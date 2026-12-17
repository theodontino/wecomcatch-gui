import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_local_files
from fastapi import HTTPException

from wecomcatch import control
from wecomcatch.agent_workflows import Grant, WorkflowRequest, Workflows, settle
from wecomcatch.attachment_output import materialize
from wecomcatch.library import Library, LibraryAction
from wecomcatch.visible import normalize_visible_messages


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.seed = test_local_files.LocalFileExportTest()
        self.seed.setUp()
        self.addCleanup(self.seed.tearDown)
        self.root = self.seed.root
        for p in (
            patch.object(control, "CONTROL_LOCK_PATH", self.root / "lease"),
            patch.dict(
                os.environ,
                WCG_DINGTALK_EXPORT_DIR="",
                WECOMCATCH_REDACTION_MAP_PATH=str(self.root / "safe.json"),
            ),
            patch("wecomcatch.library.extract", return_value=("sample", None, "text")),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.lib = Library(lambda: self.seed.archive_path, lambda: self.seed.wecom_root)
        self.service = Workflows(self.lib, None)
        self.service.session = "fixture-secret"

    def test_research_exclusions_dates_and_followup(self):
        result = self.service.run(
            WorkflowRequest(
                workflow="research", query="试卷", targets=["conv-alpha", "conv-filtered"]
            )
        )
        self.assertEqual(result["items"][1]["coverage"]["state"], "unavailable")
        result = self.service.run(
            WorkflowRequest(
                workflow="follow-up", targets=["conv-alpha"], endDate="2026-09-10", tail=2
            )
        )
        row = result["items"][0]
        self.assertEqual(row["lastDirection"], "outgoing")
        self.assertEqual(len(row["evidence"]), 2)
        self.assertTrue(row["manualReview"])
        with self.assertRaises(HTTPException):
            self.service.run(WorkflowRequest(workflow="follow-up", days=7, source="dingtalk"))

    def test_undated_range_is_evidence_only_and_never_crosses_a_gap(self):
        from wecomcatch.agent_workflows import date_window

        def rows():
            return [
                dict(segment=1, position=i, sent_at=v, timeHint="")
                for i, v in enumerate(
                    [None, "2026-12-03T12:20:00+08:00", None, "2026-12-05T12:20:00+08:00", None]
                )
            ]

        req = WorkflowRequest(
            workflow="research", source="dingtalk", startDate="2026-12-03", endDate="2026-12-05"
        )
        selected, unknown = date_window(rows(), req)
        self.assertEqual(unknown, 3)
        self.assertEqual(len(selected), 3)
        self.assertIsNone(selected[1]["sent_at"])
        self.assertEqual(selected[1]["dateBounds"], {"from": "2026-12-03", "to": "2026-12-05"})
        for change in [dict(segment=2), dict(position=10), dict(timeHint="13:00")]:
            source = rows()
            source[2].update(change)
            self.assertEqual(len(date_window(source, req)[0]), 2)
        req.workflow = "collect"
        self.assertEqual(len(date_window(rows(), req)[0]), 2)
        req.workflow = "follow-up"
        req.endDate = "2026-12-04"
        self.assertEqual(len(date_window(rows(), req)[0]), 1)

    def test_research_stays_inside_cluster_and_preserves_actual_hits(self):
        from wecomcatch.agent_workflows import summarize

        rows = [
            dict(id=str(i), segment=segment, position=i, content=body, direction="unknown")
            for i, (segment, body) in enumerate(
                [(1, "unrelated"), (2, "needle"), (2, "after"), (2, "more"), (3, "unrelated")]
            )
        ]
        req = WorkflowRequest(workflow="research", source="dingtalk", query="needle")
        summary = summarize("chat", rows, req, {}, {})
        self.assertEqual([e["id"] for e in summary["evidence"]], ["1", "2", "3"])
        self.assertEqual(summary["contextGroups"], 1)
        req.tail = 1
        summary = summarize("chat", rows, req, {}, {})
        self.assertTrue(summary["truncated"])
        self.assertTrue(summary["evidence"][0]["hit"])
        req.query = "missing"
        self.assertEqual(summarize("chat", rows, req, {}, {})["evidence"], [])
        req.workflow = "follow-up"
        req.tail = 12
        self.assertEqual(
            [e["contextGroup"] for e in summarize("chat", rows, req, {}, {})["evidence"]],
            [1, 2, 2, 2, 3],
        )

    def test_removed_rows_never_join_across_a_date_filter(self):
        from wecomcatch.agent_workflows import date_window, summarize

        for source in ["wecom", "dingtalk"]:
            rows = [
                dict(id=str(i), content=body, direction="incoming", sent_at=dt)
                for i, (dt, body) in enumerate(
                    [("2026-12-02", "hit"), ("2026-12-03", "omit"), ("2026-12-02", "unrelated")]
                )
            ]
            if source == "dingtalk":
                for i, row in enumerate(rows):
                    row.update(segment=1, position=i)
            req = WorkflowRequest(
                workflow="research", source=source, endDate="2026-12-02", query="hit"
            )
            selected, _ = date_window(rows, req)
            self.assertEqual(len(selected), 2)
            self.assertEqual(
                [r["id"] for r in summarize("chat", selected, req, {}, {})["evidence"]], ["0"]
            )
            req.query = ""
            self.assertEqual(summarize("chat", selected, req, {}, {})["contextGroups"], 2)

    def test_static_forward_and_collision(self):
        nodes = [
            {"role": "AXStaticText", "value": "虚构甲的聊天记录"},
            {"role": "AXStaticText", "value": "虚构甲：[图片]" * 4},
        ]
        row = normalize_visible_messages({"rows": [{"nodes": nodes, "source_index": 4}]}, "fixture")
        self.assertEqual(row[0]["content"], "[forward] 虚构甲的聊天记录")
        with self.lib.db() as db:
            self.lib._scan(db)
        q = WorkflowRequest(workflow="collect", targets=["conv-alpha"], query="物理")
        result = self.service.run(q)
        self.assertEqual(result["unique"], 1)
        second = self.seed.files_dir / "other"
        second.mkdir()
        (second / "物理期中分析.pdf").write_bytes(b"another")
        with self.lib.db() as db:
            self.lib._scan(db)
        result = self.service.run(q)
        self.assertFalse(result["ids"])
        self.assertEqual(result["items"][0]["state"], "ambiguous")

    def test_partial_forward_more_than_preview(self):
        def fetch(request, **kwargs):
            if request["op"] == "discover":
                return {"items": [dict(hint="[forward] 虚构甲的聊天记录", ordinal=8)]}
            items = []
            for i in range(5):
                path = self.seed.files_dir / f"{i}.png"
                path.write_bytes(
                    b"\x89PNG\r\n\x1a\nsynthetic-image" + bytes([i % 3]) + b"IEND\xaeB\x60\x82"
                )
                items.append(
                    dict(ordinal=i, state="local", path=str(path), hint="[attachment:image]")
                )
            items.append(dict(ordinal=5, state="expired", hint="[attachment:image]"))
            return dict(items=items, complete=True, expectedImages=4)

        self.service.invoke = fetch
        q = WorkflowRequest(
            workflow="collect",
            targets=["conv-alpha"],
            fetch=True,
            live=True,
            apply=True,
            confirmation="COLLECT",
        )
        with self.assertRaises(HTTPException):
            self.service.run(q)
        self.service.grant(Grant(secret="fixture-secret", enabled=True))
        self.service.run(q)
        self.assertTrue(self.service.lock.acquire(timeout=5))
        self.service.lock.release()
        self.assertEqual(self.service.progress["state"], "partial")
        result = self.service.result
        self.assertEqual(result["unique"], 3)
        self.assertEqual(result["duplicates"], 2)
        self.assertEqual(result["unresolved"], 1)
        self.assertEqual([item["inner"] for item in result["items"]], list(range(6)))
        self.assertNotIn("虚构甲", str(result))
        self.assertNotIn(str(self.root), str(result))
        sources = self.lib.action(LibraryAction(action="sources", id=result["ids"][0]))
        self.assertTrue(sources["matches"][0]["messageId"].startswith("live-"))

    def test_download_waits_for_stable_data_and_ignores_unrelated(self):
        file = self.seed.files_dir / "sample.pdf"
        parts = [
            dict(state="requested", hint="[文件] sample.pdf"),
            dict(state="requested", hint="[attachment:image]"),
        ]
        steps = iter([b"", b"%PDF-1.4", b"%PDF-1.4", b"%PDF-1.4\n%%EOF"])

        def step(_):
            data = next(steps, None)
            if data is not None:
                file.write_bytes(data)
            (self.seed.files_dir / "unrelated.png").write_bytes(b"fixture")

        settle(self.lib, parts, {}, lambda: None, delay=step)
        self.assertEqual(parts[0]["record"]["sizeBytes"], len(b"%PDF-1.4\n%%EOF"))
        self.assertEqual(parts[1]["state"], "notLoaded")

    def test_output_order_dedup_and_tamper(self):
        with tempfile.TemporaryDirectory() as folder:
            a = self.seed.files_dir / "a.txt"
            b = self.seed.files_dir / "b.txt"
            a.write_bytes(b"first")
            b.write_bytes(b"second")
            rows = [dict(path=str(p)) for p in (b, a, b)]
            with patch(
                "wecomcatch.attachment_output.transfer", return_value={"state": "copied"}
            ) as native:
                self.assertEqual(materialize(rows, "copy", False, Path(folder))["duplicates"], 1)
                native.assert_not_called()
                materialize(rows, "copy", True, Path(folder))
                self.assertEqual(
                    [Path(r["path"]).read_bytes() for r in native.call_args.args[0]["items"]],
                    [b"second", b"first"],
                )
                with self.assertRaises(ValueError):
                    materialize(
                        [dict(path=str(a), digest="unexpected")], "copy", True, Path(folder)
                    )
