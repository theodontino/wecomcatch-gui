import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import database


def message(identifier, content, direction="unknown", confidence=0.65, source_row=0):
    return {
        "id": identifier,
        "conversation_id": "conversation",
        "sent_at": None,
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
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
        ):
            database.initialize()
            first = [message("a", "one"), message("b", "two"), message("c", "three")]
            second = [message("x", "two", "incoming", 0.85), message("y", "three")]
            database.merge_messages(first)
            result = database.merge_messages(second)
            with database.connect() as connection:
                rows = connection.execute("SELECT * FROM messages ORDER BY sequence_order").fetchall()

            self.assertEqual(3, len(rows))
            self.assertEqual(0, result["inserted"])
            self.assertEqual(2, result["matched"])
            self.assertEqual("incoming", rows[1]["direction"])

    def test_updates_multiple_messages_from_the_same_source_row(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
        ):
            database.initialize()
            database.merge_messages([
                message("a", "quoted text", source_row=5),
                message("b", "reply text", source_row=5),
            ])

            result = database.merge_messages([
                message("x", "quoted text", "incoming", 0.9, source_row=5),
                message("y", "reply text", "incoming", 0.9, source_row=5),
            ], canonical_order=False)

            with database.connect() as connection:
                rows = connection.execute(
                    "SELECT direction FROM messages ORDER BY sequence_order"
                ).fetchall()
            self.assertEqual(2, result["matched"])
            self.assertEqual(["incoming", "incoming"], [row["direction"] for row in rows])

    def test_rediscovered_conversation_with_messages_is_not_requeued(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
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
            with database.connect() as connection:
                connection.execute("DELETE FROM conversations WHERE id=?", ("conversation",))
            database.replace_discovered_conversations([candidate])

            with database.connect() as connection:
                status = connection.execute(
                    "SELECT archive_status FROM conversation_current_state WHERE id=?",
                    ("conversation",),
                ).fetchone()["archive_status"]
            self.assertEqual("complete", status)

    def test_partial_scan_does_not_prune_pending_conversations(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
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

    def test_legacy_conversations_table_is_not_written_by_discovery(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
        ):
            database.initialize()
            database.replace_discovered_conversations([{
                "id": "ax-legacy",
                "title": "Legacy Backup",
                "subtitle": "preview",
                "identity_hint": "legacy\\0one",
                "source_role": "AXRow",
                "row_index": 1,
            }])

            with database.connect() as connection:
                old_count = connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
                new_count = connection.execute(
                    "SELECT COUNT(*) FROM conversation_registry WHERE registry_id='ax-legacy'"
                ).fetchone()[0]
            self.assertEqual(0, old_count)
            self.assertEqual(1, new_count)

    def test_direction_coverage_counts_text_only_as_actionable_unknown(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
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
    def test_record_scan_creates_registry_and_observation(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
        ):
            database.initialize()
            candidates = [
                {"id": "ax-test01", "title": "Test Chat", "subtitle": "hello",
                 "identity_hint": "test chat\\0one", "row_index": 5,
                 "visible_time": "今天", "unread_count_hint": 2,
                 "archive_filter": {"excluded": False}},
            ]
            result = database.record_scan(candidates, "scan-test")
            self.assertEqual(1, result["observed"])
            self.assertEqual(1, result["new_registrations"])

            with database.connect() as conn:
                reg = conn.execute("SELECT * FROM conversation_registry WHERE registry_id='ax-test01'").fetchone()
                self.assertIsNotNone(reg)
                self.assertEqual(0, reg["is_filtered"])

                obs = conn.execute(
                    "SELECT * FROM conversation_observations WHERE scan_id='scan-test'"
                ).fetchone()
                self.assertEqual("Test Chat", obs["observed_title"])
                self.assertEqual("hello", obs["observed_subtitle"])
                self.assertEqual(5, obs["observed_row_index"])
                self.assertEqual(2, obs["observed_unread_count_hint"])

                log = conn.execute(
                    "SELECT archive_status FROM conversation_archive_log WHERE registry_id='ax-test01' ORDER BY id DESC LIMIT 1"
                ).fetchone()
                self.assertEqual("pending", log["archive_status"])

    def test_record_scan_second_run_only_appends_observation(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
        ):
            database.initialize()
            candidate = {"id": "ax-test02", "title": "Chat", "identity_hint": "chat\\0one",
                         "row_index": 1, "archive_filter": {"excluded": False}}
            database.record_scan([candidate], "scan-1")
            database.record_scan([{**candidate, "title": "Chat Renamed", "subtitle": "new preview"}], "scan-2")

            with database.connect() as conn:
                reg_count = conn.execute("SELECT COUNT(*) FROM conversation_registry").fetchone()[0]
                self.assertEqual(1, reg_count)
                obs_count = conn.execute("SELECT COUNT(*) FROM conversation_observations WHERE registry_id='ax-test02'").fetchone()[0]
                self.assertEqual(2, obs_count)

    def test_set_conversation_status_writes_last_archived_at(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
        ):
            database.initialize()
            candidate = {"id": "ax-test03", "title": "Chat", "identity_hint": "chat\\0one",
                         "row_index": 1, "archive_filter": {"excluded": False}}
            database.record_scan([candidate], "scan-1")
            database.set_conversation_status("ax-test03", "complete")

            with database.connect() as conn:
                log = conn.execute(
                    "SELECT archive_status, last_archived_at FROM conversation_archive_log WHERE registry_id='ax-test03' ORDER BY id DESC LIMIT 1"
                ).fetchone()
                self.assertEqual("complete", log["archive_status"])
                self.assertIsNotNone(log["last_archived_at"])

                # Verify last_archived_at is populated
                self.assertTrue(log["last_archived_at"])

    def test_pending_excludes_complete_conversations(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
        ):
            database.initialize()
            database.record_scan([
                {"id": "ax-p1", "title": "Pending", "identity_hint": "p\\0one",
                 "row_index": 1, "archive_filter": {"excluded": False}},
                {"id": "ax-p2", "title": "Completed", "identity_hint": "p\\0two",
                 "row_index": 2, "archive_filter": {"excluded": False}},
            ], "scan-1")
            database.set_conversation_status("ax-p2", "complete")

            pending = database.pending_conversations(10)
            pending_ids = {p["id"] for p in pending}
            self.assertIn("ax-p1", pending_ids)
            self.assertNotIn("ax-p2", pending_ids)

    def test_is_filtered_can_be_unset(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
        ):
            database.initialize()
            database.record_scan([
                {"id": "ax-f1", "title": "Excluded", "identity_hint": "f\\0one",
                 "row_index": 1, "archive_filter": {"excluded": True}},
            ], "scan-1")

            with database.connect() as conn:
                reg = conn.execute("SELECT is_filtered FROM conversation_registry WHERE registry_id='ax-f1'").fetchone()
                self.assertEqual(1, reg["is_filtered"])

            # Re-scan with filter removed
            database.record_scan([
                {"id": "ax-f1", "title": "Excluded", "identity_hint": "f\\0one",
                 "row_index": 1, "archive_filter": {"excluded": False}},
            ], "scan-2")

            with database.connect() as conn:
                reg = conn.execute("SELECT is_filtered FROM conversation_registry WHERE registry_id='ax-f1'").fetchone()
                self.assertEqual(0, reg["is_filtered"])

    def test_scan_coverage_reports_missing_from_registry(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
        ):
            database.initialize()
            database.record_scan([
                {"id": "ax-c1", "title": "Visible", "identity_hint": "c\\0one",
                 "row_index": 1, "archive_filter": {"excluded": False}},
            ], "scan-1")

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
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
        ):
            database.initialize()
            database.record_scan([
                {"id": "ax-row", "title": "Row Chat", "identity_hint": "row\\0one",
                 "row_index": 1, "archive_filter": {"excluded": False}},
            ], "scan-1")

            database.update_conversation_row_index("ax-row", 9)

            pending = database.pending_conversations(10)
            with database.connect() as conn:
                latest = conn.execute(
                    """SELECT observed_row_index FROM conversation_observations
                       WHERE registry_id='ax-row' ORDER BY id DESC LIMIT 1"""
                ).fetchone()
            self.assertEqual(9, pending[0]["row_index"])
            self.assertEqual(9, latest["observed_row_index"])

    def test_status_changes_do_not_write_legacy_conversations(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
        ):
            database.initialize()
            with database.connect() as conn:
                conn.execute(
                    """INSERT INTO conversations
                       (id, title, identity_hint, first_seen_at, last_seen_at, archive_status)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        "ax-backup", "Backup", "backup\\0one",
                        "2026-01-01T00:00:00+00:00",
                        "2026-01-01T00:00:00+00:00",
                        "pending",
                    ),
                )
            database.record_scan([
                {"id": "ax-backup", "title": "Backup", "identity_hint": "backup\\0one",
                 "row_index": 1, "archive_filter": {"excluded": False}},
            ], "scan-1")

            database.set_conversation_status("ax-backup", "complete")
            database.update_conversation_row_index("ax-backup", 7)

            with database.connect() as conn:
                legacy = conn.execute(
                    "SELECT archive_status, metadata_json FROM conversations WHERE id='ax-backup'"
                ).fetchone()
                current = conn.execute(
                    "SELECT archive_status, row_index FROM conversation_current_state WHERE id='ax-backup'"
                ).fetchone()
            self.assertEqual("pending", legacy["archive_status"])
            self.assertEqual("{}", legacy["metadata_json"])
            self.assertEqual("complete", current["archive_status"])
            self.assertEqual(7, current["row_index"])

    def test_new_schema_foreign_keys_point_to_registry(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            database, "DATABASE_PATH", Path(directory) / "test.sqlite3"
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


if __name__ == "__main__":
    unittest.main()
