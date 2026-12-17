"""Tests for read-only WeCom local file indexing and chat correlation."""

import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from wecomcatch import agent_client, database, draft_packages, gui_api, gui_database
from wecomcatch.gui_api import create_app

SHANGHAI_TZ = timezone(timedelta(hours=8))


class LocalFileExportTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="wcc-local-files-")
        self.root = Path(self.temp.name)
        self.archive_path = self.root / "archive.sqlite3"
        self.gui_path = self.root / "gui.sqlite3"
        self.wecom_root = self.root / "Profiles"
        self.files_dir = self.wecom_root / "synthetic-account" / "Caches" / "Files" / "2026-09"
        self.files_dir.mkdir(parents=True)

        self.patchers = [
            patch.object(database, "DATABASE_PATH", self.archive_path),
            patch.object(gui_api, "DATABASE_PATH", self.archive_path),
            patch.object(gui_api, "GUI_DATABASE_PATH", self.gui_path),
            patch.object(gui_database, "GUI_DATABASE_PATH", self.gui_path),
            patch.object(gui_api, "WECOM_LOCAL_DATA_ROOT", self.wecom_root),
        ]
        for patcher in self.patchers:
            patcher.start()
        self._seed_archive()
        self._seed_files()
        self.client = TestClient(create_app(allow_test_client=True))

    def tearDown(self):
        self.client.close()
        for patcher in reversed(self.patchers):
            patcher.stop()
        gui_database._INITIALIZED_DATABASES.discard(str(self.gui_path.resolve()))
        self.temp.cleanup()

    def _seed_archive(self):
        database.initialize()
        database.record_scan(
            [
                {
                    "id": "conv-alpha",
                    "title": "虚构班级群",
                    "subtitle": "教学资料交流",
                    "identity_hint": "conv-alpha",
                    "row_index": 1,
                    "archive_filter": {"excluded": False},
                },
                {
                    "id": "conv-beta",
                    "title": "虚构家长私聊",
                    "subtitle": "课后沟通",
                    "identity_hint": "conv-beta",
                    "row_index": 2,
                    "archive_filter": {"excluded": False},
                },
                {
                    "id": "conv-filtered",
                    "title": "系统消息",
                    "subtitle": "",
                    "identity_hint": "conv-filtered",
                    "row_index": 3,
                    "archive_filter": {"excluded": True},
                },
            ],
            "synthetic-scan",
        )
        rows = [
            (
                "conv-alpha",
                "m1",
                "2026-09-10T09:00:00+08:00",
                "老师",
                "outgoing",
                "大家看一下本周练习",
            ),
            (
                "conv-alpha",
                "m2",
                "2026-09-10T09:01:00+08:00",
                "老师",
                "outgoing",
                "[文件] 物理期中分析.pdf 1.2MB",
            ),
            (
                "conv-alpha",
                "m3",
                "2026-09-10T09:02:00+08:00",
                "家长甲",
                "incoming",
                "收到，晚上让孩子订正",
            ),
            (
                "conv-alpha",
                "m4",
                "2026-09-10T10:00:00+08:00",
                "老师",
                "outgoing",
                "下周发 模考安排.docx 还没下载",
            ),
            (
                "conv-alpha",
                "m5",
                "2026-09-11T08:00:00+08:00",
                "老师",
                "outgoing",
                "转发 通用通知.xlsx",
            ),
            (
                "conv-beta",
                "m6",
                "2026-09-11T08:30:00+08:00",
                "家长乙",
                "incoming",
                "我也收到了 通用通知.xlsx",
            ),
            (
                "conv-filtered",
                "m7",
                "2026-09-10T09:01:00+08:00",
                "系统",
                "incoming",
                "物理期中分析.pdf",
            ),
        ]
        grouped: dict[str, list[dict]] = {}
        for idx, (conv_id, msg_id, sent_at, sender, direction, content) in enumerate(rows, start=1):
            grouped.setdefault(conv_id, []).append(
                {
                    "id": msg_id,
                    "conversation_id": conv_id,
                    "sent_at": sent_at,
                    "time_context": sent_at[:10],
                    "sender": sender,
                    "direction": direction,
                    "message_type": "text",
                    "content": content,
                    "source_snapshot": "synthetic.json",
                    "source_row": idx,
                    "confidence": 1.0,
                    "extracted_at": "2026-09-11T09:00:00+00:00",
                }
            )
        for batch in grouped.values():
            database.merge_messages(batch)

    def _seed_files(self):
        pdf = self.files_dir / "物理期中分析.pdf"
        pdf.write_bytes(b"%PDF-synthetic")
        ts_pdf = datetime(2026, 9, 10, 9, 1, 30, tzinfo=SHANGHAI_TZ).timestamp()
        os.utime(pdf, (ts_pdf, ts_pdf))

        xlsx = self.files_dir / "通用通知.xlsx"
        xlsx.write_bytes(b"synthetic-xlsx")
        ts_xlsx = datetime(2026, 9, 11, 8, 5, 0, tzinfo=SHANGHAI_TZ).timestamp()
        os.utime(xlsx, (ts_xlsx, ts_xlsx))

        orphan = self.files_dir / "未关联草稿.txt"
        orphan.write_text("local only", encoding="utf-8")

        (self.files_dir / ".hidden.pdf").write_bytes(b"ignore")
        (self.files_dir / "downloading.tmp").write_bytes(b"ignore")

    def test_files_index_and_bidirectional_chat_matches(self):
        response = self.client.get("/api/v1/evidence/files")
        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertTrue(payload["accessible"])
        self.assertEqual(3, payload["total"])
        by_title = {item["file"]["title"]: item for item in payload["items"]}

        pdf_item = by_title["物理期中分析.pdf"]
        self.assertEqual("matched", pdf_item["matchStatus"])
        self.assertEqual(1, len(pdf_item["chatMatches"]))
        self.assertEqual("conv-alpha", pdf_item["chatMatches"][0]["conversationId"])
        self.assertEqual(2, pdf_item["chatMatches"][0]["sequencePosition"])
        self.assertEqual("document", pdf_item["file"]["category"])

        self.assertEqual("ambiguous", by_title["通用通知.xlsx"]["matchStatus"])
        self.assertEqual(2, len(by_title["通用通知.xlsx"]["chatMatches"]))
        self.assertEqual("unmatched_local_only", by_title["未关联草稿.txt"]["matchStatus"])

        detail = self.client.get(f"/api/v1/evidence/files/{pdf_item['file']['id']}")
        self.assertEqual(200, detail.status_code)
        detail_match = detail.json()["chatMatches"][0]
        self.assertEqual(["m1"], [item["id"] for item in detail_match["contextBefore"]])
        self.assertEqual(["m3", "m4"], [item["id"] for item in detail_match["contextAfter"]])

        missing = self.client.get("/api/v1/evidence/files/file:doesnotexist")
        self.assertEqual(404, missing.status_code)

    def test_conversation_files_reports_local_paths_and_not_downloaded(self):
        response = self.client.get("/api/v1/evidence/conversations/conv-alpha/files")
        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual(3, payload["total"])
        by_msg = {item["message"]["id"]: item for item in payload["items"]}

        self.assertEqual("matched", by_msg["m2"]["matchStatus"])
        self.assertEqual("物理期中分析.pdf", by_msg["m2"]["localFiles"][0]["title"])
        self.assertTrue(by_msg["m2"]["localFiles"][0]["path"].endswith("物理期中分析.pdf"))

        self.assertEqual("not_downloaded_locally", by_msg["m4"]["matchStatus"])
        self.assertEqual(["模考安排.docx"], by_msg["m4"]["mentionedFilenames"])
        self.assertEqual([], by_msg["m4"]["localFiles"])

        filtered = self.client.get("/api/v1/evidence/conversations/conv-filtered/files")
        self.assertEqual(404, filtered.status_code)

    def test_missing_wecom_root_degrades_safely(self):
        with patch.object(gui_api, "WECOM_LOCAL_DATA_ROOT", self.root / "missing"):
            response = self.client.get("/api/v1/evidence/files")
        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertFalse(payload["accessible"])
        self.assertEqual("not_found", payload["accessReason"])
        self.assertEqual([], payload["items"])

    def test_agent_cli_exposes_file_commands(self):
        caps = agent_client.capabilities()
        for cmd in ("files", "file", "conversation-files"):
            self.assertIn(cmd, caps["commands"])
            self.assertIn(cmd, caps["readOnlyCommands"])

        def fake_get(self_client, path, params=None):
            res = self.client.get(path, params=params)
            self.assertEqual(200, res.status_code)
            return res.json()

        with patch.object(agent_client.AgentClient, "_get", fake_get):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = agent_client.main(["files", "--query", "物理期中分析"])
            self.assertEqual(0, code)
            data = json.loads(buf.getvalue())
            self.assertTrue(data["ok"])
            self.assertEqual(1, data["data"]["total"])
            file_id = data["data"]["items"][0]["file"]["id"]

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                code2 = agent_client.main(["file", file_id])
            self.assertEqual(0, code2)
            self.assertEqual(
                "物理期中分析.pdf", json.loads(buf2.getvalue())["data"]["file"]["title"]
            )

            buf3 = io.StringIO()
            with redirect_stdout(buf3):
                code3 = agent_client.main(["conversation-files", "conv-alpha"])
            self.assertEqual(0, code3)
            self.assertEqual(3, json.loads(buf3.getvalue())["data"]["total"])

    def test_agent_cli_guarded_sync_and_draft_fill_actions(self):
        caps = agent_client.capabilities()
        for cmd in ("sync-start", "sync-stop", "draft-fill"):
            self.assertIn(cmd, caps["commands"])
            self.assertIn(cmd, caps["dryRunCommands"])
            self.assertIn(cmd, caps["explicitApplyCommands"])

        posted = []

        def fake_get(self_client, path, params=None):
            if path == "/api/v1/runtime/identity":
                return {
                    "service": "wecomcatch-gui",
                    "apiVersion": "v1",
                    "appVersion": agent_client.__version__,
                }
            if path == "/api/v1/sync/recommendation":
                return {"recommended_mode": "quick", "full_required": False}
            return self.client.get(path, params=params).json()

        def fake_post(self_client, path, body, **kwargs):
            posted.append((path, body))
            return {"ok": True, "path": path, "body": body}

        with (
            patch.object(agent_client.AgentClient, "_get", fake_get),
            patch.object(agent_client.AgentClient, "_post", fake_post),
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = agent_client.main(["sync-start", "--mode", "quick"])
            self.assertEqual(0, code)
            self.assertTrue(json.loads(buf.getvalue())["data"]["dryRun"])
            self.assertEqual([], posted)

            buf2 = io.StringIO()
            with (
                patch("sys.stdin", io.StringIO('{"confirmation":"START_SYNC:quick"}')),
                redirect_stdout(buf2),
            ):
                code2 = agent_client.main(["sync-start", "--mode", "quick", "--apply"])
            self.assertEqual(0, code2)
            self.assertEqual(("/api/v1/tasks/sync-start", {"scanMode": "quick"}), posted[-1])

            buf3 = io.StringIO()
            with (
                patch(
                    "sys.stdin",
                    io.StringIO('{"text":"虚构草稿正文","confirmation":"FILL_DRAFT:conv-alpha"}'),
                ),
                redirect_stdout(buf3),
            ):
                code3 = agent_client.main(["draft-fill", "conv-alpha", "--apply"])
            self.assertEqual(0, code3)
            self.assertEqual(
                ("/api/v1/conversations/conv-alpha/draft", {"text": "虚构草稿正文"}),
                posted[-1],
            )

    def test_agent_cli_previews_and_fills_only_ready_st_draft_package_items(self):
        caps = agent_client.capabilities()
        self.assertIn("draft-package", caps["commands"])
        self.assertIn("draft-package", caps["dryRunCommands"])
        self.assertIn("draft-package", caps["explicitApplyCommands"])

        texts = {
            "item-ready": "合成反馈甲",
            "item-a-timeout": "合成反馈超时",
            "item-missing": "合成反馈乙",
        }
        student_ids = {
            "item-ready": "student-ready",
            "item-a-timeout": "student-timeout",
            "item-missing": "student-missing",
        }
        items = [
            {
                "itemId": item_id,
                "studentRef": {
                    "id": student_ids[item_id],
                    "businessId": f"SYNTHETIC-{index:03d}",
                    "displayName": f"虚构学生{index}",
                },
                "text": texts[item_id],
                "textSha256": hashlib.sha256(texts[item_id].encode()).hexdigest(),
                "approvedAt": "2099-01-02T03:00:00.000Z",
            }
            for index, item_id in enumerate(texts, start=1)
        ]
        manifest = [
            {
                "itemId": item["itemId"],
                "studentId": item["studentRef"]["id"],
                "textSha256": item["textSha256"],
            }
            for item in items
        ]
        manifest_sha256 = hashlib.sha256(
            json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()
        seed = {
            "contractVersion": "student-track.wecom-draft-package.v1",
            "planId": "synthetic-plan-1",
            "planRevision": 1,
            "manifestSha256": manifest_sha256,
        }
        package_id = (
            "st-draft-"
            + hashlib.sha256(
                json.dumps(seed, ensure_ascii=False, separators=(",", ":")).encode()
            ).hexdigest()
        )
        package = {
            "contractVersion": "student-track.wecom-draft-package.v1",
            "packageId": package_id,
            "createdAt": "2099-01-02T03:04:05.000Z",
            "manifestSha256": manifest_sha256,
            "plan": {"id": "synthetic-plan-1", "revision": 1, "type": "event_micro"},
            "items": items,
        }
        self.assertEqual(package_id, draft_packages.validate_draft_package(package)["packageId"])
        posted = []

        def fake_get(self_client, path, params=None):
            self.assertEqual("/api/v1/runtime/identity", path)
            return {
                "service": "wecomcatch-gui",
                "apiVersion": "v1",
                "appVersion": agent_client.__version__,
            }

        def fake_post(self_client, path, body, **kwargs):
            posted.append((path, body))
            if path == "/api/v1/draft-packages/preview":
                return {
                    "packageId": package_id,
                    "items": [
                        {
                            "itemId": "item-a-timeout",
                            "studentId": "student-timeout",
                            "status": "ready",
                            "conversationId": "conv-timeout",
                        },
                        {
                            "itemId": "item-ready",
                            "studentId": "student-ready",
                            "status": "ready",
                            "conversationId": "conv-ready",
                        },
                        {
                            "itemId": "item-missing",
                            "studentId": "student-missing",
                            "status": "mapping_missing",
                            "conversationId": None,
                        },
                    ],
                }
            if path == "/api/v1/draft-packages/live-match":
                return {
                    "matches": [
                        {
                            "conversationId": "conv-timeout",
                            "status": "ready",
                            "rowIndex": 6,
                            "subtitle": "合成家长超时",
                        },
                        {
                            "conversationId": "conv-ready",
                            "status": "ready",
                            "rowIndex": 7,
                            "subtitle": "合成家长",
                        },
                    ]
                }
            if path == "/api/v1/conversations/conv-timeout/draft":
                raise agent_client.AgentError(
                    "draft_helper_timeout", "Synthetic timeout.", retryable=True
                )
            if path == "/api/v1/conversations/conv-ready/draft":
                return {"messageSent": False, "draftLength": 5}
            self.fail(f"unexpected path {path}")

        with (
            patch.object(agent_client.AgentClient, "_get", fake_get),
            patch.object(agent_client.AgentClient, "_post", fake_post),
        ):
            preview_out = io.StringIO()
            with patch("sys.stdin", io.StringIO(json.dumps(package))), redirect_stdout(preview_out):
                self.assertEqual(0, agent_client.main(["draft-package"]))
            preview = json.loads(preview_out.getvalue())
            self.assertTrue(preview["data"]["dryRun"])
            self.assertTrue(preview["data"]["noSend"])

            apply_body = {
                "package": package,
                "confirmation": f"FILL_DRAFT_PACKAGE:{package_id}",
            }
            apply_out = io.StringIO()
            with (
                patch("sys.stdin", io.StringIO(json.dumps(apply_body))),
                redirect_stdout(apply_out),
            ):
                self.assertEqual(0, agent_client.main(["draft-package", "--apply"]))
            applied = json.loads(apply_out.getvalue())["data"]
            self.assertEqual({"filled": 1, "needsAttention": 2}, applied["counts"])
            self.assertFalse(applied["messageSent"])
            self.assertEqual(
                ["needs_attention", "needs_attention", "filled"],
                [item["status"] for item in applied["results"]],
            )
            self.assertEqual("draft_helper_timeout", applied["results"][0]["code"])
            self.assertTrue(applied["results"][0]["retryable"])
            fill_body = next(
                body for path, body in posted if path == "/api/v1/conversations/conv-ready/draft"
            )
            self.assertEqual("合成反馈甲", fill_body["text"])

            rejected = io.StringIO()
            invalid = {**apply_body, "confirmation": "FILL_DRAFT_PACKAGE:wrong"}
            with patch("sys.stdin", io.StringIO(json.dumps(invalid))), redirect_stdout(rejected):
                self.assertEqual(2, agent_client.main(["draft-package", "--apply"]))
            self.assertEqual(
                "agent_confirmation_required", json.loads(rejected.getvalue())["error"]["code"]
            )

    def test_image_cache_time_window_inference_and_zero_space_file_staging(self):
        # 1. Caches/Images 图片与群内 [attachment:image] 按 ±5 分钟时间窗弱关联
        img_dir = self.wecom_root / "synthetic-account" / "Caches" / "Images" / "2026-09"
        img_dir.mkdir(parents=True, exist_ok=True)
        img_file = img_dir / "img_midterm_001.jpg"
        img_file.write_bytes(b"fake-jpg-bytes")
        import os

        ts = 1789002060.0  # 2026-09-10 09:01 附近或设与已有 [attachment:image] 同步
        with patch.object(database, "DATABASE_PATH", self.archive_path):
            pass
        # 给 img_file 设置与 m1 (2026-09-10T09:00:00+08:00) 同一分钟，并在归档插入一条图片附件消息
        import sqlite3

        with sqlite3.connect(self.archive_path) as db:
            db.execute(
                "INSERT INTO messages (id,conversation_id,content,sent_at,time_context,direction,sequence_order,message_type,created_at) "
                "VALUES ('m-img-att','conv-alpha','[attachment:image]','2026-09-10T09:00:30+08:00','2026-09-10 09:00','incoming',99,'image','2026-09-10')"
            )
            ts = 1789002060.0  # 随便，改用 fromisoformat 精确求 2026-09-10T09:01:00+08:00
        from datetime import datetime

        exact_ts = datetime.fromisoformat("2026-09-10T09:01:00+08:00").timestamp()
        os.utime(img_file, (exact_ts, exact_ts))

        listed = self.client.get("/api/v1/evidence/files", params={"category": "image"}).json()
        self.assertEqual(listed["total"], 1)
        item = listed["items"][0]
        self.assertEqual(item["matchStatus"], "ambiguous")
        self.assertEqual(item["chatMatches"][0]["matchConfidence"], "time_window_inferred")
        detail = self.client.get(f"/api/v1/evidence/files/{item['file']['id']}").json()
        self.assertEqual([m["messageId"] for m in detail["chatMatches"]], ["m-img-att"])
        from wecomcatch.library import Library, LibraryAction, LibraryQuery

        library = Library(lambda: self.archive_path, lambda: self.wecom_root)
        with (
            patch("wecomcatch.library.extract", return_value=("", None, "metadata")),
            patch.dict(os.environ, WCG_DINGTALK_EXPORT_DIR=""),
            library.db() as catalog,
        ):
            library._scan(catalog)
            key = library.search(LibraryQuery(view="images"))["items"][0]["id"]
            for action in ("confirm", "exclude", "reset", "confirm"):
                library.action(
                    LibraryAction(
                        action=action, id=key, conversation="conv-alpha", message="m-img-att"
                    )
                )
                reviewed = library.action(LibraryAction(action="sources", id=key))
                self.assertEqual(reviewed["matches"][0]["decision"], action)
            img_file.write_bytes(b"another-image")
            os.utime(img_file, (exact_ts, exact_ts))
            library._scan(catalog)
            key2 = library.search(LibraryQuery(view="images"))["items"][0]["id"]
            self.assertNotEqual(key, key2)
            self.assertEqual(
                library.action(LibraryAction(action="sources", id=key2))["matches"][0]["decision"],
                "reset",
            )

        # 2. POST stage + CLI file-stage --compact 把受保护文件零空间克隆至 exports/agent-staged
        file_id = item["file"]["id"]
        csrf = self.client.get("/api/v1/security/csrf").json()["token"]
        staged = self.client.post(
            f"/api/v1/evidence/files/{file_id}/stage",
            headers={"Origin": "http://127.0.0.1:3210", "X-CSRF-Token": csrf},
        )
        self.assertEqual(staged.status_code, 200, staged.text)
        data = staged.json()
        self.assertTrue(data["zeroExtraWeComDownload"])
        self.assertTrue(Path(data["stagedPath"]).exists())
        self.assertIn("agent-staged", data["stagedPath"])

    def test_attachment_index_persists_metadata_and_photo_request_anchor_without_bytes(self):
        import sqlite3

        with sqlite3.connect(self.archive_path) as db:
            db.execute(
                "INSERT INTO messages (id,conversation_id,content,sent_at,time_context,direction,sequence_order,message_type,created_at) "
                "VALUES ('m-photo-request','conv-beta','请发一张孩子近照','2026-09-11T08:31:00+08:00','2026-09-11 08:31','outgoing',20,'text','2026-09-11')"
            )
            db.execute(
                "INSERT INTO messages (id,conversation_id,content,sent_at,time_context,direction,sequence_order,message_type,created_at) "
                "VALUES ('m-photo-reply','conv-beta','[attachment:image]','2026-09-11T08:32:00+08:00','2026-09-11 08:32','incoming',21,'image','2026-09-11')"
            )

        response = self.client.get("/api/v1/evidence/files", params={"limit": 1})
        self.assertEqual(200, response.status_code)
        summary = response.json()["attachmentIndex"]
        self.assertEqual(3, summary["availableFileCount"])
        self.assertEqual(1, summary["photoRequestCandidateCount"])
        self.assertEqual(0, summary["resolvedCandidateCount"])
        self.assertFalse(summary["storesImageBytes"])

        conversation = self.client.get("/api/v1/evidence/conversations/conv-beta/files")
        self.assertEqual(200, conversation.status_code)
        self.assertTrue(conversation.json()["attachmentIndex"]["unchanged"])
        photo = next(
            item
            for item in conversation.json()["items"]
            if item["message"]["id"] == "m-photo-reply"
        )
        self.assertEqual("unresolved_local_file", photo["matchStatus"])
        self.assertEqual("photo_request_followup", photo["attachmentIndex"]["candidateState"])
        self.assertEqual("m-photo-request", photo["attachmentIndex"]["requestMessageId"])
        self.assertEqual(1, photo["attachmentIndex"]["requestDistance"])
        self.assertEqual("unresolved", photo["attachmentIndex"]["localMatchKind"])

        with sqlite3.connect(self.gui_path) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(local_attachment_files)")}
            self.assertNotIn("content", columns)
            self.assertNotIn("blob", columns)
            indexed = db.execute(
                "SELECT candidate_state, local_file_id FROM message_attachment_index WHERE message_id='m-photo-reply'"
            ).fetchone()
        self.assertEqual(("photo_request_followup", None), indexed)
