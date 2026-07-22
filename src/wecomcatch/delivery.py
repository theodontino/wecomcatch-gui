"""Delivery adapters for reviewed WCC extraction candidates."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from .gui_database import list_candidates, update_candidate_status
from .paths import EXPORTS_DIR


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
            message_ids = candidate.get("sourceMessageIds") or []
            if not message_ids:
                errors.append({"candidateId": prefix, "code": "missing_message_ids"})
            duplicates = sorted(set(message_ids) & seen_messages)
            if duplicates:
                errors.append({
                    "candidateId": prefix,
                    "code": "duplicate_message",
                    "messageIds": duplicates,
                })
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
        stable_material = "\n".join([
            candidate["conversationId"],
            *sorted(message_ids),
            candidate.get("studentId") or "",
        ])
        source_key = "wecomcatch:" + hashlib.sha256(
            stable_material.encode("utf-8")
        ).hexdigest()
        confidence = candidate.get("confidence")
        if confidence not in {"high", "medium", "low"}:
            confidence = "medium"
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
    """Reserved versioned adapter; intentionally disabled in the SQLite phase."""

    def deliver(self, _candidates: list) -> dict:
        raise RuntimeError(
            "Student Track API delivery is not enabled; use the legacy JSON adapter"
        )
