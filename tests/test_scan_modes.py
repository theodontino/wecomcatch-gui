import tempfile
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from wecomcatch import cli, database, gui_api, gui_database, scan_policy
from wecomcatch.gui_api import ALLOWED_ORIGIN, create_app


def _candidate(index: int) -> dict:
    return {
        "id": f"chat-{index}",
        "title": f"合成会话 {index}",
        "subtitle": "合成预览",
        "identity_hint": f"chat-{index}",
        "row_index": index,
        "archive_filter": {"excluded": False},
        "unread_count_hint": 0,
    }


def _payload(limit: int, total: int = 500) -> tuple[str, dict]:
    return (
        f"prefix-{limit}.json",
        {
            "ok": True,
            "scope": "prefix",
            "rows": [{"row_index": index} for index in range(limit)],
            "rounds": 2,
            "total_row_count": total,
            "coverage_complete": True,
            "window_size": {"width": 1200, "height": 800},
            "conversation_table_width": 250,
            "settle_ms": 80,
            "overlap_rows": 2,
        },
    )


class QuickScanOrchestrationTest(unittest.TestCase):
    def _patch_common(self, classify, candidate_rows=None):
        candidates = [_candidate(index) for index in range(200)]

        def default_candidate_rows(payload):
            return candidates[: len(payload["rows"])]

        return (
            patch.object(cli, "initialize"),
            patch.object(cli, "normalize_wecom_window", return_value={"changed": False}),
            patch.object(cli, "restore_wecom_window"),
            patch.object(
                cli,
                "conversation_candidates_from_rows",
                side_effect=candidate_rows or default_candidate_rows,
            ),
            patch.object(cli, "annotate_candidates", side_effect=lambda items, _config: items),
            patch.object(cli, "classify_sidebar_candidates", side_effect=classify),
            patch.object(cli, "record_scan", return_value={"new_registration_ids": []}),
            patch.object(cli, "record_sidebar_scan"),
            patch.object(cli, "sidebar_pending_count", return_value=0),
            patch.object(cli, "successful_full_scan_for_cli", return_value={"total_rows": 500}),
            patch.object(
                cli,
                "scan_recommendation",
                return_value={
                    "recommended_mode": "quick",
                    "full_required": False,
                    "reasons": [],
                },
            ),
        )

    def test_stable_tail_stops_at_first_fifty(self):
        def stable(_items):
            return {"items": [], "reason_codes": [], "changed_count": 0}

        patches = self._patch_common(stable)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
            patches[8],
            patches[9],
            patches[10],
        ):
            with patch.object(
                cli, "inspect_conversation_scan", return_value=_payload(50)
            ) as inspect:
                result = cli._run_quick_sidebar_scan({"application_names": ["WeCom"]})

        self.assertEqual([50], [call.kwargs["max_rows"] for call in inspect.call_args_list])
        self.assertEqual("stable_tail", result["stop_reason"])
        self.assertEqual(50, result["observed_rows"])
        self.assertFalse(result["coverage_complete"])

    def test_changed_tail_expands_until_two_hundred_then_stops(self):
        call_count = 0

        def changing_then_stable(_items):
            nonlocal call_count
            call_count += 1
            reason = ["preview_changed"] if call_count < 4 else []
            return {
                "items": [{"id": _items[-1]["id"], "reasons": reason}],
                "reason_codes": reason,
                "changed_count": bool(reason),
            }

        patches = self._patch_common(changing_then_stable)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
            patches[8],
            patches[9],
            patches[10],
        ):
            with patch.object(
                cli,
                "inspect_conversation_scan",
                side_effect=[_payload(50), _payload(100), _payload(150), _payload(200)],
            ) as inspect:
                result = cli._run_quick_sidebar_scan({"application_names": ["WeCom"]})

        self.assertEqual(
            [50, 100, 150, 200], [call.kwargs["max_rows"] for call in inspect.call_args_list]
        )
        self.assertEqual("stable_tail", result["stop_reason"])
        self.assertEqual(200, result["observed_rows"])

    def test_stable_tail_can_stop_at_each_adaptive_prefix(self):
        for stop_after in (100, 150):
            with self.subTest(stop_after=stop_after):
                calls = 0

                def changing_until_target(_items, target=stop_after):
                    nonlocal calls
                    calls += 1
                    reason = ["preview_changed"] if calls < target // 50 else []
                    return {
                        "items": [{"id": _items[-1]["id"], "reasons": reason}],
                        "reason_codes": reason,
                        "changed_count": bool(reason),
                    }

                patches = self._patch_common(changing_until_target)
                with (
                    patches[0],
                    patches[1],
                    patches[2],
                    patches[3],
                    patches[4],
                    patches[5],
                    patches[6],
                    patches[7],
                    patches[8],
                    patches[9],
                    patches[10],
                ):
                    with patch.object(
                        cli,
                        "inspect_conversation_scan",
                        side_effect=[_payload(50), _payload(100), _payload(150)],
                    ) as inspect:
                        result = cli._run_quick_sidebar_scan({"application_names": ["WeCom"]})

                self.assertEqual(stop_after, result["observed_rows"])
                self.assertEqual(stop_after // 50, len(inspect.call_args_list))

    def test_missing_candidate_identity_below_threshold_never_becomes_stable(self):
        def stable(_items):
            return {"items": [], "reason_codes": [], "changed_count": 0}

        def missing_many_candidates(payload):
            candidates = [_candidate(index) for index in range(len(payload["rows"]))]
            dropped = {5, 6, 7, 8, 9, 10}  # 44/50 = 88% < 90%
            return [candidate for candidate in candidates if candidate["row_index"] not in dropped]

        patches = self._patch_common(stable, candidate_rows=missing_many_candidates)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patch.object(cli, "record_scan") as record,
            patches[7],
            patches[8],
            patches[9],
            patches[10],
        ):
            with patch.object(cli, "inspect_conversation_scan", return_value=_payload(50)):
                with self.assertRaisesRegex(RuntimeError, "candidate identity coverage"):
                    cli._run_quick_sidebar_scan({"application_names": ["WeCom"]})

        record.assert_not_called()

    def test_minor_unparseable_row_within_threshold_is_tolerated(self):
        def stable(_items):
            return {"items": [], "reason_codes": [], "changed_count": 0}

        def missing_one_special_row(payload):
            candidates = [_candidate(index) for index in range(len(payload["rows"]))]
            return [candidate for candidate in candidates if candidate["row_index"] != 7]

        patches = self._patch_common(stable, candidate_rows=missing_one_special_row)
        partial_native = _payload(50)
        partial_native[1]["coverage_complete"] = False
        partial_native[1]["rows"] = [r for r in partial_native[1]["rows"] if r["row_index"] != 7]
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
            patches[8],
            patches[9],
            patches[10],
        ):
            with patch.object(cli, "inspect_conversation_scan", return_value=partial_native):
                result = cli._run_quick_sidebar_scan({"application_names": ["WeCom"]})

        self.assertEqual("stable_tail", result["stop_reason"])
        self.assertEqual(49, result["observed_rows"])

    def test_incomplete_prefix_never_records_observations(self):
        patches = self._patch_common(
            lambda _items: {"items": [], "reason_codes": [], "changed_count": 0}
        )
        incomplete = _payload(50)
        incomplete[1]["coverage_complete"] = False
        incomplete[1]["rows"] = [{"row_index": index} for index in range(40)]  # 80% < 90%
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patch.object(cli, "record_scan") as record,
            patches[7],
            patches[8],
            patches[9],
            patches[10],
        ):
            with patch.object(cli, "inspect_conversation_scan", return_value=incomplete):
                with self.assertRaisesRegex(RuntimeError, "prefix coverage"):
                    cli._run_quick_sidebar_scan({"application_names": ["WeCom"]})
        record.assert_not_called()

    def test_new_identity_is_persisted_as_a_full_scan_recommendation(self):
        def new_identity(items):
            return {
                "items": [{"id": items[-1]["id"], "reasons": ["new_identity_detected"]}],
                "reason_codes": ["new_identity_detected"],
                "changed_count": 1,
            }

        patches = self._patch_common(new_identity)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patches[7],
            patches[8],
            patches[9],
            patches[10],
        ):
            with patch.object(
                cli,
                "inspect_conversation_scan",
                side_effect=[_payload(50), _payload(100), _payload(150), _payload(200)],
            ):
                result = cli._run_quick_sidebar_scan({"application_names": ["WeCom"]})

        self.assertTrue(result["full_scan_recommended"])
        self.assertIn("new_identity_detected", result["recommendation_reasons"])

    def test_total_row_count_change_between_prefixes_fails_safely(self):
        patches = self._patch_common(
            lambda _items: {
                "items": [{"id": _items[-1]["id"], "reasons": ["preview_changed"]}],
                "reason_codes": ["preview_changed"],
                "changed_count": 1,
            }
        )
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patch.object(cli, "record_scan") as record,
            patches[7],
            patches[8],
            patches[9],
            patches[10],
        ):
            with patch.object(
                cli,
                "inspect_conversation_scan",
                side_effect=[_payload(50, 500), _payload(100, 501)],
            ):
                with self.assertRaisesRegex(RuntimeError, "total row count changed"):
                    cli._run_quick_sidebar_scan({"application_names": ["WeCom"]})

        record.assert_not_called()


