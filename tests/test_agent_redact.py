"""Synthetic tests for wcg-agent --redact outbound masking and draft restoration."""

import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient

from wecomcatch import __version__
from wecomcatch.agent_client import AgentClient, main
from wecomcatch.database import SCHEMA
from wecomcatch.evidence_browser import register_evidence_routes


class AgentRedactTest(unittest.TestCase):
    def _identity(self):
        return {
            "service": "wecomcatch-gui",
            "apiVersion": "v1",
            "appVersion": __version__,
            "pid": 1,
        }

    def test_outbound_redaction_and_draft_restoration(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "synthetic.sqlite3"
            map_path = Path(directory) / "redaction-map.json"
            with sqlite3.connect(db_path) as db:
                db.executescript(SCHEMA)
                db.execute(
                    "INSERT INTO conversation_registry VALUES ('conv-s1','synthetic','2026-01-03T10:00:00+08:00',0)"
                )
                db.execute(
                    "INSERT INTO conversation_observations (scan_id,registry_id,observed_title,observed_at) "
                    "VALUES ('synthetic','conv-s1','林知夏妈妈-SZS99887766','2026-01-03T10:00:00+08:00')"
                )
                db.execute(
                    "INSERT INTO messages (id,conversation_id,content,sent_at,time_context,direction,sequence_order,message_type,created_at) "
                    "VALUES ('sha256:"
                    + "1"
                    * 64
                    + "','conv-s1','老师你好，林知夏电话13800138000，学号SZS99887766，邮箱demo@example.invalid。',"
                    "'2026-01-03T10:00:00+08:00','2026-01-03 10:00','incoming',0,'text','2026-01-03')"
                )

            app = FastAPI()
            app.get("/api/v1/runtime/identity")(self._identity)
            register_evidence_routes(app, lambda: db_path)
            with TestClient(app) as api:

                def api_get(request, timeout):
                    parsed = urlsplit(request.full_url)
                    response = api.get(parsed.path + ("?" + parsed.query if parsed.query else ""))
                    return io.BytesIO(response.content)

                client = AgentClient(3211)
                with (
                    patch.dict(os.environ, {"WECOMCATCH_REDACTION_MAP_PATH": str(map_path)}),
                    patch.object(client.opener, "open", side_effect=api_get),
                    patch("wecomcatch.agent_client.AgentClient", return_value=client),
                ):
                    search_out = io.StringIO()
                    with redirect_stdout(search_out):
                        self.assertEqual(
                            main(["search", "--query", "林知夏", "--compact", "--redact"]), 0
                        )
                    search_text = search_out.getvalue()
                    self.assertIn("家长#C001", search_text)
                    self.assertNotIn("林知夏", search_text)
                    self.assertNotIn("SZS99887766", search_text)

                    msg_out = io.StringIO()
                    with redirect_stdout(msg_out):
                        self.assertEqual(main(["messages", "conv-s1", "--compact", "--redact"]), 0)
                    msg_text = msg_out.getvalue()
                    self.assertIn("学生#C001", msg_text)
                    self.assertIn("[手机号]", msg_text)
                    self.assertIn("[学号]", msg_text)
                    self.assertIn("[邮箱]", msg_text)
                    self.assertNotIn("13800138000", msg_text)
                    self.assertNotIn("林知夏", msg_text)
                    self.assertEqual(os.stat(map_path).st_mode & 0o777, 0o600)

                    # draft-fill --apply --redact restores local salutation & student name in memory
                    stdin_payload = json.dumps(
                        {
                            "text": "家长#C001您好，学生#C001这周作业不错。",
                            "confirmation": "FILL_DRAFT:conv-s1",
                        },
                        ensure_ascii=False,
                    )
                    with (
                        patch.object(
                            client, "action", return_value={"ok": True, "messageSent": False}
                        ) as act,
                        patch("sys.stdin", io.StringIO(stdin_payload)),
                        redirect_stdout(io.StringIO()),
                    ):
                        self.assertEqual(main(["draft-fill", "conv-s1", "--apply", "--redact"]), 0)
                    act.assert_called_once_with(
                        "draft-fill",
                        "conv-s1",
                        apply=True,
                        body={"text": "林知夏妈妈您好，林知夏这周作业不错。"},
                    )

    def test_enforced_redaction_global_dict_strict_unmask_and_present_report(self):
        from wecomcatch.agent_redact_vault import (
            enqueue_presented_report,
            latest_presented_report,
            redact_text_global,
            resolve_conversation_alias,
            rotate_ledger,
            sync_ledger_from_archive,
            unmask_text,
        )

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "archive.sqlite3"
            map_path = Path(tmp) / "agent-redaction-map.json"
            with sqlite3.connect(db_path) as conn:
                conn.execute(
                    "CREATE TABLE conversations ("
                    "id TEXT PRIMARY KEY, title TEXT, subtitle TEXT, preview TEXT, "
                    "last_seen_time TEXT, unread_count INTEGER DEFAULT 0, updated_at TEXT)"
                )
                conn.execute(
                    "INSERT INTO conversations VALUES "
                    "('conv-a','林知夏妈妈','','','10:00',0,'2026-01-03T10:00:00+08:00'),"
                    "('conv-b','周明轩爸爸','','','10:01',0,'2026-01-03T10:01:00+08:00')"
                )

            with patch.dict(os.environ, {"WECOMCATCH_REDACTION_MAP_PATH": str(map_path)}):
                ledger = sync_ledger_from_archive(db_path)
                self.assertEqual(len(ledger["conversations"]), 2)
                code_a = ledger["conversations"]["conv-a"]["code"]
                code_b = ledger["conversations"]["conv-b"]["code"]
                self.assertEqual(resolve_conversation_alias(code_a, ledger), "conv-a")

                # Global dictionary masks cross-conversation student mentions.
                masked = redact_text_global("林知夏妈妈说周明轩今天表现很好", ledger)
                self.assertIn(f"家长#{code_a}", masked)
                self.assertIn(f"学生#{code_b}", masked)
                self.assertNotIn("林知夏", masked)
                self.assertNotIn("周明轩", masked)

                # Unmask reports unresolved hallucinated tokens.
                bad = unmask_text(f"家长#{code_a}和学生#C999", ledger)
                self.assertEqual(bad["unresolvedTokens"], ["学生#C999"])
                self.assertIn("林知夏妈妈", bad["text"])

                # Present report unmasks locally without echoing real names in returned summary.
                ack = enqueue_presented_report(
                    "续班名单", f"- 家长#{code_a}：学生#{code_a}已续报", db_path
                )
                self.assertTrue(ack["presented"])
                self.assertEqual(ack["unresolvedTokens"], [])
                self.assertNotIn("林知夏", json.dumps(ack, ensure_ascii=False))
                fetched = latest_presented_report(after_id=ack["id"] - 1)
                self.assertIsNotNone(fetched)
                assert fetched is not None
                self.assertIn("林知夏妈妈", fetched["markdown"])

                # Manual rotation produces valid timestamp & preserves all conversations.
                rotated = rotate_ledger(db_path)
                self.assertEqual(rotated["entryCount"], 2)
                self.assertTrue(rotated["rotatedAt"])

    def test_redaction_http_endpoints_end_to_end(self):
        from wecomcatch import gui_api, gui_database

        with tempfile.TemporaryDirectory() as tmp:
            archive_db = Path(tmp) / "archive.sqlite3"
            gui_db = Path(tmp) / "gui.sqlite3"
            map_path = Path(tmp) / "agent-redaction-map.json"
            with sqlite3.connect(archive_db) as conn:
                conn.execute(
                    "CREATE TABLE conversations ("
                    "id TEXT PRIMARY KEY, title TEXT, subtitle TEXT, preview TEXT, "
                    "last_seen_time TEXT, unread_count INTEGER DEFAULT 0, updated_at TEXT)"
                )
                conn.execute(
                    "INSERT INTO conversations VALUES "
                    "('conv-a','林知夏妈妈','','','10:00',0,'2026-01-03T10:00:00+08:00')"
                )
            with (
                patch.dict(os.environ, {"WECOMCATCH_REDACTION_MAP_PATH": str(map_path)}),
                patch.object(gui_api, "DATABASE_PATH", archive_db),
                patch.object(gui_database, "GUI_DATABASE_PATH", gui_db),
            ):
                gui_database.initialize_gui_database()
                app = gui_api.create_app(allow_test_client=True)
                with TestClient(app) as client:
                    csrf_data = client.get("/api/v1/security/csrf").json()
                    csrf = csrf_data.get("csrfToken") or csrf_data.get("token")
                    headers = {"Origin": "http://127.0.0.1:3210", "X-CSRF-Token": csrf}

                    status_resp = client.get("/api/v1/privacy/redaction")
                    self.assertEqual(status_resp.status_code, 200)
                    self.assertTrue(status_resp.json()["enabled"])
                    self.assertEqual(status_resp.json()["entryCount"], 1)

                    off_resp = client.post(
                        "/api/v1/privacy/redaction/toggle",
                        json={"enabled": False},
                        headers=headers,
                    )
                    self.assertEqual(off_resp.status_code, 200)
                    self.assertFalse(off_resp.json()["enabled"])

                    id_off = client.get("/api/v1/runtime/identity")
                    self.assertEqual(id_off.headers.get("X-WCG-Agent-Redaction"), "0")

                    on_resp = client.post(
                        "/api/v1/privacy/redaction/toggle",
                        json={"enabled": True},
                        headers=headers,
                    )
                    self.assertEqual(on_resp.status_code, 200)
                    self.assertTrue(on_resp.json()["enabled"])

                    rot_resp = client.post("/api/v1/privacy/redaction/rotate", headers=headers)
                    self.assertEqual(rot_resp.status_code, 200)
                    self.assertEqual(rot_resp.json()["entryCount"], 1)

                    unmask_resp = client.post(
                        "/api/v1/privacy/redaction/unmask",
                        json={"text": "家长#C001你好"},
                        headers=headers,
                    )
                    self.assertEqual(unmask_resp.status_code, 200)
                    self.assertEqual(unmask_resp.json()["text"], "林知夏妈妈你好")

                    pres_resp = client.post(
                        "/api/v1/privacy/redaction/present-report",
                        json={"title": "测试报告", "markdown": "家长#C001已确认"},
                        headers=headers,
                    )
                    self.assertEqual(pres_resp.status_code, 200)
                    self.assertNotIn("林知夏", pres_resp.text)
                    report_id = pres_resp.json()["id"]

                    latest_resp = client.get(
                        f"/api/v1/privacy/redaction/reports/latest?afterId={report_id - 1}"
                    )
                    self.assertEqual(latest_resp.status_code, 200)
                    self.assertIn("林知夏妈妈", latest_resp.json()["report"]["markdown"])


if __name__ == "__main__":
    unittest.main()
