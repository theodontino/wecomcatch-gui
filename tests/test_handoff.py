import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch.handoff import (
    HandoffError,
    _valid_receipt,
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
        "messages": [
            {
                "id": message_id,
                "sender": "合成发送者",
                "direction": "inbound",
                "sentAt": "2026-07-26T10:00:00+08:00",
                "timeContext": None,
                "type": "text",
                "content": "固定合成消息",
                "confidence": 1,
            }
        ],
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
    def test_receipt_requires_the_current_package_identity_and_safe_outcome(self):
        digest = "a" * 64
        receipt = {
            "contractVersion": "student-track.wecom-receipt.v1",
            "receiptId": "receipt-1",
            "packageId": "segment-1",
            "packageSha256": digest,
            "processedAt": "2026-07-28T10:00:00+08:00",
            "consumerVersion": "0.23.0",
            "status": "accepted",
            "outcome": "pending_review",
        }
        self.assertTrue(_valid_receipt(receipt, "segment-1", digest))
        self.assertFalse(_valid_receipt(receipt, "segment-2", digest))
        self.assertFalse(
            _valid_receipt({**receipt, "packageSha256": "b" * 64}, "segment-1", digest)
        )
        invalid_success = dict(receipt)
        invalid_success.pop("outcome")
        self.assertFalse(_valid_receipt(invalid_success, "segment-1", digest))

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
    def test_missing_archived_evidence_becomes_an_item_failure(
        self, get_segment, load_package, record_delivery
    ):
        get_segment.return_value = segment()
        load_package.side_effect = ValueError("one or more source messages are no longer available")

        with self.assertRaises(HandoffError) as raised:
            publish_segment("segment-1")

        self.assertEqual("invalid_package", raised.exception.code)
        record_delivery.assert_called_once_with(
            "segment-1",
            "segment-1",
            "delivery_failed",
            "source_messages_unavailable",
            "one or more source messages are no longer available",
        )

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
        self, get_segment, load_package, record_delivery
    ):
        get_segment.return_value = segment()
        load_package.side_effect = [archived_package(), archived_package("message-2")]
        with tempfile.TemporaryDirectory(prefix="wcc-handoff-test-") as directory:
            root = Path(directory)
            publish_segment("segment-1", root)
            with self.assertRaises(HandoffError) as raised:
                publish_segment("segment-1", root)
            self.assertEqual("package_conflict", raised.exception.code)
            record_delivery.assert_any_call(
                "segment-1",
                "segment-1",
                "delivery_failed",
                "package_conflict",
                "package ID already has different evidence",
            )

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

    @patch("wecomcatch.handoff.load_archived_message_package")
    @patch("wecomcatch.handoff.list_triage_segments")
    def test_replay_restores_missing_marker_from_existing_package_bytes(
        self, list_segments, load_package
    ):
        list_segments.return_value = [dict(segment(), status="delivered")]
        load_package.return_value = archived_package()
        with tempfile.TemporaryDirectory(prefix="wcc-handoff-replay-marker-") as directory:
            root = Path(directory)
            first = replay_publish_delivered(root=root)
            self.assertEqual(1, first["published"])
            package_path = root / "v1" / "packages" / "source-1" / "segment-1.json"
            marker_path = package_path.with_suffix(".sha256")
            marker_path.unlink()

            replay_publish_delivered(root=root)

            self.assertEqual(
                hashlib.sha256(package_path.read_bytes()).hexdigest(),
                marker_path.read_text(encoding="ascii").strip(),
            )


if __name__ == "__main__":
    unittest.main()
