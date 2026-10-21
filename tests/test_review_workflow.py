import gc
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from wecomcatch import (
    config,
    database,
    gui_api,
    gui_database,
    handoff,
    message_packages,
    review_workflow,
)
from wecomcatch.gui_api import ALLOWED_ORIGIN, create_app
from wecomcatch.review_workflow import (
    ReviewWorkflowError,
    get_review_candidate,
    list_review_candidates,
    review_action,
)

SOURCE_ID = "synthetic-review"
SEGMENT_ID = "synthetic-segment-a"


@contextmanager
def synthetic_review_fixture():
    """A fresh archive, GUI database and exchange; no real services or credentials."""
    with tempfile.TemporaryDirectory(prefix="wcc-review-test-") as directory, ExitStack() as stack:
        root = Path(directory)
        archive = root / "archive.sqlite3"
        gui = root / "gui.sqlite3"
        for module, attribute, value in (
            (config, "CONFIG_PATH", root / "config.local.json"),
            (database, "DATABASE_PATH", archive),
            (message_packages, "DATABASE_PATH", archive),
            (gui_api, "DATABASE_PATH", archive),
            (gui_database, "GUI_DATABASE_PATH", gui),
            (gui_api, "GUI_DATABASE_PATH", gui),
            (handoff, "STUDENT_TRACK_EXCHANGE_ROOT", root / "exchange"),
            (review_workflow, "STUDENT_TRACK_EXCHANGE_ROOT", root / "exchange"),
        ):
            stack.enter_context(patch.object(module, attribute, value))
        (root / "config.local.json").write_text(
            json.dumps({"source_profile": {"id": SOURCE_ID}}), encoding="utf-8"
        )
        database.initialize()
        gui_database.initialize_gui_database()
        directory_payload = {
            "version": "synthetic-v1",
            "source": "synthetic",
            "scope": {},
            "students": [],
        }
        gui_database.save_directory_snapshot(directory_payload)
        for suffix in ("a", "b"):
            conversation_id = f"synthetic-conversation-{suffix}"
            database.record_scan(
                [
                    {
                        "id": conversation_id,
                        "title": f"合成会话 {suffix}",
                        "subtitle": "合成测试",
                        "identity_hint": f"synthetic-{suffix}",
                        "row_index": 0,
                    }
                ],
                "synthetic-scan",
            )
            messages = [
                {
                    "id": f"synthetic-message-{suffix}-{number}",
                    "conversation_id": conversation_id,
                    "sent_at": f"2026-09-06T08:1{number}:00+00:00",
                    "time_context": "2026-09-06",
                    "sender": "虚构参与者",
                    "direction": "incoming" if number == 1 else "unknown",
                    "message_type": "text",
                    "content": f"固定合成内容 {suffix} {number}",
                    "source_snapshot": "synthetic.json",
                    "source_row": number,
                    "confidence": 1.0,
                    "extracted_at": "2026-09-06T08:18:00+00:00",
                }
                for number in (1, 2)
            ]
            database.merge_messages(messages)
            package = message_packages.load_archived_message_package(
                [item["id"] for item in messages], conversation_id, source_id=SOURCE_ID
            )
            package["id"] = f"synthetic-segment-{suffix}"
            gui_database.save_triage_segment(
                package,
                {"decision": "student_related", "studentNames": [], "reasonCodes": ["synthetic"]},
                directory_payload,
                override_status="ready_delivery",
            )
        gui_database.save_setting(
            "syntheticWorkflow", {"sourceId": SOURCE_ID, "segmentIds": [SEGMENT_ID]}
        )
        # A live WAL reader may coordinate through -shm. Keep read handles open
        # across assertions, so empty WAL sidecars are not removed/recreated.
        for path, table in ((archive, "messages"), (gui, "triage_segments")):
            reader = stack.enter_context(
                closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))
            )
            reader.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        yield root


def disk_snapshot(root):
    gc.collect()
    return {
        str(path.relative_to(root)): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file() and not path.name.endswith("-shm")
    }


class ReviewWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.fixture = synthetic_review_fixture()
        self.root = self.fixture.__enter__()

    def tearDown(self):
        self.fixture.__exit__(None, None, None)

    def payload(self, action="confirm", apply=False, segment_id=SEGMENT_ID):
        candidate = get_review_candidate(segment_id, SOURCE_ID)
        return {
            "sourceId": SOURCE_ID,
            "expectedFingerprint": candidate["fingerprint"],
            "confirmation": f"{review_workflow.TOKENS[action]}:{segment_id}" if apply else "",
            "dryRun": not apply,
        }

    def action(self, action, apply=False, segment_id=SEGMENT_ID):
        return review_action(segment_id, action, self.payload(action, apply, segment_id), SOURCE_ID)

    def assert_code(self, code, callback):
        with self.assertRaises(ReviewWorkflowError) as error:
            callback()
        self.assertEqual(code, error.exception.code)

    def test_get_and_dry_run_are_byte_and_mtime_read_only_even_without_initializer_cache(self):
        gui_database._INITIALIZED_DATABASES.discard(str((self.root / "gui.sqlite3").resolve()))
        before = disk_snapshot(self.root)
        result = list_review_candidates(SOURCE_ID)
        self.assertEqual(2, len(result["candidates"]))
        self.assertEqual(1, result["candidates"][0]["unknownDirections"])
        self.assertEqual("dry_run", self.action("confirm")["status"])
        self.assertEqual(before, disk_snapshot(self.root))

    def test_missing_evidence_read_does_not_record_a_delivery_failure(self):
        with database.connect() as connection:
            connection.execute("DELETE FROM messages WHERE id='synthetic-message-a-1'")
        before = disk_snapshot(self.root)
        candidate = get_review_candidate(SEGMENT_ID, SOURCE_ID)
        self.assertEqual("invalid_package", candidate["evidenceError"])
        self.assertIsNone(candidate["evidence"])
        self.assertEqual(before, disk_snapshot(self.root))
        self.assertEqual("ready_delivery", gui_database.get_triage_segment(SEGMENT_ID)["status"])

    def test_confirmation_required_and_stale_fingerprint_refused_without_writes(self):
        payload = self.payload(apply=True)
        payload["confirmation"] = "CONFIRM_EVIDENCE:another-target"
        before = disk_snapshot(self.root)
        self.assert_code(
            "confirmation_required",
            lambda: review_action(SEGMENT_ID, "confirm", payload, SOURCE_ID),
        )
        payload["expectedFingerprint"] = "stale"
        self.assert_code(
            "evidence_changed", lambda: review_action(SEGMENT_ID, "confirm", payload, SOURCE_ID)
        )
        self.assertEqual(before, disk_snapshot(self.root))

    def test_confirm_and_export_are_idempotent_and_approval_survives_app_restart(self):
        self.assert_code("approval_required", lambda: self.action("publish", True))
        confirmed = self.action("confirm", True)
        timestamp = confirmed["candidate"]["approval"]["confirmedAt"]
        before = disk_snapshot(self.root)
        self.assertEqual("duplicate", self.action("confirm", True)["status"])
        self.assertEqual(before, disk_snapshot(self.root))
        with TestClient(create_app(allow_test_client=True)) as client:
            detail = client.get(f"{review_workflow.ROUTE_PREFIX}/{SEGMENT_ID}").json()
            self.assertEqual(timestamp, detail["approval"]["confirmedAt"])
        before = disk_snapshot(self.root)
        self.assertEqual("dry_run", self.action("publish")["status"])
        self.assertEqual(before, disk_snapshot(self.root))
        first = self.action("publish", True)
        package_path = self.root / "exchange/v1/packages" / SOURCE_ID / f"{SEGMENT_ID}.json"
        raw = package_path.read_bytes()
        self.assertEqual("published", first["status"])
        second = self.action("publish", True)
        self.assertEqual("duplicate", second["status"])
        self.assertEqual(
            first["publication"]["packageSha256"], second["publication"]["packageSha256"]
        )
        self.assertEqual(raw, package_path.read_bytes())
        self.assertFalse((package_path.parent / "synthetic-segment-b.json").exists())
        self.assertFalse((self.root / "exchange/v1/receipts").exists())

    def test_changed_evidence_invalidates_saved_approval(self):
        self.action("confirm", True)
        original = self.payload("publish", True)
        with database.connect() as connection:
            connection.execute(
                "UPDATE messages SET content='修改后的合成内容' WHERE id='synthetic-message-a-1'"
            )
        self.assert_code(
            "evidence_changed", lambda: review_action(SEGMENT_ID, "publish", original, SOURCE_ID)
        )
        self.assert_code("approval_required", lambda: self.action("publish", True))

    def test_evidence_change_between_preflight_and_publication_writes_nothing(self):
        self.action("confirm", True)
        payload = self.payload("publish", True)
        changed = handoff.build_handoff_package(
            SEGMENT_ID, expected_source_id=SOURCE_ID, record_failures=False
        )
        changed["messages"][0]["content"] = "合成并发修改内容"
        before = disk_snapshot(self.root)
        with patch.object(handoff, "build_handoff_package", return_value=changed):
            with self.assertRaises(handoff.HandoffError) as error:
                review_action(SEGMENT_ID, "publish", payload, SOURCE_ID)
        self.assertEqual("evidence_changed", error.exception.code)
        self.assertEqual(before, disk_snapshot(self.root))

    def test_orphan_marker_is_a_conflict_and_is_never_overwritten(self):
        self.action("confirm", True)
        marker = self.root / "exchange/v1/packages" / SOURCE_ID / f"{SEGMENT_ID}.sha256"
        marker.parent.mkdir(parents=True)
        marker.write_text("synthetic-orphan-marker\n")
        before = disk_snapshot(self.root)
        self.assert_code("package_conflict", lambda: self.action("publish", True))
        self.assertEqual(before, disk_snapshot(self.root))

    def test_recovery_restores_only_missing_marker_and_preserves_existing_bytes(self):
        self.action("confirm", True)
        self.assert_code("invalid_state", lambda: self.action("recover", True))
        self.action("publish", True)
        package_path = self.root / "exchange/v1/packages" / SOURCE_ID / f"{SEGMENT_ID}.json"
        raw = package_path.read_bytes()
        marker = package_path.with_suffix(".sha256")
        marker.unlink()
        before = disk_snapshot(self.root)
        self.assertEqual("dry_run", self.action("recover")["status"])
        self.assertEqual(before, disk_snapshot(self.root))
        self.assertEqual("duplicate", self.action("recover", True)["status"])
        self.assertEqual(raw, package_path.read_bytes())
        self.assertEqual(hashlib.sha256(raw).hexdigest(), marker.read_text().strip())

    def test_failed_delivery_uses_recovery_and_does_not_retriage(self):
        gui_database.record_delivery(SEGMENT_ID, SEGMENT_ID, "delivery_failed", "synthetic_failure")
        self.action("confirm", True)
        self.assert_code("invalid_state", lambda: self.action("publish", True))
        self.assertEqual("published", self.action("recover", True)["status"])

    def test_latest_receipt_is_validated_against_exact_package_and_real_time(self):
        self.action("confirm", True)
        exported = self.action("publish", True)
        directory = self.root / "exchange/v1/receipts" / SOURCE_ID / SEGMENT_ID
        directory.mkdir(parents=True)
        valid = {
            "contractVersion": "student-track.wecom-receipt.v1",
            "receiptId": "synthetic-receipt",
            "packageId": SEGMENT_ID,
            "packageSha256": exported["publication"]["packageSha256"],
            "processedAt": "2026-09-06T10:00:00+00:00",
            "consumerVersion": "synthetic",
            "status": "accepted",
            "outcome": "pending_review",
        }
        variants = [
            valid,
            {**valid, "receiptId": "wrong-hash", "packageSha256": "0" * 64},
            {**valid, "receiptId": "malformed", "status": []},
            {**valid, "receiptId": "older", "processedAt": "2026-09-06T11:00:00+08:00"},
        ]
        for index, receipt in enumerate(variants):
            (directory / f"{index}.json").write_text(json.dumps(receipt))
        before = disk_snapshot(self.root)
        self.assertEqual(valid, get_review_candidate(SEGMENT_ID, SOURCE_ID)["receipt"])
        self.assertEqual(before, disk_snapshot(self.root))

    def test_conflicts_preserve_files_and_ledger_for_apply_and_dry_run(self):
        self.action("confirm", True)
        self.action("publish", True)
        package_path = self.root / "exchange/v1/packages" / SOURCE_ID / f"{SEGMENT_ID}.json"
        package_path.with_suffix(".sha256").write_text("incorrect-marker\n")
        before = disk_snapshot(self.root)
        self.assert_code("package_conflict", lambda: self.action("publish"))
        self.assert_code("package_conflict", lambda: self.action("publish", True))
        self.assert_code("package_conflict", lambda: self.action("recover", True))
        self.assertEqual(before, disk_snapshot(self.root))

    def test_source_filtered_paused_and_wrong_phase_fail_safely(self):
        payload = {**self.payload(), "sourceId": "other-source"}
        self.assert_code(
            "source_mismatch", lambda: review_action(SEGMENT_ID, "confirm", payload, SOURCE_ID)
        )
        self.assert_code(
            "segment_not_found", lambda: get_review_candidate(SEGMENT_ID, "other-source")
        )
        with database.connect() as connection:
            connection.execute(
                "UPDATE conversation_registry SET is_filtered=1 WHERE identity_hint='synthetic-a'"
            )
        with self.assertRaises(handoff.HandoffError) as error:
            get_review_candidate(SEGMENT_ID, SOURCE_ID)
        self.assertEqual("conversation_filtered", error.exception.code)
        self.assertEqual(1, len(list_review_candidates(SOURCE_ID)["candidates"]))
        with gui_database.connect_gui() as connection:
            connection.execute(
                "UPDATE triage_segments SET deferred_at='synthetic' WHERE id=?", (SEGMENT_ID,)
            )
        self.assert_code("segment_paused", lambda: get_review_candidate(SEGMENT_ID, SOURCE_ID))
        with gui_database.connect_gui() as connection:
            connection.execute(
                "UPDATE triage_segments SET deferred_at=NULL,status='pending_triage' WHERE id=?",
                (SEGMENT_ID,),
            )
        self.assert_code("invalid_state", lambda: get_review_candidate(SEGMENT_ID, SOURCE_ID))


