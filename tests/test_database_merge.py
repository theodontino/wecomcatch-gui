import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from wecomcatch import database


def message(
    identifier,
    content,
    direction="unknown",
    confidence=0.65,
    source_row=0,
    sent_at=None,
    time_context=None,
):
    return {
        "id": identifier,
        "conversation_id": "conversation",
        "sent_at": sent_at,
        "time_context": time_context,
        "sender": None,
        "direction": direction,
        "message_type": "text",
        "content": content,
        "source_snapshot": "snapshot.json",
        "source_row": source_row,
        "confidence": confidence,
        "extracted_at": "2026-06-15T00:00:00+00:00",
    }


class DatabaseMergeTest(unittest.TestCase):
    def test_aligns_overlapping_snapshot_without_duplicates(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            first = [message("a", "one"), message("b", "two"), message("c", "three")]
            second = [message("x", "two", "incoming", 0.85), message("y", "three")]
            database.merge_messages(first)
            result = database.merge_messages(second)
            with database.connect() as connection:
                rows = connection.execute(
                    "SELECT * FROM messages ORDER BY sequence_order"
                ).fetchall()

            self.assertEqual(3, len(rows))
            self.assertEqual(0, result["inserted"])
            self.assertEqual(2, result["matched"])
            self.assertEqual("incoming", rows[1]["direction"])

    def test_updates_multiple_messages_from_the_same_source_row(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.merge_messages(
                [
                    message("a", "quoted text", source_row=5),
                    message("b", "reply text", source_row=5),
                ]
            )

            result = database.merge_messages(
                [
                    message("x", "quoted text", "incoming", 0.9, source_row=5),
                    message("y", "reply text", "incoming", 0.9, source_row=5),
                ],
                canonical_order=False,
            )

            with database.connect() as connection:
                rows = connection.execute(
                    "SELECT direction FROM messages ORDER BY sequence_order"
                ).fetchall()
            self.assertEqual(2, result["matched"])
            self.assertEqual(["incoming", "incoming"], [row["direction"] for row in rows])

    def test_unknown_direction_never_overwrites_known_direction(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.merge_messages([message("a", "same", "incoming", 0.9, source_row=5)])
            result = database.merge_messages(
                [message("b", "same", "unknown", 0.99, source_row=5)], canonical_order=False
            )
            with database.connect() as connection:
                direction = connection.execute("SELECT direction FROM messages").fetchone()[0]
            self.assertEqual(0, result["updated"])
            self.assertEqual("incoming", direction)

    def test_conflicting_known_direction_requires_exact_row_and_higher_confidence(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.merge_messages([message("a", "same", "incoming", 0.85, source_row=5)])
            database.merge_messages(
                [message("b", "same", "outgoing", 0.86, source_row=6)], canonical_order=False
            )
            with database.connect() as connection:
                direction = connection.execute("SELECT direction FROM messages").fetchone()[0]
            self.assertEqual("incoming", direction)

    def test_same_row_and_body_with_conflicting_time_is_not_a_match(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.merge_messages(
                [message("old", "好的", source_row=1, sent_at="2026-06-18T09:00:00+08:00")]
            )
            result = database.merge_messages(
                [
                    message(
                        "visible",
                        "好的",
                        "outgoing",
                        0.9,
                        source_row=1,
                        sent_at="2026-06-18T10:00:00+08:00",
                    )
                ],
                canonical_order=False,
            )
            with database.connect() as connection:
                stored = connection.execute("SELECT direction, sent_at FROM messages").fetchone()
            self.assertEqual(0, result["updated"])
            self.assertEqual("unknown", stored["direction"])
            self.assertEqual("2026-06-18T09:00:00+08:00", stored["sent_at"])

    def test_missing_visible_time_does_not_guess_between_duplicate_bodies(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.merge_messages(
                [
                    message("first", "好的", "incoming", 0.8, 1, "2026-06-18T09:00:00+08:00"),
                    message("second", "好的", "unknown", 0.6, 2, "2026-06-18T10:00:00+08:00"),
                ]
            )
            result = database.merge_messages(
                [message("visible", "好的", "outgoing", 0.9, 1)],
                canonical_order=False,
            )
            with database.connect() as connection:
                rows = connection.execute(
                    "SELECT id, direction FROM messages ORDER BY sequence_order"
                ).fetchall()

            self.assertEqual(0, result["updated"])
            self.assertEqual(["incoming", "unknown"], [row["direction"] for row in rows])

    def test_matching_message_backfills_absolute_timestamp(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.merge_messages([message("a", "one")])
            database.merge_messages(
                [
                    message(
                        "b",
                        "one",
                        sent_at="2026-06-18T10:30:00+08:00",
                        time_context="2026-06-18 10:30",
                    )
                ]
            )
            with database.connect() as connection:
                row = connection.execute("SELECT sent_at, time_context FROM messages").fetchone()

            self.assertEqual("2026-06-18T10:30:00+08:00", row["sent_at"])
            self.assertEqual("2026-06-18 10:30", row["time_context"])

    def test_rediscovered_conversation_with_messages_is_not_requeued(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            candidate = {
                "id": "conversation",
                "title": "Project Alpha",
                "subtitle": "preview",
                "identity_hint": "project alpha\0one",
                "source_role": "AXRow",
                "row_index": 1,
            }
            database.replace_discovered_conversations([candidate])
            database.merge_messages([message("a", "one")])
            database.replace_discovered_conversations([candidate])

            with database.connect() as connection:
                status = connection.execute(
                    "SELECT archive_status FROM conversation_current_state WHERE id=?",
                    ("conversation",),
                ).fetchone()["archive_status"]
            self.assertEqual("complete", status)

    def test_partial_scan_does_not_prune_pending_conversations(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            candidates = [
                {
                    "id": f"conversation-{index}",
                    "title": f"Project {index}",
                    "subtitle": "preview",
                    "identity_hint": f"project-{index}",
                    "source_role": "AXRow",
                    "row_index": index,
                }
                for index in range(1, 4)
            ]
            database.replace_discovered_conversations(candidates)
            database.replace_discovered_conversations(candidates[:1])

            with database.connect() as connection:
                count = connection.execute(
                    "SELECT COUNT(*) count FROM conversation_current_state WHERE archive_status='pending'"
                ).fetchone()["count"]

            self.assertEqual(3, count)

    def test_clean_database_does_not_create_legacy_conversations_table(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.replace_discovered_conversations(
                [
                    {
                        "id": "ax-legacy",
                        "title": "Legacy Backup",
                        "subtitle": "preview",
                        "identity_hint": "legacy\\0one",
                        "source_role": "AXRow",
                        "row_index": 1,
                    }
                ]
            )

            with database.connect() as connection:
                legacy_table = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversations'"
                ).fetchone()
                new_count = connection.execute(
                    "SELECT COUNT(*) FROM conversation_registry WHERE registry_id='ax-legacy'"
                ).fetchone()[0]
            self.assertIsNone(legacy_table)
            self.assertEqual(1, new_count)

    def test_direction_coverage_counts_text_only_as_actionable_unknown(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            messages = [
                message("a", "known", "incoming", 0.9, source_row=1),
                message("b", "unknown", "unknown", 0.65, source_row=2),
                message("c", "[附件]", "unknown", 0.65, source_row=3),
            ]
            messages[2]["message_type"] = "attachment"
            database.merge_messages(messages)

            coverage = database.direction_coverage("conversation")

            self.assertEqual(2, coverage["text_total"])
            self.assertEqual(1, coverage["text_known"])
            self.assertEqual(1, coverage["text_unknown"])
            self.assertEqual(1, coverage["non_text_total"])


class NewModelTest(unittest.TestCase):
    def test_view_schema_replacement_is_invisible_to_concurrent_readers(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.record_scan(
                [
                    {
                        "id": "ax-concurrent",
                        "title": "Concurrent",
                        "subtitle": "preview",
                        "identity_hint": "concurrent",
                        "row_index": 1,
                        "archive_filter": {"excluded": False},
                    }
                ],
                "scan-concurrent",
            )
            with database.connect() as connection:
                connection.execute(
                    "UPDATE schema_metadata SET value='outdated' WHERE key='view_schema_version'"
                )
            database._INITIALIZED_DATABASES.discard(str(database.DATABASE_PATH.resolve()))

            dropped = threading.Event()
            release = threading.Event()
            original_recreate = database._recreate_views
            worker_errors = []

            def paused_recreate(connection):
                connection.execute("DROP VIEW IF EXISTS conversation_current_state")
                dropped.set()
                release.wait(timeout=2)
                original_recreate(connection)

            def initialize_in_worker():
                try:
                    database.initialize()
                except Exception as error:  # pragma: no cover - asserted below
                    worker_errors.append(error)

            with patch.object(database, "_recreate_views", paused_recreate):
                worker = threading.Thread(target=initialize_in_worker)
                worker.start()
                self.assertTrue(dropped.wait(timeout=2))
                try:
                    with database.connect() as connection:
                        row = connection.execute(
                            "SELECT title FROM conversation_current_state WHERE id='ax-concurrent'"
                        ).fetchone()
                    self.assertEqual("Concurrent", row["title"])
                finally:
                    release.set()
                    worker.join(timeout=2)
                self.assertFalse(worker.is_alive())
                self.assertEqual([], worker_errors)

    def test_record_scan_creates_registry_and_observation(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            candidates = [
                {
                    "id": "ax-test01",
                    "title": "Test Chat",
                    "subtitle": "hello",
                    "identity_hint": "test chat\\0one",
                    "row_index": 5,
                    "visible_time": "今天",
                    "unread_count_hint": 2,
                    "archive_filter": {"excluded": False},
                },
            ]
            result = database.record_scan(candidates, "scan-test")
            self.assertEqual(1, result["observed"])
            self.assertEqual(1, result["new_registrations"])

            with database.connect() as conn:
                reg = conn.execute(
                    "SELECT * FROM conversation_registry WHERE registry_id='ax-test01'"
                ).fetchone()
                self.assertIsNotNone(reg)
                self.assertEqual(0, reg["is_filtered"])

                obs = conn.execute(
                    "SELECT * FROM conversation_observations WHERE scan_id='scan-test'"
                ).fetchone()
                self.assertEqual("Test Chat", obs["observed_title"])
                self.assertEqual("hello", obs["observed_subtitle"])
                self.assertEqual(5, obs["observed_row_index"])
                self.assertEqual(2, obs["observed_unread_count_hint"])
                self.assertIsNotNone(obs["observed_message_at"])
                self.assertEqual("day", obs["observed_time_precision"])

                log = conn.execute(
                    "SELECT archive_status FROM conversation_archive_log WHERE registry_id='ax-test01' ORDER BY id DESC LIMIT 1"
                ).fetchone()
                self.assertEqual("pending", log["archive_status"])

    def test_record_scan_second_run_only_appends_observation(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            candidate = {
                "id": "ax-test02",
                "title": "Chat",
                "identity_hint": "chat\\0one",
                "row_index": 1,
                "archive_filter": {"excluded": False},
            }
            database.record_scan([candidate], "scan-1")
            database.record_scan(
                [{**candidate, "title": "Chat Renamed", "subtitle": "new preview"}], "scan-2"
            )

            with database.connect() as conn:
                reg_count = conn.execute("SELECT COUNT(*) FROM conversation_registry").fetchone()[0]
                self.assertEqual(1, reg_count)
                obs_count = conn.execute(
                    "SELECT COUNT(*) FROM conversation_observations WHERE registry_id='ax-test02'"
                ).fetchone()[0]
                self.assertEqual(2, obs_count)

    def test_set_conversation_status_writes_last_archived_at(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            candidate = {
                "id": "ax-test03",
                "title": "Chat",
                "identity_hint": "chat\\0one",
                "row_index": 1,
                "visible_time": "下午 2:00",
                "archive_filter": {"excluded": False},
            }
            database.record_scan([candidate], "scan-1")
            database.set_conversation_status("ax-test03", "complete")

            with database.connect() as conn:
                log = conn.execute(
                    "SELECT archive_status, last_archived_at, last_observed_message_at, "
                    "last_observed_time_precision FROM conversation_archive_log "
                    "WHERE registry_id='ax-test03' ORDER BY id DESC LIMIT 1"
                ).fetchone()
                self.assertEqual("complete", log["archive_status"])
                self.assertIsNotNone(log["last_archived_at"])

                # Verify last_archived_at is populated
                self.assertTrue(log["last_archived_at"])
                self.assertTrue(log["last_observed_message_at"].endswith("+08:00"))
                self.assertEqual("minute", log["last_observed_time_precision"])

    def test_pending_excludes_complete_conversations(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.record_scan(
                [
                    {
                        "id": "ax-p1",
                        "title": "Pending",
                        "identity_hint": "p\\0one",
                        "row_index": 1,
                        "archive_filter": {"excluded": False},
                    },
                    {
                        "id": "ax-p2",
                        "title": "Completed",
                        "identity_hint": "p\\0two",
                        "row_index": 2,
                        "archive_filter": {"excluded": False},
                    },
                ],
                "scan-1",
            )
            database.set_conversation_status("ax-p2", "complete")

            pending = database.pending_conversations(10)
            pending_ids = {p["id"] for p in pending}
            self.assertIn("ax-p1", pending_ids)
            self.assertNotIn("ax-p2", pending_ids)

    def test_partial_conversation_with_messages_remains_retryable(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.record_scan(
                [
                    {
                        "id": "conversation",
                        "title": "Retry",
                        "identity_hint": "retry\\0one",
                        "row_index": 1,
                        "archive_filter": {"excluded": False},
                    }
                ],
                "scan-1",
            )
            database.merge_messages([message("a", "partial content")])
            database.set_conversation_status("conversation", "partial")

            pending_ids = {item["id"] for item in database.pending_conversations()}

            self.assertIn("conversation", pending_ids)

    def test_initialize_backfills_absolute_archive_baseline(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.record_scan(
                [
                    {
                        "id": "ax-backfill",
                        "title": "Backfill",
                        "subtitle": "preview",
                        "identity_hint": "backfill\\0one",
                        "row_index": 1,
                        "visible_time": "下午 2:00",
                        "archive_filter": {"excluded": False},
                    }
                ],
                "scan-1",
            )
            database.set_conversation_status("ax-backfill", "complete")
            with database.connect() as conn:
                conn.execute(
                    "UPDATE conversation_observations SET observed_message_at=NULL, "
                    "observed_time_precision=NULL WHERE registry_id='ax-backfill'"
                )
                conn.execute(
                    "UPDATE conversation_archive_log SET last_observed_message_at=NULL, "
                    "last_observed_time_precision=NULL, last_observed_subtitle=NULL "
                    "WHERE registry_id='ax-backfill'"
                )

            database.initialize()
            with database.connect() as conn:
                baseline = conn.execute(
                    "SELECT last_observed_message_at, last_observed_time_precision, "
                    "last_observed_subtitle FROM conversation_archive_state "
                    "WHERE registry_id='ax-backfill'"
                ).fetchone()

            self.assertTrue(baseline["last_observed_message_at"].endswith("+08:00"))
            self.assertEqual("minute", baseline["last_observed_time_precision"])
            self.assertEqual("preview", baseline["last_observed_subtitle"])

    def test_initialize_uses_latest_message_when_old_observation_has_no_time(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.record_scan(
                [
                    {
                        "id": "conversation",
                        "title": "No sidebar time",
                        "subtitle": "preview",
                        "identity_hint": "no-time\\0one",
                        "row_index": 1,
                        "archive_filter": {"excluded": False},
                    }
                ],
                "scan-1",
            )
            database.merge_messages(
                [
                    message(
                        "latest",
                        "latest message",
                        sent_at="2026-06-18T15:30:00+08:00",
                        time_context="2026-06-18 15:30",
                    )
                ]
            )
            database.set_conversation_status("conversation", "complete")

            database.initialize()
            with database.connect() as conn:
                baseline = conn.execute(
                    "SELECT last_observed_message_at, last_observed_time_precision "
                    "FROM conversation_archive_state WHERE registry_id='conversation'"
                ).fetchone()

            self.assertEqual("2026-06-18T15:30:00+08:00", baseline["last_observed_message_at"])
            self.assertEqual("minute", baseline["last_observed_time_precision"])

    def test_is_filtered_can_be_unset(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.record_scan(
                [
                    {
                        "id": "ax-f1",
                        "title": "Excluded",
                        "identity_hint": "f\\0one",
                        "row_index": 1,
                        "archive_filter": {"excluded": True},
                    },
                ],
                "scan-1",
            )

            with database.connect() as conn:
                reg = conn.execute(
                    "SELECT is_filtered FROM conversation_registry WHERE registry_id='ax-f1'"
                ).fetchone()
                self.assertEqual(1, reg["is_filtered"])

            # Re-scan with filter removed
            database.record_scan(
                [
                    {
                        "id": "ax-f1",
                        "title": "Excluded",
                        "identity_hint": "f\\0one",
                        "row_index": 1,
                        "archive_filter": {"excluded": False},
                    },
                ],
                "scan-2",
            )

            with database.connect() as conn:
                reg = conn.execute(
                    "SELECT is_filtered FROM conversation_registry WHERE registry_id='ax-f1'"
                ).fetchone()
                self.assertEqual(0, reg["is_filtered"])

    def test_scan_coverage_reports_missing_from_registry(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.record_scan(
                [
                    {
                        "id": "ax-c1",
                        "title": "Visible",
                        "identity_hint": "c\\0one",
                        "row_index": 1,
                        "archive_filter": {"excluded": False},
                    },
                ],
                "scan-1",
            )

            coverage = database.scan_coverage("scan-1")
            self.assertEqual(1, coverage["registry_total"])
            self.assertEqual(1, coverage["observed_this_scan"])
            self.assertEqual(0, coverage["missing_from_registry"])

            # Insert another registry entry not in the scan
            with database.connect() as conn:
                conn.execute(
                    "INSERT INTO conversation_registry (registry_id, identity_hint, first_seen_at) VALUES (?, ?, ?)",
                    ("ax-hidden", "hidden", "2026-01-01T00:00:00"),
                )
                conn.execute(
                    "INSERT INTO conversation_observations (scan_id, registry_id, observed_title, observed_at) VALUES (?, ?, ?, ?)",
                    ("scan-0", "ax-hidden", "Hidden", "2026-01-01T00:00:00"),
                )
                conn.execute(
                    "INSERT INTO conversation_archive_log (registry_id, archive_status, transitioned_at) VALUES (?, ?, ?)",
                    ("ax-hidden", "pending", "2026-01-01T00:00:00"),
                )

            coverage = database.scan_coverage("scan-1")
            self.assertEqual(2, coverage["registry_total"])
            self.assertEqual(1, coverage["observed_this_scan"])
            self.assertEqual(1, coverage["missing_from_registry"])

    def test_update_conversation_row_index_updates_current_registry_state(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.record_scan(
                [
                    {
                        "id": "ax-row",
                        "title": "Row Chat",
                        "identity_hint": "row\\0one",
                        "row_index": 1,
                        "archive_filter": {"excluded": False},
                    },
                ],
                "scan-1",
            )

            database.update_conversation_row_index("ax-row", 9)

            pending = database.pending_conversations(10)
            with database.connect() as conn:
                latest = conn.execute(
                    """SELECT observed_row_index FROM conversation_observations
                       WHERE registry_id='ax-row' ORDER BY id DESC LIMIT 1"""
                ).fetchone()
            self.assertEqual(9, pending[0]["row_index"])
            self.assertEqual(9, latest["observed_row_index"])

    def test_status_changes_use_only_registry_model(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.record_scan(
                [
                    {
                        "id": "ax-backup",
                        "title": "Backup",
                        "identity_hint": "backup\\0one",
                        "row_index": 1,
                        "archive_filter": {"excluded": False},
                    },
                ],
                "scan-1",
            )

            database.set_conversation_status("ax-backup", "complete")
            database.update_conversation_row_index("ax-backup", 7)

            with database.connect() as conn:
                legacy = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversations'"
                ).fetchone()
                current = conn.execute(
                    "SELECT archive_status, row_index FROM conversation_current_state WHERE id='ax-backup'"
                ).fetchone()
            self.assertIsNone(legacy)
            self.assertEqual("complete", current["archive_status"])
            self.assertEqual(7, current["row_index"])

    def test_incremental_detection_compares_with_archive_baseline(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            candidate = {
                "id": "ax-stale",
                "title": "Family",
                "subtitle": "old",
                "identity_hint": "family\\0one",
                "row_index": 1,
                "visible_time": "下午 2:00",
                "unread_count_hint": 0,
                "archive_filter": {"excluded": False},
            }
            database.record_scan([candidate], "scan-baseline")
            database.set_conversation_status("ax-stale", "complete")
            database.record_scan([{**candidate, "subtitle": "new"}], "scan-change")
            database.record_scan([{**candidate, "subtitle": "new"}], "scan-repeat")
            with database.connect() as conn:
                conn.execute(
                    "UPDATE conversation_observations SET observed_at=? WHERE scan_id='scan-baseline'",
                    ("2026-06-18T01:00:00+00:00",),
                )
                conn.execute(
                    "UPDATE conversation_archive_log SET last_archived_at=?, transitioned_at=? "
                    "WHERE registry_id='ax-stale' AND archive_status='complete'",
                    ("2026-06-18T02:00:00+00:00", "2026-06-18T02:00:00+00:00"),
                )
                conn.execute(
                    "UPDATE conversation_observations SET observed_at=? WHERE scan_id='scan-change'",
                    ("2026-06-18T03:00:00+00:00",),
                )
                conn.execute(
                    "UPDATE conversation_observations SET observed_at=? WHERE scan_id='scan-repeat'",
                    ("2026-06-18T04:00:00+00:00",),
                )

            report = database.detect_and_mark_stale()

            self.assertEqual(1, report["marked_count"])
            self.assertIn("preview_changed", report["stale_conversations"][0]["reasons"])

    def test_incremental_detection_ignores_natural_time_label_aging(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            candidate = {
                "id": "ax-aging",
                "title": "Family",
                "subtitle": "same",
                "identity_hint": "family\\0aging",
                "row_index": 1,
                "visible_time": "下午 2:00",
                "unread_count_hint": 0,
                "archive_filter": {"excluded": False},
            }
            database.record_scan([candidate], "scan-baseline")
            database.set_conversation_status("ax-aging", "complete")
            database.record_scan([{**candidate, "visible_time": "昨天"}], "scan-current")
            with database.connect() as conn:
                conn.execute(
                    "UPDATE conversation_observations SET observed_at=? WHERE scan_id='scan-baseline'",
                    ("2026-06-17T06:00:00+00:00",),
                )
                conn.execute(
                    "UPDATE conversation_archive_log SET last_archived_at=?, transitioned_at=?, "
                    "last_observed_message_at=?, last_observed_time_precision=? "
                    "WHERE registry_id='ax-aging' AND archive_status='complete'",
                    (
                        "2026-06-17T07:00:00+00:00",
                        "2026-06-17T07:00:00+00:00",
                        "2026-06-17T14:00:00+08:00",
                        "minute",
                    ),
                )
                conn.execute(
                    "UPDATE conversation_observations SET observed_at=?, observed_message_at=?, "
                    "observed_time_precision=? WHERE scan_id='scan-current'",
                    (
                        "2026-06-18T06:00:00+00:00",
                        "2026-06-17T00:00:00+08:00",
                        "day",
                    ),
                )

            report = database.detect_and_mark_stale()

            self.assertEqual(0, report["marked_count"])

    def test_incremental_detection_uses_persisted_absolute_timestamp(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            candidate = {
                "id": "ax-time",
                "title": "Family",
                "subtitle": "same preview",
                "identity_hint": "family\\0time",
                "row_index": 1,
                "visible_time": "下午 2:00",
                "unread_count_hint": 0,
                "archive_filter": {"excluded": False},
            }
            database.record_scan([candidate], "scan-baseline")
            database.set_conversation_status("ax-time", "complete")
            database.record_scan([{**candidate, "visible_time": "下午 3:00"}], "scan-current")
            with database.connect() as conn:
                conn.execute(
                    "UPDATE conversation_observations SET observed_at=? WHERE scan_id='scan-baseline'",
                    ("2026-06-18T06:00:00+00:00",),
                )
                conn.execute(
                    "UPDATE conversation_archive_log SET last_archived_at=?, "
                    "last_observed_message_at=?, last_observed_time_precision=? "
                    "WHERE registry_id='ax-time' AND archive_status='complete'",
                    (
                        "2026-06-18T06:30:00+00:00",
                        "2026-06-18T14:00:00+08:00",
                        "minute",
                    ),
                )
                conn.execute(
                    "UPDATE conversation_observations SET observed_at=?, observed_message_at=?, "
                    "observed_time_precision=? WHERE scan_id='scan-current'",
                    (
                        "2026-06-18T07:00:00+00:00",
                        "2026-06-18T15:00:00+08:00",
                        "minute",
                    ),
                )

            report = database.detect_and_mark_stale("scan-current")

            self.assertEqual(1, report["marked_count"])
            self.assertEqual(
                ["latest_message_at_advanced"],
                report["stale_conversations"][0]["reasons"],
            )

    def test_incremental_detection_only_uses_requested_full_scan(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            candidate = {
                "id": "ax-scan-scope",
                "title": "Family",
                "subtitle": "old",
                "identity_hint": "family\\0scope",
                "row_index": 1,
                "visible_time": "下午 2:00",
                "archive_filter": {"excluded": False},
            }
            database.record_scan([candidate], "scan-baseline")
            database.set_conversation_status("ax-scan-scope", "complete")
            database.record_scan([{**candidate, "subtitle": "changed"}], "newer-scan")
            with database.connect() as conn:
                conn.execute(
                    "UPDATE conversation_archive_log SET last_archived_at=? "
                    "WHERE registry_id='ax-scan-scope' AND archive_status='complete'",
                    ("2026-06-18T01:00:00+00:00",),
                )
                conn.execute(
                    "UPDATE conversation_observations SET observed_at=? WHERE scan_id='scan-baseline'",
                    ("2026-06-18T00:00:00+00:00",),
                )
                conn.execute(
                    "UPDATE conversation_observations SET observed_at=? WHERE scan_id='newer-scan'",
                    ("2026-06-18T02:00:00+00:00",),
                )

            report = database.detect_and_mark_stale("different-scan")

            self.assertEqual(0, report["marked_count"])

    def test_archives_completed_conversation_after_five_missing_scans_and_thirty_days(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            candidate = {
                "id": "ax-unseen",
                "title": "Old family",
                "subtitle": "old",
                "identity_hint": "old family\\0one",
                "row_index": 12,
                "archive_filter": {"excluded": False},
            }
            database.record_scan([candidate], "scan-baseline")
            database.set_conversation_status("ax-unseen", "complete")
            with database.connect() as connection:
                connection.execute(
                    "UPDATE conversation_observations SET observed_at=? WHERE scan_id=?",
                    ("2026-01-01T00:00:00+00:00", "scan-baseline"),
                )
                connection.execute(
                    "UPDATE conversation_archive_log SET last_archived_at=?, transitioned_at=? "
                    "WHERE registry_id=? AND archive_status='complete'",
                    ("2026-01-01T01:00:00+00:00", "2026-01-01T01:00:00+00:00", "ax-unseen"),
                )
            for index in range(1, 5):
                database.record_sidebar_scan(
                    f"scan-{index}",
                    "full",
                    "complete",
                    started_at=f"2026-01-02T0{index}:00:00+00:00",
                    finished_at=f"2026-01-02T0{index}:00:01+00:00",
                    observed_rows=90,
                    total_rows=100,
                    coverage_complete=True,
                )

            result = database.archive_unobserved_conversations(
                "scan-current",
                now=datetime.fromisoformat("2026-02-02T00:00:00+00:00"),
            )

            self.assertEqual(1, result["archived_count"])
            with database.connect() as connection:
                current = connection.execute(
                    "SELECT archive_status FROM conversation_current_state WHERE id=?",
                    ("ax-unseen",),
                ).fetchone()
            self.assertEqual("archived_only", current["archive_status"])

    def test_auto_archived_conversation_reactivates_when_seen_again(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            candidate = {
                "id": "ax-returning",
                "title": "Returning family",
                "subtitle": "old",
                "identity_hint": "returning family\\0one",
                "row_index": 4,
                "archive_filter": {"excluded": False},
            }
            database.record_scan([candidate], "scan-baseline")
            database.set_conversation_status("ax-returning", "complete")
            with database.connect() as connection:
                connection.execute(
                    "UPDATE conversation_observations SET observed_at=? WHERE scan_id=?",
                    ("2026-01-01T00:00:00+00:00", "scan-baseline"),
                )
                connection.execute(
                    "UPDATE conversation_archive_log SET last_archived_at=?, transitioned_at=? "
                    "WHERE registry_id=? AND archive_status='complete'",
                    ("2026-01-01T01:00:00+00:00", "2026-01-01T01:00:00+00:00", "ax-returning"),
                )
            for index in range(1, 5):
                database.record_sidebar_scan(
                    f"return-scan-{index}",
                    "quick",
                    "complete",
                    started_at=f"2026-01-02T0{index}:00:00+00:00",
                    finished_at=f"2026-01-02T0{index}:00:01+00:00",
                    observed_rows=50,
                    total_rows=200,
                    coverage_complete=False,
                )

            database.archive_unobserved_conversations(
                "return-current",
                now=datetime.fromisoformat("2026-02-02T00:00:00+00:00"),
            )
            database.record_scan([{**candidate, "subtitle": "new"}], "returning-now")

            with database.connect() as connection:
                current = connection.execute(
                    "SELECT archive_status FROM conversation_current_state WHERE id=?",
                    ("ax-returning",),
                ).fetchone()
            self.assertEqual("pending", current["archive_status"])

    def test_repair_time_context_visits_every_batch(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.merge_messages(
                [
                    message(
                        str(index),
                        f"message-{index}",
                        time_context="2026年6月18日 上午 1:00",
                    )
                    for index in range(6)
                ]
            )

            report = database.repair_time_context(batch_size=2)
            with database.connect() as conn:
                remaining = conn.execute(
                    "SELECT COUNT(*) FROM messages WHERE sent_at IS NULL"
                ).fetchone()[0]

            self.assertEqual(6, report["total_checked"])
            self.assertEqual(6, report["updated"])
            self.assertEqual(0, remaining)

    def test_new_schema_foreign_keys_point_to_registry(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()

            with database.connect() as conn:
                message_targets = {
                    row["table"] for row in conn.execute("PRAGMA foreign_key_list(messages)")
                }
                checkpoint_targets = {
                    row["table"] for row in conn.execute("PRAGMA foreign_key_list(checkpoints)")
                }
            self.assertEqual({"conversation_registry"}, message_targets)
            self.assertEqual({"conversation_registry"}, checkpoint_targets)

    def test_incremental_tail_merge_preserves_order_and_resolves_local_id_collision(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(database, "DATABASE_PATH", Path(directory) / "test.sqlite3"),
        ):
            database.initialize()
            database.merge_messages(
                [
                    message("id-0", "m0", source_row=0),
                    message("id-1", "m1", source_row=1),
                    message("id-2", "m2", source_row=2),
                    message("id-3", "m3", source_row=3),
                ]
            )
            # Tail snapshot overlaps m2, m3 and appends m4 with a colliding deterministic id
            result = database.merge_messages(
                [
                    message("tail-2", "m2", source_row=0),
                    message("tail-3", "m3", source_row=1),
                    message("id-0", "m4", source_row=2),
                ],
                incremental_tail=True,
            )
            with database.connect() as conn:
                rows = conn.execute(
                    "SELECT id, content, sequence_order FROM messages ORDER BY sequence_order"
                ).fetchall()

            self.assertEqual(1, result["inserted"])
            self.assertEqual(2, result["matched"])
            self.assertEqual(["m0", "m1", "m2", "m3", "m4"], [row["content"] for row in rows])
            self.assertEqual([0.0, 1.0, 2.0, 3.0, 4.0], [row["sequence_order"] for row in rows])
            self.assertNotEqual("id-0", rows[-1]["id"])


if __name__ == "__main__":
    unittest.main()
