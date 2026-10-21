import hashlib
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import call, patch

from fastapi.testclient import TestClient

from wecomcatch import (
    __version__,
    database,
    draft_packages,
    drafting,
    gui_api,
    gui_database,
    message_packages,
)
from wecomcatch.gui_api import ALLOWED_ORIGIN, create_app
from wecomcatch.gui_tasks import GuiTaskManager


def _build_draft_package(student_id: str = "student-1") -> dict:
    text = "合成反馈草稿。"
    text_sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
    item = {
        "itemId": "synthetic-item-1",
        "studentRef": {
            "id": student_id,
            "businessId": "SYNTHETIC-001",
            "displayName": "虚构学生甲",
        },
        "text": text,
        "textSha256": text_sha256,
        "approvedAt": "2099-01-02T03:00:00.000Z",
    }
    manifest = [
        {
            "itemId": item["itemId"],
            "studentId": student_id,
            "textSha256": text_sha256,
        }
    ]
    canonical_manifest = json.dumps(manifest, ensure_ascii=False, separators=(",", ":"))
    manifest_sha256 = hashlib.sha256(canonical_manifest.encode("utf-8")).hexdigest()
    seed = {
        "contractVersion": draft_packages.CONTRACT_VERSION,
        "planId": "synthetic-plan-1",
        "planRevision": 1,
        "manifestSha256": manifest_sha256,
    }
    canonical_seed = json.dumps(seed, ensure_ascii=False, separators=(",", ":"))
    package_id = hashlib.sha256(canonical_seed.encode("utf-8")).hexdigest()
    return {
        "contractVersion": draft_packages.CONTRACT_VERSION,
        "packageId": f"st-draft-{package_id}",
        "createdAt": "2099-01-02T03:04:05.000Z",
        "manifestSha256": manifest_sha256,
        "plan": {"id": "synthetic-plan-1", "revision": 1, "type": "event_micro"},
        "items": [item],
    }


class GuiApiSecurityTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path_patch = patch.object(
            gui_database, "GUI_DATABASE_PATH", Path(self.temp.name) / "gui.sqlite3"
        )
        self.path_patch.start()
        self.api_path_patch = patch.object(
            gui_api, "GUI_DATABASE_PATH", Path(self.temp.name) / "gui.sqlite3"
        )
        self.api_path_patch.start()
        self.archive_path_patch = patch.object(
            gui_api, "DATABASE_PATH", Path(self.temp.name) / "archive.sqlite3"
        )
        self.archive_path_patch.start()
        self.database_path_patch = patch.object(
            database, "DATABASE_PATH", Path(self.temp.name) / "archive.sqlite3"
        )
        self.database_path_patch.start()
        self.message_package_path_patch = patch.object(
            message_packages,
            "DATABASE_PATH",
            Path(self.temp.name) / "archive.sqlite3",
        )
        self.message_package_path_patch.start()
        database.initialize()
        self.client = TestClient(
            create_app(static_directory=Path(self.temp.name) / "missing", allow_test_client=True)
        )

    def tearDown(self):
        self.client.close()
        self.message_package_path_patch.stop()
        self.database_path_patch.stop()
        self.archive_path_patch.stop()
        self.api_path_patch.stop()
        self.path_patch.stop()
        self.temp.cleanup()

    def test_mutation_requires_exact_origin_and_csrf_cookie_header_pair(self):
        response = self.client.post("/api/v1/tasks/unsupported")
        self.assertEqual(403, response.status_code)

        token_response = self.client.get("/api/v1/security/csrf")
        token = token_response.json()["token"]
        response = self.client.post(
            "/api/v1/tasks/unsupported",
            headers={"Origin": "http://localhost:3210", "X-CSRF-Token": token},
        )
        self.assertEqual(403, response.status_code)

        response = self.client.post(
            "/api/v1/tasks/unsupported",
            headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token},
        )
        self.assertEqual(409, response.status_code)

    def test_api_only_backend_never_mounts_legacy_webui(self):
        response = self.client.get("/")
        self.assertEqual(404, response.status_code)
        self.assertEqual({"detail": "Not Found"}, response.json())

    def test_roster_refresh_returns_structured_actionable_error(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        with patch.object(
            gui_api,
            "_refresh_roster",
            side_effect=RuntimeError("Student Track roster API is not configured"),
        ):
            response = self.client.post("/api/v1/directory/refresh", headers=headers)

        self.assertEqual(409, response.status_code)
        detail = response.json()["detail"]
        self.assertEqual("student_track_roster_not_configured", detail["code"])
        self.assertEqual("student_track", detail["stage"])
        self.assertTrue(detail["recoverable"])
        self.assertEqual("configure_student_track", detail["recommendedAction"])
        self.assertFalse(detail["retryable"])

    def test_roster_binding_suggestions_stay_in_current_unfiltered_source(self):
        current_source = gui_api.source_profile()["id"]
        snapshot = {
            "version": "synthetic-directory-source-scope",
            "source": "synthetic-st",
            "scope": {},
            "classes": [],
            "semesters": [],
            "sessions": [],
            "students": [{"id": "student-1", "name": "虚构学生甲"}],
        }
        gui_database.save_directory_snapshot(snapshot)
        database.record_scan(
            [
                {
                    "id": "chat-filtered",
                    "title": "虚构过滤会话",
                    "subtitle": "",
                    "identity_hint": "chat-filtered",
                    "row_index": 1,
                    "archive_filter": {"excluded": True},
                }
            ],
            "synthetic-scan",
        )
        suggestions = [
            {
                "id": "current-valid",
                "status": "pending",
                "sourceId": current_source,
                "conversationId": "chat-valid",
                "conversationTitle": "虚构学生甲家长",
                "studentId": "student-1",
                "snapshotVersion": snapshot["version"],
            },
            {
                "id": "current-filtered",
                "status": "pending",
                "sourceId": current_source,
                "conversationId": "chat-filtered",
                "conversationTitle": "虚构过滤会话",
                "studentId": "student-1",
                "snapshotVersion": snapshot["version"],
            },
            {
                "id": "foreign",
                "status": "pending",
                "sourceId": "source-foreign",
                "conversationId": "chat-foreign",
                "conversationTitle": "虚构外部来源会话",
                "studentId": "student-1",
                "snapshotVersion": snapshot["version"],
            },
        ]
        gui_database.save_setting("rosterBindingSuggestions", suggestions)

        status = self.client.get("/api/v1/directory/refresh-status")
        self.assertEqual(200, status.status_code)
        self.assertEqual(["current-valid"], [item["id"] for item in status.json()["suggestions"]])
        self.assertEqual(1, status.json()["pendingSuggestionCount"])

        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        foreign = self.client.post(
            "/api/v1/directory/binding-suggestions/foreign/accept",
            headers=headers,
        )
        self.assertEqual(404, foreign.status_code)
        filtered = self.client.post(
            "/api/v1/directory/binding-suggestions/current-filtered/accept",
            headers=headers,
        )
        self.assertEqual(409, filtered.status_code)
        self.assertEqual("conversation_filtered", filtered.json()["detail"]["code"])

        accepted = self.client.post(
            "/api/v1/directory/binding-suggestions/current-valid/accept",
            headers=headers,
        )
        self.assertEqual(200, accepted.status_code)
        self.assertEqual(current_source, accepted.json()["mapping"]["sourceId"])

    def test_explicit_directory_mapping_makes_draft_package_ready_without_filling(self):
        archive_path = Path(self.temp.name) / "archive.sqlite3"
        with sqlite3.connect(archive_path) as connection:
            connection.execute(
                """INSERT INTO conversation_registry
                   (registry_id, identity_hint, first_seen_at, is_filtered)
                   VALUES ('chat-map', 'synthetic-chat-map', '2099-01-01T00:00:00+00:00', 0)"""
            )
            connection.execute(
                """INSERT INTO conversation_observations
                   (scan_id, registry_id, observed_title, observed_at)
                   VALUES ('scan-map', 'chat-map', '虚构学生甲家长',
                           '2099-01-01T00:00:00+00:00')"""
            )
        gui_database.save_directory_snapshot(
            {
                "version": "synthetic-directory-mapper",
                "source": "synthetic-st",
                "scope": {},
                "classes": [],
                "semesters": [],
                "sessions": [],
                "students": [
                    {
                        "id": "student-1",
                        "studentId": "SYNTHETIC-001",
                        "name": "虚构学生甲",
                        "classId": "class-1",
                    }
                ],
            }
        )
        package = _build_draft_package()
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}

        with (
            patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
            patch.object(gui_api, "fill_conversation_draft") as fill,
        ):
            before = self.client.post(
                "/api/v1/draft-packages/preview",
                headers=headers,
                json=package,
            )
            saved = self.client.post(
                "/api/v1/directory/mappings",
                headers=headers,
                json={"studentId": "student-1", "conversationId": "chat-map"},
            )
            after = self.client.post(
                "/api/v1/draft-packages/preview",
                headers=headers,
                json=package,
            )

        self.assertEqual(200, before.status_code)
        self.assertEqual("mapping_missing", before.json()["items"][0]["status"])
        self.assertEqual(200, saved.status_code)
        self.assertEqual("student-1", saved.json()["studentId"])
        self.assertEqual("chat-map", saved.json()["conversationId"])
        self.assertEqual(200, after.status_code)
        self.assertEqual("ready", after.json()["items"][0]["status"])
        self.assertEqual("chat-map", after.json()["items"][0]["conversationId"])
        fill.assert_not_called()

    def test_explicit_directory_mapping_replaces_old_mapping_and_rejects_conflict(self):
        archive_path = Path(self.temp.name) / "archive.sqlite3"
        with sqlite3.connect(archive_path) as connection:
            for index, (conversation_id, title, is_filtered) in enumerate(
                (
                    ("chat-new", "虚构新会话", 0),
                    ("chat-claimed", "虚构已绑定会话", 0),
                    ("chat-filtered", "虚构已过滤会话", 1),
                )
            ):
                connection.execute(
                    """INSERT INTO conversation_registry
                       (registry_id, identity_hint, first_seen_at, is_filtered)
                       VALUES (?, ?, '2099-01-01T00:00:00+00:00', ?)""",
                    (conversation_id, f"synthetic-{conversation_id}", is_filtered),
                )
                connection.execute(
                    """INSERT INTO conversation_observations
                       (scan_id, registry_id, observed_title, observed_at)
                       VALUES (?, ?, ?, '2099-01-01T00:00:00+00:00')""",
                    (f"scan-{index}", conversation_id, title),
                )
        students = [
            {
                "id": "student-1",
                "studentId": "SYNTHETIC-001",
                "name": "虚构学生甲",
            },
            {
                "id": "student-2",
                "studentId": "SYNTHETIC-002",
                "name": "虚构学生乙",
            },
        ]
        gui_database.save_directory_snapshot(
            {
                "version": "synthetic-directory-conflict",
                "source": "synthetic-st",
                "scope": {},
                "classes": [],
                "semesters": [],
                "sessions": [],
                "students": students,
            }
        )
        gui_database.save_source_identity_mapping(
            "source-1",
            "chat-old",
            "虚构旧会话",
            students[0],
            "synthetic-directory-conflict",
        )
        gui_database.save_source_identity_mapping(
            "source-1",
            "chat-claimed",
            "虚构已绑定会话",
            students[1],
            "synthetic-directory-conflict",
        )
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}

        with patch.object(gui_api, "source_profile", return_value={"id": "source-1"}):
            replaced = self.client.post(
                "/api/v1/directory/mappings",
                headers=headers,
                json={"studentId": "student-1", "conversationId": "chat-new"},
            )
            conflict = self.client.post(
                "/api/v1/directory/mappings",
                headers=headers,
                json={"studentId": "student-1", "conversationId": "chat-claimed"},
            )
            filtered = self.client.post(
                "/api/v1/directory/mappings",
                headers=headers,
                json={"studentId": "student-1", "conversationId": "chat-filtered"},
            )

        self.assertEqual(200, replaced.status_code)
        self.assertEqual(
            [],
            gui_database.remembered_student_ids("source-1", "chat-old", "虚构旧会话"),
        )
        self.assertEqual(
            ["student-1"],
            gui_database.remembered_student_ids("source-1", "chat-new", "虚构新会话"),
        )
        self.assertEqual(409, conflict.status_code)
        self.assertEqual("student_mapping_conflict", conflict.json()["detail"]["code"])
        self.assertEqual(409, filtered.status_code)
        self.assertEqual("student_mapping_changed", filtered.json()["detail"]["code"])
        self.assertEqual(
            ["student-2"],
            gui_database.remembered_student_ids("source-1", "chat-claimed", "虚构已绑定会话"),
        )

    def test_doctor_endpoint_returns_structured_report(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        report = {
            "overallStatus": "attention",
            "observedAt": "2026-08-10T00:00:00+00:00",
            "checks": [{"id": "exchange_protocol", "title": "exchange", "status": "warning"}],
            "environment": {},
        }
        with patch.object(gui_api, "run_doctor", return_value=report):
            response = self.client.post("/api/v1/doctor/run", headers=headers)

        self.assertEqual(200, response.status_code)
        self.assertEqual(report, response.json())

    def test_triage_endpoint_forwards_bounded_pagination(self):
        with (
            patch.object(gui_api, "list_triage_segments", return_value=[]) as listing,
            patch.object(gui_api, "_filtered_conversation_ids", return_value=set()),
        ):
            response = self.client.get("/api/v1/triage?status=needs_triage&limit=100&offset=200")

        self.assertEqual(200, response.status_code)
        listing.assert_called_once_with(status="needs_triage", source_id="wecom-local")

    def test_triage_endpoint_rejects_excessive_page_size(self):
        response = self.client.get("/api/v1/triage?limit=501")

        self.assertEqual(422, response.status_code)

    def test_runtime_identity_is_minimal_and_versioned(self):
        response = self.client.get("/api/v1/runtime/identity")

        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual({"service", "apiVersion", "appVersion", "pid"}, set(payload))
        self.assertEqual("wecomcatch-gui", payload["service"])
        self.assertEqual("v1", payload["apiVersion"])
        self.assertEqual(__version__, payload["appVersion"])
        self.assertGreater(payload["pid"], 0)

    def test_runtime_identity_marks_only_explicit_preview(self):
        with patch.dict("os.environ", {"WECOMCATCH_PREVIEW": "1"}):
            payload = self.client.get("/api/v1/runtime/identity").json()
        self.assertIs(payload["preview"], True)
        self.assertEqual({"service", "apiVersion", "appVersion", "pid", "preview"}, set(payload))
        with patch.dict("os.environ", {"WECOMCATCH_PREVIEW": "0"}):
            payload = self.client.get("/api/v1/runtime/identity").json()
        self.assertNotIn("preview", payload)

    def test_preview_refuses_mutation_even_with_valid_csrf(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        before = Path(self.temp.name, "gui.sqlite3").read_bytes()
        with patch.dict("os.environ", {"WECOMCATCH_PREVIEW": "1"}):
            response = self.client.post(
                "/api/v1/settings/model",
                json={"cloudModelEnabled": True},
                headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token},
            )
        self.assertEqual(403, response.status_code)
        self.assertEqual("preview_read_only", response.json()["detail"]["code"])
        self.assertEqual(before, Path(self.temp.name, "gui.sqlite3").read_bytes())

    def test_rejects_forwarded_requests_and_unexpected_host(self):
        for header, value in (
            ("Forwarded", "for=127.0.0.1"),
            ("X-Forwarded-For", "127.0.0.1"),
            ("X-Forwarded-Host", "127.0.0.1:3210"),
            ("X-Forwarded-Proto", "http"),
            ("X-Real-IP", "127.0.0.1"),
        ):
            with self.subTest(header=header):
                response = self.client.get("/api/v1/security/csrf", headers={header: value})
                self.assertEqual(403, response.status_code)

        response = self.client.get("/api/v1/security/csrf", headers={"Host": "untrusted.example"})
        self.assertEqual(403, response.status_code)

    def test_review_data_deletion_requires_exact_confirmation(self):
        gui_database.create_candidate(
            {
                "conversationId": "chat-1",
                "conversationTitle": "测试会话",
                "summary": "待删除候选",
            }
        )
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}

        response = self.client.request(
            "DELETE",
            "/api/v1/privacy/data",
            headers=headers,
            json={"confirmation": "delete"},
        )
        self.assertEqual(400, response.status_code)
        self.assertEqual(1, len(gui_database.list_candidates()))

        response = self.client.request(
            "DELETE",
            "/api/v1/privacy/data",
            headers=headers,
            json={"confirmation": "DELETE"},
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.json()["deleted"]["candidates"])
        self.assertEqual([], gui_database.list_candidates())

    def test_explicit_current_conversation_can_be_used_once_or_replace_old_mapping(self):
        archive_path = Path(self.temp.name) / "archive.sqlite3"
        with sqlite3.connect(archive_path) as connection:
            connection.execute(
                """INSERT INTO conversation_registry
                   (registry_id, identity_hint, first_seen_at, is_filtered)
                   VALUES ('chat-1', 'synthetic-chat-1', '2026-01-01T00:00:00+00:00', 0)"""
            )
            connection.execute(
                """INSERT INTO conversation_observations
                   (scan_id, registry_id, observed_title, observed_at)
                   VALUES ('scan-1', 'chat-1', '虚构家长', '2026-01-01T00:00:00+00:00')"""
            )
        gui_database.save_directory_snapshot(
            {
                "version": "directory-current",
                "source": "test",
                "scope": {},
                "classes": [],
                "semesters": [],
                "sessions": [],
                "students": [
                    {
                        "id": "student-1",
                        "studentId": "S001",
                        "name": "张三",
                        "classId": "class-1",
                    }
                ],
            }
        )
        gui_database.save_source_identity_mapping(
            "source-1",
            "chat-old",
            "虚构旧会话",
            {"id": "student-1", "studentId": "S001", "name": "张三"},
            "directory-current",
        )
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        with (
            patch.object(gui_api, "DATABASE_PATH", archive_path),
            patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
            patch.object(
                gui_api,
                "fill_conversation_draft",
                side_effect=[
                    {"messageSent": False, "targetVerified": True},
                    drafting.DraftOperationError(
                        "current_conversation_not_target",
                        "请先在企微手动打开目标会话",
                        retryable=True,
                    ),
                    {"messageSent": False, "targetVerified": True},
                ],
            ) as fill,
        ):
            once_response = self.client.post(
                "/api/v1/conversations/chat-1/draft",
                headers=headers,
                json={
                    "text": "合成草稿",
                    "studentId": "student-1",
                    "useCurrentSelection": True,
                    "mappingDecision": "once",
                },
            )
            self.assertEqual(200, once_response.status_code)
            self.assertNotIn("mappingSaved", once_response.json())
            self.assertEqual(
                ["student-1"],
                gui_database.remembered_student_ids("source-1", "chat-old", "虚构旧会话"),
            )
            self.assertEqual(
                [],
                gui_database.remembered_student_ids("source-1", "chat-1", "虚构家长"),
            )
            failed_response = self.client.post(
                "/api/v1/conversations/chat-1/draft",
                headers=headers,
                json={
                    "text": "合成草稿",
                    "studentId": "student-1",
                    "useCurrentSelection": True,
                    "mappingDecision": "remember",
                },
            )
            self.assertEqual(409, failed_response.status_code)
            self.assertEqual(
                "current_conversation_not_target",
                failed_response.json()["detail"]["code"],
            )
            self.assertTrue(failed_response.json()["detail"]["retryable"])
            self.assertEqual(
                ["student-1"],
                gui_database.remembered_student_ids("source-1", "chat-old", "虚构旧会话"),
            )
            self.assertEqual(
                [],
                gui_database.remembered_student_ids("source-1", "chat-1", "虚构家长"),
            )
            response = self.client.post(
                "/api/v1/conversations/chat-1/draft",
                headers=headers,
                json={
                    "text": "合成草稿",
                    "studentId": "student-1",
                    "useCurrentSelection": True,
                    "confirmStudentMapping": True,
                },
            )

        self.assertEqual(
            [],
            gui_database.remembered_student_ids("source-1", "chat-old", "虚构旧会话"),
        )
        self.assertEqual(200, response.status_code)
        self.assertTrue(response.json()["mappingSaved"])
        self.assertEqual(3, fill.call_count)
        fill.assert_called_with(
            "chat-1",
            "合成草稿",
            use_current_selection=True,
            live_row_index=None,
            live_expected_subtitle=None,
        )
        self.assertEqual(
            ["student-1"],
            gui_database.remembered_student_ids("source-1", "chat-1", "虚构家长"),
        )
        self.assertEqual(1, gui_database.valid_source_identity_mapping_count("student-1"))

    def test_draft_mode_uses_one_time_versioned_authorization(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}

        rejected = self.client.post(
            "/api/v1/settings/operations",
            headers=headers,
            json={"enabled": True, "acknowledgeNoSendBoundary": False},
        )
        self.assertEqual(400, rejected.status_code)
        self.assertEqual("draft_authorization_required", rejected.json()["detail"]["code"])

        enabled = self.client.post(
            "/api/v1/settings/operations",
            headers=headers,
            json={"enabled": True, "acknowledgeNoSendBoundary": True},
        )
        self.assertEqual(200, enabled.status_code)
        self.assertTrue(enabled.json()["draftInsertionEnabled"])
        self.assertEqual("draft-fill-v1", enabled.json()["draftAuthorizationVersion"])
        self.assertFalse(enabled.json()["messageSendingEnabled"])

        self.client.post("/api/v1/settings/operations", headers=headers, json={"enabled": False})
        reenabled = self.client.post(
            "/api/v1/settings/operations", headers=headers, json={"enabled": True}
        )
        self.assertEqual(200, reenabled.status_code)
        self.assertTrue(reenabled.json()["draftInsertionEnabled"])

    def test_restore_unread_uses_an_independent_authorization(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}

        rejected = self.client.post(
            "/api/v1/settings/operations",
            headers=headers,
            json={
                "enabled": False,
                "restoreUnreadEnabled": True,
                "acknowledgeRestoreUnreadBoundary": False,
            },
        )
        self.assertEqual(400, rejected.status_code)
        self.assertEqual(
            "restore_unread_authorization_required",
            rejected.json()["detail"]["code"],
        )

        enabled = self.client.post(
            "/api/v1/settings/operations",
            headers=headers,
            json={
                "enabled": False,
                "restoreUnreadEnabled": True,
                "acknowledgeRestoreUnreadBoundary": True,
            },
        )
        self.assertEqual(200, enabled.status_code)
        self.assertTrue(enabled.json()["restoreUnreadEnabled"])
        self.assertEqual(
            "restore-unread-v1",
            enabled.json()["restoreUnreadAuthorizationVersion"],
        )
        self.assertFalse(enabled.json()["messageSendingEnabled"])

        with patch.object(gui_api.TASKS, "start_cli_task", return_value={"id": "task"}) as start:
            response = self.client.post("/api/v1/tasks/sync-start", headers=headers)

        self.assertEqual(200, response.status_code)
        start.assert_called_once_with("sync-start", restore_unread=True)

    def test_draft_endpoint_forwards_text_without_per_action_confirmation(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        result = {
            "ok": True,
            "conversationId": "chat-1",
            "draftLength": 4,
            "messageSent": False,
        }
        with patch.object(gui_api, "fill_conversation_draft", return_value=result) as fill:
            response = self.client.post(
                "/api/v1/conversations/chat-1/draft",
                headers=headers,
                json={"text": "测试草稿"},
            )

        self.assertEqual(200, response.status_code)
        self.assertFalse(response.json()["messageSent"])
        fill.assert_called_once_with(
            "chat-1",
            "测试草稿",
            use_current_selection=False,
            live_row_index=None,
            live_expected_subtitle=None,
        )

    def test_draft_endpoint_forwards_explicit_current_selection_fallback(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        result = {
            "ok": True,
            "conversationId": "chat-1",
            "draftLength": 4,
            "targetVerified": True,
            "messageSent": False,
        }
        with patch.object(gui_api, "fill_conversation_draft", return_value=result) as fill:
            response = self.client.post(
                "/api/v1/conversations/chat-1/draft",
                headers=headers,
                json={"text": "测试草稿", "useCurrentSelection": True},
            )

        self.assertEqual(200, response.status_code)
        fill.assert_called_once_with(
            "chat-1",
            "测试草稿",
            use_current_selection=True,
            live_row_index=None,
            live_expected_subtitle=None,
        )

    def test_draft_package_preview_match_and_fill_after_new_message(self):
        with database.connect() as connection:
            for conversation_id, title, filtered in (
                ("chat-current", "虚构当前家长", 0),
                ("chat-excluded", "虚构旧会话", 1),
            ):
                connection.execute(
                    """INSERT INTO conversation_registry
                       (registry_id, identity_hint, first_seen_at, is_filtered)
                       VALUES (?, ?, '2099-01-01T00:00:00+00:00', ?)""",
                    (conversation_id, f"synthetic-{conversation_id}", filtered),
                )
                connection.execute(
                    """INSERT INTO conversation_observations
                       (scan_id, registry_id, observed_title, observed_at)
                       VALUES ('synthetic-scan', ?, ?, '2099-01-01T00:00:00+00:00')""",
                    (conversation_id, title),
                )
        gui_database.initialize_gui_database()
        with gui_database.connect_gui() as connection:
            for conversation_id in ("chat-current", "chat-excluded"):
                connection.execute(
                    """INSERT INTO source_identity_mappings
                       (source_id, conversation_id, identity_kind, identity_key,
                        conversation_title, student_id, student_business_id, student_name,
                        snapshot_version, confirmed_at, status)
                       VALUES ('source-1', ?, 'conversation', ?, '虚构家长',
                               'student-1', 'SYNTHETIC-001', '虚构学生甲',
                               'synthetic-snapshot', '2099-01-02T03:00:00Z', 'valid')""",
                    (conversation_id, conversation_id),
                )
        package = _build_draft_package()
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        enabled = self.client.post(
            "/api/v1/settings/operations",
            headers=headers,
            json={"enabled": True, "acknowledgeNoSendBoundary": True},
        )
        self.assertEqual(200, enabled.status_code)
        snapshots = [
            {
                "rows": [
                    {
                        "row_index": index,
                        "fields": [{"role": "AXStaticText", "text": "虚构当前家长"}],
                    }
                ],
                "total_row_count": 30,
            }
            for index in (12, 13)
        ]
        with (
            patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
            patch.object(drafting, "load_config", return_value={"application_names": ["WeCom"]}),
            patch.object(
                drafting.WeComControlLease, "acquire", side_effect=lambda _: nullcontext()
            ),
            patch.object(drafting, "normalize_wecom_window"),
            patch.object(drafting, "read_conversation_rows", side_effect=snapshots) as read,
            patch.object(drafting, "select_existing_conversation") as select,
            patch.object(
                drafting,
                "fill_current_composer",
                return_value={
                    "draft_length": len(package["items"][0]["text"]),
                    "message_sent": False,
                },
            ) as fill,
            patch.object(drafting.time, "sleep"),
        ):
            preview = self.client.post(
                "/api/v1/draft-packages/preview", headers=headers, json=package
            )
            self.assertEqual(200, preview.status_code)
            self.assertEqual("ready", preview.json()["items"][0]["status"])
            target = preview.json()["items"][0]["conversationId"]
            self.assertEqual("chat-current", target)
            matched = self.client.post(
                "/api/v1/draft-packages/live-match",
                headers=headers,
                json={"conversationIds": [target], "scope": "auto"},
            )
            self.assertEqual(200, matched.status_code)
            live_target = matched.json()["matches"][0]
            self.assertEqual("ready", live_target["status"])
            response = self.client.post(
                f"/api/v1/conversations/{target}/draft",
                headers=headers,
                json={
                    "studentId": "student-1",
                    "text": package["items"][0]["text"],
                    "liveRowIndex": live_target["rowIndex"],
                },
            )

        self.assertEqual(200, response.status_code)
        self.assertFalse(response.json()["messageSent"])
        self.assertEqual(2, read.call_count)
        select.assert_called_once_with(
            13, ["WeCom"], expected_title="虚构当前家长", expected_subtitle=None
        )
        fill.assert_called_once_with(package["items"][0]["text"], "虚构当前家长", ["WeCom"])

    def test_draft_live_match_uses_one_bounded_snapshot(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        result = {
            "limit": 150,
            "scannedCount": 140,
            "totalRowCount": 565,
            "matches": [{"conversationId": "chat-1", "status": "ready", "rowIndex": 4}],
        }
        with patch.object(gui_api, "match_recent_conversations", return_value=result) as match:
            response = self.client.post(
                "/api/v1/draft-packages/live-match",
                headers=headers,
                json={"conversationIds": ["chat-1"]},
            )

        self.assertEqual(200, response.status_code)
        self.assertEqual(150, response.json()["limit"])
        match.assert_called_once_with(["chat-1"], visible_only=True)

    def test_draft_live_match_accepts_expanded_250_scope(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        result = {
            "scope": "expanded",
            "limit": 250,
            "scannedCount": 250,
            "totalRowCount": 565,
            "matches": [{"conversationId": "chat-1", "status": "not_found"}],
        }
        with patch.object(gui_api, "match_recent_conversations", return_value=result) as match:
            response = self.client.post(
                "/api/v1/draft-packages/live-match",
                headers=headers,
                json={"conversationIds": ["chat-1"], "scope": "expanded"},
            )

        self.assertEqual(200, response.status_code)
        self.assertEqual(250, response.json()["limit"])
        match.assert_called_once_with(["chat-1"], visible_only=False, row_limit=250)

    def test_draft_live_match_auto_uses_bounded_progressive_lookup(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        result = {
            "scope": "auto",
            "limit": 150,
            "scannedCount": 120,
            "totalRowCount": 565,
            "matches": [{"conversationId": "chat-1", "status": "ready"}],
        }
        with patch.object(gui_api, "match_recent_conversations", return_value=result) as match:
            response = self.client.post(
                "/api/v1/draft-packages/live-match",
                headers=headers,
                json={"conversationIds": ["chat-1"], "scope": "auto"},
            )

        self.assertEqual(200, response.status_code)
        match.assert_called_once_with(["chat-1"], expand_as_needed=True)

    def test_transient_composer_timeout_is_scoped_to_one_item(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        error = gui_api.DraftOperationError(
            "draft_helper_timeout",
            "企微输入框响应超时",
            retryable=True,
        )
        with patch.object(gui_api, "fill_conversation_draft", side_effect=error):
            response = self.client.post(
                "/api/v1/conversations/chat-1/draft",
                headers=headers,
                json={"text": "测试草稿"},
            )

        self.assertEqual(409, response.status_code)
        self.assertEqual("item", response.json()["detail"]["scope"])
        self.assertTrue(response.json()["detail"]["retryable"])

    def test_preference_recovery_preview_is_read_only_and_aggregate_only(self):
        with (
            patch.object(gui_api, "_require_cached_directory", return_value={"students": []}),
            patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
            patch.object(gui_api, "_filtered_conversation_ids", return_value=set()),
            patch.object(
                gui_api,
                "list_triage_segment_references",
                return_value=[
                    {"id": "segment-1", "conversationId": "chat-1"},
                    {"id": "segment-2", "conversationId": "chat-2"},
                ],
            ),
            patch.object(
                gui_api,
                "_explicit_preference_recovery_candidates",
                return_value=[{"segmentId": "segment-1"}],
            ),
        ):
            response = self.client.get("/api/v1/triage/preference-recovery")

        self.assertEqual(200, response.status_code)
        self.assertEqual(
            {
                "archived": 2,
                "eligible": 1,
                "directEligible": 1,
                "questionAnswerEligible": 0,
                "limit": 25,
            },
            response.json(),
        )

    def test_preference_recovery_requires_exact_confirmation(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        response = self.client.post(
            "/api/v1/triage/preference-recovery",
            headers={"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token},
            json={"confirmation": "yes", "limit": 25},
        )

        self.assertEqual(400, response.status_code)
        detail = response.json()["detail"]
        self.assertEqual("api_request_failed", detail["code"])
        self.assertEqual("confirmation_required", detail["message"])

    def test_preference_recovery_reruns_model_and_publishes_review_candidate(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        package = {
            "sourceId": "source-test",
            "conversation": {"id": "conversation-1", "title": "合成会话"},
            "messages": [
                {
                    "id": "message-1",
                    "direction": "incoming",
                    "sender": "合成家长",
                    "content": "简短文字反馈即可。",
                }
            ],
        }
        target = {
            "segmentId": "segment-1",
            "package": package,
            "students": [{"id": "student-1", "name": "测试学生"}],
        }
        model_result = {
            "decision": "student_related",
            "studentNames": ["测试学生"],
            "unmatchedStudentNames": [],
            "relevantMessageIds": ["message-1"],
            "reasonCodes": ["feedback_category_feedback_preference"],
        }
        with (
            patch.object(
                gui_api,
                "load_settings",
                return_value={
                    "modelProfiles": [{"id": "triage", "enabled": True}],
                    "modelAssignments": {"triageProfileId": "triage"},
                },
            ),
            patch.object(gui_api, "_require_cached_directory", return_value={"students": []}),
            patch.object(gui_api, "source_profile", return_value={"id": "source-test"}),
            patch.object(
                gui_api,
                "_preference_recovery_candidates",
                side_effect=[[target], []],
            ),
            patch.object(gui_api, "run_semantic_triage", return_value=model_result) as triage,
            patch.object(
                gui_api,
                "save_triage_segment",
                return_value={"id": "segment-1", "status": "ready_delivery"},
            ),
            patch.object(
                gui_api,
                "publish_segment",
                return_value={"status": "published"},
            ) as publish,
        ):
            response = self.client.post(
                "/api/v1/triage/preference-recovery",
                headers=headers,
                json={
                    "confirmation": "REPROCESS_EXPLICIT_PREFERENCES",
                    "limit": 25,
                },
            )

        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.json()["attempted"])
        self.assertEqual(1, response.json()["published"])
        self.assertEqual(0, response.json()["unchanged"])
        self.assertEqual(0, response.json()["remaining"])
        triage.assert_called_once()
        publish.assert_called_once_with("segment-1", expected_source_id="source-test")

    def test_draft_endpoint_returns_structured_operation_failure(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        error = drafting.DraftOperationError(
            "existing_draft_present", "企微输入框已有未发送内容，未覆盖原草稿"
        )
        with patch.object(gui_api, "fill_conversation_draft", side_effect=error):
            response = self.client.post(
                "/api/v1/conversations/chat-1/draft",
                headers=headers,
                json={"text": "测试草稿"},
            )

        self.assertEqual(409, response.status_code)
        self.assertEqual("existing_draft_present", response.json()["detail"]["code"])
        self.assertEqual("item", response.json()["detail"]["scope"])

    def test_exception_action_returns_structured_item_conflict(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        error = gui_api.ExceptionActionError("项目当前不能暂缓")
        with (
            patch.object(gui_api, "_require_segment_in_current_scope", return_value={}),
            patch.object(gui_api, "defer_segment", side_effect=error),
        ):
            response = self.client.post(
                "/api/v1/exceptions/segment-1/defer",
                headers=headers,
            )

        self.assertEqual(409, response.status_code)
        self.assertEqual("exception_action_not_allowed", response.json()["detail"]["code"])
        self.assertEqual("item", response.json()["detail"]["scope"])
        self.assertFalse(response.json()["detail"]["retryable"])

    def test_loopback_summary_model_does_not_require_keychain_secret(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        model = {
            "cloudModelEnabled": True,
            "baseUrl": "http://127.0.0.1:1234/v1",
            "model": "local-model",
        }
        plan = {"estimatedChunkCount": 1}
        task = {"id": "task-local-summary", "status": "running"}
        with (
            patch.object(gui_api, "load_settings", return_value={"model": model}),
            patch.object(gui_api, "incremental_summary_plan", return_value=plan),
            patch.object(gui_api.TASKS, "start_summary_task", return_value=task),
        ):
            response = self.client.post(
                "/api/v1/summaries/batch",
                headers=headers,
                json={
                    "conversationIds": ["chat-1"],
                    "acknowledgeExternalData": True,
                },
            )
        self.assertEqual(200, response.status_code)
        self.assertEqual("task-local-summary", response.json()["id"])

    def test_direction_repair_defaults_to_one_api_batch_when_preview_exceeds_limit(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        targets = [
            {"id": f"chat-{index}", "row_index": index, "title": f"会话 {index}"}
            for index in range(251)
        ]
        with (
            patch.object(gui_api, "direction_repair_targets", return_value=targets),
            patch.object(
                gui_api,
                "direction_coverage",
                return_value={"text_unknown": 1, "text_total": 1},
            ),
            patch.object(gui_api, "load_settings", return_value={}),
            patch.object(gui_api, "load_config", return_value={}),
            patch.object(gui_api, "_assigned_model_profile", return_value=None),
            patch.object(
                gui_api.TASKS,
                "start_direction_task",
                return_value={"id": "direction-task", "status": "running"},
            ) as start_task,
        ):
            response = self.client.post("/api/v1/directions/repair", headers=headers, json={})

        self.assertEqual(200, response.status_code)
        self.assertEqual(250, response.json()["batchConversationCount"])
        self.assertEqual(1, response.json()["remainingConversationCount"])
        selected = start_task.call_args.args[0]
        self.assertEqual(250, len(selected))
        self.assertEqual("chat-0", selected[0]["id"])

    def test_triage_run_accepts_limit_and_uses_pending_gate_queue(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        settings = {
            "modelProfiles": [{"id": "local-triage", "model": "test-model"}],
            "modelAssignments": {"triageProfileId": "local-triage"},
        }
        with (
            patch.object(gui_api, "load_settings", return_value=settings),
            patch.object(
                gui_api,
                "_require_cached_directory",
                return_value={"version": "directory-v1", "students": []},
            ),
            patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
            patch.object(gui_api, "list_triage_segments", return_value=[]) as list_segments,
        ):
            response = self.client.post(
                "/api/v1/triage/run",
                headers=headers,
                json={"afterWatermark": 17, "limit": 5},
            )

        self.assertEqual(200, response.status_code)
        self.assertEqual(0, response.json()["processed"])
        self.assertEqual(0, response.json()["remainingPending"])
        self.assertFalse(response.json()["hasMore"])
        self.assertEqual(
            [
                call(status="pending_triage", source_id="source-1"),
                call(status="pending_triage", source_id="source-1"),
            ],
            list_segments.call_args_list,
        )
        pipeline_log = gui_database.pipeline_log_snapshot()
        self.assertEqual("completed", pipeline_log["runs"][0]["status"])
        self.assertEqual("semantic_triage", pipeline_log["events"][0]["operation"])
        self.assertEqual("noop", pipeline_log["events"][0]["outcome"])

    def test_triage_system_failure_stops_batch_after_durable_prefix(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        segments = [
            {
                "id": f"segment-{index}",
                "sourceId": "source-1",
                "sourceWatermark": index * 10,
                "conversationId": f"chat-{index}",
                "conversationTitle": f"合成会话 {index}",
                "messageIds": [f"message-{index}"],
                "inputMessageIds": [f"message-{index}"],
            }
            for index in range(1, 4)
        ]

        def archived_package(message_ids, conversation_id, source_id=""):
            index = int(conversation_id.rsplit("-", 1)[1])
            return {
                "id": f"segment-{index}",
                "sourceId": "source-1",
                "sourceWatermark": index * 10,
                "conversation": {"id": conversation_id, "title": f"合成会话 {index}"},
                "messages": [{"id": message_ids[0], "content": "合成内容"}],
                "fingerprint": f"synthetic-{index}",
            }

        def save_segment(package, _result, _snapshot):
            return {
                "id": package["id"],
                "sourceWatermark": package["sourceWatermark"],
                "status": "archived_only",
            }

        settings = {
            "modelProfiles": [{"id": "triage", "model": "synthetic"}],
            "modelAssignments": {"triageProfileId": "triage"},
        }
        system_error = gui_api.TriageSystemError(
            "model_timeout",
            "synthetic timeout",
            retryable=True,
        )
        with (
            patch.object(gui_api, "load_settings", return_value=settings),
            patch.object(
                gui_api,
                "_require_cached_directory",
                return_value={"version": "directory-v1", "students": []},
            ),
            patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
            patch.object(gui_api, "list_triage_segments", return_value=segments),
            patch.object(
                gui_api,
                "load_archived_message_package",
                side_effect=archived_package,
            ),
            patch.object(
                gui_api,
                "exact_name_candidates",
                return_value={"students": [], "ambiguousNames": []},
            ),
            patch.object(
                gui_api,
                "run_semantic_triage",
                side_effect=[
                    {
                        "decision": "low_value",
                        "studentNames": [],
                        "relevantMessageIds": ["message-1"],
                        "reasonCodes": ["generic_acknowledgement"],
                    },
                    system_error,
                ],
            ) as triage,
            patch.object(gui_api, "save_triage_segment", side_effect=save_segment) as save,
            patch.object(gui_api, "save_triage_watermark", side_effect=lambda _sid, wm: wm) as wm,
        ):
            response = self.client.post(
                "/api/v1/triage/run",
                headers=headers,
                json={"limit": 3},
            )

        self.assertEqual(409, response.status_code)
        self.assertEqual("model_timeout", response.json()["detail"]["code"])
        self.assertEqual("system", response.json()["detail"]["scope"])
        self.assertEqual(2, triage.call_count)
        self.assertEqual(1, save.call_count)
        wm.assert_called_once_with("source-1", 10)

    def test_valid_business_uncertain_continues_and_advances_each_checkpoint(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        segments = [
            {
                "id": f"segment-{index}",
                "sourceId": "source-1",
                "sourceWatermark": index * 10,
                "conversationId": f"chat-{index}",
                "conversationTitle": f"合成会话 {index}",
                "messageIds": [f"message-{index}"],
                "inputMessageIds": [f"message-{index}"],
            }
            for index in (1, 2)
        ]

        def archived_package(message_ids, conversation_id, source_id=""):
            index = int(conversation_id.rsplit("-", 1)[1])
            return {
                "id": f"segment-{index}",
                "sourceId": "source-1",
                "sourceWatermark": index * 10,
                "conversation": {"id": conversation_id, "title": f"合成会话 {index}"},
                "messages": [{"id": message_ids[0], "content": "合成内容"}],
                "fingerprint": f"synthetic-{index}",
            }

        def save_segment(package, result, _snapshot):
            return {
                "id": package["id"],
                "sourceWatermark": package["sourceWatermark"],
                "status": "needs_triage" if result["decision"] == "uncertain" else "archived_only",
            }

        settings = {
            "modelProfiles": [{"id": "triage", "model": "synthetic"}],
            "modelAssignments": {"triageProfileId": "triage"},
        }
        with (
            patch.object(gui_api, "load_settings", return_value=settings),
            patch.object(
                gui_api,
                "_require_cached_directory",
                return_value={"version": "directory-v1", "students": []},
            ),
            patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
            patch.object(gui_api, "list_triage_segments", side_effect=[segments, []]),
            patch.object(
                gui_api,
                "load_archived_message_package",
                side_effect=archived_package,
            ),
            patch.object(
                gui_api,
                "exact_name_candidates",
                return_value={"students": [], "ambiguousNames": []},
            ),
            patch.object(
                gui_api,
                "run_semantic_triage",
                side_effect=[
                    {
                        "decision": "uncertain",
                        "studentNames": [],
                        "relevantMessageIds": [],
                        "reasonCodes": ["ambiguous_context"],
                    },
                    {
                        "decision": "low_value",
                        "studentNames": [],
                        "relevantMessageIds": ["message-2"],
                        "reasonCodes": ["generic_acknowledgement"],
                    },
                ],
            ),
            patch.object(gui_api, "save_triage_segment", side_effect=save_segment),
            patch.object(gui_api, "save_triage_watermark", side_effect=lambda _sid, wm: wm) as wm,
        ):
            response = self.client.post(
                "/api/v1/triage/run",
                headers=headers,
                json={"limit": 2},
            )

        self.assertEqual(200, response.status_code)
        self.assertEqual(2, response.json()["processed"])
        self.assertEqual("needs_triage", response.json()["segments"][0]["status"])
        self.assertEqual(
            [call("source-1", 10), call("source-1", 20)],
            wm.call_args_list,
        )

    def test_targeted_later_triage_item_does_not_jump_global_watermark(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        earlier = {
            "id": "segment-1",
            "sourceId": "source-1",
            "sourceWatermark": 10,
            "conversationId": "chat-1",
            "conversationTitle": "较早合成会话",
            "messageIds": ["message-1"],
            "inputMessageIds": ["message-1"],
        }
        later = {
            "id": "segment-2",
            "sourceId": "source-1",
            "sourceWatermark": 20,
            "conversationId": "chat-2",
            "conversationTitle": "较晚合成会话",
            "messageIds": ["message-2"],
            "inputMessageIds": ["message-2"],
        }
        settings = {
            "modelProfiles": [{"id": "triage", "model": "synthetic"}],
            "modelAssignments": {"triageProfileId": "triage"},
        }
        package = {
            "id": "segment-2",
            "sourceId": "source-1",
            "sourceWatermark": 20,
            "conversation": {"id": "chat-2", "title": "较晚合成会话"},
            "messages": [{"id": "message-2", "content": "合成内容"}],
            "fingerprint": "synthetic-2",
        }
        with (
            patch.object(gui_api, "load_settings", return_value=settings),
            patch.object(
                gui_api,
                "_require_cached_directory",
                return_value={"version": "directory-v1", "students": []},
            ),
            patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
            patch.object(
                gui_api,
                "list_triage_segments",
                side_effect=[[later, earlier], [earlier]],
            ),
            patch.object(gui_api, "load_archived_message_package", return_value=package),
            patch.object(
                gui_api,
                "exact_name_candidates",
                return_value={"students": [], "ambiguousNames": []},
            ),
            patch.object(
                gui_api,
                "run_semantic_triage",
                return_value={
                    "decision": "low_value",
                    "studentNames": [],
                    "relevantMessageIds": ["message-2"],
                    "reasonCodes": ["generic_acknowledgement"],
                },
            ),
            patch.object(
                gui_api,
                "save_triage_segment",
                return_value={
                    "id": "segment-2",
                    "sourceWatermark": 20,
                    "status": "archived_only",
                },
            ),
            patch.object(gui_api, "save_triage_watermark") as wm,
        ):
            response = self.client.post(
                "/api/v1/triage/run",
                headers=headers,
                json={"packageIds": ["segment-2"], "limit": 1},
            )

        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.json()["processed"])
        self.assertEqual(1, response.json()["remainingPending"])
        wm.assert_not_called()

    def test_roster_gate_uses_sent_time_fallback_and_scopes_stale_cleanup(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        root = Path(self.temp.name)
        archive_path = root / "archive.sqlite3"
        now = datetime.now(timezone.utc).isoformat()
        candidates = [
            {
                "id": "chat-old-sent",
                "title": "张三家长旧消息",
                "subtitle": "合成预览",
                "identity_hint": "synthetic-old",
                "row_index": 1,
                "archive_filter": {"excluded": False},
            },
            {
                "id": "chat-created-fallback",
                "title": "张三家长回退时间",
                "subtitle": "合成预览",
                "identity_hint": "synthetic-fallback",
                "row_index": 2,
                "archive_filter": {"excluded": False},
            },
        ]
        messages = [
            {
                "id": "message-old-sent",
                "conversation_id": "chat-old-sent",
                "sent_at": "2020-01-01T00:00:00+00:00",
                "time_context": "2020-01-01 00:00",
                "sender": "合成家长",
                "direction": "incoming",
                "message_type": "text",
                "content": "合成旧消息",
                "source_snapshot": "synthetic.json",
                "source_row": 1,
                "confidence": 1.0,
                "extracted_at": now,
            },
            {
                "id": "message-created-fallback",
                "conversation_id": "chat-created-fallback",
                "sent_at": "",
                "time_context": "",
                "sender": "合成家长",
                "direction": "incoming",
                "message_type": "text",
                "content": "合成近期消息",
                "source_snapshot": "synthetic.json",
                "source_row": 1,
                "confidence": 1.0,
                "extracted_at": now,
            },
        ]

        with (
            patch.object(database, "DATABASE_PATH", archive_path),
            patch.object(gui_api, "DATABASE_PATH", archive_path),
        ):
            database.initialize()
            database.record_scan(candidates, "scan-synthetic")
            for message in messages:
                database.merge_messages([message])
            directory = {"version": "directory-v1", "students": []}
            for source_id, package_id in (
                ("source-1", "stale-current-source"),
                ("source-2", "stale-other-source"),
            ):
                gui_database.save_triage_segment(
                    {
                        "id": package_id,
                        "sourceId": source_id,
                        "sourceWatermark": 1,
                        "conversation": {
                            "id": "chat-old-sent",
                            "title": "张三家长旧消息",
                        },
                        "messages": [{"id": f"{package_id}-message"}],
                        "fingerprint": f"synthetic-{package_id}",
                    },
                    {
                        "decision": "uncertain",
                        "studentNames": [],
                        "relevantMessageIds": [],
                        "reasonCodes": ["ambiguous_context"],
                    },
                    directory,
                    override_status="pending_triage",
                )
            with (
                patch.object(
                    gui_api,
                    "_require_cached_directory",
                    return_value={
                        "version": "directory-v1",
                        "students": [{"id": "student-1", "name": "张三"}],
                    },
                ),
                patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
                patch.object(
                    gui_api,
                    "list_candidate_message_packages",
                    return_value={"packages": [], "nextWatermark": 0, "hasMore": False},
                ) as packages,
            ):
                response = self.client.post("/api/v1/roster-gate/run", headers=headers)

        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.json()["scopedConversations"])
        self.assertEqual(1, response.json()["staleArchived"])
        self.assertEqual(
            ["chat-created-fallback"],
            packages.call_args.kwargs["scope_conversation_ids"],
        )
        self.assertEqual(
            "archived_only",
            gui_database.get_triage_segment("stale-current-source")["status"],
        )
        self.assertEqual(
            "pending_triage",
            gui_database.get_triage_segment("stale-other-source")["status"],
        )

    def test_roster_gate_backfills_newly_scoped_conversation_before_global_watermark(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        root = Path(self.temp.name)
        archive_path = root / "archive-new-roster.sqlite3"
        now = datetime.now(timezone.utc).isoformat()
        with (
            patch.object(database, "DATABASE_PATH", archive_path),
            patch.object(gui_api, "DATABASE_PATH", archive_path),
        ):
            database.initialize()
            database.record_scan(
                [
                    {
                        "id": "chat-existing",
                        "title": "甲同学家长",
                        "subtitle": "合成预览",
                        "identity_hint": "existing",
                        "row_index": 1,
                        "archive_filter": {"excluded": False},
                    },
                    {
                        "id": "chat-new",
                        "title": "乙同学家长",
                        "subtitle": "合成预览",
                        "identity_hint": "new",
                        "row_index": 2,
                        "archive_filter": {"excluded": False},
                    },
                ],
                "scan-new-roster",
            )
            for index, conversation_id in enumerate(("chat-existing", "chat-new"), start=1):
                database.merge_messages(
                    [
                        {
                            "id": f"archive-message-{index}",
                            "conversation_id": conversation_id,
                            "sent_at": now,
                            "time_context": now,
                            "sender": "合成家长",
                            "direction": "incoming",
                            "message_type": "text",
                            "content": "合成近期消息",
                            "source_snapshot": "synthetic.json",
                            "source_row": 1,
                            "confidence": 1.0,
                            "extracted_at": now,
                        }
                    ]
                )
            gui_database.save_triage_segment(
                {
                    "id": "existing-segment",
                    "sourceId": "source-1",
                    "sourceWatermark": 200,
                    "conversation": {"id": "chat-existing", "title": "甲同学家长"},
                    "messages": [{"id": "existing-source-message"}],
                    "fingerprint": "synthetic-existing-fingerprint",
                },
                {
                    "decision": "uncertain",
                    "studentNames": [],
                    "relevantMessageIds": [],
                    "reasonCodes": ["ambiguous_context"],
                },
                {"version": "directory-v1", "students": []},
                override_status="pending_triage",
            )
            gui_database.save_roster_gate_watermark("source-1", 200)
            new_package = {
                "id": "new-roster-segment",
                "sourceId": "source-1",
                "sourceWatermark": 100,
                "conversation": {"id": "chat-new", "title": "乙同学家长"},
                "messages": [{"id": "new-roster-message", "sender": "乙同学家长"}],
                "fingerprint": "synthetic-new-roster-fingerprint",
            }

            def package_page(after_watermark, **kwargs):
                scoped = kwargs["scope_conversation_ids"]
                if scoped == ["chat-existing"]:
                    self.assertEqual(200, after_watermark)
                    return {"packages": [], "nextWatermark": 200, "hasMore": False}
                self.assertEqual(["chat-new"], scoped)
                self.assertEqual(0, after_watermark)
                return {"packages": [new_package], "nextWatermark": 100, "hasMore": False}

            with (
                patch.object(
                    gui_api,
                    "_require_cached_directory",
                    return_value={
                        "version": "directory-v2",
                        "students": [
                            {"id": "student-a", "name": "甲同学"},
                            {"id": "student-b", "name": "乙同学"},
                        ],
                    },
                ),
                patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
                patch.object(
                    gui_api,
                    "list_candidate_message_packages",
                    side_effect=package_page,
                ) as packages,
            ):
                response = self.client.post("/api/v1/roster-gate/run", headers=headers)

        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.json()["gated"])
        self.assertEqual(
            "pending_triage", gui_database.get_triage_segment("new-roster-segment")["status"]
        )
        self.assertEqual(2, packages.call_count)

    def test_empty_roster_snapshot_preserves_stale_work_and_watermarks(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        root = Path(self.temp.name)
        archive_path = root / "archive-empty-roster.sqlite3"
        with (
            patch.object(database, "DATABASE_PATH", archive_path),
            patch.object(gui_api, "DATABASE_PATH", archive_path),
        ):
            database.initialize()
            for package_id, status in (
                ("stale-pending", "pending_triage"),
                ("stale-ready", "ready_delivery"),
            ):
                gui_database.save_triage_segment(
                    {
                        "id": package_id,
                        "sourceId": "source-1",
                        "sourceWatermark": 1,
                        "conversation": {"id": package_id, "title": "合成旧会话"},
                        "messages": [{"id": f"{package_id}-message"}],
                        "fingerprint": f"synthetic-{package_id}",
                    },
                    {
                        "decision": "uncertain",
                        "studentNames": [],
                        "relevantMessageIds": [],
                        "reasonCodes": ["ambiguous_context"],
                    },
                    {"version": "directory-empty", "students": []},
                    override_status="pending_triage",
                )
                if status == "ready_delivery":
                    with gui_database.connect_gui() as connection:
                        connection.execute(
                            "UPDATE triage_segments SET status='ready_delivery' WHERE id=?",
                            (package_id,),
                        )
            gui_database.save_roster_gate_watermark("source-1", 77)
            gui_api._save_roster_conversation_watermarks("source-1", {"stale-pending": 55})
            with (
                patch.object(
                    gui_api,
                    "_require_cached_directory",
                    return_value={"version": "directory-empty", "students": []},
                ),
                patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
                patch.object(gui_api, "list_candidate_message_packages") as packages,
            ):
                response = self.client.post("/api/v1/roster-gate/run", headers=headers)

        self.assertEqual(409, response.status_code)
        self.assertEqual("roster_snapshot_empty", response.json()["detail"]["code"])
        packages.assert_not_called()
        self.assertEqual(
            "pending_triage", gui_database.get_triage_segment("stale-pending")["status"]
        )
        self.assertEqual("ready_delivery", gui_database.get_triage_segment("stale-ready")["status"])
        self.assertEqual(77, gui_database.get_roster_gate_watermark("source-1"))
        self.assertEqual(
            {"stale-pending": 55},
            gui_api._roster_conversation_watermarks(gui_database.load_settings(), "source-1"),
        )

    def test_deferred_pending_and_ready_items_are_not_consumed_by_background_pipeline(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        settings = {
            "modelProfiles": [{"id": "triage", "model": "synthetic"}],
            "modelAssignments": {"triageProfileId": "triage"},
        }
        deferred_pending = {
            "id": "deferred-pending",
            "sourceId": "source-1",
            "sourceWatermark": 10,
            "conversationId": "chat-deferred",
            "conversationTitle": "合成暂缓会话",
            "messageIds": ["message-deferred"],
            "inputMessageIds": ["message-deferred"],
            "deferredAt": "2026-09-04T00:00:00+00:00",
            "trashedAt": None,
        }
        with (
            patch.object(gui_api, "load_settings", return_value=settings),
            patch.object(
                gui_api,
                "_require_cached_directory",
                return_value={"version": "directory-v1", "students": []},
            ),
            patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
            patch.object(
                gui_api,
                "list_triage_segments",
                return_value=[deferred_pending],
            ),
            patch.object(gui_api, "run_semantic_triage") as triage,
        ):
            response = self.client.post(
                "/api/v1/triage/run",
                headers=headers,
                json={"limit": 5},
            )
        self.assertEqual(200, response.status_code)
        self.assertEqual(0, response.json()["processed"])
        self.assertEqual(0, response.json()["remainingPending"])
        triage.assert_not_called()

        deferred_ready = {
            "id": "deferred-ready",
            "sourceId": "source-1",
            "status": "ready_delivery",
            "deferredAt": "2026-09-04T00:00:00+00:00",
            "trashedAt": None,
        }
        with tempfile.TemporaryDirectory() as directory:
            manager = GuiTaskManager(storage_dir=Path(directory) / "gui-tasks")
            with (
                patch.object(gui_api, "TASKS", manager),
                patch.object(gui_api, "PIPELINE_OPERATION_LOCK", threading.Lock()),
                patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
                patch.object(
                    gui_api,
                    "triage_incomplete_summary",
                    return_value={"pendingTriage": 0},
                ),
                patch.object(
                    gui_api,
                    "list_triage_segment_references",
                    return_value=[deferred_ready],
                ),
                patch.object(gui_api, "detect_revision_candidates", return_value=[]) as revisions,
                patch.object(gui_api, "_ensure_pipeline_run", return_value={"id": "run-1"}),
                patch.object(gui_api, "publish_segment") as publish,
            ):
                started = self.client.post(
                    "/api/v1/tasks/triage-publish",
                    headers=headers,
                    json={"limit": 5},
                )
                task_id = started.json()["id"]
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    task = next(item for item in manager.snapshot() if item["id"] == task_id)
                    if task["status"] != "running":
                        break
                    time.sleep(0.01)

        self.assertEqual("complete", task["status"])
        publish.assert_not_called()
        revisions.assert_not_called()

    def test_background_publish_rechecks_item_deferred_after_selection(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        gui_database.save_triage_segment(
            {
                "id": "ready-then-deferred",
                "sourceId": "source-1",
                "sourceWatermark": 10,
                "conversation": {"id": "chat-1", "title": "合成会话"},
                "messages": [{"id": "message-1", "content": "合成内容"}],
                "fingerprint": "synthetic-ready-then-deferred",
            },
            {
                "decision": "student_related",
                "studentNames": [],
                "relevantMessageIds": ["message-1"],
                "reasonCodes": ["feedback_value"],
            },
            {"version": "directory-v1", "students": []},
            override_status="ready_delivery",
        )
        exchange_root = Path(self.temp.name) / "exchange"
        real_publish = gui_api.publish_segment

        def defer_after_selection(segment_id: str, *, expected_source_id: str = ""):
            gui_database.set_segment_exception_state(segment_id, deferred=True)
            return real_publish(
                segment_id,
                exchange_root,
                expected_source_id=expected_source_id,
            )

        manager = GuiTaskManager(storage_dir=Path(self.temp.name) / "race-tasks")
        with (
            patch.object(gui_api, "TASKS", manager),
            patch.object(gui_api, "PIPELINE_OPERATION_LOCK", threading.Lock()),
            patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
            patch.object(gui_api, "detect_revision_candidates", return_value=[]),
            patch.object(gui_api, "_ensure_pipeline_run", return_value={"id": "run-1"}),
            patch.object(gui_api, "publish_segment", side_effect=defer_after_selection),
            patch("wecomcatch.handoff.load_archived_message_package") as archive_load,
        ):
            started = self.client.post(
                "/api/v1/tasks/triage-publish",
                headers=headers,
                json={"limit": 5},
            )
            task_id = started.json()["id"]
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                task = next(item for item in manager.snapshot() if item["id"] == task_id)
                if task["status"] != "running":
                    break
                time.sleep(0.01)

        saved = gui_database.get_triage_segment("ready-then-deferred")
        self.assertEqual("complete", task["status"])
        self.assertEqual(0, task["publishedCount"])
        self.assertEqual(0, task["attentionCount"])
        self.assertEqual("ready_delivery", saved["status"])
        self.assertIsNotNone(saved["deferredAt"])
        self.assertFalse((exchange_root / "v1").exists())
        archive_load.assert_not_called()

    def test_background_publish_stops_on_unsupported_contract(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        ready = {
            "id": "segment-ready",
            "sourceId": "source-1",
            "status": "ready_delivery",
            "deferredAt": None,
            "trashedAt": None,
        }
        with tempfile.TemporaryDirectory() as directory:
            manager = GuiTaskManager(storage_dir=Path(directory) / "gui-tasks")
            with (
                patch.object(gui_api, "TASKS", manager),
                patch.object(gui_api, "PIPELINE_OPERATION_LOCK", threading.Lock()),
                patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
                patch.object(
                    gui_api,
                    "triage_incomplete_summary",
                    return_value={"pendingTriage": 0},
                ),
                patch.object(gui_api, "list_triage_segment_references", return_value=[ready]),
                patch.object(gui_api, "detect_revision_candidates", return_value=[]),
                patch.object(gui_api, "_ensure_pipeline_run", return_value={"id": "run-1"}),
                patch.object(
                    gui_api,
                    "publish_segment",
                    side_effect=gui_api.HandoffError(
                        "unsupported_contract", "synthetic unsupported contract"
                    ),
                ),
                patch.object(gui_api, "get_triage_segment") as get_segment,
                patch.object(gui_api, "batch_update_triage_status") as update_status,
            ):
                response = self.client.post(
                    "/api/v1/tasks/triage-publish",
                    headers=headers,
                    json={"limit": 1},
                )
                self.assertEqual(200, response.status_code)
                task_id = response.json()["id"]
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    task = next(item for item in manager.snapshot() if item["id"] == task_id)
                    if task["status"] != "running":
                        break
                    time.sleep(0.01)

        self.assertEqual("failed", task["status"])
        self.assertEqual("unsupported_contract", task["errorCode"])
        get_segment.assert_not_called()
        update_status.assert_not_called()

    def test_background_publish_preserves_delivery_failed_item_state(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        ready = {
            "id": "segment-ready",
            "sourceId": "source-1",
            "status": "ready_delivery",
            "deferredAt": None,
            "trashedAt": None,
        }
        with tempfile.TemporaryDirectory() as directory:
            manager = GuiTaskManager(storage_dir=Path(directory) / "gui-tasks")
            with (
                patch.object(gui_api, "TASKS", manager),
                patch.object(gui_api, "PIPELINE_OPERATION_LOCK", threading.Lock()),
                patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
                patch.object(
                    gui_api,
                    "triage_incomplete_summary",
                    return_value={"pendingTriage": 0},
                ),
                patch.object(
                    gui_api,
                    "list_triage_segment_references",
                    side_effect=[[ready], []],
                ),
                patch.object(gui_api, "detect_revision_candidates", return_value=[]),
                patch.object(gui_api, "_ensure_pipeline_run", return_value={"id": "run-1"}),
                patch.object(
                    gui_api,
                    "publish_segment",
                    side_effect=gui_api.HandoffError(
                        "invalid_package", "synthetic unavailable evidence"
                    ),
                ),
                patch.object(
                    gui_api,
                    "get_triage_segment",
                    return_value={"id": "segment-ready", "status": "delivery_failed"},
                ),
                patch.object(gui_api, "batch_update_triage_status") as update_status,
            ):
                response = self.client.post(
                    "/api/v1/tasks/triage-publish",
                    headers=headers,
                    json={"limit": 1},
                )
                self.assertEqual(200, response.status_code)
                task_id = response.json()["id"]
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    task = next(item for item in manager.snapshot() if item["id"] == task_id)
                    if task["status"] != "running":
                        break
                    time.sleep(0.01)

        self.assertEqual("complete", task["status"])
        self.assertEqual(1, task["attentionCount"])
        update_status.assert_not_called()

    def test_single_handoff_publish_uses_targeted_revision_guard(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        with (
            patch.object(
                gui_api,
                "_require_segment_in_current_scope",
                return_value={"id": "segment-1", "sourceId": "wecom-local"},
            ),
            patch.object(gui_api, "detect_revision_candidates", return_value=[]),
            patch.object(gui_api, "handoff_overview") as overview,
            patch.object(
                gui_api,
                "publish_segment",
                return_value={"status": "published", "packageId": "segment-1"},
            ) as publish,
        ):
            response = self.client.post(
                "/api/v1/handoff/publish/segment-1",
                headers=headers,
                json={},
            )

        self.assertEqual(200, response.status_code)
        self.assertEqual("published", response.json()["status"])
        overview.assert_not_called()
        publish.assert_called_once_with("segment-1", expected_source_id="wecom-local")

    def test_explicit_batch_publish_blocks_revision_candidates_per_item(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        with (
            patch.object(
                gui_api,
                "_require_segments_in_current_scope",
                return_value=[
                    {"id": "blocked", "sourceId": "wecom-local"},
                    {"id": "normal", "sourceId": "wecom-local"},
                ],
            ),
            patch.object(
                gui_api,
                "detect_revision_candidates",
                return_value=[{"segmentId": "blocked"}],
            ),
            patch.object(
                gui_api,
                "publish_segment",
                return_value={"status": "published", "packageId": "normal"},
            ) as publish,
        ):
            response = self.client.post(
                "/api/v1/handoff/publish",
                headers=headers,
                json={"segmentIds": ["blocked", "normal"]},
            )

        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual(1, payload["published"])
        self.assertEqual(1, payload["failed"])
        self.assertEqual(1, payload["blockedRevisions"])
        self.assertEqual("normal", publish.call_args.args[0])

    def test_directory_endpoint_returns_missing_cache_without_contacting_student_track(self):
        with patch.object(gui_api, "_directory_provider") as provider:
            response = self.client.get("/api/v1/directory")

        self.assertEqual(200, response.status_code)
        self.assertEqual("missing", response.json()["cache"]["state"])
        self.assertEqual([], response.json()["students"])
        provider.assert_not_called()

    def test_expired_cache_blocks_only_new_roster_gate(self):
        with (
            patch.object(
                gui_api,
                "_latest_directory_snapshot",
                return_value=(
                    {
                        "version": "directory-v1",
                        "students": [{"id": "student-1", "name": "合成学生"}],
                    },
                    {"createdAt": ""},
                ),
            ),
            patch.object(
                gui_api,
                "_directory_cache_status",
                return_value={"state": "expired"},
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "roster_snapshot_expired"):
                gui_api._require_cached_directory(for_new_queue=True)
            self.assertEqual(
                "directory-v1",
                gui_api._require_cached_directory(for_new_queue=False)["version"],
            )

    def test_pipeline_start_reuses_the_single_process_lock(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        gui_api.PIPELINE_OPERATION_LOCK.acquire()
        try:
            response = self.client.post(
                "/api/v1/triage/run",
                headers=headers,
                json={"limit": 1},
            )
        finally:
            gui_api.PIPELINE_OPERATION_LOCK.release()

        self.assertEqual(409, response.status_code)
        self.assertEqual("pipeline_busy", response.json()["detail"]["code"])
        self.assertEqual("system", response.json()["detail"]["scope"])

    def test_pipeline_start_surfaces_checkpoint_persistence_failure(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        with patch.object(
            gui_api.TASKS,
            "start_pipeline_task",
            side_effect=ValueError("task_checkpoint_persist_failed"),
        ):
            response = self.client.post(
                "/api/v1/tasks/triage-publish",
                headers=headers,
                json={"limit": 1},
            )

        self.assertEqual(409, response.status_code)
        self.assertEqual(
            "task_checkpoint_persist_failed",
            response.json()["detail"]["code"],
        )
        self.assertEqual("system", response.json()["detail"]["scope"])

    def test_manual_handoff_writes_share_the_background_pipeline_lock(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        requests = [
            ("/api/v1/handoff/publish", {"segmentIds": ["segment-1"]}),
            ("/api/v1/handoff/publish/segment-1", None),
            (
                "/api/v1/handoff/revisions/package-1.r2/publish",
                {"evidenceFingerprint": "a" * 64},
            ),
        ]
        gui_api.PIPELINE_OPERATION_LOCK.acquire()
        try:
            for path, payload in requests:
                with self.subTest(path=path):
                    response = self.client.post(path, headers=headers, json=payload)
                    self.assertEqual(409, response.status_code)
                    self.assertEqual("pipeline_busy", response.json()["detail"]["code"])
                    self.assertEqual("system", response.json()["detail"]["scope"])
        finally:
            gui_api.PIPELINE_OPERATION_LOCK.release()

    def test_revision_publish_requires_and_forwards_the_reviewed_fingerprint(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        headers = {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}
        fingerprint = "a" * 64
        with patch.object(
            gui_api,
            "publish_revision",
            return_value={"status": "published", "packageId": "package-1.r2"},
        ) as publish_revision:
            invalid = self.client.post(
                "/api/v1/handoff/revisions/package-1.r2/publish",
                headers=headers,
                json={},
            )
            self.assertEqual(422, invalid.status_code)
            publish_revision.assert_not_called()

            published = self.client.post(
                "/api/v1/handoff/revisions/package-1.r2/publish",
                headers=headers,
                json={"evidenceFingerprint": fingerprint},
            )

        self.assertEqual(200, published.status_code)
        publish_revision.assert_called_once_with(
            "package-1.r2",
            expected_fingerprint=fingerprint,
            expected_source_id="wecom-local",
        )


class ModelAssignmentSafetyTest(unittest.TestCase):
    def test_disabled_assigned_summary_profile_never_falls_back_to_legacy_model(self):
        stored = {
            "modelProfiles": [
                {
                    "id": "disabled-summary",
                    "enabled": False,
                    "capability": "chat",
                    "baseUrl": "http://127.0.0.1:1234/v1",
                    "model": "disabled",
                }
            ],
            "modelAssignments": {"summaryProfileId": "disabled-summary"},
            "model": {
                "cloudModelEnabled": True,
                "baseUrl": "https://legacy.example/v1",
                "model": "legacy-cloud",
            },
        }

        self.assertEqual({}, gui_api._assigned_model_settings(stored, "summaryProfileId"))


class MessagePackageApiTest(unittest.TestCase):
    def test_roster_reconciliation_ignores_foreign_and_filtered_segments(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            previous = {
                "version": "directory-old",
                "source": "synthetic",
                "scope": {},
                "classes": [],
                "semesters": [],
                "sessions": [],
                "students": [],
            }
            current = {
                **previous,
                "version": "directory-new",
                "students": [{"id": "student-1", "name": "张三"}],
            }
            gui_database.save_directory_snapshot(current)

            def save_segment(segment_id, source_id, conversation_id):
                gui_database.save_triage_segment(
                    {
                        "id": segment_id,
                        "sourceId": source_id,
                        "sourceWatermark": 1,
                        "conversation": {
                            "id": conversation_id,
                            "title": "张三家长",
                        },
                        "messages": [{"id": f"message-{segment_id}"}],
                        "fingerprint": f"synthetic-{segment_id}",
                    },
                    {
                        "decision": "low_value",
                        "studentNames": [],
                        "relevantMessageIds": [f"message-{segment_id}"],
                        "reasonCodes": ["generic_acknowledgement"],
                    },
                    current,
                )

            save_segment("foreign", "source-b", "chat-foreign")
            save_segment("filtered", "source-1", "chat-filtered")
            save_segment("visible", "source-1", "chat-visible")
            with (
                patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
                patch.object(
                    gui_api,
                    "_filtered_conversation_ids",
                    return_value={"chat-filtered"},
                ),
            ):
                result = gui_api._reconcile_roster_bindings(
                    previous,
                    current,
                    "auto_exact",
                )

            self.assertEqual(1, result["automaticBindingsCreated"])
            suggestion = gui_database.load_settings()["rosterBindingSuggestions"][0]
            self.assertEqual("source-1", suggestion["sourceId"])
            self.assertEqual("chat-visible", suggestion["conversationId"])

    def test_new_roster_student_creates_archived_identity_binding_suggestion(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            previous = {
                "version": "directory-old",
                "source": "test",
                "scope": {},
                "classes": [],
                "semesters": [],
                "sessions": [],
                "students": [],
            }
            current = {
                **previous,
                "version": "directory-new",
                "students": [
                    {
                        "id": "student-1",
                        "studentId": "S001",
                        "name": "张三",
                        "classId": "class-1",
                    }
                ],
            }
            gui_database.save_directory_snapshot(current)
            gui_database.save_triage_segment(
                {
                    "id": "package-1",
                    "sourceId": "source-1",
                    "sourceWatermark": 1,
                    "conversation": {"id": "chat-1", "title": "张三家长"},
                    "timeRange": {"start": "2026-01-01", "end": "2026-01-01"},
                    "messages": [{"id": "message-1"}],
                    "fingerprint": "sha256:roster-suggestion",
                },
                {
                    "decision": "low_value",
                    "studentNames": [],
                    "relevantMessageIds": ["message-1"],
                    "reasonCodes": ["not_in_current_roster"],
                    "classifier": "roster-whitelist-v1",
                },
                previous,
            )

            with (
                patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
                patch.object(gui_api, "_filtered_conversation_ids", return_value=set()),
            ):
                result = gui_api._reconcile_roster_bindings(previous, current, "suggest")
            self.assertEqual(1, result["newStudentCount"])
            self.assertEqual(1, result["suggestionsCreated"])
            suggestion = gui_database.load_settings()["rosterBindingSuggestions"][0]
            self.assertEqual("张三", suggestion["studentName"])
            self.assertEqual("pending", suggestion["status"])

    def test_unique_published_conversation_can_be_backfilled_but_ambiguity_is_not_guessed(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            previous = {
                "version": "directory-old",
                "source": "test",
                "scope": {},
                "classes": [],
                "semesters": [],
                "sessions": [],
                "students": [],
            }
            current = {
                **previous,
                "version": "directory-new",
                "students": [
                    {
                        "id": "student-1",
                        "studentId": "S001",
                        "name": "张三",
                        "classId": "class-1",
                    }
                ],
            }
            gui_database.save_directory_snapshot(current)

            def published_segment(segment_id: str, conversation_id: str, watermark: int):
                gui_database.save_triage_segment(
                    {
                        "id": segment_id,
                        "sourceId": "source-1",
                        "sourceWatermark": watermark,
                        "conversation": {
                            "id": conversation_id,
                            "title": f"张三家长{watermark}",
                        },
                        "timeRange": {"start": "2026-01-01", "end": "2026-01-01"},
                        "messages": [{"id": f"message-{watermark}"}],
                        "fingerprint": f"sha256:published-{watermark}",
                    },
                    {
                        "decision": "medium_value",
                        "studentNames": ["张三"],
                        "relevantMessageIds": [f"message-{watermark}"],
                        "reasonCodes": ["student_feedback"],
                        "classifier": "test",
                    },
                    current,
                )
                with gui_database.connect_gui() as connection:
                    connection.execute(
                        "UPDATE triage_segments SET status='handoff_published' WHERE id=?",
                        (segment_id,),
                    )

            published_segment("package-1", "chat-1", 1)
            with (
                patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
                patch.object(gui_api, "_filtered_conversation_ids", return_value=set()),
            ):
                result = gui_api._reconcile_roster_bindings(previous, current, "auto_exact")
            self.assertEqual(1, result["automaticBindingsCreated"])
            self.assertEqual(
                ["student-1"],
                gui_database.remembered_student_ids("source-1", "chat-1", "张三家长1"),
            )

            with gui_database.connect_gui() as connection:
                connection.execute("DELETE FROM source_identity_mappings")
            gui_database.save_setting("rosterBindingSuggestions", [])
            published_segment("package-2", "chat-2", 2)
            with (
                patch.object(gui_api, "source_profile", return_value={"id": "source-1"}),
                patch.object(gui_api, "_filtered_conversation_ids", return_value=set()),
            ):
                result = gui_api._reconcile_roster_bindings(previous, current, "auto_exact")
            self.assertEqual(0, result["automaticBindingsCreated"])
            self.assertEqual(2, result["suggestionsCreated"])
            self.assertEqual(
                [],
                gui_database.remembered_student_ids("source-1", "chat-1", "张三家长1"),
            )

    def test_old_unmatched_package_is_archived_before_model_triage(self):
        package = {
            "timeRange": {"end": "2020-01-01T09:00:00+08:00"},
            "messages": [{"id": "message-old"}],
        }
        result = gui_api._deterministic_past_archive(
            package,
            {"students": [], "ambiguousNames": []},
            6,
        )
        self.assertTrue(result["archiveAsPastStudent"])
        self.assertEqual(
            ["past_message_without_current_student"],
            result["reasonCodes"],
        )
        self.assertIsNone(
            gui_api._deterministic_past_archive(
                package,
                {"students": [{"id": "current"}], "ambiguousNames": []},
                6,
            )
        )

    def test_returns_generic_versioned_packages_without_student_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive_path = root / "archive.sqlite3"
            with (
                patch.object(database, "DATABASE_PATH", archive_path),
                patch.object(message_packages, "DATABASE_PATH", archive_path),
                patch.object(gui_api, "DATABASE_PATH", archive_path),
                patch.object(gui_database, "GUI_DATABASE_PATH", root / "gui.sqlite3"),
            ):
                database.initialize()
                database.record_scan(
                    [
                        {
                            "id": "chat-1",
                            "title": "Example",
                            "subtitle": "preview",
                            "identity_hint": "example",
                            "row_index": 1,
                            "archive_filter": {"excluded": False},
                        }
                    ],
                    "scan-1",
                )
                database.merge_messages(
                    [
                        {
                            "id": "message-1",
                            "conversation_id": "chat-1",
                            "sent_at": "2026-07-22T10:00:00+08:00",
                            "time_context": "2026-07-22 10:00",
                            "sender": "sender",
                            "direction": "incoming",
                            "message_type": "text",
                            "content": "请确认这件事情，可以吗？",
                            "source_snapshot": "snapshot.json",
                            "source_row": 1,
                            "confidence": 0.9,
                            "extracted_at": "2026-07-22T02:00:00+00:00",
                        }
                    ]
                )
                with TestClient(
                    create_app(static_directory=root / "missing", allow_test_client=True)
                ) as client:
                    response = client.get("/api/v1/message-packages?limit=10")

                self.assertEqual(200, response.status_code)
                payload = response.json()
                self.assertEqual("wcc.candidate-message-package.v2", payload["contractVersion"])
                self.assertEqual(1, len(payload["packages"]))
                self.assertNotIn("studentId", payload["packages"][0])


if __name__ == "__main__":
    unittest.main()
