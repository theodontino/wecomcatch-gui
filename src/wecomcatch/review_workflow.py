"""Explicit review of saved evidence; WCG writes packages and never receipts."""

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Union

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from .gui_database import get_triage_segment, list_triage_segments, load_settings, save_setting
from .handoff import (
    HandoffError,
    _valid_receipt,
    build_handoff_package,
    handoff_evidence_fingerprint,
    publish_segment,
    validate_handoff_package,
)
from .message_packages import _connect_archive, source_profile
from .paths import STUDENT_TRACK_EXCHANGE_ROOT

CANDIDATE_STATUSES = {"ready_delivery", "delivery_failed", "handoff_published"}
APPROVAL_SETTING = "reviewWorkflowApprovals"
ROUTE_PREFIX = "/api/v1/review-workflow/candidates"
TOKENS = {
    "confirm": "CONFIRM_EVIDENCE",
    "publish": "PUBLISH_EVIDENCE",
    "recover": "RECOVER_EVIDENCE",
}


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sourceId: str
    expectedFingerprint: str
    confirmation: str = ""
    dryRun: bool = True


class ReviewWorkflowError(HandoffError):
    pass


def _scope(segment_id: str, source_id: str) -> dict:
    try:
        segment = get_triage_segment(segment_id, source_id=source_id, read_only=True)
    except ValueError as error:
        raise ReviewWorkflowError(
            "segment_not_found", "Current source has no such candidate"
        ) from error
    if segment.get("deferredAt") or segment.get("trashedAt"):
        raise ReviewWorkflowError("segment_paused", "Candidate is paused")
    if segment["status"] not in CANDIDATE_STATUSES:
        raise ReviewWorkflowError("invalid_state", "Candidate is not ready for evidence review")
    with _connect_archive(read_only=True) as connection:
        state = connection.execute(
            "SELECT is_filtered FROM conversation_current_state WHERE id=?",
            (segment["conversationId"],),
        ).fetchone()
    if state and state["is_filtered"]:
        raise ReviewWorkflowError(
            "conversation_filtered", "Filtered conversations cannot be reviewed"
        )
    return segment


def _approval(source_id: str, segment_id: str, fingerprint: str) -> Optional[dict]:
    approvals = load_settings(read_only=True).get(APPROVAL_SETTING) or []
    return next(
        (
            item
            for item in approvals
            if item.get("sourceId") == source_id
            and item.get("segmentId") == segment_id
            and item.get("fingerprint") == fingerprint
        ),
        None,
    )


def _matching_receipt(root: Path, source_id: str, segment_id: str, digest: str) -> Optional[dict]:
    receipts = []
    for path in (root / "v1" / "receipts" / source_id / segment_id).glob("*.json"):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            if _valid_receipt(item, segment_id, digest):
                receipts.append(item)
        except (OSError, ValueError, TypeError):
            continue
    return (
        max(
            receipts,
            key=lambda item: datetime.fromisoformat(item["processedAt"].replace("Z", "+00:00")),
        )
        if receipts
        else None
    )


def _durable_state(
    package: Optional[dict], segment: dict, root: Path
) -> tuple[dict, Optional[dict]]:
    package_path = root / "v1" / "packages" / segment["sourceId"] / f"{segment['id']}.json"
    marker_path = package_path.with_suffix(".sha256")
    state = {
        "packageExists": package_path.is_file(),
        "markerExists": marker_path.is_file(),
        "markerValid": False,
        "evidenceMatches": False,
        "packageSha256": None,
        "code": None,
    }
    receipt = None
    if state["markerExists"] and not state["packageExists"]:
        state["code"] = "package_conflict"
    if state["packageExists"]:
        try:
            raw = package_path.read_bytes()
            existing = json.loads(raw)
            validate_handoff_package(existing)
            digest = hashlib.sha256(raw).hexdigest()
            state["packageSha256"] = digest
            identity_matches = (
                existing.get("packageId") == segment["id"]
                and existing["source"]["id"] == segment["sourceId"]
            )
            state["evidenceMatches"] = bool(
                identity_matches
                and package
                and handoff_evidence_fingerprint(existing) == handoff_evidence_fingerprint(package)
            )
            state["markerValid"] = bool(
                state["markerExists"] and marker_path.read_text(encoding="ascii").strip() == digest
            )
            if not identity_matches or (package and not state["evidenceMatches"]):
                state["code"] = "package_conflict"
            if state["markerExists"] and not state["markerValid"]:
                state["code"] = "package_conflict"
            if identity_matches and state["markerValid"]:
                receipt = _matching_receipt(root, segment["sourceId"], segment["id"], digest)
        except (OSError, ValueError, KeyError, TypeError, HandoffError):
            state["code"] = "package_conflict"
    return state, receipt


