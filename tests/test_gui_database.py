import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from wecomcatch import gui_database


class GuiDatabaseTest(unittest.TestCase):
    def test_active_pipeline_counts_exclude_deferred_and_trashed_rows(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            gui_database.initialize_gui_database()
            rows = []
            for segment_id, status in (
                ("pending-active", "pending_triage"),
                ("pending-deferred", "pending_triage"),
                ("ready-active", "ready_delivery"),
                ("ready-trashed", "ready_delivery"),
            ):
                rows.append(
                    (
                        segment_id,
                        "source-1",
                        1,
                        segment_id,
                        "合成会话",
                        "[]",
                        f"fingerprint-{segment_id}",
                        "student_related",
                        status,
                        "[]",
                        "test",
                        "2026-09-04T00:00:00+00:00",
                        "2026-09-04T00:00:00+00:00",
                    )
                )
            with gui_database.connect_gui() as connection:
                connection.executemany(
                    """INSERT INTO triage_segments
                       (id, source_id, source_watermark, conversation_id,
                        conversation_title, message_ids_json, fingerprint, decision,
                        status, reason_codes_json, classifier, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    rows,
                )
                connection.execute(
                    "UPDATE triage_segments SET deferred_at=? WHERE id='pending-deferred'",
                    ("2026-09-04T00:01:00+00:00",),
                )
                connection.execute(
                    "UPDATE triage_segments SET trashed_at=? WHERE id='ready-trashed'",
                    ("2026-09-04T00:01:00+00:00",),
                )

            all_counts = gui_database.triage_incomplete_summary("source-1")
            active_counts = gui_database.triage_incomplete_summary("source-1", active_only=True)

            self.assertEqual(2, all_counts["pendingTriage"])
            self.assertEqual(2, all_counts["readyDelivery"])
            self.assertEqual(1, active_counts["pendingTriage"])
            self.assertEqual(1, active_counts["readyDelivery"])

    def test_direction_invalidation_uses_all_inputs_and_preserves_published_segments(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            gui_database.initialize_gui_database()
            with gui_database.connect_gui() as connection:
                connection.executemany(
                    """INSERT INTO triage_segments
                       (id, source_id, source_watermark, conversation_id, conversation_title,
                        message_ids_json, input_message_ids_json, fingerprint, decision, status,
                        reason_codes_json, classifier, created_at, updated_at)
                       VALUES (?, 'source', 1, 'chat', '测试会话', ?, ?, ?,
                               'student_related', ?, '[]', 'test', ?, ?)""",
                    [
                        (
                            "active",
                            '["relevant"]',
                            '["ignored-by-model", "relevant"]',
                            "active-fp",
                            "ready_delivery",
                            "2026-01-01T00:00:00Z",
                            "2026-01-01T00:00:00Z",
                        ),
                        (
                            "published",
                            '["relevant"]',
                            '["ignored-by-model", "relevant"]',
                            "published-fp",
                            "handoff_published",
                            "2026-01-01T00:00:00Z",
                            "2026-01-01T00:00:00Z",
                        ),
                    ],
                )

            changed = gui_database.invalidate_triage_for_messages(["ignored-by-model"])

            self.assertEqual(["active"], changed)
            self.assertEqual("pending_triage", gui_database.get_triage_segment("active")["status"])
            self.assertEqual(
                "handoff_published", gui_database.get_triage_segment("published")["status"]
            )

    def test_staged_summary_is_invisible_until_build_commit(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            common = {
                "conversationId": "chat",
                "conversationTitle": "测试会话",
                "summary": "旧摘要",
                "deltaSummary": "旧摘要",
                "sourceMessageIds": ["m1"],
                "evidence": [],
                "firstSequence": 1,
                "lastSequence": 1,
                "chunkFingerprint": "old-chunk",
                "cumulativeFingerprint": "old-cumulative",
                "summaryVersion": "test-v2",
                "scope": "all",
            }
            old = gui_database.save_conversation_summary(common)
            staged = gui_database.save_conversation_summary(
                {
                    **common,
                    "summary": "未完成新摘要",
                    "chunkFingerprint": "new-chunk",
                    "cumulativeFingerprint": "new-cumulative",
                    "buildId": "build-1",
                    "isCommitted": False,
                }
            )

            self.assertEqual(
                old["id"], gui_database.latest_conversation_summary("chat", "all")["id"]
            )
            self.assertEqual(
                staged["id"],
                gui_database.latest_conversation_summary("chat", "all", build_id="build-1")["id"],
            )
            self.assertEqual(
                [old["id"]],
                [item["id"] for item in gui_database.list_conversation_summaries("chat", False)],
            )
            gui_database.commit_summary_build("build-1")
            self.assertEqual(
                staged["id"], gui_database.latest_conversation_summary("chat", "all")["id"]
            )

    def test_666_item_queue_counts_unique_failures_not_attempts(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            gui_database.initialize_gui_database()
            rows = [
                (
                    f"segment-{index}",
                    "test-source",
                    index,
                    f"conversation-{index}",
                    "测试会话",
                    "[]",
                    f"sha256:test-{index}",
                    "student_related",
                    "ready_delivery",
                    "[]",
                    "semantic-feedback-triage-v3",
                    "2026-01-01T00:00:00Z",
                    "2026-01-01T00:00:00Z",
                )
                for index in range(666)
            ]
            with gui_database.connect_gui() as connection:
                connection.executemany(
                    """INSERT INTO triage_segments
                       (id, source_id, source_watermark, conversation_id,
                        conversation_title, message_ids_json, fingerprint, decision,
                        status, reason_codes_json, classifier, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    rows,
                )
            for _attempt in range(7):
                gui_database.record_delivery(
                    "segment-333",
                    "segment-333",
                    "delivery_failed",
                    remote_status="item:422",
                    error="evidence_mismatch",
                )
            counts = gui_database.triage_incomplete_summary("test-source")
            totals = gui_database.triage_totals("test-source")
            page = gui_database.list_triage_segments(status="ready_delivery", limit=25, offset=100)
            item = gui_database.get_triage_segment("segment-333")
            self.assertEqual(665, counts["readyDelivery"])
            self.assertEqual(1, counts["deliveryFailed"])
            self.assertEqual({"segmentCount": 666, "failed": 0}, totals)
            self.assertEqual(25, len(page))
            self.assertEqual(7, item["delivery"]["attemptCount"])

    def test_delivery_status_routes_item_failure_and_preserves_safe_metadata(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            snapshot = {
                "version": "snapshot-delivery",
                "source": "test",
                "scope": {},
                "classes": [],
                "semesters": [],
                "sessions": [],
                "students": [
                    {
                        "id": "student-1",
                        "studentId": "S001",
                        "name": "张三",
                        "classId": "class-1",
                    }
                ],
            }
            package = {
                "id": "pkg-delivery",
                "sourceId": "source-1",
                "sourceWatermark": 1,
                "conversation": {"id": "chat-1", "title": "测试会话"},
                "timeRange": {
                    "start": "2026-01-01T09:00:00+08:00",
                    "end": "2026-01-01T09:01:00+08:00",
                },
                "messages": [{"id": "message-1"}],
                "fingerprint": "sha256:delivery",
            }
            gui_database.save_triage_segment(
                package,
                {
                    "decision": "student_related",
                    "studentNames": ["张三"],
                    "relevantMessageIds": ["message-1"],
                    "reasonCodes": [
                        "feedback_category_parent_concern",
                        "feedback_priority_high",
                    ],
                    "classifier": "semantic-feedback-triage-v3",
                },
                snapshot,
            )
            gui_database.record_delivery(
                "pkg-delivery",
                "pkg-delivery",
                "delivery_failed",
                remote_status="item:422",
                error="evidence_mismatch",
            )
            item = gui_database.get_triage_segment("pkg-delivery")
            self.assertEqual("delivery_failed", item["status"])
            self.assertEqual("evidence_mismatch", item["delivery"]["errorCode"])
            self.assertEqual(1, item["delivery"]["attemptCount"])

    def test_unmatched_past_student_can_be_archived_as_a_retired_identity(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            snapshot = {
                "version": "snapshot-retired",
                "source": "test",
                "scope": {},
                "classes": [],
                "semesters": [],
                "sessions": [],
                "students": [],
            }
            package = {
                "id": "pkg-retired-1",
                "sourceId": "source-1",
                "sourceWatermark": 1,
                "conversation": {"id": "chat-1", "title": "教师工作台"},
                "timeRange": {
                    "start": "2025-01-01T09:00:00+08:00",
                    "end": "2025-01-01T09:01:00+08:00",
                },
                "messages": [{"id": "message-1"}],
                "fingerprint": "sha256:retired-1",
            }
            result = {
                "decision": "student_related",
                "studentNames": [],
                "unmatchedStudentNames": ["旧学生"],
                "relevantMessageIds": ["message-1"],
                "reasonCodes": ["name_not_in_directory"],
                "classifier": "test",
                "modelProfileId": "local",
                "modelName": "small",
            }
            first = gui_database.save_triage_segment(package, result, snapshot)
            self.assertEqual("pending_alignment", first["status"])
            self.assertEqual(["旧学生"], first["unmatchedStudentNames"])

            gui_database.archive_retired_student_identities(
                [
                    {
                        "studentName": "旧学生",
                        "lastMessageAt": "2025-01-01T09:01:00+08:00",
                    }
                ],
                6,
            )
            self.assertEqual(
                "retired_archived",
                gui_database.get_triage_segment("pkg-retired-1")["status"],
            )
            second = gui_database.save_triage_segment(
                {
                    **package,
                    "id": "pkg-retired-2",
                    "sourceWatermark": 2,
                    "messages": [{"id": "message-2"}],
                    "fingerprint": "sha256:retired-2",
                },
                {
                    **result,
                    "relevantMessageIds": ["message-2"],
                },
                snapshot,
            )
            self.assertEqual("retired_archived", second["status"])

    def test_semantic_triage_replaces_gate_message_ids_and_classifier(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            snapshot = {
                "version": "snapshot-1",
                "source": "test",
                "scope": {},
                "classes": [],
                "semesters": [],
                "sessions": [],
                "students": [
                    {
                        "id": "student-1",
                        "studentId": "S001",
                        "name": "张三",
                        "classId": "class-1",
                    }
                ],
            }
            package = {
                "id": "pkg-1",
                "sourceId": "source-1",
                "sourceWatermark": 2,
                "conversation": {"id": "chat-1", "title": "张三家长"},
                "timeRange": {
                    "start": "2026-07-24T09:00:00+08:00",
                    "end": "2026-07-24T09:01:00+08:00",
                },
                "messages": [{"id": "noise-1"}, {"id": "useful-1"}],
                "fingerprint": "sha256:pkg-1",
            }
            gui_database.save_triage_segment(
                package,
                {
                    "decision": "student_related",
                    "studentNames": ["张三"],
                    "relevantMessageIds": ["noise-1", "useful-1"],
                    "reasonCodes": ["roster_gate_pass"],
                    "classifier": "roster-whitelist-v1",
                },
                snapshot,
                override_status="pending_triage",
            )
            updated = gui_database.save_triage_segment(
                package,
                {
                    "decision": "student_related",
                    "studentNames": ["张三"],
                    "relevantMessageIds": ["useful-1"],
                    "reasonCodes": [
                        "feedback_category_learning_progress",
                        "feedback_priority_medium",
                    ],
                    "classifier": "semantic-feedback-triage-v2",
                },
                snapshot,
            )
            self.assertEqual(["useful-1"], updated["messageIds"])
            self.assertEqual("semantic-feedback-triage-v2", updated["classifier"])
            self.assertEqual("ready_delivery", updated["status"])

    def test_schema_initialization_is_safe_under_parallel_gui_requests(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            with ThreadPoolExecutor(max_workers=8) as executor:
                results = list(
                    executor.map(lambda _index: gui_database.list_candidates(), range(24))
                )
        self.assertEqual([[] for _index in range(24)], results)

    def test_handoff_lineage_keeps_one_candidate_and_advances_only_after_publish(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            gui_database.record_handoff_lineage_baseline(
                "package-1",
                "segment-1",
                "fingerprint-1",
                "a" * 64,
            )
            first = gui_database.upsert_handoff_revision_candidate(
                "package-1",
                "segment-2",
                "fingerprint-2",
                {"previousMessageCount": 1, "currentMessageCount": 2},
            )
            updated = gui_database.upsert_handoff_revision_candidate(
                "package-1",
                "segment-3",
                "fingerprint-3",
                {"previousMessageCount": 1, "currentMessageCount": 3},
            )
            self.assertEqual("package-1.r2", first["packageId"])
            self.assertEqual("package-1.r2", updated["packageId"])
            self.assertEqual("segment-3", updated["segmentId"])
            self.assertEqual(
                ["package-1.r2"],
                [item["packageId"] for item in gui_database.list_handoff_lineage("candidate")],
            )

            published = gui_database.mark_handoff_revision_published(
                "package-1.r2",
                "b" * 64,
            )
            self.assertEqual("published", published["status"])
            next_candidate = gui_database.upsert_handoff_revision_candidate(
                "package-1",
                "segment-4",
                "fingerprint-4",
                {"previousMessageCount": 3, "currentMessageCount": 4},
            )
            self.assertEqual("package-1.r3", next_candidate["packageId"])
            self.assertEqual("package-1.r2", next_candidate["parentPackageId"])

    def test_mapping_invalidates_when_title_changes_and_batch_is_capped(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            snapshot = {
                "version": "snapshot-1",
                "source": "test",
                "scope": {},
                "classes": [],
                "semesters": [],
                "sessions": [],
                "students": [
                    {
                        "id": "student-1",
                        "studentId": "test-S001",
                        "name": "张三",
                        "classId": "class-1",
                    }
                ],
            }
            gui_database.save_directory_snapshot(snapshot)
            gui_database.save_mapping(
                {
                    "conversationId": "chat-1",
                    "conversationTitle": "张三家长",
                    "studentId": "student-1",
                    "snapshotVersion": "snapshot-1",
                }
            )
            mappings = gui_database.list_mappings({"chat-1": "已改名会话"})
            self.assertEqual("title_changed", mappings[0]["status"])
            gui_database.save_directory_snapshot(
                {
                    **snapshot,
                    "version": "snapshot-2",
                    "students": [],
                }
            )
            mappings = gui_database.list_mappings({"chat-1": "张三家长"})
            self.assertEqual("student_out_of_scope", mappings[0]["status"])
            with self.assertRaisesRegex(ValueError, "50"):
                gui_database.update_candidate_status([str(i) for i in range(51)], "ignored")

    def test_roster_suggestion_mapping_is_remembered_without_unarchiving_segment(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            snapshot = {
                "version": "snapshot-new-roster",
                "source": "test",
                "scope": {},
                "classes": [],
                "semesters": [],
                "sessions": [],
                "students": [
                    {
                        "id": "student-1",
                        "studentId": "S001",
                        "name": "张三",
                        "classId": "class-1",
                    }
                ],
            }
            gui_database.save_directory_snapshot(snapshot)
            mapping = gui_database.save_source_identity_mapping(
                "source-1",
                "chat-1",
                "张三家长",
                snapshot["students"][0],
                snapshot["version"],
            )
            self.assertEqual("张三", mapping["studentName"])
            self.assertEqual(
                ["student-1"],
                gui_database.remembered_student_ids("source-1", "chat-1", "张三家长"),
            )

    def test_confirmation_requires_mapping_session_summary_and_evidence(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            candidate = gui_database.create_candidate(
                {
                    "conversationId": "chat-1",
                    "conversationTitle": "测试会话",
                    "summary": "家长希望多鼓励。",
                }
            )
            with self.assertRaisesRegex(ValueError, "require"):
                gui_database.update_candidate_status([candidate["id"]], "confirmed")

    def test_retention_only_purges_old_terminal_candidates(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            ignored = gui_database.create_candidate(
                {
                    "conversationId": "chat-ignored",
                    "conversationTitle": "已忽略会话",
                    "summary": "旧候选",
                    "status": "ignored",
                }
            )
            pending = gui_database.create_candidate(
                {
                    "conversationId": "chat-pending",
                    "conversationTitle": "待处理会话",
                    "summary": "仍需处理",
                    "status": "pending_review",
                }
            )
            summary_payload = {
                "conversationId": "chat-summary",
                "conversationTitle": "摘要会话",
                "summary": "累计摘要",
                "deltaSummary": "新增摘要",
                "sourceMessageIds": ["message-1"],
                "evidence": [{"messageId": "message-1", "quote": "证据"}],
                "firstSequence": 0,
                "lastSequence": 0,
                "firstMessageAt": "2026-01-01T09:00:00+08:00",
                "lastMessageAt": "2026-01-01T09:00:00+08:00",
                "chunkFingerprint": "chunk-old",
                "cumulativeFingerprint": "all-old",
                "summaryVersion": "test-v1",
            }
            old_summary = gui_database.save_conversation_summary(summary_payload)
            latest_summary = gui_database.save_conversation_summary(
                {
                    **summary_payload,
                    "chunkFingerprint": "chunk-new",
                    "cumulativeFingerprint": "all-new",
                    "lastSequence": 1,
                    "sourceMessageIds": ["message-2"],
                }
            )
            report = gui_database.save_summary_report(
                {
                    "periodType": "daily",
                    "periodStart": "2026-01-01T00:00:00+08:00",
                    "periodEnd": "2026-01-02T00:00:00+08:00",
                    "timezone": "Asia/Shanghai",
                    "title": "旧日报",
                    "contentMarkdown": "# 旧日报\n",
                    "summaryIds": [old_summary["id"]],
                    "sourceFingerprint": "report-old",
                }
            )
            old_timestamp = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
            with gui_database.connect_gui() as connection:
                connection.execute(
                    "UPDATE extraction_candidates SET updated_at=? WHERE id IN (?, ?)",
                    (old_timestamp, ignored["id"], pending["id"]),
                )
                connection.execute(
                    "UPDATE conversation_summary_versions SET created_at=? WHERE id=?",
                    (old_timestamp, old_summary["id"]),
                )
                connection.execute(
                    "UPDATE summary_reports SET created_at=? WHERE id=?",
                    (old_timestamp, report["id"]),
                )

            self.assertEqual(3, gui_database.purge_terminal_candidates(30))
            self.assertEqual(
                [pending["id"]], [item["id"] for item in gui_database.list_candidates()]
            )
            self.assertEqual(
                [latest_summary["id"]],
                [
                    item["id"]
                    for item in gui_database.list_conversation_summaries(latest_only=False)
                ],
            )
            self.assertEqual([], gui_database.list_summary_reports())

    def test_delete_review_data_preserves_settings(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            snapshot = {
                "version": "snapshot-delete",
                "source": "test",
                "scope": {},
                "classes": [],
                "semesters": [],
                "sessions": [],
                "students": [
                    {
                        "id": "student-1",
                        "studentId": "test-S001",
                        "name": "张三",
                        "classId": "class-1",
                    }
                ],
            }
            gui_database.save_directory_snapshot(snapshot)
            gui_database.save_mapping(
                {
                    "conversationId": "chat-1",
                    "conversationTitle": "张三家长",
                    "studentId": "student-1",
                    "snapshotVersion": "snapshot-delete",
                }
            )
            gui_database.create_candidate(
                {
                    "conversationId": "chat-1",
                    "conversationTitle": "张三家长",
                    "summary": "待删除候选",
                }
            )
            gui_database.save_setting("privacy", {"retentionDays": 90})
            gui_database.save_triage_watermark("source-1", 42)

            self.assertEqual(
                {
                    "candidates": 1,
                    "mappings": 1,
                    "snapshots": 1,
                    "summaries": 0,
                    "reports": 0,
                    "triageSegments": 0,
                    "pipelineRuns": 0,
                    "pipelineEvents": 0,
                    "handoffLineage": 0,
                },
                gui_database.delete_review_data(),
            )
            self.assertEqual([], gui_database.list_candidates())
            self.assertEqual([], gui_database.list_mappings())
            self.assertEqual([], gui_database.list_directory_snapshots())
            self.assertEqual({"retentionDays": 90}, gui_database.load_settings()["privacy"])
            self.assertEqual(0, gui_database.get_triage_watermark("source-1"))

    def test_triage_watermark_is_durable_and_monotonic(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            self.assertEqual(0, gui_database.get_triage_watermark("source-1"))
            self.assertEqual(120, gui_database.save_triage_watermark("source-1", 120))
            self.assertEqual(120, gui_database.save_triage_watermark("source-1", 80))
            self.assertEqual(120, gui_database.get_triage_watermark("source-1"))

    def test_saved_search_evidence_round_trips_and_is_deleted_with_review_data(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"),
        ):
            saved = gui_database.save_search_answer(
                {
                    "question": "谁需要跟进？",
                    "retrievalQuery": "跟进",
                    "answer": "现有证据不足以确认。",
                    "status": "retrieval_only",
                    "filters": {"scope": "feedback_only"},
                    "citations": [],
                    "evidence": [{"message_id": "message-1", "content": "需要跟进"}],
                }
            )
            self.assertEqual("message-1", saved["evidence"][0]["message_id"])
            counts = gui_database.delete_review_data()
            self.assertEqual(1, counts["savedSearchAnswers"])
            self.assertEqual([], gui_database.list_saved_search_answers())


if __name__ == "__main__":
    unittest.main()
