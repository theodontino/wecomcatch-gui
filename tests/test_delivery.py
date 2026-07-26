import tempfile
import unittest
import json
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from wecomcatch import delivery, gui_database


class StudentTrackLegacyJsonAdapterTest(unittest.TestCase):
    def test_emits_current_candidate_only_contract_and_marks_exported(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"), \
             patch.object(delivery, "EXPORTS_DIR", Path(directory) / "exports"):
            candidate = gui_database.create_candidate({
                "conversationId": "test-chat", "conversationTitle": "张三家长",
                "studentId": "student-1", "studentBusinessId": "test-S001", "studentName": "张三",
                "sessionCode": "test-session-1", "occurredAt": "2026-01-02T10:00:00Z",
                "summary": "家长希望在课堂上多给予鼓励。", "confidence": "high",
                "evidence": [{"messageId": "test-message-1", "quote": "希望多鼓励"}],
            })
            gui_database.update_candidate_status([candidate["id"]], "confirmed")
            adapter = delivery.StudentTrackLegacyJsonAdapter()
            preview = adapter.preview([candidate["id"]])

            self.assertTrue(preview["valid"])
            self.assertEqual("wecomcatch", preview["payload"]["source"])
            self.assertEqual("candidateOnly", preview["payload"]["mode"])
            record = preview["payload"]["records"][0]
            self.assertEqual(["test-message-1"], record["source"]["messageIds"])
            self.assertEqual("test-session-1", record["sessionCode"])
            self.assertEqual("test-S001", record["matchedStudent"]["studentId"])
            self.assertEqual("feedback-preference", record["feedbackUse"]["category"])

            result = adapter.export([candidate["id"]])
            self.assertTrue(Path(result["path"]).is_file())
            self.assertEqual("exported", gui_database.get_candidate(candidate["id"])["status"])

    def test_rejects_duplicate_source_messages_in_one_batch(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"):
            ids = []
            for index in range(2):
                candidate = gui_database.create_candidate({
                    "conversationId": f"test-chat-{index}", "conversationTitle": "测试会话",
                    "studentId": f"student-{index}", "studentBusinessId": f"test-S00{index}", "studentName": "张三",
                    "sessionCode": "test-session-1", "summary": f"测试摘要 {index}",
                    "evidence": [{"messageId": "shared-message", "quote": "同一证据"}],
                })
                gui_database.update_candidate_status([candidate["id"]], "confirmed")
                ids.append(candidate["id"])
            preview = delivery.StudentTrackLegacyJsonAdapter().preview(ids)
            self.assertFalse(preview["valid"])
            self.assertIn("duplicate_message", [item["code"] for item in preview["errors"]])

    def test_rejects_legacy_candidate_without_feedback_value(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(gui_database, "GUI_DATABASE_PATH", Path(directory) / "gui.sqlite3"):
            candidate = gui_database.create_candidate({
                "conversationId": "test-chat", "conversationTitle": "测试会话",
                "studentId": "student-1", "studentBusinessId": "test-S001",
                "studentName": "张三", "sessionCode": "test-session-1",
                "summary": "收到，谢谢老师。",
                "evidence": [{"messageId": "test-message-1", "quote": "收到"}],
            })
            gui_database.update_candidate_status([candidate["id"]], "confirmed")
            preview = delivery.StudentTrackLegacyJsonAdapter().preview([candidate["id"]])
            self.assertFalse(preview["valid"])
            self.assertIn("not_feedback_relevant", [item["code"] for item in preview["errors"]])

    def test_api_delivery_passes_only_selected_evidence_and_feedback_use(self):
        segment = {
            "id": "segment-1", "status": "ready_delivery", "decision": "student_related",
            "conversationId": "chat-1", "conversationTitle": "张三家长",
            "messageIds": ["useful-1"], "students": [{
                "id": "student-1", "name": "张三", "studentId": "S001",
            }],
            "directoryVersion": "directory-v1", "sourceId": "wecom-local",
            "classifier": "semantic-feedback-triage-v2", "modelName": "small",
            "reasonCodes": [
                "feedback_category_parent_concern",
                "feedback_priority_high",
            ],
            "semesterId": "semester-1",
        }
        response = Mock()
        response.read.return_value = json.dumps({
            "status": "pending_review",
        }).encode()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        adapter = delivery.StudentTrackApiDeliveryAdapter(
            "http://127.0.0.1:3320", "test-token",
        )
        with patch.object(delivery, "get_triage_segment", return_value=segment), \
             patch.object(adapter, "_messages", return_value=[{
                 "id": "useful-1", "sender": "家长",
                 "sentAt": "2026-07-24T08:00:00Z", "content": "最近有点担心",
             }]), \
             patch.object(delivery, "urlopen", return_value=response) as urlopen, \
             patch.object(delivery, "record_delivery"):
            adapter.deliver("segment-1")
        payload = json.loads(urlopen.call_args.args[0].data)
        self.assertEqual(["useful-1"], [item["id"] for item in payload["messages"]])
        self.assertEqual({
            "relevant": True,
            "category": "parent-concern",
            "priority": "high",
        }, payload["triage"]["feedbackUse"])

    def test_structured_item_failure_is_quarantined_without_exposing_body(self):
        segment = {
            "id": "segment-1", "status": "ready_delivery", "decision": "student_related",
            "conversationId": "chat-1", "conversationTitle": "测试会话",
            "messageIds": ["message-1"], "students": [{
                "id": "student-1", "name": "张三", "studentId": "S001",
            }],
            "directoryVersion": "directory-v1", "sourceId": "wecom-local",
            "classifier": "semantic-feedback-triage-v3", "modelName": "small",
            "reasonCodes": [
                "feedback_category_parent_concern",
                "feedback_priority_high",
            ],
            "semesterId": "semester-1",
        }
        body = json.dumps({"error": {
            "code": "evidence_mismatch",
            "scope": "item",
            "retryable": False,
            "message": "private response body",
        }}).encode()
        http_error = HTTPError(
            "http://127.0.0.1:3000/test", 422, "unprocessable", {}, BytesIO(body),
        )
        adapter = delivery.StudentTrackApiDeliveryAdapter(
            "http://127.0.0.1:3000", "test-token",
        )
        with patch.object(delivery, "get_triage_segment", return_value=segment), \
             patch.object(adapter, "_messages", return_value=[{
                 "id": "message-1", "content": "固定合成消息",
             }]), \
             patch.object(delivery, "urlopen", side_effect=http_error), \
             patch.object(delivery, "record_delivery") as record:
            with self.assertRaises(delivery.StudentTrackDeliveryError) as raised:
                adapter.deliver("segment-1")
        self.assertEqual("evidence_mismatch", raised.exception.code)
        self.assertEqual("item", raised.exception.scope)
        record.assert_called_once_with(
            "segment-1",
            "segment-1",
            "delivery_failed",
            remote_status="item:422",
            error="evidence_mismatch",
        )

    def test_unknown_http_failure_stops_as_a_system_error(self):
        failure = delivery._http_delivery_error(HTTPError(
            "http://127.0.0.1:3000/test",
            418,
            "unexpected",
            {},
            BytesIO(b"not-json-private-body"),
        ))
        self.assertEqual("internal_error", failure.code)
        self.assertEqual("system", failure.scope)


if __name__ == "__main__":
    unittest.main()