class ScanPolicyTest(unittest.TestCase):
    def test_bootstrap_requires_full_scan(self):
        with (
            patch.object(scan_policy, "successful_full_scan", return_value=None),
            patch.object(scan_policy, "latest_sidebar_scan", return_value=None),
            patch.object(scan_policy, "quick_scans_since_full", return_value=[]),
            patch.object(scan_policy, "sidebar_pending_count", return_value=0),
        ):
            result = scan_policy.scan_recommendation({"conversation_filter": {}})

        self.assertTrue(result["full_required"])
        self.assertEqual("full", result["recommended_mode"])
        self.assertEqual(["no_full_baseline"], result["reasons"])

    def test_quick_is_recommended_after_recent_stable_full_scan(self):
        full = {
            "mode": "full",
            "status": "complete",
            "finished_at": "2099-01-01T00:00:00+00:00",
            "total_rows": 50,
            "filter_fingerprint": scan_policy.filter_fingerprint({"conversation_filter": {}}),
        }
        with (
            patch.object(scan_policy, "successful_full_scan", return_value=full),
            patch.object(scan_policy, "latest_sidebar_scan", return_value=full),
            patch.object(scan_policy, "quick_scans_since_full", return_value=[]),
            patch.object(scan_policy, "sidebar_pending_count", return_value=0),
            patch.object(scan_policy, "archive_job_status", return_value={"job_status": "idle"}),
            patch.object(scan_policy, "unstarted_target_ids", return_value=[]),
        ):
            result = scan_policy.scan_recommendation({"conversation_filter": {}})

        self.assertFalse(result["full_required"])
        self.assertEqual("quick", result["recommended_mode"])
        self.assertEqual([], result["reasons"])

    def test_old_quick_limit_result_does_not_survive_new_full_baseline(self):
        full = {
            "mode": "full",
            "status": "complete",
            "coverage_complete": True,
            "finished_at": "2099-01-01T00:00:00+00:00",
            "total_rows": 50,
            "filter_fingerprint": scan_policy.filter_fingerprint({"conversation_filter": {}}),
        }
        with (
            patch.object(scan_policy, "successful_full_scan", return_value=full),
            patch.object(scan_policy, "latest_sidebar_scan", return_value=full),
            patch.object(scan_policy, "quick_scans_since_full", return_value=[]),
            patch.object(scan_policy, "sidebar_pending_count", return_value=0),
            patch.object(scan_policy, "archive_job_status", return_value={"job_status": "idle"}),
            patch.object(scan_policy, "unstarted_target_ids", return_value=[]),
        ):
            result = scan_policy.scan_recommendation({"conversation_filter": {}})

        self.assertNotIn("quick_scan_limit_reached", result["reasons"])
        self.assertEqual("quick", result["recommended_mode"])

    def test_incomplete_latest_full_scan_requires_full_recommendation(self):
        baseline = {
            "mode": "full",
            "status": "complete",
            "coverage_complete": True,
            "finished_at": "2099-01-01T00:00:00+00:00",
            "total_rows": 50,
            "filter_fingerprint": scan_policy.filter_fingerprint({"conversation_filter": {}}),
        }
        incomplete = dict(baseline, coverage_complete=False, finished_at="2099-01-02T00:00:00+00:00")
        with (
            patch.object(scan_policy, "successful_full_scan", return_value=baseline),
            patch.object(scan_policy, "latest_sidebar_scan", return_value=incomplete),
            patch.object(scan_policy, "quick_scans_since_full", return_value=[]),
            patch.object(scan_policy, "sidebar_pending_count", return_value=0),
            patch.object(scan_policy, "archive_job_status", return_value={"job_status": "idle"}),
            patch.object(scan_policy, "unstarted_target_ids", return_value=[]),
        ):
            result = scan_policy.scan_recommendation({"conversation_filter": {}})

        self.assertEqual("full", result["recommended_mode"])
        self.assertIn("previous_scan_incomplete", result["reasons"])

    def test_tenth_quick_scan_is_included_in_current_recommendation(self):
        fingerprint = scan_policy.filter_fingerprint({"conversation_filter": {}})
        full = {
            "mode": "full",
            "status": "complete",
            "coverage_complete": True,
            "finished_at": "2026-08-09T00:00:00+00:00",
            "total_rows": 50,
            "filter_fingerprint": fingerprint,
        }
        quick_scans = [
            {
                "mode": "quick",
                "status": "complete",
                "started_at": f"2026-08-09T00:{index:02d}:00+00:00",
                "finished_at": f"2026-08-09T00:{index:02d}:01+00:00",
                "filter_fingerprint": fingerprint,
                "total_rows": 50,
            }
            for index in range(1, 11)
        ]
        with (
            patch.object(scan_policy, "successful_full_scan", return_value=full),
            patch.object(scan_policy, "latest_sidebar_scan", return_value=quick_scans[0]),
            patch.object(scan_policy, "quick_scans_since_full", return_value=quick_scans),
            patch.object(scan_policy, "sidebar_pending_count", return_value=0),
            patch.object(scan_policy, "archive_job_status", return_value={"job_status": "idle"}),
            patch.object(scan_policy, "unstarted_target_ids", return_value=[]),
        ):
            result = scan_policy.scan_recommendation({"conversation_filter": {}})

        self.assertEqual(10, result["quick_scans_since_full"])
        self.assertIn("quick_scan_count_limit", result["reasons"])
        self.assertEqual("full", result["recommended_mode"])

    def test_sidebar_scan_metadata_is_additive_and_round_trips(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "archive.sqlite3"
            key = str(path.resolve())
            with patch.object(database, "DATABASE_PATH", path):
                database._INITIALIZED_DATABASES.discard(key)
                database.record_sidebar_scan(
                    "quick-1",
                    "quick",
                    "complete",
                    started_at="2026-08-09T00:00:00+00:00",
                    finished_at="2026-08-09T00:00:01+00:00",
                    observed_rows=50,
                    total_rows=500,
                    coverage_complete=True,
                    stop_reason="stable_tail",
                    filter_fingerprint="abc",
                    target_count=2,
                    full_scan_recommended=True,
                    recommendation_reasons=["quick_scan_limit_reached"],
                )
                saved = database.get_sidebar_scan("quick-1")
                with self.assertRaises(sqlite3.IntegrityError):
                    database.record_sidebar_scan(
                        "quick-1",
                        "quick",
                        "complete",
                        started_at="2026-08-09T00:00:00+00:00",
                    )

            self.assertEqual("quick", saved["mode"])
            self.assertEqual(50, saved["observed_rows"])
            self.assertTrue(saved["coverage_complete"])
            self.assertEqual(["quick_scan_limit_reached"], saved["recommendation_reasons"])

    def test_candidate_change_reasons_do_not_touch_excluded_or_unobserved_rows(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "archive.sqlite3"),
        ):
            baseline = _candidate(0)
            baseline.update({"subtitle": "旧预览", "visible_time": "10:00"})
            database.initialize()
            database.record_scan([baseline], "full-base")
            database.set_conversation_status(baseline["id"], "complete")

            changed = dict(baseline, subtitle="新预览", visible_time="10:30", unread_count_hint=2)
            new_identity = _candidate(1)
            ambiguous = dict(_candidate(2), identity_ambiguous=True)
            excluded = dict(_candidate(3), archive_filter={"excluded": True})
            result = database.classify_sidebar_candidates(
                [changed, new_identity, ambiguous, excluded]
            )
            reasons = {item["id"]: set(item["reasons"]) for item in result["items"]}

        self.assertIn("latest_message_at_advanced", reasons[changed["id"]])
        self.assertIn("preview_changed", reasons[changed["id"]])
        self.assertIn("unread_messages", reasons[changed["id"]])
        self.assertIn("new_identity_detected", reasons[new_identity["id"]])
        self.assertIn("identity_ambiguous", reasons[ambiguous["id"]])
        self.assertEqual(set(), reasons[excluded["id"]])


class ScanModeApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path_patch = patch.object(
            gui_database, "GUI_DATABASE_PATH", Path(self.temp.name) / "gui.sqlite3"
        )
        self.path_patch.start()
        self.client = TestClient(create_app(allow_test_client=True))

    def tearDown(self):
        self.client.close()
        self.path_patch.stop()
        self.temp.cleanup()

    def _headers(self):
        token = self.client.get("/api/v1/security/csrf").json()["token"]
        return {"Origin": ALLOWED_ORIGIN, "X-CSRF-Token": token}

    def test_quick_is_rejected_before_first_full_baseline(self):
        with patch.object(
            gui_api,
            "scan_recommendation",
            return_value={
                "recommended_mode": "full",
                "full_required": True,
                "reasons": ["no_full_baseline"],
            },
        ):
            response = self.client.post(
                "/api/v1/tasks/sync-start",
                headers=self._headers(),
                json={"scanMode": "quick"},
            )

        self.assertEqual(409, response.status_code)
        self.assertEqual("full_scan_required", response.json()["detail"]["code"])

    def test_recommendation_endpoint_is_read_only_and_mode_is_forwarded(self):
        recommendation = {
            "recommended_mode": "quick",
            "full_required": False,
            "reasons": [],
            "last_full_scan_at": None,
            "quick_scans_since_full": 0,
            "last_observed_rows": 50,
            "last_total_rows": 100,
        }
        with (
            patch.object(gui_api, "scan_recommendation", return_value=recommendation),
            patch.object(gui_api.TASKS, "start_cli_task", return_value={"id": "task"}) as start,
        ):
            read = self.client.get("/api/v1/sync/recommendation")
            response = self.client.post(
                "/api/v1/tasks/sync-start",
                headers=self._headers(),
                json={"scanMode": "quick"},
            )

        self.assertEqual(200, read.status_code)
        self.assertEqual("quick", read.json()["recommendedMode"])
        self.assertEqual(200, response.status_code)
        start.assert_called_once_with("sync-start", restore_unread=False, scan_mode="quick")


if __name__ == "__main__":
    unittest.main()
