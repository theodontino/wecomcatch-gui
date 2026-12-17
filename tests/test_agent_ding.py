import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import HTTPException

from wecomcatch import control
from wecomcatch.dingtalk import DingCommand, DingError, DingGrant, DingService, overlap
from wecomcatch.library import Library
from wecomcatch.mcp_server import VERSION, Server

A = "ding-" + "1" * 32
B = "ding-" + "2" * 32
C = "ding-" + "3" * 32


def msg(value):
    return {"content": value, "time": "", "sender": "", "direction": "unknown", "kind": "text"}


class Desktop:
    profile = "school"
    selected = A
    position = 1
    preview = "chemistry"
    draft = ""

    def __call__(self, op, **kw):
        if kw.get("profile", self.profile) != self.profile:
            raise DingError("profileChanged")
        if op == "profile":
            return {"profile": self.profile}
        if op == "catalog":
            return {
                "current": self.selected,
                "profile": self.profile,
                "rows": [
                    dict(id=x, title="测试群", unread=x == C, preview=self.preview)
                    for x in (A, B, C)
                ],
            }
        if op == "select":
            assert kw["expected"] == self.selected
            assert kw["target"] != C
            self.selected = kw["target"]
            return {}
        if kw["target"] != self.selected:
            raise DingError("selectionChanged")
        if op == "position":
            self.position = kw["position"]
            return {}
        if op == "read":
            page = (
                ["化学", "x", "试卷 13800138000"] if self.position == 1 else ["前页", "化学", "x"]
            )
            return {"messages": [msg(x) for x in page], "position": self.position}
        if op == "inspectDraft":
            if self.draft:
                raise DingError("existingDraft")
            return {"empty": True}
        if op == "fill":
            self.draft = kw["text"]
            return {"filled": True, "messageSent": False}
        raise AssertionError(op)


class DingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.desktop = Desktop()
        self.service = DingService(lambda: root / "archive.sqlite3", self.desktop)
        self.service.session = "synthetic"
        for p in [
            patch.object(control, "CONTROL_LOCK_PATH", root / "control"),
            patch.dict(os.environ, WECOMCATCH_REDACTION_MAP_PATH=str(root / "map")),
        ]:
            p.start()
            self.addCleanup(p.stop)
        self.grant("archive")

    def grant(self, scope, enabled=True):
        return self.service.grant(DingGrant(secret="synthetic", scope=scope, enabled=enabled))

    def request(self, action, **kw):
        return self.service.execute(DingCommand(action=action, **kw))

    def sync(self, mode="full", pages=2):
        with self.service.db() as db:
            self.service.sync(db, "school", DingCommand(action="sync", mode=mode, pages=pages))

    def test_pagination_context_unread_and_incremental(self):
        self.sync()
        self.assertEqual(self.desktop.selected, A)
        self.assertEqual(self.desktop.position, 1)
        self.assertEqual(self.request("status")["messages"], 8)
        self.assertEqual(self.request("messages", target=C)["items"], [])
        self.sync()
        self.sync("quick")
        self.assertEqual(self.request("status")["messages"], 8)
        found = self.request("search", query="化学", limit=1)
        self.assertEqual(found["nextOffset"], 1)
        self.assertNotIn("测试群", str(found))
        page = self.request("packet", target=A, query="试卷")
        self.assertEqual(len(page["items"]), 3)
        self.assertNotIn("13800138000", str(page))
        self.assertFalse(overlap([msg("X")] * 3, [msg("X"), msg("X"), msg("Y")]))

    def test_unverifiable_header_skips_only_one_chat(self):
        def helper(op, **kw):
            if op == "read" and kw["target"] == A:
                raise DingError("unsupportedChat")
            return self.desktop(op, **kw)

        self.service.helper = helper
        self.sync("quick")
        status = self.request("status")
        self.assertEqual((status["failed"], status["added"]), (1, 4))
        self.assertEqual(self.desktop.selected, A)
        self.assertFalse(self.request("messages", target=A)["items"])

    def test_empty_selection_limits_current_but_allows_quick(self):
        self.desktop.selected = ""
        with self.assertRaises(DingError):
            self.sync("current")
        self.sync("quick")
        self.assertEqual(self.request("status")["messages"], 8)
        self.assertEqual(self.desktop.selected, B)

    def test_time_direction_and_shared_date_filter(self):
        from wecomcatch.agent_workflows import WorkflowRequest, ding_data
        from wecomcatch.dingtalk import marker_time, normalize_page

        self.sync("full", pages=1)
        self.assertEqual(self.request("status")["pending"], 2)
        self.assertIsNone(marker_time("12:35"))
        self.assertIsNone(marker_time("2026年13月10日 17:10"))
        page = {"messages": [{**msg("abc"), "time": "2026年12月14日 22:00"}, msg("xyz")]}
        normalize_page(page)
        with self.service.db() as db:
            self.service.record(db, A, page["messages"], "fits", True)
            page["messages"][0]["direction"] = "incoming"
            self.assertEqual(self.service.record(db, A, page["messages"], "fits", True), 0)
        req = WorkflowRequest(
            workflow="research",
            source="dingtalk",
            targets=[A],
            startDate="2026-12-14",
            endDate="2026-12-14",
        )
        results, _ = ding_data(self.service, req)
        _, _, rows, coverage = results[0]
        self.assertEqual(coverage["undatedInArchive"], 4)
        self.assertEqual([r["direction"] for r in rows], ["incoming"])
        self.assertEqual(rows[0]["sent_at"], "2026-12-14T22:00:00+08:00")

    def test_idle_requires_separate_grant_and_matching_session(self):
        opts = dict(
            idle=True,
            appSession="synthetic",
            mode="quick",
            pages=10,
            apply=True,
            confirmation="DING:sync:quick:10",
        )
        self.assertFalse(self.request("status")["idleEnabled"])
        with self.assertRaises(HTTPException):
            self.request("sync", **opts)
        self.grant("idle")
        self.assertTrue(self.service.progress()["idleEnabled"])
        self.assertFalse(self.request("status")["draftEnabled"])
        for extra in [
            dict(appSession="other"),
            dict(mode="full", confirmation="DING:sync:full:10"),
            dict(pages=500, confirmation="DING:sync:quick:500"),
        ]:
            with self.assertRaises(HTTPException):
                self.request("sync", **{**opts, **extra})
        started = threading.Event()

        def helper(op, **kwargs):
            if op == "read":
                started.set()
                self.service.cancel.wait(2)
                raise DingError("stopped")
            return self.desktop(op, **kwargs)

        self.service.helper = helper
        reply = self.request("sync", **opts)
        self.assertTrue(started.wait(2))
        self.assertTrue(reply["idleRun"].startswith("ding-idle-"))
        self.assertEqual(self.service.progress()["idleRun"], reply["idleRun"])
        self.assertEqual(self.request("stop", idleRun="old")["state"], "already_finished")
        self.assertFalse(self.service.cancel.is_set())
        self.assertEqual(self.request("stop", idleRun=reply["idleRun"])["state"], "stop_requested")
        deadline = time.monotonic() + 2
        while self.service.running and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(self.service.running)
        self.assertEqual(self.request("status")["state"], "stopped")
        self.assertFalse(self.service.progress()["idleRun"])
        self.desktop.profile = "different"
        self.grant("archive")
        self.assertFalse(self.request("status")["idleEnabled"])

    def test_idle_defers_unchanged_gaps_without_removing_pending(self):
        self.sync("full", pages=2)
        calls = []

        def helper(op, **kw):
            calls.append(op)
            return self.desktop(op, **kw)

        self.service.helper = helper
        with self.service.db() as db:
            self.service.sync(
                db, "school", DingCommand(action="sync", mode="quick", idle=True, pages=10)
            )
        self.assertEqual(calls, ["catalog"])
        self.assertEqual(self.request("status")["pending"], 2)
        self.desktop.preview = "changed"
        with self.service.db() as db:
            self.service.sync(
                db, "school", DingCommand(action="sync", mode="quick", idle=True, pages=10)
            )
        self.assertIn("read", calls)
        self.assertEqual(self.request("status")["pending"], 0)

    def test_stop_checkpoints_confirmed_pages_before_leaving_chat(self):
        calls = []

        def helper(op, **kw):
            calls.append(op)
            if op == "read":
                return {**self.desktop(op, **kw), "wheel": True}
            if op == "older":
                if calls.count("older") == 1:
                    return {"messages": [msg("early"), msg("化学"), msg("x")], "position": 0.5}
                self.service.cancel.set()
                raise DingError("stopped")
            return self.desktop(op, **kw)

        self.service.helper = helper
        with self.assertRaisesRegex(DingError, "stopped"):
            self.sync("full", pages=100)
        status = self.request("status")
        self.assertEqual((status["messages"], status["pending"], status["done"]), (4, 2, 0))
        self.assertEqual(status["pendingByHistoryEnd"]["interrupted"], 1)
        self.assertNotIn("bottom", calls)
        self.assertNotIn("select", calls)

    def test_stop_interrupts_page_without_selection_or_scroll_restore(self):
        calls = []
        hit = threading.Event()

        def helper(op, **kw):
            calls.append(op)
            if op == "read":
                return {**self.desktop(op, **kw), "wheel": True}
            if op == "older":
                hit.set()
                return wait_for_stop()
            return self.desktop(op, **kw)

        def wait_for_stop():
            self.service.cancel.wait(2)
            raise DingError("stopped")

        self.service.helper = helper
        self.request("sync", mode="full", pages=10, apply=True, confirmation="DING:sync:full:10")
        self.assertTrue(hit.wait(2))
        self.request("stop")
        until = time.monotonic() + 1
        while self.service.running and time.monotonic() < until:
            time.sleep(0.01)
        self.assertEqual(calls[-1], "older")
        self.assertEqual(self.request("status")["state"], "stopped")
        self.assertEqual(self.request("status")["pending"], 2)
        self.service.helper = self.desktop
        self.request("sync", mode="resume", pages=5, apply=True, confirmation="DING:sync:resume:5")
        until = time.monotonic() + 2
        while self.service.running and time.monotonic() < until:
            time.sleep(0.01)
        self.assertEqual(self.request("status")["pending"], 0)

    def test_cancel_active_helper(self):
        from wecomcatch.dingtalk import run_helper

        event = threading.Event()
        timer = threading.Timer(0.08, event.set)
        timer.start()
        start = time.monotonic()
        with self.assertRaisesRegex(DingError, "stopped"):
            run_helper(self.sleeper(), b"{}", event)
        self.assertLess(time.monotonic() - start, 1)

    def sleeper(self):
        path = self.service.path().parent / "synthetic-helper"
        path.write_text("#!/bin/sh\nexec /bin/sleep 3\n")
        path.chmod(0o700)
        return path

    def test_preview_replaced_before_accepting_fits(self):
        reads = []

        def helper(op, **kw):
            if op == "read":
                reads.append(op)
                return {
                    "wheel": True,
                    "fits": True,
                    "messages": [msg("preview")]
                    if len(reads) % 2
                    else [msg("actual"), msg("latest")],
                }
            return self.desktop(op, **kw)

        self.service.helper = helper
        with patch("wecomcatch.dingtalk.time.sleep"):
            self.sync("full", pages=10)
        self.assertEqual(self.request("status")["messages"], 4)
        self.assertEqual(self.request("status")["pendingByCoverage"], {})
        self.assertNotIn("preview", str(self.request("messages", target=A)))

    def test_repeated_reads_only_fill_verified_missing_context(self):
        from wecomcatch.dingtalk import verified_hints

        first = "2026-12-01T08:20:00+08:00"
        second = "2026-12-01T08:24:00+08:00"
        old = [msg("alpha"), {**msg("beta"), "time": second}, msg("gamma")]
        new = [{**old[0], "time": first}, old[1], {**old[2], "time": second}]
        self.assertEqual(verified_hints(old, new), [(0, {"time": first}), (2, {"time": second})])
        self.assertFalse(verified_hints(old, [*new[:2], {**new[2], "time": first}]))
        self.assertFalse(verified_hints([{**old[0], "timeConflict": True}], new[:1]))
        self.assertFalse(verified_hints(old[:1], [{**new[0], "time": "08:20"}]))
        self.sync("full", pages=1)
        with self.service.db() as db:
            self.service.record(db, A, old, "fits", True)
            self.assertEqual(self.service.record(db, A, new, "fits", True), 0)
            self.assertEqual(self.service.latest(db, A)[1], new)

    def test_disputed_time_requires_same_live_nodes(self):
        from wecomcatch.dingtalk import live_overlap

        old = [{**msg(x), "time": "2026-01-01"} for x in "abcdef"]
        new = [dict(m) for m in old[1:]] + [msg("g")]
        new[2]["time"] = "2026-01-02"
        self.assertEqual(live_overlap({"messages": old}, new), 0)
        self.assertEqual(live_overlap({"messages": old, "sharedNodes": 5}, new), 5)
        self.assertEqual(new[2]["time"], "")
        self.assertEqual(old[3]["time"], "2026-01-01")

    def test_single_text_frame_only_bridges_an_unambiguous_live_seam(self):
        from wecomcatch.dingtalk import live_overlap

        shared = {**msg("synthetic attachment notes"), "rowFrame": [34, 423, 200, 57]}
        page = {"messages": [msg("older"), shared], "priorViewport": 2}
        newest = [dict(shared), msg("newer")]
        self.assertEqual(live_overlap(page, newest), 1)
        self.assertEqual(overlap(page["messages"], newest), 0)
        self.assertEqual(live_overlap({"messages": page["messages"]}, newest), 0)
        self.assertEqual(live_overlap(page, [shared, dict(shared)]), 0)
        self.assertEqual(live_overlap(page, [{**shared, "rowFrame": [34, 211, 200, 57]}]), 0)
        brief = {**shared, "content": "好的"}
        self.assertEqual(live_overlap({**page, "messages": [msg("before"), brief]}, [brief]), 0)

    def test_image_placeholders_need_both_node_and_geometry(self):
        from wecomcatch.dingtalk import live_overlap

        def picture(y):
            return {**msg("[attachment:image]"), "kind": "image", "imageFrame": [70, y, 100, 95]}

        older = [picture(340), picture(220), picture(110)]
        recent = [picture(220), picture(110), picture(0)]
        page = {"messages": older, "priorViewport": 3}
        self.assertEqual(live_overlap(page, recent), 0)
        page["sharedNodes"] = 2
        self.assertEqual(live_overlap(page, recent), 2)
        self.assertEqual(live_overlap(page, [picture(330), *recent[1:]]), 0)
        page["sharedNodes"] = 1
        self.assertEqual(live_overlap(page, recent[1:]), 1)
        self.assertEqual(live_overlap(page, [picture(220)]), 0)

    def test_multiple_time_conflicts_need_confirmed_adjacent_viewports(self):
        from wecomcatch.dingtalk import live_overlap

        incoming = [{**msg(x), "time": "2026-12-05"} for x in "abcde"]
        previous = [{**x, "time": "2026-12-07"} for x in incoming]
        page = {"messages": incoming, "sharedNodes": 5}
        self.assertEqual(live_overlap(page, previous), 0)
        page["priorViewport"] = 5
        previous[0]["direction"] = "incoming"
        incoming[0]["direction"] = "outgoing"
        self.assertEqual(live_overlap(page, previous), 0)
        incoming[0]["direction"] = "incoming"
        self.assertEqual(live_overlap(page, previous), 5)
        self.assertFalse(any(m["time"] for m in previous))
        self.assertTrue(all(m["time"] for m in incoming))

    def test_single_boundary_only_with_live_node_evidence(self):
        from wecomcatch.dingtalk import live_overlap

        page = {"messages": [msg("older"), msg("shared")]}
        recent = [msg("shared"), msg("new")]
        self.assertEqual(live_overlap(page, recent), 0)
        page["sharedNodes"] = 1
        self.assertEqual(live_overlap(page, recent), 1)
        self.assertEqual(live_overlap(page, recent + [msg("shared")]), 0)
        self.assertEqual(live_overlap(page, [msg("different")]), 0)
        self.assertEqual(overlap(page["messages"], recent), 0)
        page["messages"][-1]["time"] = "2026-12-03"
        recent[0]["time"] = "2026-12-04"
        self.assertEqual(live_overlap(page, recent), 0)

    def test_wheel_needs_earlier_content_and_restores_tail(self):
        calls = []

        def helper(op, **kw):
            calls.append(op)
            if op == "read":
                return {**self.desktop(op, **kw), "wheel": True}
            if op == "older":
                self.desktop.position = 0 if kw["target"] == A else 1
                return {**self.desktop("read", **kw), "position": 0}
            if op == "bottom":
                self.desktop.position = 1
                return self.desktop("read", **kw)
            return self.desktop(op, **kw)

        self.service.helper = helper
        self.sync("full", pages=10)
        self.assertEqual(calls.count("bottom"), 2)
        self.assertNotIn("position", calls)
        self.assertEqual(self.request("status")["pending"], 1)
        self.assertEqual(self.request("messages", target=A)["items"][-1]["content"], "前页")
        self.assertEqual(self.request("messages", target=B)["items"][0]["coverage"], "no_progress")

    def test_duplicate_hint_respects_dates_and_pagination(self):
        self.sync("full", pages=1)
        old = [{**msg(x), "time": "2026-12-05T11:30:00+08:00"} for x in "abcd"]
        image = {**msg("[attachment:image]"), "kind": "image"}
        with self.service.db() as db:
            self.service.record(db, A, old, "fits", True)
            self.service.record(db, A, [*old[:2], image, *old[2:]], "fits", True)
            self.service.record(db, B, old, "fits", True)
            self.service.record(
                db, B, [{**r, "time": "2026-12-06T11:30:00+08:00"} for r in old], "fits", True
            )
        recent = self.request("messages", target=A, limit=1)["items"][0]
        prior = self.request("messages", target=A, offset=5, limit=1)["items"][0]
        self.assertEqual(prior["possibleDuplicateOf"], recent["id"])
        self.assertNotEqual(prior["id"], recent["id"])
        self.assertFalse(
            any("possibleDuplicateOf" in row for row in self.request("messages", target=B)["items"])
        )

    def test_detached_duplicate_hints_do_not_pick_an_ambiguous_target(self):
        self.sync("current", pages=1)
        old = [{**msg(x), "time": "2026-12-05T11:30:00+08:00"} for x in "abcd"]
        with self.service.db() as db:
            self.service.record(db, A, old, "gap", True)
            self.service.save_parts(db, A, [[msg("unrelated")], old])
        result = self.service.workflow_rows(A)
        self.assertEqual(result[0]["possibleDuplicateOf"], result[5]["id"])
        with self.service.db() as db:
            self.service.save_parts(db, A, [[msg("unrelated")], old, old])
        item = self.request("messages", target=A, limit=1)["items"][0]
        self.assertEqual(item["possibleDuplicateCount"], 2)
        self.assertNotIn("possibleDuplicateOf", item)

    def test_large_workflow_uses_one_authorized_read_and_keeps_redaction(self):
        self.sync("current", pages=1)
        with self.service.db() as db:
            self.service.record(db, A, [msg(str(i)) for i in range(300)], "fits", True)
        with patch.object(self.service, "query", wraps=self.service.query) as query:
            rows = self.service.workflow_rows(A)
            self.assertEqual(query.call_count, 1)
        self.assertEqual(len(rows), 303)
        self.assertNotIn("13800138000", str(rows))
        self.assertEqual(len(self.request("messages", target=A, limit=10)["items"]), 10)
        self.grant("archive", False)
        with self.assertRaises(HTTPException):
            self.service.workflow_rows(A)

    def test_image_upgrade_keeps_text_ids_and_positions_readable(self):
        self.sync("full", pages=1)
        old = [{**msg(x), "time": f"2026-12-05T11:3{i}:00+08:00"} for i, x in enumerate("abcd")]
        image = {**msg("[attachment:image]"), "kind": "image"}
        fresh = [msg("before"), *old[:2], image, *old[2:], msg("after")]
        with self.service.db() as db:
            self.service.record(db, A, old, "fits", True)
            segment, _ = self.service.latest(db, A)
            ids = [
                r[0]
                for r in db.execute(
                    "select id from messages where segment=? order by position", (segment,)
                )
            ]
            self.assertEqual(self.service.record(db, A, fresh, "fits", True), 3)
            self.assertEqual(self.service.record(db, A, fresh, "fits", True), 0)
            self.assertEqual(self.service.latest(db, A), (segment, fresh))
            new = [
                r[0]
                for r in db.execute(
                    "select id from messages where segment=? order by position", (segment,)
                )
            ]
            self.assertEqual(ids, new[1:3] + new[4:6])
            self.service.record(db, B, old, "fits", True)
            original, _ = self.service.latest(db, B)
            fresh[1] = {**fresh[1], "direction": "outgoing", "time": "2026-12-07T11:30:00+08:00"}
            self.service.record(db, B, fresh, "fits", True)
            self.assertNotEqual(self.service.latest(db, B)[0], original)

    def test_budget_tracks_mode_and_honors_explicit_limits(self):
        for mode, expected in (("current", 1), ("quick", 10), ("full", 500), ("resume", 500)):
            self.assertEqual(self.request("sync", mode=mode)["pages"], expected)
            self.assertEqual(self.request("sync", mode=mode, pages=30)["pages"], 30)
            self.assertEqual(
                DingCommand(action="sync", mode=mode, confirmation=f"DING:sync:{mode}:1").pages, 1
            )

    def test_stalled_middle_retries_before_switching(self):
        calls = []

        def helper(op, **kw):
            if op == "older":
                calls.append(kw["bridge"])
            if op in ("read", "older", "bottom"):
                if op == "bottom" or not calls:
                    return {
                        "wheel": True,
                        "height": 2000,
                        "position": 1,
                        "messages": [msg(x) for x in "efgh"],
                    }
                value = "abcd" if True in calls else "cdef"
                return {
                    "wheel": True,
                    "height": 2000,
                    "position": 0 if True in calls else 0.4,
                    "messages": [msg(x) for x in value],
                }
            return self.desktop(op, **kw)

        self.service.helper = helper
        with patch.object(self.service.cancel, "wait"):
            self.sync("current", pages=12)
        self.assertEqual(calls.count(True), 1)
        self.assertEqual(self.request("messages", target=A)["items"][-1]["content"], "a")
        self.assertEqual(self.request("status")["pending"], 0)

    def test_failed_bridge_does_not_end_history_or_link_across_gap(self):
        calls = []

        def helper(op, **kw):
            if op in {"read", "bottom"}:
                return {"wheel": True, "messages": [msg(x) for x in "ghij"], "position": 1}
            if op == "older":
                calls.append(kw["bridge"])
                n = len(calls)
                body = "cdef" if n == 1 else "ghij" if n == 2 else "abcd"
                return {"messages": [msg(x) for x in body], "position": 0 if n >= 3 else 0.5}
            return self.desktop(op, **kw)

        self.service.helper = helper
        for _ in range(2):
            calls.clear()
            self.sync("current", pages=9)
            self.assertEqual(calls, [False, True, False, False, False])
            self.assertEqual(self.request("status")["pending"], 1)
            self.assertEqual(self.request("status")["pendingByHistoryEnd"], {"stationary": 1})
            result = self.request("messages", target=A)["items"]
            self.assertEqual([r["content"] for r in result], list("jihgfedcba"))
            self.assertNotEqual(result[0]["segment"], result[-1]["segment"])
            self.assertEqual(len(self.request("packet", target=A, query="g")["items"]), 3)
            self.assertEqual(result[-1]["segmentCoverage"], "history_gap")

    def test_delayed_load_after_two_stationary_probes(self):
        n = 0

        def helper(op, **kw):
            nonlocal n
            if op in {"read", "older", "bottom"}:
                if op == "older":
                    n += 1
                if op == "bottom" or not n:
                    return {
                        "wheel": True,
                        "height": 900,
                        "position": 1,
                        "messages": [msg(x) for x in "efgh"],
                    }
                value = "cdef" if n < 3 else "abcd"
                return {
                    "wheel": True,
                    "height": 900,
                    "position": 0,
                    "messages": [msg(x) for x in value],
                }
            return self.desktop(op, **kw)

        self.service.helper = helper
        with patch.object(self.service.cancel, "wait"):
            self.sync("current", pages=12)
        self.assertEqual(n, 6)
        self.assertEqual(
            [r["content"] for r in self.request("messages", target=A)["items"]], list("hgfedcba")
        )

    def test_restore_requires_position_and_failure_stays_visible(self):
        calls = []

        def helper(op, **kw):
            if op == "read" and kw["target"] == B:
                raise DingError("unsupportedChat")
            if op == "read":
                return {**self.desktop(op, **kw), "wheel": True}
            if op == "older":
                return {"messages": [msg("early"), msg("化学"), msg("x")], "position": 0}
            if op == "bottom":
                calls.append(kw["restoreOnly"])
                return {}
            return self.desktop(op, **kw)

        self.service.helper = helper
        self.sync("full", pages=4)
        self.assertEqual(calls, [True] * 24)
        self.assertEqual(self.request("status")["reason"], "restore_failed")

    def test_small_reverse_step_bridges_a_scroll_gap(self):
        self.request("search")
        steps = []

        def helper(op, **kw):
            if op in ("read", "bottom"):
                return {"position": 1, "wheel": True, "messages": [msg(x) for x in "efgh"]}
            if op == "older":
                steps.append((kw["bridge"], kw["fine"]))
                value = "cdef" if kw["bridge"] else "abcd"
                return {"position": 0.5 if kw["bridge"] else 0, "messages": [msg(x) for x in value]}
            return self.desktop(op, **kw)

        self.service.helper = helper
        self.sync("current", pages=6)
        self.assertEqual([v[0] for v in steps], [False, True, False, False, False])
        self.assertTrue(steps[2][1])
        self.assertEqual(self.request("status")["pending"], 0)
        self.assertEqual(
            [r["content"] for r in self.request("messages", target=A)["items"]], list("hgfedcba")
        )

    def test_prior_pieces_only_accelerate_unique_contiguous_windows(self):
        from wecomcatch.desktop_history import CheckpointIndex
        from wecomcatch.dingtalk import compatible, message_key

        blocks = [[msg(str(i)) for i in range(n, n + 36)] for n in [0, 36, 70]]
        index = CheckpointIndex(blocks, key=message_key, compatible=compatible)
        self.assertEqual(index.locate(blocks[1][13:20]), (blocks[1], 13))
        self.assertIsNone(index.locate(blocks[0][-2:] + blocks[1][:3]))
        self.assertIsNone(index.locate(blocks[0][:4] + [msg("mismatch")]))
        ambig = CheckpointIndex([blocks[1], blocks[1]], key=message_key, compatible=compatible)
        self.assertIsNone(ambig.locate(blocks[1][:4]))
        with self.service.db() as db:
            self.service.record(db, A, blocks[0], "gap", True)
            self.service.save_parts(db, A, blocks[1:])
            saved = self.service.history_checkpoints(db, A, blocks[0])
            self.assertEqual(saved.locate(blocks[1][20:26])[1], 20)
            other = self.service.history_checkpoints(db, B, [])
            self.assertIsNone(other.locate(blocks[1][20:26]))

    def test_resume_jumps_only_inside_verified_saved_history(self):
        self.sync("full", pages=1)
        baseline = [msg(str(i)) for i in range(60)]
        steps = []
        with self.service.db() as db:
            with db:
                self.service.record(db, A, baseline, "page_limit", True)
            pages = iter([baseline[24:30], baseline[0:28], [msg("earlier")] + baseline[:6]])

            def read(op, **kw):
                if op in {"read", "bottom"}:
                    return {"wheel": True, "messages": baseline[-6:], "position": 1}
                self.assertEqual(op, "older")
                steps.append(kw["fast"])
                return {"wheel": True, "messages": next(pages), "position": 0.1}

            self.service.helper = read
            self.assertEqual(self.service.history(db, "school", A, 4, "resume"), 1)
            self.assertEqual(steps, [True, False, False])
            self.assertEqual(self.service.latest(db, A)[1], [msg("earlier")] + baseline)

            def unknown(op, **kw):
                if op == "older":
                    return {"wheel": True, "messages": [msg("unrelated")], "position": 0.1}
                return read(op, **kw)

            self.service.helper = unknown
            self.assertEqual(self.service.history(db, "school", A, 2, "resume"), 0)
            self.assertEqual(
                db.execute("SELECT coverage FROM chats WHERE id=?", (A,)).fetchone()[0], "gap"
            )

    def test_visible_capture_cannot_clear_incomplete_history(self):
        self.sync("full", pages=2)
        self.sync("current", pages=1)
        self.assertEqual(self.request("status")["pending"], 2)
        self.sync("resume", pages=5)
        self.assertEqual(self.request("status")["pending"], 0)

    def test_resume_only_revisits_unfinished_history(self):
        self.sync("full", pages=2)
        self.assertEqual(self.request("status")["pending"], 2)
        self.sync("resume", pages=4)
        self.assertEqual(self.request("status")["pending"], 0)
        self.assertEqual(self.request("status")["messages"], 8)
        self.assertEqual(self.request("status")["recommendation"], "quick")
        self.sync("resume", pages=4)
        self.assertEqual(self.request("status")["total"], 0)

    def test_user_selection_change_yields_without_reselecting(self):
        attempts = []

        def helper(op, **kw):
            if op == "select":
                attempts.append(kw["target"])
            if op == "read" and kw["target"] == B:
                raise DingError("selectionChanged")
            return self.desktop(op, **kw)

        self.service.helper = helper
        with self.assertRaises(DingError):
            self.sync("quick")
        self.assertEqual(attempts, [B])

    def test_authorization_switches_and_nonoverwriting(self):
        self.sync("current")
        self.assertEqual(self.request("status")["conversations"], 1)
        with self.assertRaises(HTTPException):
            self.request("draft", target=A)
        self.grant("draft")
        self.assertTrue(self.request("draft", target=A)["dryRun"])
        with self.assertRaises(HTTPException):
            self.request("draft", target=A, text="private", apply=True)
        with control.WeComControlLease.acquire("synthetic"):
            with self.assertRaises(HTTPException):
                self.request("draft", target=A)
        with self.assertRaises(HTTPException):
            self.request("draft", target=B)
        kw = dict(target=A, text="synthetic", confirmation="DING:draft:" + A, apply=True)
        self.assertFalse(self.request("draft", **kw)["messageSent"])
        with self.assertRaises(HTTPException):
            self.request("draft", **kw)
        self.desktop.profile = "another"
        with self.assertRaises(HTTPException):
            self.request("draft", target=A)
        self.grant("archive")
        self.assertFalse(self.request("status")["draftEnabled"])
        self.assertEqual(self.request("search")["items"], [])
        self.grant("archive", False)
        with self.assertRaises(HTTPException):
            self.request("search")

    def test_preview_stop_and_untrusted_grant(self):
        with self.assertRaises(HTTPException):
            self.service.grant(DingGrant(secret="other", scope="draft", enabled=True))
        self.assertTrue(self.request("sync", mode="full")["dryRun"])
        self.assertFalse(self.request("status")["messages"])
        self.request("stop")
        with self.assertRaises(DingError):
            self.sync()

    def test_async_sync_and_ding_file_candidates(self):
        self.assertEqual(
            self.request("sync", apply=True, confirmation="DING:sync:current:1")["state"], "running"
        )
        deadline = time.monotonic() + 3
        while self.service.running and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.request("status")["added"], 3)
        self.assertEqual(self.request("messages", target=A)["missingTimeOnPage"], 3)
        with self.service.db() as db:
            self.service.record(db, A, [{**msg("synthetic.txt"), "kind": "file"}], "visible", True)
        self.assertEqual(self.request("status")["gaps"], 1)
        base = self.service.path().parent
        with tempfile.TemporaryDirectory() as other:
            export = Path(other)
            (export / "synthetic.txt").write_text("only a fixture")
            with patch.dict(os.environ, WCG_DINGTALK_EXPORT_DIR=str(export)):
                lib = Library(self.service.path, lambda: base / "wecom")
                with lib.db() as db:
                    lib._scan(db)
        self.assertEqual(len(self.request("files", target=A)["items"][0]["libraryCandidates"]), 1)


