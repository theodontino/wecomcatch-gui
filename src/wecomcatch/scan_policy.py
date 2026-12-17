"""Policy and aggregate recommendations for the two sidebar scan modes."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone

from .config import load_config
from .database import (
    latest_sidebar_scan,
    quick_scans_since_full,
    sidebar_pending_count,
    successful_full_scan,
)
from .jobs import archive_job_status, unstarted_target_ids

QUICK_SCAN_LIMITS = (50, 100, 150, 200)
QUICK_STABLE_TAIL_ROWS = 25
FULL_SCAN_AFTER_HOURS = 24
FULL_SCAN_AFTER_QUICK_COUNT = 10
FULL_SCAN_QUEUE_NON_DECREASING_COUNT = 3


def filter_fingerprint(config: dict | None = None) -> str:
    config = config or load_config()
    payload = config.get("conversation_filter") or {}
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def scan_recommendation(config: dict | None = None, current_scan: dict | None = None) -> dict:
    """Return a deterministic, explainable recommendation from local state only."""
    config = config or load_config()
    full = successful_full_scan()
    latest = latest_sidebar_scan()
    quick_scans = quick_scans_since_full()
    if isinstance(current_scan, dict):
        current = dict(current_scan)
        current.setdefault("status", "complete")
        current_mode = current.get("mode")
        current_time = _parse_time(current.get("finished_at") or current.get("started_at"))
        latest_time = _parse_time(
            (latest or {}).get("finished_at") or (latest or {}).get("started_at")
        )
        if latest is None or (current_time and (latest_time is None or current_time > latest_time)):
            latest = current
        if (
            current_mode == "full"
            and current.get("status") == "complete"
            and current.get("coverage_complete") is not False
        ):
            full = current
        elif current_mode == "quick" and current.get("status") == "complete":
            full_finished = _parse_time(
                (full or {}).get("finished_at") or (full or {}).get("started_at")
            )
            if full_finished is None or current_time is None or current_time > full_finished:
                if not any(item.get("scan_id") == current.get("scan_id") for item in quick_scans):
                    quick_scans = [current, *quick_scans]
    full_required = full is None
    reasons = baseline_reasons(full, len(quick_scans))
    if not full_required:
        # Only scans after the current complete baseline can influence the
        # recommendation.  Looking at the last quick scan in the whole table
        # lets an old limit_reached result survive a later full scan forever.
        latest_quick = quick_scans[0] if quick_scans else None
        if latest_quick:
            if latest_quick.get("status") != "complete":
                reasons.append("previous_scan_incomplete")
            for reason in latest_quick.get("recommendation_reasons") or []:
                if reason in {
                    "new_identity_detected",
                    "identity_ambiguous",
                    "identity_drift",
                    "preview_changed",
                    "total_row_count_changed",
                }:
                    reasons.append(reason)
            if latest_quick.get("stop_reason") == "limit_reached":
                reasons.append("quick_scan_limit_reached")
            if (
                latest_quick.get("total_rows") is not None
                and full.get("total_rows") is not None
                and latest_quick["total_rows"] != full["total_rows"]
            ):
                reasons.append("total_row_count_changed")
            if latest_quick.get("filter_fingerprint") != full.get("filter_fingerprint"):
                reasons.append("conversation_filter_changed")

        if latest and latest.get("mode") == "full":
            if latest.get("status") != "complete" or latest.get("coverage_complete") is False:
                reasons.append("previous_scan_incomplete")
            if latest.get("filter_fingerprint") != filter_fingerprint(config):
                reasons.append("conversation_filter_changed")

        if _queue_is_not_converging(quick_scans):
            reasons.append("queue_not_converging")

        try:
            archive = archive_job_status()
            batch = archive.get("batch") if isinstance(archive.get("batch"), dict) else {}
            if unstarted_target_ids() or (
                int(archive.get("target_count") or 0) > 0
                and (
                    batch.get("status") in {None, "running", "partial"}
                    or int(batch.get("remaining") or 0) > 0
                )
            ):
                reasons.append("archive_incomplete")
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            reasons.append("archive_status_unavailable")

    reasons = sorted(set(reasons))
    recommended = "full" if full_required or reasons else "quick"
    return {
        "recommended_mode": recommended,
        "full_required": full_required,
        "reasons": reasons,
        "last_full_scan_at": (full or {}).get("finished_at") if full else None,
        "quick_scans_since_full": len(quick_scans),
        "last_observed_rows": (latest or {}).get("observed_rows") if latest else None,
        "last_total_rows": (latest or {}).get("total_rows") if latest else None,
        "last_coverage_ratio": _coverage_ratio(latest),
        "last_scan_mode": (latest or {}).get("mode") if latest else None,
        "last_scan_status": (latest or {}).get("status") if latest else None,
        "pending_count": _safe_pending_count(),
    }


def _coverage_ratio(scan: dict | None) -> float | None:
    if not scan:
        return None
    ratio = scan.get("coverage_ratio")
    if ratio is not None:
        try:
            return max(0.0, min(1.0, float(ratio)))
        except (TypeError, ValueError):
            return None
    observed = scan.get("observed_rows")
    total = scan.get("total_rows")
    try:
        if total:
            return max(0.0, min(1.0, float(observed or 0) / float(total)))
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return None


def _queue_is_not_converging(scans: list) -> bool:
    candidates = [
        scan
        for scan in scans
        if scan.get("status") == "complete"
        and int(scan.get("target_count") or 0) > 0
        and scan.get("pending_count") is not None
    ]
    if len(candidates) < FULL_SCAN_QUEUE_NON_DECREASING_COUNT:
        return False
    recent = sorted(candidates, key=lambda scan: scan.get("started_at") or "")[
        -FULL_SCAN_QUEUE_NON_DECREASING_COUNT:
    ]
    return all(
        int(recent[index]["pending_count"]) >= int(recent[index - 1]["pending_count"])
        for index in range(1, len(recent))
    )


def _safe_pending_count():
    try:
        return sidebar_pending_count()
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        return None


def _parse_time(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def baseline_reasons(full, quick_count):
    if not full:
        return ["no_full_baseline"]
    reasons = []
    last = _parse_time(full.get("finished_at") or full.get("started_at"))
    if (
        last is None
        or (datetime.now(timezone.utc) - last).total_seconds() > FULL_SCAN_AFTER_HOURS * 3600
    ):
        reasons.append("full_scan_expired")
    if quick_count >= FULL_SCAN_AFTER_QUICK_COUNT:
        reasons.append("quick_scan_count_limit")
    return reasons


def prefix_stop(total, limit, stable):
    if total <= limit:
        return "end_of_list"
    if stable:
        return "stable_tail"
    return None


def scan_prefix(read_prefix):
    """The platform returns (sidebar count, rows in display order, stability predicate)."""
    expected = None
    limits = []
    for limit in QUICK_SCAN_LIMITS:
        limits.append(limit)
        total, rows, unchanged = read_prefix(limit)
        if expected is not None and total != expected:
            raise RuntimeError("quick sidebar scan total row count changed between passes")
        expected = total
        tail = rows[-QUICK_STABLE_TAIL_ROWS:]
        stop = prefix_stop(total, limit, bool(tail) and all(unchanged(r) for r in tail))
        if stop:
            return rows, limits, stop
    return rows, limits, "limit_reached"
