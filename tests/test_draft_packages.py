import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import draft_packages, gui_database


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def build_package(text: str = "教师最终确认文本。") -> dict:
    item = {
        "itemId": "test-item-1",
        "studentRef": {
            "id": "test-student-1",
            "businessId": "TEST-001",
            "displayName": "张三",
        },
        "text": text,
        "textSha256": _sha256(text),
        "approvedAt": "2099-01-02T03:00:00.000Z",
    }
    manifest = [
        {
            "itemId": item["itemId"],
            "studentId": item["studentRef"]["id"],
            "textSha256": item["textSha256"],
        }
    ]
    manifest_sha256 = _sha256(_canonical(manifest))
    seed = {
        "contractVersion": draft_packages.CONTRACT_VERSION,
        "planId": "test-plan-1",
        "planRevision": 1,
        "manifestSha256": manifest_sha256,
    }
    return {
        "contractVersion": draft_packages.CONTRACT_VERSION,
        "packageId": f"st-draft-{_sha256(_canonical(seed))}",
        "createdAt": "2099-01-02T03:04:05.000Z",
        "manifestSha256": manifest_sha256,
        "plan": {"id": "test-plan-1", "revision": 1, "type": "event_micro"},
        "items": [item],
    }


class DraftPackageTest(unittest.TestCase):
    def test_validates_hashes_and_previews_a_unique_mapping_without_returning_text(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            gui_database.initialize_gui_database()
            with gui_database.connect_gui() as connection:
                connection.execute(
                    """INSERT INTO source_identity_mappings
                       (source_id, conversation_id, identity_kind, identity_key,
                        conversation_title, student_id, student_business_id, student_name,
                        snapshot_version, confirmed_at, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'valid')""",
                    (
                        "test-source",
                        "test-conversation-1",
                        "conversation",
                        "test-conversation-1",
                        "测试会话",
                        "test-student-1",
                        "TEST-001",
                        "张三",
                        "test-snapshot",
                        "2099-01-02T03:00:00Z",
                    ),
                )

            preview = draft_packages.preview_draft_package(
                build_package(),
                source_id="test-source",
                excluded_conversation_ids=set(),
            )

        self.assertFalse(preview["messageSent"])
        self.assertEqual(
            {"ready": 1, "mapping_missing": 0, "mapping_ambiguous": 0}, preview["counts"]
        )
        self.assertEqual("test-conversation-1", preview["items"][0]["conversationId"])
        self.assertEqual(
            [
                {
                    "conversationId": "test-conversation-1",
                    "conversationTitle": "测试会话",
                }
            ],
            preview["items"][0]["conversationCandidates"],
        )
        self.assertNotIn("text", preview["items"][0])

    def test_rejects_tampered_text_and_ambiguous_student_mapping(self):
        package = build_package()
        package["items"][0]["text"] = "被修改的文本"
        with self.assertRaisesRegex(draft_packages.DraftPackageError, "正文哈希"):
            draft_packages.validate_draft_package(package)

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            gui_database.initialize_gui_database()
            with gui_database.connect_gui() as connection:
                for conversation_id in ("test-conversation-1", "test-conversation-2"):
                    connection.execute(
                        """INSERT INTO source_identity_mappings
                           (source_id, conversation_id, identity_kind, identity_key,
                            conversation_title, student_id, student_business_id, student_name,
                            snapshot_version, confirmed_at, status)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'valid')""",
                        (
                            "test-source",
                            conversation_id,
                            "conversation",
                            conversation_id,
                            "测试会话",
                            "test-student-1",
                            "TEST-001",
                            "张三",
                            "test-snapshot",
                            "2099-01-02T03:00:00Z",
                        ),
                    )
            preview = draft_packages.preview_draft_package(
                build_package(),
                source_id="test-source",
                excluded_conversation_ids=set(),
            )
            self.assertEqual("mapping_ambiguous", preview["items"][0]["status"])
            with self.assertRaisesRegex(draft_packages.DraftPackageError, "多个企微会话"):
                draft_packages.assert_draft_student_mapping(
                    "test-student-1",
                    "test-conversation-1",
                    source_id="test-source",
                )
            draft_packages.assert_draft_student_mapping(
                "test-student-1",
                "test-conversation-1",
                source_id="test-source",
                allow_explicit_ambiguous=True,
            )

    def test_preview_and_fill_ignore_an_excluded_old_mapping(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            gui_database.initialize_gui_database()
            with gui_database.connect_gui() as connection:
                for conversation_id in ("test-current", "test-excluded"):
                    connection.execute(
                        """INSERT INTO source_identity_mappings
                           (source_id, conversation_id, identity_kind, identity_key,
                            conversation_title, student_id, student_business_id, student_name,
                            snapshot_version, confirmed_at, status)
                           VALUES ('test-source', ?, 'conversation', ?, '虚构家长',
                                   'test-student-1', 'TEST-001', '虚构学生',
                                   'test-snapshot', '2099-01-02T03:00:00Z', 'valid')""",
                        (conversation_id, conversation_id),
                    )
            excluded = {"test-excluded"}
            preview = draft_packages.preview_draft_package(
                build_package(), source_id="test-source", excluded_conversation_ids=excluded
            )
            self.assertEqual("ready", preview["items"][0]["status"])
            self.assertEqual("test-current", preview["items"][0]["conversationId"])
            draft_packages.assert_draft_student_mapping(
                "test-student-1",
                "test-current",
                source_id="test-source",
                excluded_conversation_ids=excluded,
            )

    def test_preview_and_mapping_guard_ignore_foreign_source(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            gui_database.initialize_gui_database()
            with gui_database.connect_gui() as connection:
                connection.execute(
                    """INSERT INTO source_identity_mappings
                       (source_id, conversation_id, identity_kind, identity_key,
                        conversation_title, student_id, student_business_id, student_name,
                        snapshot_version, confirmed_at, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'valid')""",
                    (
                        "foreign-source",
                        "foreign-conversation",
                        "conversation",
                        "foreign-conversation",
                        "虚构外部来源会话",
                        "test-student-1",
                        "TEST-001",
                        "张三",
                        "test-snapshot",
                        "2099-01-02T03:00:00Z",
                    ),
                )

            preview = draft_packages.preview_draft_package(
                build_package(),
                source_id="current-source",
                excluded_conversation_ids=set(),
            )
            with self.assertRaises(draft_packages.DraftPackageError) as raised:
                draft_packages.assert_draft_student_mapping(
                    "test-student-1",
                    "foreign-conversation",
                    source_id="current-source",
                )

        self.assertEqual("mapping_missing", preview["items"][0]["status"])
        self.assertEqual([], preview["items"][0]["conversationCandidates"])
        self.assertEqual("student_mapping_missing", raised.exception.code)

    def test_preview_hides_mapping_for_filtered_conversation(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            gui_database.initialize_gui_database()
            with gui_database.connect_gui() as connection:
                connection.execute(
                    """INSERT INTO source_identity_mappings
                       (source_id, conversation_id, identity_kind, identity_key,
                        conversation_title, student_id, student_business_id, student_name,
                        snapshot_version, confirmed_at, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'valid')""",
                    (
                        "current-source",
                        "filtered-conversation",
                        "conversation",
                        "filtered-conversation",
                        "虚构已排除会话",
                        "test-student-1",
                        "TEST-001",
                        "张三",
                        "test-snapshot",
                        "2099-01-02T03:00:00Z",
                    ),
                )

            preview = draft_packages.preview_draft_package(
                build_package(),
                source_id="current-source",
                excluded_conversation_ids={"filtered-conversation"},
            )

        self.assertEqual("mapping_missing", preview["items"][0]["status"])
        self.assertIsNone(preview["items"][0]["conversationId"])
        self.assertEqual([], preview["items"][0]["conversationCandidates"])
        self.assertNotIn("虚构已排除会话", json.dumps(preview, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
