"""Delivery adapters for reviewed WCC extraction candidates."""

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .feedback_triage import feedback_use_from_reason_codes, infer_legacy_feedback_use
from .gui_database import (
    get_triage_segment,
    list_candidates,
    record_delivery,
    update_candidate_status,
)
from .paths import DATABASE_PATH, EXPORTS_DIR

DELIVERY_ERROR_CODES = {
    "auth_failed",
    "directory_conflict",
    "invalid_batch",
    "evidence_mismatch",
    "model_not_found",
    "model_output_invalid",
    "service_unavailable",
    "internal_error",
}


class StudentTrackDeliveryError(RuntimeError):
    """A privacy-safe Student Track failure suitable for queue routing."""

    def __init__(
        self,
        code: str,
        scope: str,
        retryable: bool,
        http_status: int = 0,
    ):
        self.code = code if code in DELIVERY_ERROR_CODES else "internal_error"
        self.scope = scope if scope in {"system", "item"} else "system"
        self.retryable = bool(retryable)
        self.http_status = max(0, int(http_status or 0))
        super().__init__(self.code)


def _http_delivery_error(error: HTTPError) -> StudentTrackDeliveryError:
    try:
        raw = error.read(16384).decode("utf-8")
        payload = json.loads(raw)
        detail = payload.get("error") if isinstance(payload, dict) else None
        code = str(detail.get("code") or "") if isinstance(detail, dict) else ""
        scope = str(detail.get("scope") or "") if isinstance(detail, dict) else ""
        retryable = bool(detail.get("retryable")) if isinstance(detail, dict) else False
        if code in DELIVERY_ERROR_CODES and scope in {"system", "item"}:
            return StudentTrackDeliveryError(code, scope, retryable, error.code)
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError):
        pass
    if error.code in {401, 403}:
        return StudentTrackDeliveryError("auth_failed", "system", False, error.code)
    if error.code in {408, 429} or error.code >= 500:
        return StudentTrackDeliveryError("service_unavailable", "system", True, error.code)
    return StudentTrackDeliveryError("internal_error", "system", False, error.code)