def get_review_candidate(segment_id: str, source_id: str, root: Optional[Path] = None) -> dict:
    segment = _scope(segment_id, source_id)
    root = (root or STUDENT_TRACK_EXCHANGE_ROOT).expanduser()
    package, evidence_error = None, None
    try:
        package = build_handoff_package(
            segment_id, expected_source_id=source_id, record_failures=False
        )
    except HandoffError as error:
        if error.code == "conversation_filtered":
            raise
        evidence_error = error.code
    fingerprint = handoff_evidence_fingerprint(package) if package else ""
    durable, receipt = _durable_state(package, segment, root)
    return {
        "id": segment_id,
        "sourceId": source_id,
        "status": segment["status"],
        "conversationId": segment["conversationId"],
        "conversationTitle": segment["conversationTitle"],
        "timeRange": package["timeRange"]
        if package
        else {
            "start": segment["timeStart"],
            "end": segment["timeEnd"],
        },
        "unknownDirections": sum(
            item.get("direction") not in {"incoming", "outgoing", "inbound", "outbound"}
            for item in (package or {}).get("messages", [])
        ),
        "fingerprint": fingerprint,
        "approval": _approval(source_id, segment_id, fingerprint) if fingerprint else None,
        "evidence": {
            key: package[key]
            for key in ("conversation", "timeRange", "completeness", "classification", "messages")
        }
        if package
        else None,
        "evidenceError": evidence_error,
        "receipt": receipt,
        "durableState": durable,
        "recoverable": bool(
            package
            and not durable["code"]
            and (
                segment["status"] == "delivery_failed"
                or (durable["packageExists"] and not durable["markerValid"])
            )
        ),
    }


def list_review_candidates(source_id: str, root: Optional[Path] = None) -> dict:
    candidates = []
    for item in list_triage_segments(source_id=source_id, read_only=True):
        if (
            item["status"] not in CANDIDATE_STATUSES
            or item.get("deferredAt")
            or item.get("trashedAt")
        ):
            continue
        try:
            candidates.append(get_review_candidate(item["id"], source_id, root))
        except HandoffError as error:
            if error.code != "conversation_filtered":
                raise
    return {"sourceId": source_id, "candidates": candidates}


