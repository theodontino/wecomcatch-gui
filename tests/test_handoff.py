import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch.handoff import (
    HandoffError,
    publish_segment,
    replay_publish_delivered,
    validate_handoff_package,
)


def archived_package(message_id="message-1"):
    return {
        "conversation": {"id": "conversation-1", "title": "合成会话"},
        "timeRange": {
            "start": "2026-07-26T10:00:00+08:00",
            "end": "2026-07-26T10:01:00+08:00",
            "timezone": "Asia/Shanghai",
        },
        "completeness": {"archiveStatus": "complete", "sourceMessageCount": 1},
        "messages": [{
            "id": message_id,
            "sender": "合成发送者",
            "direction": "inbound",
            "sentAt": "2026-07-26T10:00:00+08:00",
            "timeContext": None,
            "type": "text",
            "content": "固定合成消息",
            "confidence": 1,
        }],
        "fingerprint": f"sha256:{'a' * 64}",
    }


def segment():
    return {
        "id": "segment-1",
        "status": "ready_delivery",
        "messageIds": ["message-1"],
        "conversationId": "conversation-1",
        "sourceId": "source-1",
        "sourceWatermark": 10,
        "decision": "student_related",
        "reasonCodes": ["feedback_value"],
        "classifier": "semantic-triage-v3",
    }


class HandoffTests(unittest.TestCase):
    def test_rejects_duplicate_message_ids(self):
        package = {
            "contractVersion": "wcc.student-track-file.v1",
            "packageId": "segment-1",
            "source": {"id": "source-1"},
            "conversation": {"id": "conversation-1"},
            "messages": [{"id": "message-1", "content": "a"}, {"id": "message-1", "content": "b"}],
        }
        with self.assertRaises(HandoffError):
            validate_handoff_package(package)

    @patch("wecomcatch.handoff.record_delivery")
    @patch("wecomcatch.handoff.load_archived_message_package")
    @patch("wecomcatch.handoff.get_triage_segment")
    def test_publishes_atomically_and_reuses_identical_evidence(
        self, get_segment, load_package, record_delivery
    ):
        get_segment.return_value = segment()
        load_package.return_value = archived_package()
        with tempfile.TemporaryDirectory(prefix="wcc-handoff-test-") as directory:
            root = Path(directory)
            first = publish_segment("segment-1", root)
            package_path = root / "v1/packages/source-1/segment-1.json"
            marker_path = package_path.with_suffix(".sha256")
            self.assertEqual("published", first["status"])
            self.assertTrue(package_path.is_file())
            self.assertTrue(marker_path.is_file())
            expected = hashlib.sha256(package_path.read_bytes()).hexdigest()
            self.assertEqual(expected, marker_path.read_text().strip())

            second = publish_segment("segment-1", root)
            self.assertEqual("duplicate", second["status"])
            self.assertEqual(expected, second["packageSha256"])
            self.assertEqual(2, record_delivery.call_count)

    @patch("wecomcatch.handoff.record_delivery")
    @patch("wecomcatch.handoff.load_archived_message_package")
    @patch("wecomcatch.handoff.get_triage_segment")
    def test_does_not_overwrite_conflicting_package(
        self, get_segment, load_package, _record_delivery
    ):
        get_segment.return_value = segment()
        load_package.return_value = archived_package()
        with tempfile.TemporaryDirectory(prefix="wcc-handoff-test-") as directory:
            root = Path(directory)
            publish_segment("segment-1", root)
            original = root / "v1/packages/source-1/segment-1.json"
            payload = json.loads(original.read_text())
            payload["messages"][0]["content"] = "篡改后的不同证据"
            original.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(HandoffError) as raised:
                publish_segment("segment-1", root)
            self.assertEqual("package_conflict", raised.exception.code)

    @patch("wecomcatch.handoff.load_archived_message_package")
    @patch("wecomcatch.handoff.list_triage_segments")
    def test_replay_publishes_delivered_segments_and_keeps_idempotent(
        self, list_segments, load_package
    ):
        delivered_segment = dict(segment(), status="delivered")
        list_segments.return_value = [delivered_segment]
        load_package.return_value = archived_package()
        with tempfile.TemporaryDirectory(prefix="wcc-handoff-replay-") as directory:
            root = Path(directory)
            first = replay_publish_delivered(root=root)
            package_path = root / "v1/packages/source-1/segment-1.json"
            marker_path = package_path.with_suffix(".sha256")
            self.assertEqual(1, first["published"])
            self.assertEqual(0, first["duplicates"])
            self.assertEqual(0, len(first["failed"]))
            self.assertTrue(package_path.is_file())
            self.assertTrue(marker_path.is_file())
            expected = hashlib.sha256(package_path.read_bytes()).hexdigest()
            self.assertEqual(expected, marker_path.read_text().strip())

            second = replay_publish_delivered(root=root)
            self.assertEqual(0, second["published"])
            self.assertEqual(1, second["duplicates"])
            self.assertEqual(0, len(second["failed"]))


if __name__ == "__main__":
    unittest.main()
