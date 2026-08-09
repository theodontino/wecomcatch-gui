import argparse
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime

from . import __version__
from .accessibility import conversation_candidates_from_rows, inspect, inspect_conversation_scan
from .config import load_config
from .control import WeComControlLease
from .database import (
    classify_sidebar_candidates,
    detect_and_mark_stale,
    initialize,
    pending_conversations,
    record_scan,
    record_sidebar_scan,
    repair_time_context,
    scan_coverage,
    sidebar_pending_count,
)
from .database import (
    status as database_status,
)
from .exporting import export_completed
from .filtering import annotate_candidates
from .handoff import replay_publish_delivered
from .jobs import archive_job_status, start_archive_pending_job, unstarted_target_ids
from .paths import (
    DATABASE_PATH,
    DIAGNOSTICS_DIR,
    EXPORTS_DIR,
    PROJECT_ROOT,
    ensure_layout,
)
from .scan_policy import (
    QUICK_SCAN_LIMITS,
    QUICK_STABLE_TAIL_ROWS,
    filter_fingerprint,
    scan_recommendation,
)
from .windowing import normalize_wecom_window, restore_wecom_window

# A full scan is a safe baseline once the native traversal has observed at
# least this share of the reported sidebar.  The native helper still rejects
# structural hazards (reordering, window changes, non-contiguous rows); this
# threshold only avoids pretending that a small, harmless tail gap makes the
# entire baseline unusable.
FULL_SCAN_COVERAGE_THRESHOLD = 0.90
# Keep the old name as an internal compatibility alias for downstream tests and
# diagnostic scripts that imported it before the threshold was made explicit.
MIN_FULL_SCAN_COVERAGE = FULL_SCAN_COVERAGE_THRESHOLD
SCAN_MODE_ENV = "WECOMCATCH_SCAN_MODE"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="wecomcatch")
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("init", help="initialize the registry database")
    subparsers.add_parser("doctor", help="check WeCom and macOS Accessibility")
    subparsers.add_parser(
        "sync-start",
        help="full sidebar scan, compare absolute timestamps, archive changed chats",
    )
    subparsers.add_parser("sync-status", help="show the active sync job")
    subparsers.add_parser("export", help="export completed conversations")
    subparsers.add_parser("repair-time", help="repair missing absolute message timestamps")
    subparsers.add_parser("status", help="show database status")
    pipeline_log_parser = subparsers.add_parser(
        "pipeline-log",
        help="show privacy-safe GUI pipeline runs and events",
    )
    pipeline_log_parser.add_argument("--runs", type=int, default=20)
    pipeline_log_parser.add_argument("--events", type=int, default=100)
    gui_parser = subparsers.add_parser("gui", help="start the local WeComCatch GUI")
    gui_parser.add_argument(
        "--no-browser",
        action="store_true",
        help="start the API-only backend without launching the native app",
    )
    replay_parser = subparsers.add_parser(
        "handoff-replay-delivered",
        help="one-shot backfill: re-publish delivered segments to the file handoff",
    )
    replay_parser.add_argument(
        "--limit", type=int, default=0, help="max segments to replay (0 = all)"
    )

    args = parser.parse_args(argv)
    try:
        commands = {
            "init": command_init,
            "doctor": command_doctor,
            "sync-start": command_sync_start,
            "sync-status": command_sync_status,
            "export": command_export,
            "repair-time": command_repair_time,
            "status": command_status,
            "pipeline-log": lambda: command_pipeline_log(args.runs, args.events),
            "gui": lambda: command_gui(open_browser=not args.no_browser),
            "handoff-replay-delivered": lambda: command_handoff_replay_delivered(args.limit),
        }
        return commands[args.command]()
    except (RuntimeError, OSError, json.JSONDecodeError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


def command_init() -> int:
    ensure_layout()
    initialize()
    print(f"Initialized WeComCatch at {PROJECT_ROOT}")
    print(f"Database: {DATABASE_PATH}")
    return 0


def command_doctor() -> int:
    ensure_layout()
    config = load_config()
    checks = {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "clang": shutil.which("clang"),
        "osascript": shutil.which("osascript"),
        "screencapture": shutil.which("screencapture"),
    }
    process_result = subprocess.run(
        ["pgrep", "-fl", "^/Applications/企业微信.app/Contents/MacOS/企业微信$"],
        text=True,
        capture_output=True,
    )
    checks["wecom_processes"] = process_result.stdout.strip().splitlines()
    if process_result.returncode not in (0, 1):
        checks["process_probe_error"] = (
            process_result.stderr.strip()
            or f"pgrep failed with exit code {process_result.returncode}"
        )
    try:
        _, payload = inspect(
            config["application_names"],
            min(config["accessibility_max_depth"], 1),
            min(config["accessibility_max_children"], 10),
        )
        checks["accessibility_trusted"] = payload.get("trusted", False)
        checks["matched_application"] = payload.get("application")
        checks["accessibility_error"] = payload.get("error")
    except RuntimeError as error:
        checks["accessibility_trusted"] = False
        checks["accessibility_error"] = str(error)
    report_path = DIAGNOSTICS_DIR / f"doctor-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    report_path.write_text(json.dumps(checks, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(checks, ensure_ascii=False, indent=2))
    print(f"Report: {report_path}")
    return 0 if checks.get("accessibility_trusted") and checks.get("matched_application") else 2


def command_sync_start() -> int:
    scan_mode = _scan_mode_from_environment()
    current_job = archive_job_status()
    if current_job.get("job_status") == "running":
        current_job["already_running"] = True
        print(json.dumps(current_job, ensure_ascii=False, indent=2))
        return 0

    with WeComControlLease.acquire(PROJECT_ROOT.name) as control_lease:
        config = load_config()
        if scan_mode == "quick":
            recommendation = scan_recommendation(config)
            if recommendation["full_required"]:
                raise RuntimeError("a full sidebar scan is required before quick scanning")
            scan = _run_quick_sidebar_scan(config)
        else:
            scan = _run_full_sidebar_scan(config)
        changes = detect_and_mark_stale(scan["scan_id"])
        observed_ids = set(scan["observed_ids"])
        resume_ids = [
            conversation_id
            for conversation_id in unstarted_target_ids()
            if conversation_id in observed_ids
        ]
        pending_ids = [
            item["id"] for item in pending_conversations(0) if item["id"] in observed_ids
        ]
        target_ids = list(dict.fromkeys(resume_ids or pending_ids))
        deferred_count = len(set(pending_ids) - set(target_ids))
        _update_scan_target_count(scan, len(target_ids), config=config)

        result = {
            "mode": (
                "quick_sidebar_adaptive_sync"
                if scan_mode == "quick"
                else "full_sidebar_absolute_time_sync"
            ),
            "scan_mode": scan_mode,
            "scan": {
                key: value
                for key, value in scan.items()
                if key not in {"observed_ids", "new_registration_ids"}
            },
            "changes": changes,
            "resume_unstarted_count": len(resume_ids),
            "deferred_pending_count": deferred_count,
            "target_count": len(target_ids),
            "safety_mode": "no_outbound_communication",
        }
        if target_ids:
            result["job"] = start_archive_pending_job(
                conversation_ids=target_ids,
                mode="sync",
                control_lock_fd=control_lease.descriptor,
            )
        else:
            result["job"] = {
                "job_status": "idle",
                "decision": "run_export_next",
                "reason": "no_new_or_changed_conversations",
            }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _scan_mode_from_environment() -> str:
    value = os.environ.get(SCAN_MODE_ENV, "full").strip().lower()
    if value not in {"quick", "full"}:
        raise RuntimeError("invalid internal sidebar scan mode")
    return value


def _run_full_sidebar_scan(config: dict) -> dict:
    scan_id = f"full-sidebar-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}"
    started_at = datetime.now().astimezone().isoformat()
    window_state = None
    try:
        try:
            initialize()
            window_state = normalize_wecom_window(config)
            scan_settings = config.get("sidebar_scan", {})
            _diagnostic_path, payload = inspect_conversation_scan(
                config["application_names"],
                settle_seconds=float(scan_settings.get("settle_seconds", 0.08)),
                overlap_rows=int(scan_settings.get("overlap_rows", 2)),
            )
        finally:
            if window_state is not None:
                restore_wecom_window(window_state, config)
    except Exception:
        _record_scan_failure(scan_id, "full", started_at, config)
        raise

    try:
        rows_by_index = {int(row["row_index"]): row for row in payload.get("rows", [])}
        rounds = int(payload.get("rounds") or 0)
        source_total_row_count = int(payload.get("total_row_count") or 0)
        window_size = payload.get("window_size") or {}
        initial_window_size = (
            (float(window_size.get("width", 0.0)), float(window_size.get("height", 0.0)))
            if window_size
            else None
        )
        initial_table_width = payload.get("conversation_table_width")

        # ``coverage_complete`` is the native helper's exact contiguous-row
        # check.  It may be false for a small number of rows that the AX tree
        # drops, while the overall observation is still useful.  Structural
        # failures are already returned as ``ok=false`` and raised by the
        # bridge; here we apply the product-level 90% acceptance threshold.
        raw_coverage = None
        if source_total_row_count:
            raw_coverage = len(rows_by_index) / source_total_row_count
            if raw_coverage < FULL_SCAN_COVERAGE_THRESHOLD:
                raise RuntimeError(
                    "full sidebar scan incomplete: "
                    f"observed {len(rows_by_index)} of {source_total_row_count} rows "
                    f"({raw_coverage:.1%})"
                )
        elif payload.get("coverage_complete") is False:
            raise RuntimeError("full sidebar scan incomplete: native coverage check failed")

        normalized_payload = {"rows": [rows_by_index[index] for index in sorted(rows_by_index)]}
        candidates = annotate_candidates(
            conversation_candidates_from_rows(normalized_payload), config
        )
        scan_result = record_scan(candidates, scan_id)
        observed_ids = {candidate["id"] for candidate in candidates}
        included_ids = {
            candidate["id"]
            for candidate in candidates
            if not candidate.get("archive_filter", {}).get("excluded")
        }
        new_registration_ids = [
            conversation_id
            for conversation_id in scan_result.get("new_registration_ids", [])
            if conversation_id in included_ids
        ]

        coverage = scan_coverage(scan_id)
        report = {
            "scan_id": scan_id,
            "mode": "full",
            "started_at": started_at,
            "rounds": rounds,
            "raw_row_count": len(rows_by_index),
            "source_total_row_count": source_total_row_count,
            "observed_rows": len(rows_by_index),
            "total_rows": source_total_row_count,
            "coverage_complete": (
                source_total_row_count == 0
                or (raw_coverage is not None and raw_coverage >= FULL_SCAN_COVERAGE_THRESHOLD)
            ),
            "coverage_ratio": (
                1.0
                if source_total_row_count == 0
                else (raw_coverage if raw_coverage is not None else 0.0)
            ),
            "stop_reason": (
                "full_complete"
                if source_total_row_count == 0 or len(rows_by_index) >= source_total_row_count
                else "full_coverage_threshold"
            ),
            "window_size": initial_window_size,
            "conversation_table_width": initial_table_width,
            "scan_engine": "single_process_visible_rows_v1",
            "scan_settle_ms": payload.get("settle_ms"),
            "scan_overlap_rows": payload.get("overlap_rows"),
            "window_normalization": window_state,
            "observed_count": len(observed_ids),
            "observed_ids": sorted(observed_ids),
            "new_registration_ids": new_registration_ids,
            "new_registration_count": len(new_registration_ids),
            "registry_total": coverage["registry_total"],
            "missing_from_registry": coverage["missing_from_registry"],
            "filtered_count": coverage["filtered_count"],
            "filter_fingerprint": filter_fingerprint(config),
        }
        recommendation = scan_recommendation(config, current_scan=report)
        recommendation_reasons = set(recommendation.get("reasons") or [])
        if not report["coverage_complete"]:
            recommendation_reasons.add("previous_scan_incomplete")
        report["full_scan_recommended"] = bool(recommendation_reasons)
        report["recommendation_reasons"] = sorted(recommendation_reasons)
        return _write_scan_report(report)
    except Exception:
        _record_scan_failure(scan_id, "full", started_at, config)
        raise


def _run_quick_sidebar_scan(config: dict) -> dict:
    scan_id = f"quick-sidebar-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}"
    started_at = datetime.now().astimezone().isoformat()
    window_state = None
    attempted_limits = []
    total_rounds = 0
    final_payload = None
    final_candidates = []
    final_classification = {"reason_codes": [], "items": []}
    stop_reason = "limit_reached"
    expected_total_row_count = None
    try:
        try:
            initialize()
            window_state = normalize_wecom_window(config)
            scan_settings = config.get("sidebar_scan", {})
            for row_limit in QUICK_SCAN_LIMITS:
                attempted_limits.append(row_limit)
                _diagnostic_path, payload = inspect_conversation_scan(
                    config["application_names"],
                    settle_seconds=float(scan_settings.get("settle_seconds", 0.08)),
                    overlap_rows=int(scan_settings.get("overlap_rows", 2)),
                    max_rows=row_limit,
                )
                _validate_quick_payload(payload, row_limit)
                payload_total_row_count = int(payload.get("total_row_count") or 0)
                if (
                    expected_total_row_count is not None
                    and payload_total_row_count != expected_total_row_count
                ):
                    raise RuntimeError("quick sidebar scan total row count changed between passes")
                expected_total_row_count = payload_total_row_count
                final_payload = payload
                total_rounds += int(payload.get("rounds") or 0)
                rows = sorted(payload.get("rows") or [], key=lambda row: int(row["row_index"]))
                expected_rows = min(row_limit, int(payload.get("total_row_count") or row_limit))
                final_candidates = annotate_candidates(
                    conversation_candidates_from_rows({"rows": rows}), config
                )
                _validate_quick_candidate_coverage(final_candidates, expected_rows)
                final_classification = classify_sidebar_candidates(final_candidates)
                tail = final_candidates[-min(QUICK_STABLE_TAIL_ROWS, expected_rows) :]
                by_id = {item["id"]: item for item in final_classification["items"]}
                stability_blocking_reasons = {
                    "new_identity_detected",
                    "identity_ambiguous",
                    "identity_drift",
                    "latest_message_at_advanced",
                    "absolute_time_baseline_missing",
                    "preview_changed",
                    "unread_messages",
                }
                stable_tail = bool(tail) and all(
                    not (
                        set(by_id.get(item["id"], {}).get("reasons") or [])
                        & stability_blocking_reasons
                    )
                    for item in tail
                )
                if int(payload.get("total_row_count") or 0) <= row_limit:
                    stop_reason = "end_of_list"
                    break
                if stable_tail:
                    stop_reason = "stable_tail"
                    break
            if final_payload is None:
                raise RuntimeError("quick sidebar scan returned no rows")
        finally:
            if window_state is not None:
                restore_wecom_window(window_state, config)
    except Exception:
        _record_scan_failure(scan_id, "quick", started_at, config)
        raise

    try:
        rows = sorted(final_payload.get("rows") or [], key=lambda row: int(row["row_index"]))
        candidates = final_candidates
        scan_result = record_scan(candidates, scan_id)
        observed_ids = {candidate["id"] for candidate in candidates}
        included_ids = {
            candidate["id"]
            for candidate in candidates
            if not candidate.get("archive_filter", {}).get("excluded")
        }
        new_registration_ids = [
            conversation_id
            for conversation_id in scan_result.get("new_registration_ids", [])
            if conversation_id in included_ids
        ]
        source_total_row_count = int(final_payload.get("total_row_count") or len(rows))
        coverage_complete = bool(final_payload.get("coverage_complete", True)) and (
            source_total_row_count <= len(rows)
        )
        full = successful_full_scan_for_cli()
        reasons = set(final_classification.get("reason_codes") or [])
        if (
            full
            and full.get("total_rows") is not None
            and full["total_rows"] != source_total_row_count
        ):
            reasons.add("total_row_count_changed")
        # Persist the just-observed quick result before asking the policy for a
        # recommendation.  Otherwise the 10th quick scan and the third
        # non-converging queue sample are invisible until the next request.
        current_recommendation_reasons = set()
        current_recommendation_reasons.update(
            reason
            for reason in final_classification.get("reason_codes") or []
            if reason
            in {
                "new_identity_detected",
                "identity_ambiguous",
                "identity_drift",
                "preview_changed",
                "total_row_count_changed",
            }
        )
        if stop_reason == "limit_reached":
            current_recommendation_reasons.add("quick_scan_limit_reached")
        current_recommendation_reasons.update(
            reason for reason in reasons if reason == "total_row_count_changed"
        )
        report = {
            "scan_id": scan_id,
            "mode": "quick",
            "started_at": started_at,
            "rounds": total_rounds,
            "scan_limits_attempted": attempted_limits,
            "raw_row_count": len(rows),
            "source_total_row_count": source_total_row_count,
            "observed_rows": len(rows),
            "total_rows": source_total_row_count,
            "coverage_complete": coverage_complete,
            "coverage_ratio": (
                1.0 if source_total_row_count == 0 else len(rows) / source_total_row_count
            ),
            "stop_reason": stop_reason,
            "window_size": final_payload.get("window_size"),
            "conversation_table_width": final_payload.get("conversation_table_width"),
            "scan_engine": "bounded_prefix_visible_rows_v1",
            "scan_settle_ms": final_payload.get("settle_ms"),
            "scan_overlap_rows": final_payload.get("overlap_rows"),
            "window_normalization": window_state,
            "observed_count": len(observed_ids),
            "observed_ids": sorted(observed_ids),
            "new_registration_ids": new_registration_ids,
            "new_registration_count": len(new_registration_ids),
            "tail_reason_codes": sorted(reasons),
            "filter_fingerprint": filter_fingerprint(config),
            "full_scan_recommended": bool(current_recommendation_reasons),
            "recommendation_reasons": sorted(current_recommendation_reasons),
        }
        recommendation = scan_recommendation(config, current_scan=report)
        current_recommendation_reasons.update(recommendation.get("reasons") or [])
        report["full_scan_recommended"] = bool(current_recommendation_reasons)
        report["recommendation_reasons"] = sorted(current_recommendation_reasons)
        return _write_scan_report(report)
    except Exception:
        _record_scan_failure(scan_id, "quick", started_at, config)
        raise


def _validate_quick_payload(payload: dict, row_limit: int) -> None:
    if not isinstance(payload, dict) or not payload.get("ok", True):
        raise RuntimeError("quick sidebar scan returned an invalid payload")
    if payload.get("scope") not in {None, "prefix"}:
        raise RuntimeError("quick sidebar scan returned a non-prefix payload")
    rows = payload.get("rows") or []
    total_rows = int(payload.get("total_row_count") or 0)
    expected = min(row_limit, total_rows or row_limit)
    indices = sorted({int(row["row_index"]) for row in rows})
    if len(indices) < expected or indices[:expected] != list(range(expected)):
        raise RuntimeError("quick sidebar scan prefix coverage is incomplete")
    if total_rows > row_limit and payload.get("coverage_complete") is False:
        raise RuntimeError("quick sidebar scan prefix coverage is incomplete")


def _validate_quick_candidate_coverage(candidates: list, expected_rows: int) -> None:
    """Do not let an unparseable AX row silently become a stable tail.

    The native bridge validates row indices, but the candidate parser is
    intentionally conservative and may drop a row with no usable title.  A
    quick scan must treat that row as unknown and expand/fail instead of
    claiming that the observed prefix is stable.
    """
    indices = sorted({int(candidate["row_index"]) for candidate in candidates})
    expected = list(range(max(0, int(expected_rows))))
    if indices != expected:
        raise RuntimeError("quick sidebar scan candidate identity coverage is incomplete")


def successful_full_scan_for_cli():
    from .database import successful_full_scan

    return successful_full_scan()


def _persist_scan_metadata(
    report: dict,
    *,
    status: str,
    target_count: int = 0,
    full_scan_recommended: bool = False,
    recommendation_reasons: list = None,
) -> None:
    record_sidebar_scan(
        report["scan_id"],
        report["mode"],
        status,
        started_at=report["started_at"],
        finished_at=datetime.now().astimezone().isoformat() if status != "running" else None,
        observed_rows=report.get("observed_rows", 0),
        total_rows=report.get("total_rows"),
        coverage_complete=report.get("coverage_complete", False),
        stop_reason=report.get("stop_reason"),
        filter_fingerprint=report.get("filter_fingerprint"),
        pending_count=_safe_pending_count(),
        target_count=target_count,
        full_scan_recommended=full_scan_recommended,
        recommendation_reasons=recommendation_reasons or [],
    )


def _update_scan_target_count(report: dict, target_count: int, config: dict = None) -> None:
    if not report.get("started_at"):
        return
    report["target_count"] = max(0, int(target_count or 0))
    report["finished_at"] = datetime.now().astimezone().isoformat()
    recommendation = scan_recommendation(config, current_scan=report)
    recommendation_reasons = set(report.get("recommendation_reasons") or [])
    recommendation_reasons.update(recommendation.get("reasons") or [])
    report["full_scan_recommended"] = bool(recommendation_reasons)
    report["recommendation_reasons"] = sorted(recommendation_reasons)
    _persist_scan_metadata(
        report,
        status="complete",
        target_count=target_count,
        full_scan_recommended=report["full_scan_recommended"],
        recommendation_reasons=report["recommendation_reasons"],
    )
    _write_scan_report(report)


def _record_scan_failure(scan_id: str, mode: str, started_at: str, config: dict) -> None:
    try:
        record_sidebar_scan(
            scan_id,
            mode,
            "failed",
            started_at=started_at,
            finished_at=datetime.now().astimezone().isoformat(),
            filter_fingerprint=filter_fingerprint(config),
            pending_count=_safe_pending_count(),
            full_scan_recommended=True,
            recommendation_reasons=["previous_scan_incomplete"],
        )
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        pass


def _safe_pending_count():
    try:
        return sidebar_pending_count()
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        return None


def _write_scan_report(report: dict) -> dict:
    report_path = DIAGNOSTICS_DIR / f"{report['scan_id']}.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_path"] = str(report_path)
    return report


def command_sync_status() -> int:
    print(json.dumps(archive_job_status(), ensure_ascii=False, indent=2))
    return 0


def command_export() -> int:
    results = export_completed()
    print(
        json.dumps(
            {"exported": len(results), "directory": str(EXPORTS_DIR)}, ensure_ascii=False, indent=2
        )
    )
    return 0


def command_repair_time() -> int:
    print(json.dumps(repair_time_context(), ensure_ascii=False, indent=2))
    return 0


def command_status() -> int:
    print(json.dumps(database_status(), ensure_ascii=False, indent=2))
    return 0


def command_pipeline_log(run_limit: int = 20, event_limit: int = 100) -> int:
    from .gui_database import pipeline_log_snapshot

    print(
        json.dumps(
            pipeline_log_snapshot(run_limit, event_limit),
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def command_gui(open_browser: bool = True) -> int:
    from .gui import run

    return run(open_browser=open_browser)


def command_handoff_replay_delivered(limit: int) -> int:
    ensure_layout()
    result = replay_publish_delivered(limit=limit)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not result["failed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
