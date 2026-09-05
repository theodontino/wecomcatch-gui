import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch.handoff import (
    HandoffError,
    _valid_receipt,
    detect_revision_candidates,
    handoff_evidence_fingerprint,
    handoff_overview,
    publish_ready,
    publish_revision,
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
    @patch("wecomcatch.handoff.load_archived_message_package")
    @patch("wecomcatch.handoff.get_triage_segment")
    def test_publish_rechecks_deferred_state_before_building_package(
        self, get_segment, load_package
    ):
        get_segment.return_value = {
            **segment(),
            "deferredAt": "2026-09-04T00:00:00+00:00",
            "trashedAt": None,
        }

        with self.assertRaises(HandoffError) as raised:
            publish_segment("segment-1")

        self.assertEqual("segment_paused", raised.exception.code)
        load_package.assert_not_called()

    def test_revision_fingerprint_ignores_identity_and_producer_metadata(self):
        first = {
            **{
                "contractVersion": "wcc.student-track-file.v1",
                "packageId": "segment-1",
                "producedAt": "2026-07-26T10:00:00Z",
                "producer": {"name": "wecomcatch", "version": "0.4.0"},
                "source": {"id": "source-1"},
                "classification": {"decision": "student_related"},
            },
            **archived_package(),
        }
        second = {
            **first,
            "packageId": "segment-1.r2",
            "producedAt": "2026-07-27T10:00:00Z",
            "producer": {"name": "wecomcatch", "version": "0.5.0"},
        }
        self.assertEqual(
            handoff_evidence_fingerprint(first),
            handoff_evidence_fingerprint(second),
        )
        second["messages"] = [{**second["messages"][0], "content": "修订后的固定证据"}]
        self.assertNotEqual(
            handoff_evidence_fingerprint(first),
            handoff_evidence_fingerprint(second),
        )

    @patch("wecomcatch.handoff.upsert_handoff_revision_candidate")
    @patch("wecomcatch.handoff.build_handoff_package")
    @patch("wecomcatch.handoff.list_triage_segment_references")
    @patch("wecomcatch.handoff.list_handoff_lineage")
    def test_revision_detection_never_reuses_published_lineage_as_next_candidate(
        self,
        list_lineage,
        list_references,
        build_package,
        upsert_candidate,
    ):
        list_lineage.return_value = [
            {
                "packageId": "segment-1",
                "rootPackageId": "segment-1",
                "parentPackageId": None,
                "revisionNumber": 1,
                "segmentId": "segment-1",
                "evidenceFingerprint": "root-fingerprint",
            },
            {
                "packageId": "segment-1.r2",
                "rootPackageId": "segment-1",
                "parentPackageId": "segment-1",
                "revisionNumber": 2,
                "segmentId": "segment-2",
                "evidenceFingerprint": "revision-fingerprint",
            },
        ]
        list_references.return_value = [
            {
                "id": "segment-1",
                "sourceId": "source-1",
                "conversationId": "conversation-1",
                "status": "handoff_published",
                "updatedAt": "2026-07-26T10:00:00Z",
            },
            {
                "id": "segment-2",
                "sourceId": "source-1",
                "conversationId": "conversation-1",
                "status": "handoff_published",
                "updatedAt": "2026-07-26T10:01:00Z",
            },
        ]

        self.assertEqual([], detect_revision_candidates())
        list_references.assert_called_once()
        build_package.assert_not_called()
        upsert_candidate.assert_not_called()

    @patch("wecomcatch.handoff.build_handoff_package")
    @patch("wecomcatch.handoff.list_triage_segment_references")
    @patch("wecomcatch.handoff.list_handoff_lineage")
    def test_revision_detection_excludes_deferred_segment(
        self,
        list_lineage,
        list_references,
        build_package,
    ):
        list_lineage.return_value = [
            {
                "packageId": "segment-1",
                "rootPackageId": "segment-1",
                "revisionNumber": 1,
                "segmentId": "segment-1",
                "evidenceFingerprint": "old-fingerprint",
            }
        ]
        list_references.return_value = [
            {
                "id": "segment-1",
                "status": "ready_delivery",
                "deferredAt": "2026-09-04T00:00:00+00:00",
                "trashedAt": None,
            }
        ]

        self.assertEqual([], detect_revision_candidates())
        build_package.assert_not_called()

    @patch("wecomcatch.handoff.upsert_handoff_revision_candidate")
    @patch("wecomcatch.handoff.build_handoff_package")
    @patch("wecomcatch.handoff.list_triage_segment_references")
    @patch("wecomcatch.handoff.list_handoff_lineage")
    def test_revision_detection_uses_one_lightweight_index_for_matching_segment(
        self,
        list_lineage,
        list_references,
        build_package,
        upsert_candidate,
    ):
        list_lineage.return_value = [
            {
                "packageId": "segment-1",
                "rootPackageId": "segment-1",
                "parentPackageId": None,
                "revisionNumber": 1,
                "segmentId": "segment-1",
                "evidenceFingerprint": "old-fingerprint",
            }
        ]
        list_references.return_value = [
            {
                "id": "segment-1",
                "sourceId": "source-1",
                "conversationId": "conversation-1",
                "conversationTitle": "合成会话",
                "status": "ready_delivery",
                "updatedAt": "2026-07-26T10:00:00Z",
            },
        ]
        current = {
            "contractVersion": "wcc.student-track-file.v1",
            "packageId": "segment-1",
            "producedAt": "2026-07-26T10:00:00Z",
            "producer": {"name": "wecomcatch", "version": "0.5.0"},
            "source": {"id": "source-1", "watermark": 11},
            "classification": {"worthProcessing": True, "decision": "student_related"},
            **archived_package("message-2"),
        }
        build_package.return_value = current
        upsert_candidate.return_value = {"packageId": "segment-1.r2", "segmentId": "segment-1"}
        with tempfile.TemporaryDirectory(prefix="wcc-revision-index-") as directory:
            package_dir = Path(directory) / "v1/packages/source-1"
            package_dir.mkdir(parents=True)
            previous = {
                **current,
                "packageId": "segment-1",
                "messages": archived_package("message-1")["messages"],
            }
            (package_dir / "segment-1.json").write_text(
                json.dumps(previous, ensure_ascii=False), encoding="utf-8"
            )

            result = detect_revision_candidates(Path(directory))

        self.assertEqual("segment-1.r2", result[0]["packageId"])
        self.assertEqual("conversation-1", result[0]["conversationId"])
        self.assertEqual("合成会话", result[0]["conversationTitle"])
        list_references.assert_called_once()
        build_package.assert_called_once_with("segment-1")
        upsert_candidate.assert_called_once()

    @patch("wecomcatch.handoff.upsert_handoff_revision_candidate")
    @patch("wecomcatch.handoff.build_handoff_package")
    @patch("wecomcatch.handoff.list_triage_segment_references")
    @patch("wecomcatch.handoff.list_handoff_lineage")
    def test_new_segment_in_same_conversation_is_not_a_revision(
        self,
        list_lineage,
        list_references,
        build_package,
        upsert_candidate,
    ):
        list_lineage.return_value = [
            {
                "packageId": "segment-1",
                "rootPackageId": "segment-1",
                "parentPackageId": None,
                "revisionNumber": 1,
                "segmentId": "segment-1",
                "evidenceFingerprint": "old-fingerprint",
            }
        ]
        list_references.return_value = [
            {
                "id": "segment-1",
                "sourceId": "source-1",
                "conversationId": "conversation-1",
                "status": "handoff_published",
                "updatedAt": "2026-07-26T10:00:00Z",
            },
            {
                "id": "segment-2",
                "sourceId": "source-1",
                "conversationId": "conversation-1",
                "status": "ready_delivery",
                "updatedAt": "2026-07-27T10:00:00Z",
            },
        ]

        self.assertEqual([], detect_revision_candidates())
        build_package.assert_not_called()
        upsert_candidate.assert_not_called()

    @patch("wecomcatch.handoff.handoff_overview")
    @patch("wecomcatch.handoff.publish_segment")
    @patch("wecomcatch.handoff.list_triage_segment_references")
    @patch("wecomcatch.handoff.detect_revision_candidates")
    def test_publish_ready_reports_blocked_revisions_without_overview_scan(
        self,
        detect_candidates,
        list_references,
        publish_segment_mock,
        overview,
    ):
        detect_candidates.return_value = [{"segmentId": "blocked"}]
        list_references.side_effect = [
            [{"id": "blocked"}, {"id": "normal"}],
            [{"id": "blocked"}],
        ]
        publish_segment_mock.return_value = {"status": "published", "packageId": "normal"}

        result = publish_ready(25)

        self.assertEqual(1, result["published"])
        self.assertEqual(1, result["attempted"])
        self.assertEqual(1, result["blockedRevisions"])
        self.assertEqual(1, result["remainingReady"])
        publish_segment_mock.assert_called_once_with("normal", None)
        overview.assert_not_called()

    @patch("wecomcatch.handoff.publish_segment")
    @patch("wecomcatch.handoff.list_triage_segment_references")
    @patch("wecomcatch.handoff.detect_revision_candidates", return_value=[])
    def test_publish_ready_excludes_paused_items_from_selection_and_remaining(
        self,
        _detect_candidates,
        list_references,
        publish_segment_mock,
    ):
        active = {"id": "active", "deferredAt": None, "trashedAt": None}
        deferred = {
            "id": "deferred",
            "deferredAt": "2026-09-04T00:00:00+00:00",
            "trashedAt": None,
        }
        trashed = {
            "id": "trashed",
            "deferredAt": None,
            "trashedAt": "2026-09-04T00:00:00+00:00",
        }
        list_references.side_effect = [
            [deferred, active, trashed],
            [deferred, active, trashed],
        ]
        publish_segment_mock.return_value = {"status": "published", "packageId": "active"}

        result = publish_ready(25)

        self.assertEqual(1, result["attempted"])
        self.assertEqual(1, result["remainingReady"])
        publish_segment_mock.assert_called_once_with("active", None)

    @patch("wecomcatch.handoff.latest_directory_supports", return_value=False)
    @patch("wecomcatch.handoff.detect_revision_candidates", return_value=[])
    @patch("wecomcatch.handoff.list_triage_segments")
    def test_handoff_overview_excludes_paused_ready_items(
        self, list_segments, _detect_candidates, _supports
    ):
        list_segments.return_value = [
            {
                **segment(),
                "conversationTitle": "活动合成会话",
                "students": [],
                "updatedAt": "2026-09-04T00:00:00+00:00",
                "deferredAt": None,
                "trashedAt": None,
            },
            {
                **segment(),
                "id": "deferred",
                "conversationTitle": "暂缓合成会话",
                "students": [],
                "updatedAt": "2026-09-04T00:00:00+00:00",
                "deferredAt": "2026-09-04T00:00:00+00:00",
                "trashedAt": None,
            },
        ]
        with tempfile.TemporaryDirectory(prefix="wcc-handoff-overview-") as directory:
            result = handoff_overview(Path(directory))

        self.assertEqual(1, result["readyCount"])
        self.assertEqual(["segment-1"], [item["id"] for item in result["readyItems"]])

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

    @patch("wecomcatch.handoff.record_delivery")
    @patch("wecomcatch.handoff.mark_handoff_revision_published")
    @patch("wecomcatch.handoff.latest_directory_supports", return_value=True)
    @patch("wecomcatch.handoff.detect_revision_candidates")
    @patch("wecomcatch.handoff.get_handoff_lineage_item")
    @patch("wecomcatch.handoff.build_handoff_package")
    def test_publishes_revision_without_overwriting_original(
        self,
        build_package,
        get_lineage,
        detect_candidates,
        _supports,
        mark_published,
        record_delivery,
    ):
        current = {
            "contractVersion": "wcc.student-track-file.v1",
            "packageId": "segment-1",
            "producedAt": "2026-07-26T10:00:00Z",
            "producer": {"name": "wecomcatch", "version": "0.5.0"},
            "source": {"id": "source-1", "watermark": 11},
            "classification": {
                "worthProcessing": True,
                "decision": "student_related",
                "reasons": ["feedback_value"],
                "classifier": "semantic-triage-v3",
            },
            **archived_package("message-2"),
        }
        fingerprint = handoff_evidence_fingerprint(current)
        build_package.return_value = current
        get_lineage.return_value = {
            "packageId": "segment-1.r2",
            "rootPackageId": "segment-1",
            "parentPackageId": "segment-1",
            "revisionNumber": 2,
            "segmentId": "segment-1",
            "evidenceFingerprint": fingerprint,
            "status": "candidate",
        }
        detect_candidates.return_value = [get_lineage.return_value]
        with tempfile.TemporaryDirectory(prefix="wcc-revision-test-") as directory:
            root = Path(directory)
            package_dir = root / "v1/packages/source-1"
            package_dir.mkdir(parents=True)
            original_path = package_dir / "segment-1.json"
            original_raw = b'{"immutable":"original"}\n'
            original_path.write_bytes(original_raw)
            (package_dir / "segment-1.sha256").write_text(
                hashlib.sha256(original_raw).hexdigest() + "\n",
                encoding="ascii",
            )

            result = publish_revision("segment-1.r2", root, fingerprint)

            self.assertEqual("published", result["status"])
            self.assertEqual(original_raw, original_path.read_bytes())
            revision_path = package_dir / "segment-1.r2.json"
            self.assertTrue(revision_path.is_file())
            self.assertEqual("segment-1.r2", json.loads(revision_path.read_text())["packageId"])
            self.assertTrue((package_dir / "segment-1.r2.sha256").is_file())
            mark_published.assert_called_once_with(
                "segment-1.r2",
                result["packageSha256"],
            )
            record_delivery.assert_called_once_with(
                "segment-1",
                "segment-1.r2",
                "handoff_published",
                "local_file_revision",
            )

    @patch("wecomcatch.handoff.record_delivery")
    @patch("wecomcatch.handoff.mark_handoff_revision_published")
    @patch("wecomcatch.handoff.latest_directory_supports", return_value=True)
    @patch("wecomcatch.handoff.detect_revision_candidates")
    @patch("wecomcatch.handoff.get_handoff_lineage_item")
    @patch("wecomcatch.handoff.build_handoff_package")
    def test_revision_publish_recovers_an_identical_file_written_before_ledger_commit(
        self,
        build_package,
        get_lineage,
        detect_candidates,
        _supports,
        mark_published,
        record_delivery,
    ):
        current = {
            "contractVersion": "wcc.student-track-file.v1",
            "packageId": "segment-2",
            "producedAt": "2026-07-26T10:00:00Z",
            "producer": {"name": "wecomcatch", "version": "0.5.0-beta.1"},
            "source": {"id": "source-1", "watermark": 11},
            "classification": {
                "worthProcessing": True,
                "decision": "student_related",
                "reasons": ["feedback_value"],
                "classifier": "semantic-triage-v3",
            },
            **archived_package("message-2"),
        }
        fingerprint = handoff_evidence_fingerprint(current)
        build_package.return_value = current
        get_lineage.return_value = {
            "packageId": "segment-1.r2",
            "rootPackageId": "segment-1",
            "parentPackageId": "segment-1",
            "revisionNumber": 2,
            "segmentId": "segment-2",
            "evidenceFingerprint": fingerprint,
            "status": "candidate",
        }
        detect_candidates.return_value = [get_lineage.return_value]
        with tempfile.TemporaryDirectory(prefix="wcc-revision-recovery-") as directory:
            root = Path(directory)
            package_dir = root / "v1/packages/source-1"
            package_dir.mkdir(parents=True)
            existing = {
                **current,
                "packageId": "segment-1.r2",
                "producedAt": "2026-07-29T10:00:00Z",
            }
            package_path = package_dir / "segment-1.r2.json"
            package_path.write_text(
                json.dumps(existing, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

            result = publish_revision("segment-1.r2", root, fingerprint)

            self.assertEqual("duplicate", result["status"])
            marker_path = package_dir / "segment-1.r2.sha256"
            self.assertTrue(marker_path.is_file())
            self.assertEqual(
                hashlib.sha256(package_path.read_bytes()).hexdigest(),
                marker_path.read_text().strip(),
            )
            mark_published.assert_called_once_with(
                "segment-1.r2",
                result["packageSha256"],
            )
            record_delivery.assert_called_once_with(
                "segment-2",
                "segment-1.r2",
                "handoff_published",
                "local_file_revision",
            )

    @patch("wecomcatch.handoff.latest_directory_supports", return_value=True)
    @patch("wecomcatch.handoff.detect_revision_candidates")
    @patch("wecomcatch.handoff.get_handoff_lineage_item")
    def test_revision_publish_rejects_evidence_changed_after_teacher_review(
        self,
        get_lineage,
        detect_candidates,
        _supports,
    ):
        get_lineage.return_value = {
            "packageId": "segment-1.r2",
            "rootPackageId": "segment-1",
            "parentPackageId": "segment-1",
            "revisionNumber": 2,
            "segmentId": "segment-old",
            "evidenceFingerprint": "a" * 64,
            "status": "candidate",
        }
        detect_candidates.return_value = [
            {
                **get_lineage.return_value,
                "segmentId": "segment-new",
                "evidenceFingerprint": "b" * 64,
            }
        ]

        with self.assertRaises(HandoffError) as raised:
            publish_revision(
                "segment-1.r2",
                expected_fingerprint="a" * 64,
            )
        self.assertEqual("revision_changed", raised.exception.code)

    @patch("wecomcatch.handoff.latest_directory_supports", return_value=False)
    def test_revision_publish_requires_fresh_student_track_capability(self, _supports):
        with self.assertRaises(HandoffError) as raised:
            publish_revision("segment-1.r2")
        self.assertEqual("revision_capability_missing", raised.exception.code)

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