class ReviewWorkflowApiTests(unittest.TestCase):
    def test_preview_gate_is_exact_synthetic_scope_and_preserves_csrf_and_task_guard(self):
        with synthetic_review_fixture(), TestClient(create_app(allow_test_client=True)) as client:
            token = client.get("/api/v1/security/csrf").json()["token"]
            headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
            detail = client.get(f"{review_workflow.ROUTE_PREFIX}/{SEGMENT_ID}").json()
            payload = {"sourceId": SOURCE_ID, "expectedFingerprint": detail["fingerprint"]}
            target = f"{review_workflow.ROUTE_PREFIX}/{SEGMENT_ID}/confirm"
            with patch.dict(
                "os.environ", {"WECOMCATCH_PREVIEW": "1", "WECOMCATCH_PREVIEW_WORKFLOW": "1"}
            ):
                self.assertEqual(403, client.post(target, json=payload).status_code)
                response = client.post(target, json=payload, headers=headers)
                self.assertEqual(200, response.status_code)
                self.assertEqual("dry_run", response.json()["status"])
                self.assertEqual(
                    403,
                    client.post(
                        f"{review_workflow.ROUTE_PREFIX}/synthetic-segment-b/confirm",
                        json=payload,
                        headers=headers,
                    ).status_code,
                )
                self.assertEqual(
                    403, client.post("/api/v1/tasks/triage-publish", headers=headers).status_code
                )
                with patch.dict("os.environ", {"WECOMCATCH_PREVIEW_WORKFLOW": "0"}):
                    self.assertEqual(
                        403, client.post(target, json=payload, headers=headers).status_code
                    )
                gui_api.PIPELINE_OPERATION_LOCK.acquire()
                try:
                    response = client.post(target, json=payload, headers=headers)
                    self.assertEqual(409, response.status_code)
                    self.assertEqual("pipeline_busy", response.json()["detail"]["code"])
                finally:
                    gui_api.PIPELINE_OPERATION_LOCK.release()


if __name__ == "__main__":
    unittest.main()