class StudentTrackLegacyJsonAdapter:
    format_version = "student-track-legacy-json-v1"

    def preview(self, candidate_ids: list = None) -> dict:
        selected = self._select(candidate_ids)
        errors = []
        if not selected:
            errors.append({"candidateId": None, "code": "no_candidates"})
        seen_messages = set()
        records = []
        for candidate in selected:
            prefix = candidate["id"]
            if candidate["status"] != "confirmed":
                errors.append({"candidateId": prefix, "code": "not_confirmed"})
            if not candidate.get("studentId") or not candidate.get("studentBusinessId"):
                errors.append({"candidateId": prefix, "code": "missing_mapping"})
            if not candidate.get("sessionCode"):
                errors.append({"candidateId": prefix, "code": "invalid_session"})
            if not candidate.get("summary", "").strip():
                errors.append({"candidateId": prefix, "code": "empty_summary"})
            if infer_legacy_feedback_use(candidate.get("summary") or "") is None:
                errors.append({"candidateId": prefix, "code": "not_feedback_relevant"})
            message_ids = candidate.get("sourceMessageIds") or []
            if not message_ids:
                errors.append({"candidateId": prefix, "code": "missing_message_ids"})
            duplicates = sorted(set(message_ids) & seen_messages)
            if duplicates:
                errors.append(
                    {
                        "candidateId": prefix,
                        "code": "duplicate_message",
                        "messageIds": duplicates,
                    }
                )
            seen_messages.update(message_ids)
            records.append(self._record(candidate))
        return {
            "adapter": self.format_version,
            "candidateCount": len(selected),
            "valid": not errors,
            "errors": errors,
            "payload": {
                "source": "wecomcatch",
                "mode": "candidateOnly",
                "formatVersion": self.format_version,
                "generatedAt": datetime.now(timezone.utc).isoformat(),
                "records": records,
            },
        }

    def export(self, candidate_ids: list = None, output_path: Path = None) -> dict:
        preview = self.preview(candidate_ids)
        if not preview["valid"]:
            raise ValueError("candidate export validation failed")
        EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
        export_dir = EXPORTS_DIR / "student-track"
        export_dir.mkdir(parents=True, exist_ok=True)
        if output_path is None:
            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            output_path = export_dir / f"wecomcatch-candidates-{timestamp}.json"
        output_path = Path(output_path).resolve()
        if export_dir.resolve() not in output_path.parents:
            raise ValueError("export path must stay inside the WCC Student Track export directory")
        output_path.write_text(
            json.dumps(preview["payload"], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        update_candidate_status(
            [record["candidateId"] for record in preview["payload"]["records"]],
            "exported",
        )
        return {
            "path": str(output_path),
            "candidateCount": preview["candidateCount"],
            "adapter": self.format_version,
        }

    def _select(self, candidate_ids: list = None) -> list:
        candidates = list_candidates()
        if candidate_ids is None:
            return [item for item in candidates if item["status"] == "confirmed"]
        if len(candidate_ids) > 50:
            raise ValueError("an export batch cannot exceed 50 candidates")
        indexed = {item["id"]: item for item in candidates}
        missing = [item for item in candidate_ids if item not in indexed]
        if missing:
            raise ValueError("candidate not found: " + ", ".join(missing))
        return [indexed[item] for item in dict.fromkeys(candidate_ids)]

    @staticmethod
    def _record(candidate: dict) -> dict:
        message_ids = candidate.get("sourceMessageIds") or []
        stable_material = "\n".join(
            [
                candidate["conversationId"],
                *sorted(message_ids),
                candidate.get("studentId") or "",
            ]
        )
        source_key = "wecomcatch:" + hashlib.sha256(stable_material.encode("utf-8")).hexdigest()
        confidence = candidate.get("confidence")
        if confidence not in {"high", "medium", "low"}:
            confidence = "medium"
        feedback_use = infer_legacy_feedback_use(candidate.get("summary") or "")
        return {
            "candidateId": candidate["id"],
            "kind": "communication",
            "sourceKey": source_key,
            "source": {
                "conversationId": candidate["conversationId"],
                "conversationTitle": candidate["conversationTitle"],
                "messageIds": message_ids,
            },
            "matchedStudent": {
                "id": candidate.get("studentId"),
                "name": candidate.get("studentName"),
                "studentId": candidate.get("studentBusinessId"),
                "confidence": "high",
            },
            "occurredAt": candidate.get("occurredAt") or "",
            "sessionCode": candidate.get("sessionCode"),
            "target": candidate.get("target") or "家长",
            "summary": candidate["summary"],
            "summaryForStudentTrack": candidate["summary"],
            "feedbackUse": feedback_use,
            "evidence": candidate.get("evidence") or [],
            "feedbackContext": {"toneHint": "", "nextAction": ""},
            "attentionSignals": [],
            "confidence": confidence,
            "model": {
                "provider": candidate.get("modelProvider"),
                "name": candidate.get("modelName"),
                "version": candidate.get("modelVersion"),
                "extractionVersion": candidate.get("extractionVersion"),
            },
        }


class StudentTrackApiDeliveryAdapter:
    contract_version = "wcc.student-track-candidates.v1"

    def __init__(self, base_url: str, token: str, timeout_seconds: int = 120):
        self.base_url = str(base_url or "").rstrip("/")
        self.token = str(token or "")
        self.timeout_seconds = max(5, min(int(timeout_seconds), 300))

    def deliver(self, segment_id: str) -> dict:
        segment = get_triage_segment(segment_id)
        if segment["status"] not in {"ready_delivery", "delivery_failed"}:
            raise ValueError("only aligned student-related segments can be delivered")
        if not segment["students"]:
            raise ValueError("delivery requires at least one aligned student")
        feedback_use = feedback_use_from_reason_codes(
            segment.get("reasonCodes") or [],
            segment.get("decision") or "",
        )
        if feedback_use is None:
            raise ValueError("delivery requires feedback-relevant triage")
        messages = self._messages(segment["conversationId"], segment["messageIds"])
        batch_id = segment["id"]
        payload = {
            "contractVersion": self.contract_version,
            "batchId": batch_id,
            "directoryVersion": segment.get("directoryVersion") or "",
            "source": {"id": segment["sourceId"], "accountLabel": "default"},
            "conversation": {
                "id": segment["conversationId"],
                "title": segment["conversationTitle"],
            },
            "messages": messages,
            "subjects": segment["students"],
            "semesterSuggestion": segment.get("semesterId"),
            "triage": {
                "classifier": segment["classifier"],
                "modelName": segment.get("modelName"),
                "reasonCodes": segment.get("reasonCodes") or [],
                "feedbackUse": feedback_use,
            },
        }
        request = Request(
            self.base_url + "/api/integrations/wecomcatch/v1/candidate-batches",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                result = json.loads(response.read().decode("utf-8"))
            record_delivery(segment_id, batch_id, "delivered", result.get("status") or "accepted")
            return result
        except HTTPError as error:
            failure = _http_delivery_error(error)
            ledger_status = (
                "pending_alignment"
                if failure.code == "directory_conflict"
                else "delivery_failed"
                if failure.scope == "item"
                else "system_blocked"
            )
            record_delivery(
                segment_id,
                batch_id,
                ledger_status,
                remote_status=f"{failure.scope}:{failure.http_status}",
                error=failure.code,
            )
            raise failure from error
        except (URLError, TimeoutError) as error:
            failure = StudentTrackDeliveryError("service_unavailable", "system", True, 0)
            record_delivery(
                segment_id,
                batch_id,
                "system_blocked",
                remote_status="system:0",
                error=failure.code,
            )
            raise failure from error
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            failure = StudentTrackDeliveryError("internal_error", "system", False, 0)
            record_delivery(
                segment_id,
                batch_id,
                "system_blocked",
                remote_status="system:0",
                error=failure.code,
            )
            raise failure from error

    @staticmethod
    def _messages(conversation_id: str, message_ids: list) -> list:
        if not message_ids:
            raise ValueError("delivery requires source message IDs")
        placeholders = ",".join("?" for _item in message_ids)
        with sqlite3.connect(DATABASE_PATH) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                f"""SELECT id, sender, sent_at, content FROM messages
                    WHERE conversation_id=? AND id IN ({placeholders})
                    ORDER BY sequence_order, created_at""",
                (conversation_id, *message_ids),
            ).fetchall()
        if len(rows) != len(set(message_ids)):
            raise ValueError("one or more delivery messages are missing from the archive")
        return [
            {
                "id": row["id"],
                "sender": row["sender"],
                "sentAt": row["sent_at"],
                "content": row["content"] or "",
            }
            for row in rows
        ]