def review_action(
    segment_id: str,
    action: str,
    payload: Union[ReviewRequest, dict],
    source_id: str,
    root: Optional[Path] = None,
) -> dict:
    request = (
        payload if isinstance(payload, ReviewRequest) else ReviewRequest.model_validate(payload)
    )
    if action not in TOKENS:
        raise ReviewWorkflowError("invalid_state", "Unknown review action")
    if request.sourceId != source_id:
        raise ReviewWorkflowError("source_mismatch", "Request does not match the current source")
    candidate = get_review_candidate(segment_id, source_id, root)
    if candidate["evidenceError"]:
        raise ReviewWorkflowError(candidate["evidenceError"], "Source evidence is unavailable")
    if not request.expectedFingerprint or request.expectedFingerprint != candidate["fingerprint"]:
        raise ReviewWorkflowError(
            "evidence_changed", "Evidence changed; review the current candidate"
        )
    if action != "confirm":
        if not candidate["approval"]:
            raise ReviewWorkflowError(
                "approval_required", "Confirm the current evidence before publication"
            )
        if candidate["durableState"]["code"]:
            raise ReviewWorkflowError(
                "package_conflict", "Immutable package conflicts with the current evidence"
            )
        if action == "recover" and not candidate["recoverable"]:
            raise ReviewWorkflowError(
                "invalid_state", "Candidate has no interrupted publication to recover"
            )
        if action == "publish" and candidate["status"] == "delivery_failed":
            raise ReviewWorkflowError(
                "invalid_state", "Failed deliveries require explicit recovery"
            )
    if not request.dryRun and request.confirmation != f"{TOKENS[action]}:{segment_id}":
        raise ReviewWorkflowError("confirmation_required", "Exact action confirmation is required")
    response = {
        "action": action,
        "dryRun": request.dryRun,
        "status": "dry_run",
        "candidate": candidate,
        "publication": None,
        "reversibility": "local_record" if action == "confirm" else "immutable_publication",
    }
    if request.dryRun:
        return response
    if action == "confirm":
        if candidate["approval"]:
            response["status"] = "duplicate"
            return response
        record = {
            "sourceId": source_id,
            "segmentId": segment_id,
            "fingerprint": candidate["fingerprint"],
            "confirmedAt": datetime.now(timezone.utc).isoformat(),
        }
        approvals = load_settings(read_only=True).get(APPROVAL_SETTING) or []
        save_setting(APPROVAL_SETTING, [*approvals, record])
        response["status"] = "confirmed"
    else:
        response["publication"] = publish_segment(
            segment_id,
            root,
            expected_source_id=source_id,
            expected_fingerprint=request.expectedFingerprint,
        )
        response["status"] = response["publication"]["status"]
    response["candidate"] = get_review_candidate(segment_id, source_id, root)
    return response


def preview_workflow_request_allowed(path: str, source_id: str) -> bool:
    """Only explicitly seeded synthetic target actions bypass preview's write gate."""
    if os.environ.get("WECOMCATCH_PREVIEW_WORKFLOW") != "1":
        return False
    match = re.fullmatch(re.escape(ROUTE_PREFIX) + r"/([^/]+)/(confirm|publish|recover)", path)
    if not match:
        return False
    fixture = load_settings(read_only=True).get("syntheticWorkflow") or {}
    return fixture.get("sourceId") == source_id and match[1] in (fixture.get("segmentIds") or [])


def register_review_workflow_routes(app, exclusive_operation) -> None:
    def translate(error: HandoffError):
        raise HTTPException(
            404 if error.code == "segment_not_found" else 409,
            {
                "code": error.code,
                "scope": "item",
                "retryable": False,
                "message": str(error),
            },
        ) from error

    @app.get(ROUTE_PREFIX)
    def candidates():
        try:
            return list_review_candidates(source_profile()["id"])
        except HandoffError as error:
            translate(error)

    @app.get(ROUTE_PREFIX + "/{segment_id}")
    def candidate(segment_id: str):
        try:
            return get_review_candidate(segment_id, source_profile()["id"])
        except HandoffError as error:
            translate(error)

    def run_action(segment_id: str, request: ReviewRequest, action: str):
        try:
            return review_action(segment_id, action, request, source_profile()["id"])
        except HandoffError as error:
            translate(error)

    @app.post(ROUTE_PREFIX + "/{segment_id}/confirm")
    @exclusive_operation
    def confirm(segment_id: str, request: ReviewRequest):
        return run_action(segment_id, request, "confirm")

    @app.post(ROUTE_PREFIX + "/{segment_id}/publish")
    @exclusive_operation
    def publish(segment_id: str, request: ReviewRequest):
        return run_action(segment_id, request, "publish")

    @app.post(ROUTE_PREFIX + "/{segment_id}/recover")
    @exclusive_operation
    def recover(segment_id: str, request: ReviewRequest):
        return run_action(segment_id, request, "recover")
