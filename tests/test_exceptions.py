"""Unit tests for the tiered exception center (issue #3 in v0.3.0)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import exceptions, gui_database


def _seed_segment(
    segment_id: str,
    *,
    decision: str,
    status: str,
    reason_codes: list,
    conversation_id: str = "chat-1",
    conversation_title: str = "测试会话",
    trashed_at: str = None,
    deferred_at: str = None,
) -> None:
    """Insert a triage segment directly into the GUI database."""
    with gui_database.connect_gui() as connection:
        connection.execute(
            """INSERT INTO triage_segments
               (id, source_id, source_watermark, conversation_id, conversation_title,
                message_ids_json, fingerprint, decision, status, reason_codes_json,
                classifier, created_at, updated_at, deferred_at, trashed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                segment_id,
                "src-1",
                0,
                conversation_id,
                conversation_title,
                '["message-1"]',
                f"fp-{segment_id}",
                decision,
                status,
                json.dumps(reason_codes, ensure_ascii=False),
                "semantic-feedback-triage-v3",
                "2026-07-22T09:00:00+08:00",
                "2026-07-22T09:00:00+08:00",
                deferred_at,
                trashed_at,
            ),
        )


class ExceptionCenterTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.gui_path = root / f"gui-{id(self)}.sqlite3"
        self.path_patch = patch.object(gui_database, "GUI_DATABASE_PATH", self.gui_path)
        self.path_patch.start()
        gui_database.initialize_gui_database()

    def tearDown(self):
        self.path_patch.stop()
        gui_database._INITIALIZED_DATABASES.discard(str(self.gui_path.resolve()))
        self.temp.cleanup()

    def test_classify_segment_uses_reason_codes_over_status(self):
        segment = {
            "reasonCodes": ["duplicate_exact_name"],
            "status": "ready_delivery",
        }
        self.assertEqual("needs_human", exceptions.classify_segment(segment))
        segment = {"reasonCodes": ["model_failed:timeout"], "status": "ready_delivery"}
        self.assertEqual("retryable", exceptions.classify_segment(segment))
        segment = {"reasonCodes": ["advertising"], "status": "ready_delivery"}
        self.assertEqual("trash", exceptions.classify_segment(segment))
        segment = {"reasonCodes": ["database_error"], "status": "ready_delivery"}
        self.assertEqual("system_blocking", exceptions.classify_segment(segment))

    def test_classify_segment_falls_back_to_status(self):
        self.assertEqual(
            "needs_human",
            exceptions.classify_segment({"reasonCodes": [], "status": "delivery_failed"}),
        )
        self.assertEqual(
            "retryable",
            exceptions.classify_segment({"reasonCodes": [], "status": "needs_triage"}),
        )
        self.assertEqual(
            "needs_human",
            exceptions.classify_segment({"reasonCodes": [], "status": "delivered"}),
        )
        self.assertEqual(
            "trash",
            exceptions.classify_segment({"reasonCodes": [], "status": "archived_only"}),
        )

    def test_list_exceptions_groups_into_four_buckets(self):
        _seed_segment(
            "seg-1",
            decision="student_related",
            status="ready_delivery",
            reason_codes=["duplicate_exact_name"],
        )
        _seed_segment(
            "seg-2",
            decision="other_important",
            status="needs_triage",
            reason_codes=["model_failed:timeout"],
        )
        _seed_segment(
            "seg-3", decision="low_value", status="ready_delivery", reason_codes=["advertising"]
        )
        _seed_segment(
            "seg-4", decision="uncertain", status="ready_delivery", reason_codes=["database_error"]
        )
        _seed_segment("seg-5", decision="student_related", status="ready_delivery", reason_codes=[])

        result = exceptions.list_exceptions(limit=200)
        self.assertEqual(5, result["total"])
        self.assertEqual(2, result["counts"]["needs_human"])
        self.assertEqual(1, result["counts"]["retryable"])
        self.assertEqual(1, result["counts"]["trash"])
        self.assertEqual(1, result["counts"]["system_blocking"])
        labels = {item["id"]: item["category"] for item in result["items"]}
        self.assertEqual(
            {
                "seg-1": "needs_human",
                "seg-2": "retryable",
                "seg-3": "trash",
                "seg-4": "system_blocking",
                "seg-5": "needs_human",
            },
            labels,
        )

    def test_list_exceptions_filters_by_category(self):
        _seed_segment(
            "seg-1",
            decision="student_related",
            status="ready_delivery",
            reason_codes=["duplicate_exact_name"],
        )
        _seed_segment(
            "seg-2",
            decision="other_important",
            status="needs_triage",
            reason_codes=["model_failed:timeout"],
        )
        needs_human = exceptions.list_exceptions(category="needs_human", limit=200)
        self.assertEqual(1, needs_human["total"])
        self.assertEqual("seg-1", needs_human["items"][0]["id"])
        self.assertEqual(1, needs_human["counts"]["needs_human"])
        self.assertEqual(1, needs_human["counts"]["retryable"])

    def test_list_exceptions_counts_full_scope_when_rows_are_limited(self):
        _seed_segment(
            "seg-1",
            decision="student_related",
            status="ready_delivery",
            reason_codes=["duplicate_exact_name"],
        )
        _seed_segment(
            "seg-2",
            decision="other_important",
            status="needs_triage",
            reason_codes=["model_failed:timeout"],
        )

        result = exceptions.list_exceptions(limit=1)

        self.assertEqual(2, result["total"])
        self.assertEqual(1, len(result["items"]))
        self.assertEqual(1, result["counts"]["needs_human"])
        self.assertEqual(1, result["counts"]["retryable"])

    def test_list_exceptions_scope_excludes_trashed_and_deferred_by_default(self):
        _seed_segment(
            "seg-active",
            decision="student_related",
            status="ready_delivery",
            reason_codes=["duplicate_exact_name"],
        )
        _seed_segment(
            "seg-trashed",
            decision="low_value",
            status="ready_delivery",
            reason_codes=["advertising"],
            trashed_at="2026-07-22T10:00:00+08:00",
        )
        _seed_segment(
            "seg-deferred",
            decision="student_related",
            status="ready_delivery",
            reason_codes=["duplicate_exact_name"],
            deferred_at="2026-07-22T10:00:00+08:00",
        )

        active = exceptions.list_exceptions(scope="active", limit=200)
        active_ids = {item["id"] for item in active["items"]}
        self.assertEqual({"seg-active"}, active_ids)

        trashed = exceptions.list_exceptions(scope="trashed", limit=200)
        trashed_ids = {item["id"] for item in trashed["items"]}
        self.assertEqual({"seg-trashed"}, trashed_ids)

        deferred = exceptions.list_exceptions(scope="deferred", limit=200)
        deferred_ids = {item["id"] for item in deferred["items"]}
        self.assertEqual({"seg-deferred"}, deferred_ids)

        everything = exceptions.list_exceptions(scope="all", limit=200)
        all_ids = {item["id"] for item in everything["items"]}
        self.assertEqual({"seg-active", "seg-trashed", "seg-deferred"}, all_ids)

    def test_list_exceptions_rejects_invalid_inputs(self):
        with self.assertRaises(ValueError):
            exceptions.list_exceptions(scope="bogus")
        with self.assertRaises(ValueError):
            exceptions.list_exceptions(category="bogus")

    def test_defer_and_resume_segment_round_trip(self):
        _seed_segment(
            "seg-1",
            decision="student_related",
            status="ready_delivery",
            reason_codes=["duplicate_exact_name"],
        )
        deferred = exceptions.defer_segment("seg-1")
        self.assertIsNotNone(deferred["deferred_at"])
        self.assertIsNone(deferred["trashed_at"])

        resumed = exceptions.resume_segment("seg-1")
        self.assertIsNone(resumed["deferred_at"])
        self.assertIsNone(resumed["trashed_at"])

    def test_trash_and_restore_preserve_the_exact_workflow_status(self):
        _seed_segment(
            "seg-1",
            decision="student_related",
            status="ready_delivery",
            reason_codes=["advertising"],
        )
        trashed = exceptions.trash_segment("seg-1")
        self.assertEqual("ready_delivery", trashed["status"])
        self.assertIsNotNone(trashed["trashed_at"])

        restored = exceptions.restore_segment("seg-1")
        self.assertEqual("ready_delivery", restored["status"])
        self.assertIsNone(restored["trashed_at"])

    def test_trash_bulk_ignores_missing_ids(self):
        _seed_segment(
            "seg-1", decision="low_value", status="ready_delivery", reason_codes=["advertising"]
        )
        _seed_segment(
            "seg-2", decision="low_value", status="ready_delivery", reason_codes=["advertising"]
        )
        result = exceptions.trash_segments(["seg-1", "seg-missing", "seg-2"])
        self.assertEqual(2, result["updated"])

    def test_actions_reject_ineligible_segment_without_mutating_it(self):
        _seed_segment(
            "seg-human",
            decision="student_related",
            status="ready_delivery",
            reason_codes=["duplicate_exact_name"],
        )
        with self.assertRaises(exceptions.ExceptionActionError) as raised:
            exceptions.trash_segment("seg-human")
        self.assertEqual("exception_action_not_allowed", raised.exception.code)
        self.assertEqual("item", raised.exception.scope)
        self.assertFalse(raised.exception.retryable)
        unchanged = gui_database.get_triage_segment("seg-human")
        self.assertEqual("ready_delivery", unchanged["status"])
        self.assertIsNone(unchanged["trashedAt"])

        _seed_segment(
            "seg-trash", decision="low_value", status="ready_delivery", reason_codes=["advertising"]
        )
        exceptions.trash_segment("seg-trash")
        with self.assertRaises(exceptions.ExceptionActionError):
            exceptions.defer_segment("seg-trash")
        trashed = gui_database.get_triage_segment("seg-trash")
        self.assertEqual("ready_delivery", trashed["status"])
        self.assertIsNone(trashed["deferredAt"])

    def test_bulk_action_validates_before_partial_mutation(self):
        _seed_segment(
            "seg-valid", decision="low_value", status="ready_delivery", reason_codes=["advertising"]
        )
        _seed_segment(
            "seg-invalid",
            decision="student_related",
            status="ready_delivery",
            reason_codes=["duplicate_exact_name"],
        )
        with self.assertRaises(exceptions.ExceptionActionError):
            exceptions.trash_segments(["seg-valid", "seg-invalid"])
        self.assertEqual("ready_delivery", gui_database.get_triage_segment("seg-valid")["status"])
        self.assertEqual("ready_delivery", gui_database.get_triage_segment("seg-invalid")["status"])

    def test_unknown_segment_raises(self):
        with self.assertRaises(ValueError):
            exceptions.defer_segment("nope")

    def test_find_retryable_segment_ids_only_returns_retryable(self):
        _seed_segment(
            "seg-retry",
            decision="other_important",
            status="needs_triage",
            reason_codes=["model_failed:timeout"],
        )
        _seed_segment(
            "seg-human",
            decision="student_related",
            status="ready_delivery",
            reason_codes=["duplicate_exact_name"],
        )
        safe = exceptions.find_retryable_segment_ids(["seg-retry", "seg-human", "seg-missing"])
        self.assertEqual(["seg-retry"], safe)


if __name__ == "__main__":
    unittest.main()
