import io
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from wecomcatch import agent_client
from wecomcatch.library import Library, LibraryQuery, register_library
from wecomcatch.local_file_stage import stage_local_file
from wecomcatch.reminders import NativeReply, ReminderBridge, ReminderRequest


class LibraryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.root = base / "cache"
        self.exports = base / "ding"
        self.exports.mkdir()
        self.root.mkdir()
        env = patch.dict(os.environ, WCG_DINGTALK_EXPORT_DIR=str(self.exports))
        env.start()
        self.addCleanup(env.stop)
        self.service = Library(lambda: base / "runtime/archive.sqlite3", lambda: self.root)

    def scan(self):
        with self.service.db() as db:
            self.service._scan(db)

    def test_duplicate_archive_version_and_offline(self):
        file = self.root / "one.txt"
        file.write_text("高一化学")
        (self.exports / "two.txt").write_bytes(file.read_bytes())
        (self.root / "escape.txt").symlink_to(file)
        self.scan()
        app = FastAPI()
        register_library(app, self.service.archive_path, self.service.wecom_root)
        with TestClient(app) as client:
            page = client.post(
                "/api/v1/library/search", json={"view": "duplicates", "query": "化学"}
            ).json()
            self.assertEqual(page["totalMatches"], 2)
            self.assertEqual(page["duplicateBytes"], len(file.read_bytes()))
            pick = next(row for row in page["items"] if row["source"] == "wecom")
            payload = {"action": "archive", "id": pick["id"]}
            path = Path(client.post("/api/v1/library/action", json=payload).json()["path"])
            file.write_text("高二化学")
            self.scan()
            self.assertEqual(self.service.search(LibraryQuery(view="versions"))["totalMatches"], 2)
            self.assertEqual(self.service.search(LibraryQuery(view="duplicates"))["groupsCount"], 0)
            self.assertEqual(path.read_text(), "高一化学")
            file.unlink()
            self.scan()
            self.assertEqual(
                client.post("/api/v1/library/action", json=payload).json()["path"], str(path)
            )
            path.write_text("damaged")
            self.assertEqual(client.post("/api/v1/library/action", json=payload).status_code, 409)

    def test_content_staging_survives_replacement(self):
        path = self.root / "sample.png"
        record = {"id": "file:test", "path": str(path), "title": path.name}
        path.write_bytes(b"abc")
        a = stage_local_file(record, self.exports)
        path.write_bytes(b"def")
        b = stage_local_file(record, self.exports)
        self.assertEqual(Path(a["stagedPath"]).read_bytes(), b"abc")
        self.assertEqual(Path(b["stagedPath"]).read_bytes(), b"def")

    def test_office_short_words_and_interruption(self):
        with ZipFile(self.exports / "example.docx", "w") as f:
            f.writestr("word/document.xml", "<doc><p><t>试</t><t>卷</t></p></doc>")
        with self.service.db() as db:
            with db:
                db.execute("UPDATE progress SET stop=1")
            self.service._scan(db)
            self.assertEqual(db.execute("SELECT state FROM progress").fetchone()[0], "stopped")
            with db:
                db.execute("UPDATE progress SET stop=0")
            with self.service._lock(), self.assertRaises(HTTPException):
                self.service.start()
        self.scan()
        self.assertEqual(self.service.search(LibraryQuery(query="试卷"))["totalMatches"], 1)


class BridgeTest(unittest.TestCase):
    def test_confirmation_and_single_delivery(self):
        bridge = ReminderBridge("synthetic")
        req = ReminderRequest(action="create", key="task", title="核对资料")
        self.assertTrue(bridge.request(req)["dryRun"])
        req.apply = True
        with self.assertRaises(HTTPException):
            bridge.request(req)
        req.confirmation = "REMINDER:create:task"
        with self.assertRaises(HTTPException):
            bridge.request(req)
        with self.assertRaises(HTTPException):
            bridge.poll(NativeReply(secret="wrong"))
        with ThreadPoolExecutor(max_workers=2) as pool:
            with bridge.lock:
                poll = pool.submit(bridge.poll, NativeReply(secret="synthetic"))
                self.assertTrue(bridge.lock.wait_for(lambda: bridge.alive, timeout=2))
            response = pool.submit(bridge.request, req)
            ticket = poll.result(timeout=2)["ticket"]
            with self.assertRaises(HTTPException):
                bridge.request(req)
            bridge.poll(NativeReply(secret="synthetic", ticket=ticket, result={"state": "created"}))
            self.assertEqual(response.result(timeout=2)["state"], "created")

    def test_agent_preview_and_redaction(self):
        with (
            patch.object(agent_client.AgentClient, "verify_identity"),
            patch.object(
                agent_client.AgentClient,
                "_post",
                return_value={"items": [{"title": "synthetic", "snippet": "private"}]},
            ) as post,
            patch("wecomcatch.agent_redact_vault.redact_text_global", return_value="masked"),
            patch("sys.stdin", io.StringIO('{"key":"example","title":"test"}')),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(agent_client.main(["--redact", "reminders", "create"]), 0)
            self.assertFalse(post.call_args.args[1]["apply"])
            self.assertEqual(json.loads(out.getvalue())["data"]["items"], [{"title": "masked"}])
