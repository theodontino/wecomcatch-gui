import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import database, message_packages


class MessagePackagesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.archive_path = Path(self.temp.name) / "archive.sqlite3"
        self.database_patch = patch.object(database, "DATABASE_PATH", self.archive_path)
        self.package_patch = patch.object(message_packages, "DATABASE_PATH", self.archive_path)
        self.database_patch.start()
        self.package_patch.start()
        database.initialize()
        database.record_scan([{
            "id": "conversation-1",
            "title": "Example conversation",
            "subtitle": "preview",
            "identity_hint": "example",
            "row_index": 1,
            "archive_filter": {"excluded": False},
        }], "scan-1")

    def tearDown(self):
        self.package_patch.stop()
        self.database_patch.stop()
        self.temp.cleanup()

    def _message(self, identifier, content, sent_at, direction="incoming", kind="text"):
        return {
            "id": identifier,
            "conversation_id": "conversation-1",
            "sent_at": sent_at,
            "time_context": sent_at[:16],
            "sender": "sender",
            "direction": direction,
            "message_type": kind,
            "content": content,
            "source_snapshot": "snapshot.json",
            "source_row": 1,
            "confidence": 0.9,
            "extracted_at": "2026-07-22T00:00:00+00:00",
        }

    def test_contract_filters_noise_and_keeps_traceable_raw_messages(self):
        database.merge_messages([
            self._message("system", "以下为新消息", "2026-07-22T09:00:00+08:00"),
            self._message("attachment", "[图片]", "2026-07-22T09:01:00+08:00", kind="attachment"),
            self._message("ad", "扫码领取限时优惠", "2026-07-22T09:02:00+08:00"),
            self._message("incoming", "请确认明天的安排，可以吗？", "2026-07-22T09:03:00+08:00"),
            self._message("outgoing", "可以，明天见。", "2026-07-22T09:04:00+08:00", "outgoing"),
        ])

        result = message_packages.list_candidate_message_packages()

        self.assertEqual("wcc.candidate-message-package.v1", result["contractVersion"])
        self.assertEqual(1, len(result["packages"]))
        package = result["packages"][0]
        self.assertEqual(["incoming", "outgoing"], [item["id"] for item in package["messages"]])
        self.assertTrue(package["classification"]["worthProcessing"])
        self.assertEqual("sender", package["messages"][0]["sender"])
        self.assertNotIn("studentId", package)
        self.assertNotIn("summary", package)
        self.assertTrue(package["fingerprint"].startswith("sha256:"))

    def test_segments_on_shanghai_day_boundary_and_advances_watermark(self):
        database.merge_messages([
            self._message("first", "请确认第一件事情？", "2026-07-22T23:58:00+08:00"),
            self._message("second", "请确认第二件事情？", "2026-07-23T00:02:00+08:00"),
        ])

        first = message_packages.list_candidate_message_packages(limit=1)
        self.assertEqual(1, len(first["packages"]))
        self.assertTrue(first["hasMore"])

        second = message_packages.list_candidate_message_packages(
            after_watermark=first["nextWatermark"], limit=1
        )
        self.assertEqual(1, len(second["packages"]))
        self.assertNotEqual(first["packages"][0]["id"], second["packages"][0]["id"])

        exhausted = message_packages.list_candidate_message_packages(
            after_watermark=second["nextWatermark"], limit=1
        )
        self.assertEqual([], exhausted["packages"])

    def test_low_value_segments_are_optional(self):
        database.merge_messages([
            self._message("short", "好的", "2026-07-22T09:00:00+08:00", "outgoing"),
        ])

        candidates = message_packages.list_candidate_message_packages()
        all_packages = message_packages.list_candidate_message_packages(include_low_value=True)

        self.assertEqual([], candidates["packages"])
        self.assertEqual(1, len(all_packages["packages"]))
        self.assertFalse(all_packages["packages"][0]["classification"]["worthProcessing"])


if __name__ == "__main__":
    unittest.main()
