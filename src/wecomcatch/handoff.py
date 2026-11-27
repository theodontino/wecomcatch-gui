"""Local file handoff producer for Student Track.

WCC owns package files only. Student Track owns receipts. This module never
opens the Student Track database and never removes a published package.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .gui_database import (
    get_handoff_lineage_item,
    get_triage_segment,
    latest_directory_supports,
    list_handoff_lineage,
    list_triage_segment_references,
    list_triage_segments,
    mark_handoff_revision_published,
    record_delivery,
    record_handoff_lineage_baseline,
    upsert_handoff_revision_candidate,
)
from .message_packages import load_archived_message_package
from .paths import STUDENT_TRACK_EXCHANGE_ROOT

CONTRACT_VERSION = "wcc.student-track-file.v1"
RECEIPT_VERSION = "student-track.wecom-receipt.v1"
MAX_MESSAGES = 80
SAFE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,160}$")
EVIDENCE_FINGERPRINT_ALGORITHM = "handoff-evidence-v1"
REVISION_CAPABILITY = "handoff-revisions-v1"


class HandoffError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _is_active_handoff_item(item: dict) -> bool:
    return not item.get("deferredAt") and not item.get("trashedAt")


def _assert_segment_publishable(
    segment_id: str, expected_source_id: str = "", *, read_only: bool = False
) -> dict:
    segment = (
        get_triage_segment(segment_id, read_only=True)
        if read_only
        else get_triage_segment(segment_id)
    )
    if expected_source_id and segment["sourceId"] != expected_source_id:
        raise HandoffError("source_mismatch", "segment does not belong to the current source")
    if not _is_active_handoff_item(segment):
        raise HandoffError("segment_paused", "deferred or trashed segments cannot be published")
    if segment["status"] not in {"ready_delivery", "delivery_failed", "handoff_published"}:
        raise HandoffError("invalid_state", "only ready segments can be published")
    return segment


def build_handoff_package(
    segment_id: str, *, expected_source_id: str = "", record_failures: bool = True
) -> dict:
    segment = _assert_segment_publishable(
        segment_id, expected_source_id, read_only=not record_failures
    )
    try:
        archive_options = {} if record_failures else {"read_only": True}
        archived = load_archived_message_package(
            segment["messageIds"],
            segment["conversationId"],
            source_id=segment["sourceId"],
            **archive_options,
        )
    except ValueError as error:
        error_code = getattr(error, "code", "source_messages_unavailable")
        if error_code == "conversation_filtered":
            raise HandoffError(error_code, str(error)) from error
        # Historical/diagnostic rows can outlive the archived message they once
        # referenced. Isolate that item instead of turning a batch into a 500.
        if record_failures:
            record_delivery(
                segment_id,
                segment["id"],
                "delivery_failed",
                "source_messages_unavailable",
                str(error),
            )
        raise HandoffError(
            "invalid_package", "published source evidence is no longer available"
        ) from error
    package = {
        "contractVersion": CONTRACT_VERSION,
        "packageId": segment["id"],
        "producedAt": datetime.now(timezone.utc).isoformat(),
        "producer": {"name": "wecomcatch", "version": __version__},
        "source": {
            "id": segment["sourceId"],
            "watermark": int(segment["sourceWatermark"]),
        },
        "conversation": archived["conversation"],
        "timeRange": archived["timeRange"],
        "completeness": archived["completeness"],
        "classification": {
            "worthProcessing": segment["decision"] == "student_related",
            "decision": segment["decision"],
            "reasons": segment.get("reasonCodes") or ["semantic_triage_confirmed"],
            "classifier": segment.get("classifier") or "semantic-triage-v3",
        },
        "messages": archived["messages"],
        "sourceFingerprint": archived["fingerprint"],
    }
    validate_handoff_package(package)
    return package


def validate_handoff_package(package: dict) -> None:
    if package.get("contractVersion") != CONTRACT_VERSION:
        raise HandoffError("unsupported_contract", "unsupported contract version")
    for value in (
        package.get("packageId"),
        (package.get("source") or {}).get("id"),
        (package.get("conversation") or {}).get("id"),
    ):
        if not isinstance(value, str) or not SAFE_ID.fullmatch(value):
            raise HandoffError("invalid_package", "invalid package identifier")
    messages = package.get("messages")
    if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_MESSAGES:
        raise HandoffError("invalid_package", "package must contain 1 to 80 messages")
    ids = [item.get("id") for item in messages if isinstance(item, dict)]
    if len(ids) != len(messages) or len(set(ids)) != len(ids):
        raise HandoffError("invalid_package", "message IDs must be unique")
    if any(
        not isinstance(item.get("content"), str) or not item["content"].strip() for item in messages
    ):
        raise HandoffError("invalid_package", "message content cannot be empty")


def handoff_evidence_fingerprint(package: dict) -> str:
    evidence = {
        "messages": package.get("messages") or [],
        "conversation": package.get("conversation") or {},
        "timeRange": package.get("timeRange") or {},
        "completeness": package.get("completeness") or {},
        "classification": package.get("classification") or {},
    }
    return hashlib.sha256(
        json.dumps(
            _normalize_evidence(evidence),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _normalize_evidence(value):
    if isinstance(value, dict):
        return {key: _normalize_evidence(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_normalize_evidence(item) for item in value]
    if isinstance(value, str):
        return " ".join(value.split())
    return value


def _revision_diff(previous: dict, current: dict) -> dict:
    previous_ids = [item.get("id") for item in previous.get("messages") or []]
    current_ids = [item.get("id") for item in current.get("messages") or []]
    return {
        "previousMessageCount": len(previous_ids),
        "currentMessageCount": len(current_ids),
        "addedMessageIds": [item for item in current_ids if item not in previous_ids][:20],
        "removedMessageIds": [item for item in previous_ids if item not in current_ids][:20],
        "timeRangeChanged": previous.get("timeRange") != current.get("timeRange"),
        "classificationChanged": previous.get("classification") != current.get("classification"),
    }


def publish_segment(
    segment_id: str,
    root: Path | None = None,
    *,
    expected_source_id: str = "",
    expected_fingerprint: str = "",
) -> dict:
    root = (root or STUDENT_TRACK_EXCHANGE_ROOT).expanduser()
    build_options = {"record_failures": False} if expected_fingerprint else {}
    package = build_handoff_package(
        segment_id, expected_source_id=expected_source_id, **build_options
    )
    if expected_fingerprint and handoff_evidence_fingerprint(package) != expected_fingerprint:
        raise HandoffError("evidence_changed", "source evidence changed after review")
    source_id = package["source"]["id"]
    directory = root / "v1" / "packages" / source_id
    package_path = directory / f"{package['packageId']}.json"
    marker_path = directory / f"{package['packageId']}.sha256"
    raw = _canonical_json(package)
    digest = hashlib.sha256(raw).hexdigest()

    if package_path.exists():
        existing = package_path.read_bytes()
        existing_digest = hashlib.sha256(existing).hexdigest()
        if marker_path.exists():
            recorded_digest = marker_path.read_text(encoding="ascii").strip()
            if recorded_digest != existing_digest:
                raise HandoffError(
                    "package_conflict", "published package was modified after completion"
                )
        if existing_digest != digest:
            # producedAt is not package identity. A previously published package
            # remains immutable and is returned as a duplicate if its evidence
            # fingerprint and semantic decision are unchanged.
            existing_package = json.loads(existing)
            if _semantic_identity(existing_package) != _semantic_identity(package):
                message = "package ID already has different evidence"
                # The package is already durable, but this mutable triage row no
                # longer represents it. Do not leave it in the publish queue:
                # retrying cannot safely resolve an immutable package conflict.
                record_delivery(
                    segment_id,
                    package["packageId"],
                    "delivery_failed",
                    "package_conflict",
                    message,
                )
                raise HandoffError("package_conflict", message)
            digest = existing_digest
        if not marker_path.exists():
            _assert_segment_publishable(segment_id, expected_source_id)
            _atomic_write(marker_path, f"{digest}\n".encode("ascii"))
        _assert_segment_publishable(segment_id, expected_source_id)
        record_delivery(segment_id, package["packageId"], "handoff_published", "local_file")
        return _publish_result(package, digest, "duplicate", root)

    _assert_segment_publishable(segment_id, expected_source_id)
    _atomic_write(package_path, raw)
    _assert_segment_publishable(segment_id, expected_source_id)
    _atomic_write(marker_path, f"{digest}\n".encode("ascii"))
    record_delivery(segment_id, package["packageId"], "handoff_published", "local_file")
    return _publish_result(package, digest, "published", root)


def publish_ready(
    limit: int = 100,
    root: Path | None = None,
    *,
    source_id: str = "",
    excluded_conversation_ids: set[str] | None = None,
) -> dict:
    revision_candidates = detect_revision_candidates(root, source_id=source_id)
    revision_segment_ids = {item["segmentId"] for item in revision_candidates}
    ready_references = [
        item
        for item in list_triage_segment_references({"ready_delivery"}, source_id=source_id)
        if _is_active_handoff_item(item)
        and item.get("conversationId") not in (excluded_conversation_ids or set())
    ]
    selected = [item for item in ready_references if item["id"] not in revision_segment_ids][
        : max(1, min(limit, 200))
    ]
    results, errors = [], []
    for segment in selected:
        try:
            if source_id:
                results.append(publish_segment(segment["id"], root, expected_source_id=source_id))
            else:
                results.append(publish_segment(segment["id"], root))
        except HandoffError as error:
            errors.append({"packageId": segment["id"], "code": error.code})
    remaining_ready = sum(
        _is_active_handoff_item(item)
        and item.get("conversationId") not in (excluded_conversation_ids or set())
        for item in list_triage_segment_references({"ready_delivery"}, source_id=source_id)
    )
    ready_ids = {item["id"] for item in ready_references}
    blocked_revisions = len(revision_segment_ids & ready_ids)
    return {
        "published": sum(item["status"] == "published" for item in results),
        "duplicates": sum(item["status"] == "duplicate" for item in results),
        "failed": len(errors),
        "attempted": len(results) + len(errors),
        "blockedRevisions": blocked_revisions,
        "remainingReady": remaining_ready,
        "items": results,
        "errors": errors,
    }


def detect_revision_candidates(
    root: Path | None = None,
    segment_ids: set[str] | None = None,
    *,
    source_id: str = "",
) -> list[dict]:
    """Detect changed evidence without repeatedly hydrating the whole queue.

    ``segment_ids`` narrows the scan for single-item publication.  The default
    full scan is still used by the handoff overview and batch publisher, but it
    now builds one lightweight triage index instead of calling the full
    ``list_triage_segments`` query once for every published lineage root.
    """
    root = (root or STUDENT_TRACK_EXCHANGE_ROOT).expanduser()
    published = list_handoff_lineage("published")
    by_root: dict[str, list[dict]] = {}
    for item in published:
        by_root.setdefault(item["rootPackageId"], []).append(item)
    revision_statuses = {"ready_delivery", "delivery_failed"}
    # A revision is a changed re-evaluation of the same deterministic source
    # segment. A later segment from the same conversation is new evidence with
    # its own package ID and must not become a correction of every older package.
    segment_references = list_triage_segment_references(source_id=source_id)
    references_by_id = {item["id"]: item for item in segment_references}
    target_ids = set(segment_ids or ())
    package_cache: dict[str, dict] = {}
    fingerprint_cache: dict[str, str] = {}
    candidates = []
    for root_package_id, items in by_root.items():
        latest = max(items, key=lambda item: item["revisionNumber"])
        try:
            current_segment = references_by_id.get(latest["segmentId"])
            if (
                current_segment is None
                or current_segment["status"] not in revision_statuses
                or not _is_active_handoff_item(current_segment)
                or (target_ids and current_segment["id"] not in target_ids)
            ):
                continue
            segment_id = current_segment["id"]
            if segment_id not in package_cache:
                if source_id:
                    package_cache[segment_id] = build_handoff_package(
                        segment_id,
                        expected_source_id=source_id,
                    )
                else:
                    package_cache[segment_id] = build_handoff_package(segment_id)
                fingerprint_cache[segment_id] = handoff_evidence_fingerprint(
                    package_cache[segment_id]
                )
            current = package_cache[segment_id]
            current_fingerprint = fingerprint_cache[segment_id]
            if current_fingerprint == latest["evidenceFingerprint"]:
                continue
            previous_path = (
                root / "v1" / "packages" / current["source"]["id"] / f"{latest['packageId']}.json"
            )
            previous = json.loads(previous_path.read_text(encoding="utf-8"))
            candidate = upsert_handoff_revision_candidate(
                root_package_id,
                current_segment["id"],
                current_fingerprint,
                _revision_diff(previous, current),
            )
            # The lineage table intentionally stores package identity only.  Add
            # the current conversation reference to this read-only response so
            # the GUI can open archived evidence without changing the handoff
            # contract or duplicating message content in the lineage table.
            candidates.append(
                {
                    **candidate,
                    "conversationId": current_segment.get("conversationId"),
                    "conversationTitle": current_segment.get("conversationTitle"),
                }
            )
        except (OSError, ValueError, KeyError, HandoffError, json.JSONDecodeError):
            continue
    return candidates


def publish_revision(
    package_id: str,
    root: Path | None = None,
    expected_fingerprint: str = "",
    *,
    expected_source_id: str = "",
) -> dict:
    root = (root or STUDENT_TRACK_EXCHANGE_ROOT).expanduser()
    if not latest_directory_supports(REVISION_CAPABILITY):
        raise HandoffError(
            "revision_capability_missing",
            "fresh Student Track directory snapshot does not allow handoff revisions",
        )
    try:
        candidate = get_handoff_lineage_item(package_id)
    except ValueError as error:
        raise HandoffError("invalid_state", "revision candidate not found") from error
    if candidate["status"] not in {"candidate", "published"} or candidate["revisionNumber"] < 2:
        raise HandoffError("invalid_state", "revision is not awaiting publication")
    if candidate["status"] == "candidate":
        refreshed = next(
            (
                item
                for item in detect_revision_candidates(root, source_id=expected_source_id)
                if item["packageId"] == package_id
            ),
            None,
        )
        if refreshed is None:
            raise HandoffError(
                "revision_changed",
                "revision no longer represents changed evidence; refresh before publishing",
            )
        candidate = refreshed
        if not expected_fingerprint or expected_fingerprint != candidate["evidenceFingerprint"]:
            raise HandoffError(
                "revision_changed",
                "revision evidence changed after confirmation; review the refreshed candidate",
            )
    package = build_handoff_package(
        candidate["segmentId"],
        expected_source_id=expected_source_id,
    )
    current_fingerprint = handoff_evidence_fingerprint(package)
    if (
        candidate["status"] == "candidate"
        and current_fingerprint != candidate["evidenceFingerprint"]
    ):
        latest = max(
            (
                item
                for item in list_handoff_lineage("published")
                if item["rootPackageId"] == candidate["rootPackageId"]
            ),
            key=lambda item: item["revisionNumber"],
        )
        previous_path = (
            root / "v1" / "packages" / package["source"]["id"] / f"{latest['packageId']}.json"
        )
        previous = json.loads(previous_path.read_text(encoding="utf-8"))
        upsert_handoff_revision_candidate(
            candidate["rootPackageId"],
            candidate["segmentId"],
            current_fingerprint,
            _revision_diff(previous, package),
        )
        raise HandoffError(
            "revision_changed",
            "revision evidence changed after confirmation; review the refreshed candidate",
        )
    package["packageId"] = candidate["packageId"]
    package["producedAt"] = datetime.now(timezone.utc).isoformat()
    validate_handoff_package(package)
    directory = root / "v1" / "packages" / package["source"]["id"]
    package_path = directory / f"{package_id}.json"
    marker_path = directory / f"{package_id}.sha256"
    if marker_path.exists() and not package_path.exists():
        raise HandoffError("package_conflict", "revision marker exists without its package")
    if package_path.exists():
        try:
            existing_raw = package_path.read_bytes()
            existing = json.loads(existing_raw)
            validate_handoff_package(existing)
        except (OSError, ValueError, KeyError, HandoffError, json.JSONDecodeError) as error:
            raise HandoffError(
                "package_conflict", "existing revision package is invalid"
            ) from error
        digest = hashlib.sha256(existing_raw).hexdigest()
        marker_digest = (
            marker_path.read_text(encoding="ascii").strip() if marker_path.exists() else ""
        )
        if (
            existing.get("packageId") != package_id
            or handoff_evidence_fingerprint(existing) != candidate["evidenceFingerprint"]
            or (marker_digest and marker_digest != digest)
        ):
            raise HandoffError(
                "package_conflict", "revision package path contains different evidence"
            )
        if not marker_path.exists():
            _atomic_write(marker_path, f"{digest}\n".encode("ascii"))
        if candidate["status"] == "candidate":
            mark_handoff_revision_published(package_id, digest)
        record_delivery(
            candidate["segmentId"],
            candidate["packageId"],
            "handoff_published",
            "local_file_revision",
        )
        return {
            **_publish_result(existing, digest, "duplicate", root),
            "rootPackageId": candidate["rootPackageId"],
            "parentPackageId": candidate["parentPackageId"],
            "revisionNumber": candidate["revisionNumber"],
        }
    raw = _canonical_json(package)
    digest = hashlib.sha256(raw).hexdigest()
    _atomic_write(package_path, raw)
    _atomic_write(marker_path, f"{digest}\n".encode("ascii"))
    mark_handoff_revision_published(package_id, digest)
    record_delivery(
        candidate["segmentId"],
        candidate["packageId"],
        "handoff_published",
        "local_file_revision",
    )
    return {
        **_publish_result(package, digest, "published", root),
        "rootPackageId": candidate["rootPackageId"],
        "parentPackageId": candidate["parentPackageId"],
        "revisionNumber": candidate["revisionNumber"],
    }


def replay_publish_delivered(root: Path | None = None, limit: int = 0) -> dict:
    """One-shot backfill: re-publish `delivered` segments to the file handoff.

    Used to migrate segments that were delivered via the legacy Student Track
    HTTP API before the local file handoff existed. ST's DraftRecord layer
    deduplicates on (batchId, studentId, messageIds), so re-publishing the
    same `triage_segments.id` does not create duplicate drafts. The triage
    status is left untouched; only files under the exchange root are written.
    """
    root = (root or STUDENT_TRACK_EXCHANGE_ROOT).expanduser()
    eligible = [item for item in list_triage_segments(status="delivered")]
    if limit:
        eligible = eligible[:limit]
    published, duplicates, failed = 0, 0, []
    for segment in eligible:
        try:
            package = _build_replay_package(segment)
            source_id = package["source"]["id"]
            directory = root / "v1" / "packages" / source_id
            package_path = directory / f"{package['packageId']}.json"
            marker_path = directory / f"{package['packageId']}.sha256"
            raw = _canonical_json(package)
            digest = hashlib.sha256(raw).hexdigest()
            if package_path.exists():
                existing_digest = hashlib.sha256(package_path.read_bytes()).hexdigest()
                if existing_digest != digest:
                    existing = json.loads(package_path.read_text(encoding="utf-8"))
                    if _semantic_identity(existing) != _semantic_identity(package):
                        raise HandoffError(
                            "package_conflict", "package ID already has different evidence"
                        )
                    digest = existing_digest
                if not marker_path.exists():
                    _atomic_write(marker_path, f"{digest}\n".encode("ascii"))
                duplicates += 1
                continue
            _atomic_write(package_path, raw)
            _atomic_write(marker_path, f"{digest}\n".encode("ascii"))
            published += 1
        except (OSError, ValueError, KeyError, HandoffError) as error:
            failed.append(
                {"packageId": segment["id"], "code": getattr(error, "code", "internal_error")}
            )
    return {
        "root": str(root),
        "scanned": len(eligible),
        "published": published,
        "duplicates": duplicates,
        "failed": failed,
    }


def _build_replay_package(segment: dict) -> dict:
    """Mirror build_handoff_package but accept `delivered` segments."""
    if segment["status"] != "delivered":
        raise HandoffError("invalid_state", "replay only applies to delivered segments")
    archived = load_archived_message_package(
        segment["messageIds"],
        segment["conversationId"],
        source_id=segment["sourceId"],
    )
    package = {
        "contractVersion": CONTRACT_VERSION,
        "packageId": segment["id"],
        "producedAt": datetime.now(timezone.utc).isoformat(),
        "producer": {"name": "wecomcatch", "version": __version__},
        "source": {
            "id": segment["sourceId"],
            "watermark": int(segment["sourceWatermark"]),
        },
        "conversation": archived["conversation"],
        "timeRange": archived["timeRange"],
        "completeness": archived["completeness"],
        "classification": {
            "worthProcessing": segment["decision"] == "student_related",
            "decision": segment["decision"],
            "reasons": segment.get("reasonCodes") or ["semantic_triage_confirmed"],
            "classifier": segment.get("classifier") or "semantic-triage-v3",
        },
        "messages": archived["messages"],
        "sourceFingerprint": archived["fingerprint"],
    }
    validate_handoff_package(package)
    return package


def handoff_overview(
    root: Path | None = None,
    *,
    source_id: str = "",
    excluded_conversation_ids: set[str] | None = None,
) -> dict:
    root = (root or STUDENT_TRACK_EXCHANGE_ROOT).expanduser()
    packages = []
    package_root = root / "v1" / "packages"
    if package_root.exists():
        for marker in sorted(
            package_root.glob("*/*.sha256"), key=lambda path: path.stat().st_mtime, reverse=True
        ):
            package_path = marker.with_suffix(".json")
            if not package_path.is_file():
                continue
            try:
                package = json.loads(package_path.read_text(encoding="utf-8"))
                validate_handoff_package(package)
            except (OSError, ValueError, HandoffError):
                continue
            if source_id and package["source"]["id"] != source_id:
                continue
            package_sha256 = hashlib.sha256(package_path.read_bytes()).hexdigest()
            try:
                marker_sha256 = marker.read_text(encoding="ascii").strip()
            except OSError:
                continue
            if marker_sha256 != package_sha256:
                continue
            evidence_fingerprint = handoff_evidence_fingerprint(package)
            if not re.search(r"\.r[2-9][0-9]*$", package["packageId"]):
                record_handoff_lineage_baseline(
                    package["packageId"],
                    package["packageId"],
                    evidence_fingerprint,
                    package_sha256,
                )
            receipts = _read_receipts(
                root,
                package["source"]["id"],
                package["packageId"],
                package_sha256,
            )
            packages.append(
                {
                    "packageId": package["packageId"],
                    "sourceId": package["source"]["id"],
                    "conversationId": package["conversation"].get("id"),
                    "conversationTitle": package["conversation"].get("title") or "未命名会话",
                    "messageCount": len(package["messages"]),
                    "producedAt": package["producedAt"],
                    "receipt": receipts[-1] if receipts else None,
                    "evidenceFingerprint": evidence_fingerprint,
                }
            )
    revision_candidates = detect_revision_candidates(root, source_id=source_id)
    revision_segment_ids = {item["segmentId"] for item in revision_candidates}
    ready_items = [
        item
        for item in list_triage_segments(status="ready_delivery", source_id=source_id)
        if item["id"] not in revision_segment_ids
        and _is_active_handoff_item(item)
        and item.get("conversationId") not in (excluded_conversation_ids or set())
    ]
    ready_summary = []
    for item in ready_items:
        ready_summary.append(
            {
                "id": item["id"],
                "sourceId": item["sourceId"],
                "conversationId": item["conversationId"],
                "conversationTitle": item["conversationTitle"],
                "messageCount": len(item.get("messageIds") or []),
                "decision": item.get("decision"),
                "reasonCodes": item.get("reasonCodes") or [],
                "students": item.get("students") or [],
                "updatedAt": item["updatedAt"],
            }
        )
    return {
        "root": str(root),
        "readyCount": len(ready_items),
        "publishedCount": len(packages),
        "readyItems": ready_summary[:200],
        "packages": packages[:200],
        "revisionCapabilityReady": latest_directory_supports(REVISION_CAPABILITY),
        "revisionCandidates": revision_candidates[:200],
    }


def _read_receipts(
    root: Path,
    source_id: str,
    package_id: str,
    package_sha256: str,
) -> list[dict]:
    directory = root / "v1" / "receipts" / source_id / package_id
    if not directory.exists():
        return []
    output = []
    for path in sorted(directory.glob("*.json")):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            if _valid_receipt(item, package_id, package_sha256):
                output.append(item)
        except (OSError, ValueError):
            continue
    return sorted(output, key=lambda item: item.get("processedAt") or "")


def _valid_receipt(item: object, package_id: str, package_sha256: str) -> bool:
    if not isinstance(item, dict) or set(item) - {
        "contractVersion",
        "receiptId",
        "packageId",
        "packageSha256",
        "processedAt",
        "consumerVersion",
        "status",
        "outcome",
        "code",
    }:
        return False
    if (
        item.get("contractVersion") != RECEIPT_VERSION
        or item.get("packageId") != package_id
        or item.get("packageSha256") != package_sha256
        or not isinstance(item.get("receiptId"), str)
        or not SAFE_ID.fullmatch(item["receiptId"])
        or not isinstance(item.get("consumerVersion"), str)
        or not item["consumerVersion"]
        or not isinstance(item.get("processedAt"), str)
    ):
        return False
    try:
        processed_at = datetime.fromisoformat(item["processedAt"].replace("Z", "+00:00"))
    except ValueError:
        return False
    if processed_at.tzinfo is None:
        return False
    status = item.get("status")
    outcome = item.get("outcome")
    code = item.get("code")
    if status in {"accepted", "duplicate"}:
        return outcome in {"pending_review", "no_value"} and code is None
    if status in {"rejected", "retryable_failure"}:
        return outcome is None and code in {
            "unsupported_contract",
            "invalid_package",
            "hash_mismatch",
            "package_conflict",
            "evidence_mismatch",
            "service_unavailable",
            "internal_error",
        }
    return False


def _semantic_identity(package: dict) -> tuple:
    return (
        package.get("sourceFingerprint"),
        (package.get("classification") or {}).get("decision"),
        tuple(item.get("id") for item in package.get("messages") or []),
    )


def _publish_result(package: dict, digest: str, status: str, root: Path) -> dict:
    return {
        "packageId": package["packageId"],
        "sourceId": package["source"]["id"],
        "packageSha256": digest,
        "status": status,
        "exchangeRoot": str(root),
    }


def _canonical_json(payload: dict) -> bytes:
    return (
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, separators=(",", ": "))
        + "\n"
    ).encode("utf-8")


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    finally:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