class MCPTests(unittest.TestCase):
    def test_legacy_modern_and_no_action_dispatch(self):
        client = Mock()
        server = Server(client)

        def rpc(method, params=None):
            return server.reply(dict(jsonrpc="2.0", id=42, method=method, params=params or {}))

        self.assertIn("error", rpc("tools/list"))
        meta = {
            "io.modelcontextprotocol/protocolVersion": VERSION,
            "io.modelcontextprotocol/clientCapabilities": {},
        }
        self.assertEqual(
            rpc("server/discover", {"_meta": meta})["result"]["supportedVersions"], [VERSION]
        )
        self.assertEqual(rpc("tools/list", {"_meta": meta})["result"]["resultType"], "complete")
        rpc("initialize", dict(protocolVersion="2025-11-25"))
        server.reply(dict(jsonrpc="2.0", method="notifications/initialized"))
        tools = rpc("tools/list")["result"]["tools"]
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in tools))
        for name, args in [
            ("ding", {}),
            ("wcg_search", {"source": "dingtalk", "query": "", "apply": True}),
            ("wcg_library", {"view": "other"}),
            ("wcg_messages", {"source": "wecom", "target": "ding-bad"}),
        ]:
            self.assertEqual(
                rpc("tools/call", dict(name=name, arguments=args))["error"]["code"], -32602
            )
        self.assertEqual(client.mock_calls, [])
        client.ding.return_value = {"items": []}
        answer = rpc(
            "tools/call",
            dict(name="wcg_search", arguments={"source": "dingtalk", "query": "example"}),
        )
        self.assertEqual(json.loads(answer["result"]["content"][0]["text"]), {"items": []})
        client.ding.assert_called_once_with(
            "search", target="", query="example", limit=30, offset=0
        )
