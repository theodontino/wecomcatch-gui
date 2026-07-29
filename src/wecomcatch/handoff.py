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
from .gui_database import get_triage_segment, list_triage_segments, record_delivery
from .message_packages import load_archived_message_package
from .paths import STUDENT_TRACK_EXCHANGE_ROOT

CONTRACT_VERSION = "wcc.student-track-file.v1"
RECEIPT_VERSION = "student-track.wecom-receipt.v1"
MAX_MESSAGES = 80
SAFE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,160}$")


class HandoffError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def build_handoff_package(segment_id: str) -> dict:
    segment = get_triage_segment(segment_id)
    if segment["status"] not in {"ready_delivery", "delivery_failed", "handoff_published"}:
        raise HandoffError("invalid_state", "only ready segments can be published")
    try:
        archived = load_archived_message_package(segment["messageIds"], segment["conversationId"])
    except ValueError as error:
        # Historical/diagnostic rows can outlive the archived message they once
        # referenced. Isolate that item instead of turning a batch into a 500.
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


def publish_segment(segment_id: str, root: Path | None = None) -> dict:
    root = (root or STUDENT_TRACK_EXCHANGE_ROOT).expanduser()
    package = build_handoff_package(segment_id)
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
            _atomic_write(marker_path, f"{digest}\n".encode("ascii"))
        record_delivery(segment_id, package["packageId"], "handoff_published", "local_file")
        return _publish_result(package, digest, "duplicate", root)

    _atomic_write(package_path, raw)
    _atomic_write(marker_path, f"{digest}\n".encode("ascii"))
    record_delivery(segment_id, package["packageId"], "handoff_published", "local_file")
    return _publish_result(package, digest, "published", root)


def publish_ready(limit: int = 100, root: Path | None = None) -> dict:
    selected = list_triage_segments(status="ready_delivery")[: max(1, min(limit, 200))]
    results, errors = [], []
    for segment in selected:
        try:
            results.append(publish_segment(segment["id"], root))
        except HandoffError as error:
            errors.append({"packageId": segment["id"], "code": error.code})
    return {
        "published": sum(item["status"] == "published" for item in results),
        "duplicates": sum(item["status"] == "duplicate" for item in results),
        "failed": len(errors),
        "items": results,
        "errors": errors,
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
    archived = load_archived_message_package(segment["messageIds"], segment["conversationId"])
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


def handoff_overview(root: Path | None = None) -> dict:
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
            package_sha256 = hashlib.sha256(package_path.read_bytes()).hexdigest()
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
                    "conversationTitle": package["conversation"].get("title") or "未命名会话",
                    "messageCount": len(package["messages"]),
                    "producedAt": package["producedAt"],
                    "receipt": receipts[-1] if receipts else None,
                }
            )
    ready_items = list_triage_segments(status="ready_delivery")
    ready_summary = []
    for item in ready_items:
        ready_summary.append(
            {
                "id": item["id"],
                "sourceId": item["sourceId"],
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
