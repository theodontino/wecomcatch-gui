import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from wecomcatch import diagnostics
from wecomcatch.error_catalog import error_detail, known_error_codes, normalize_error_detail
from wecomcatch.operational import operational_state, public_task


class ErrorCatalogTest(unittest.TestCase):
    def test_accessibility_error_is_recoverable_sync_guidance(self):
        detail = error_detail("accessibility_permission_required")

        self.assertEqual("sync", detail["stage"])
        self.assertTrue(detail["recoverable"])
        self.assertEqual("open_accessibility_settings", detail["recommendedAction"])
        self.assertNotIn("Traceback", str(detail))

    def test_existing_detail_is_enriched_without_losing_safe_extensions(self):
        detail = normalize_error_detail(
            {
                "code": "pipeline_busy",
                "scope": "system",
                "retryable": True,
                "message": "已有流水线任务正在运行",
                "runId": None,
            },
            409,
        )

        self.assertEqual("pipeline", detail["stage"])
        self.assertTrue(detail["recoverable"])
        self.assertIn("runId", detail)

    def test_unknown_domain_code_gets_domain_stage_without_losing_code(self):
        self.assertEqual("draft", error_detail("existing_draft_present")["stage"])
        self.assertEqual("handoff", error_detail("package_conflict")["stage"])

    def test_catalog_contains_established_swift_error_codes(self):
        expected = {
            "accessibility_permission_required",
            "student_track_directory_unavailable",
            "draft_authorization_required",
            "pipeline_busy",
            "backend_exited",
            "incompatible_service",
        }
        self.assertTrue(expected.issubset(known_error_codes()))


class OperationalStateTest(unittest.TestCase):
    def test_task_keeps_raw_status_and_adds_normalized_lifecycle(self):
        task = public_task(
            {
                "id": "task-synthetic",
                "status": "partial",
                "phase": "archive",
                "progress": 100,
                "errorCode": "archive_items_failed",
                "error": "有项目被隔离",
            }
        )

        self.assertEqual("partial", task["status"])
        self.assertEqual("partial", task["operationalState"]["status"])
        self.assertEqual("sync", task["operationalState"]["error"]["stage"])

    def test_domain_status_does_not_become_false_success(self):
        state = operational_state({"status": "ready_delivery", "phase": "pipeline"})
        self.assertEqual("idle", state["status"])

    def test_interrupted_task_is_recoverable_partial_state(self):
        state = operational_state(
            {
                "status": "interrupted",
                "phase": "interrupted",
                "errorCode": "backend_restarted",
            }
        )

        self.assertEqual("partial", state["status"])
        self.assertTrue(state["error"]["retryable"])


class DoctorReportTest(unittest.TestCase):
    def test_report_aggregates_failures_without_reading_business_content(self):
        process = CompletedProcess(args=["pgrep"], returncode=1, stdout="", stderr="")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root / "runtime"
            runtime.mkdir()
            with (
                patch.object(diagnostics, "RUNTIME_DIR", runtime),
                patch.object(diagnostics, "DATABASE_PATH", runtime / "archive.sqlite3"),
                patch.object(diagnostics, "GUI_DATABASE_PATH", runtime / "gui.sqlite3"),
                patch.object(diagnostics, "STUDENT_TRACK_EXCHANGE_ROOT", root / "exchange"),
                patch.object(diagnostics, "PROJECT_ROOT", root),
                patch.object(
                    diagnostics,
                    "load_config",
                    return_value={
                        "application_names": ["WeCom"],
                        "accessibility_max_depth": 1,
                        "accessibility_max_children": 10,
                    },
                ),
                patch.object(diagnostics.subprocess, "run", return_value=process),
                patch.object(diagnostics.platform, "platform", return_value="macOS-synthetic"),
                patch.object(
                    diagnostics,
                    "inspect",
                    return_value=(
                        "synthetic.json",
                        {"trusted": False, "application": None, "error": "permission required"},
                    ),
                ),
            ):
                report = diagnostics.run_doctor()

        self.assertEqual("blocked", report["overallStatus"])
        self.assertEqual(6, len(report["checks"]))
        serialized = str(report)
        self.assertNotIn("messageId", serialized)
        self.assertNotIn("conversationId", serialized)

    def test_healthy_core_with_uninitialized_exchange_needs_attention(self):
        process = CompletedProcess(args=["pgrep"], returncode=0, stdout="42 企业微信\n", stderr="")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root / "runtime"
            runtime.mkdir()
            contract = root / "docs" / "contracts"
            contract.mkdir(parents=True)
            (contract / "student-track-wecom-draft-package-v1.schema.json").write_text("{}")
            with (
                patch.object(diagnostics, "RUNTIME_DIR", runtime),
                patch.object(diagnostics, "DATABASE_PATH", runtime / "archive.sqlite3"),
                patch.object(diagnostics, "GUI_DATABASE_PATH", runtime / "gui.sqlite3"),
                patch.object(diagnostics, "STUDENT_TRACK_EXCHANGE_ROOT", root / "exchange"),
                patch.object(diagnostics, "PROJECT_ROOT", root),
                patch.object(
                    diagnostics,
                    "load_config",
                    return_value={
                        "application_names": ["WeCom"],
                        "accessibility_max_depth": 1,
                        "accessibility_max_children": 10,
                    },
                ),
                patch.object(diagnostics.subprocess, "run", return_value=process),
                patch.object(diagnostics.platform, "platform", return_value="macOS-synthetic"),
                patch.object(
                    diagnostics,
                    "inspect",
                    return_value=("synthetic.json", {"trusted": True, "application": "WeCom"}),
                ),
            ):
                report = diagnostics.run_doctor()

        self.assertEqual("attention", report["overallStatus"])
        exchange = next(item for item in report["checks"] if item["id"] == "exchange_protocol")
        self.assertEqual("warning", exchange["status"])
