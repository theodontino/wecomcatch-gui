import argparse
import json
import platform
import shutil
import subprocess
import sys
from datetime import datetime

from . import __version__
from .accessibility import conversation_candidates_from_rows, inspect, inspect_conversation_scan
from .config import load_config
from .control import WeComControlLease
from .database import (
    detect_and_mark_stale,
    initialize,
    record_scan,
    repair_time_context,
    scan_coverage,
)
from .database import (
    status as database_status,
)
from .exporting import export_completed
from .filtering import annotate_candidates
from .handoff import replay_publish_delivered
from .jobs import archive_job_status, start_archive_pending_job, unfinished_target_ids
from .openclaw import summarize_archive
from .paths import (
    DATABASE_PATH,
    DIAGNOSTICS_DIR,
    EXPORTS_DIR,
    PROJECT_ROOT,
    ensure_layout,
)
from .windowing import normalize_wecom_window, restore_wecom_window

MIN_FULL_SCAN_COVERAGE = 0.50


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
    summarize_parser = subparsers.add_parser("summarize", help="summarize one export")
    summarize_parser.add_argument("conversation_id")
    subparsers.add_parser("repair-time", help="repair missing absolute message timestamps")
    subparsers.add_parser("status", help="show database status")
    pipeline_log_parser = subparsers.add_parser(
        "pipeline-log",
        help="show privacy-safe GUI pipeline runs and events",
    )
    pipeline_log_parser.add_argument("--runs", type=int, default=20)
    pipeline_log_parser.add_argument("--events", type=int, default=100)
    gui_parser = subparsers.add_parser("gui", help="start the local WeComCatch GUI")
    gui_parser.add_argument("--no-browser", action="store_true")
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
            "summarize": lambda: command_summarize(args.conversation_id),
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
    current_job = archive_job_status()
    if current_job.get("job_status") == "running":
        current_job["already_running"] = True
        print(json.dumps(current_job, ensure_ascii=False, indent=2))
        return 0

    with WeComControlLease.acquire(PROJECT_ROOT.name) as control_lease:
        config = load_config()
        scan = _run_full_sidebar_scan(config)
        changes = detect_and_mark_stale(scan["scan_id"])
        observed_ids = set(scan["observed_ids"])
        retry_ids = [
            conversation_id
            for conversation_id in unfinished_target_ids()
            if conversation_id in observed_ids
        ]
        target_ids = list(
            dict.fromkeys(
                scan["new_registration_ids"]
                + [item["id"] for item in changes["stale_conversations"]]
                + retry_ids
            )
        )

        result = {
            "mode": "full_sidebar_absolute_time_sync",
            "scan": {
                key: value
                for key, value in scan.items()
                if key not in {"observed_ids", "new_registration_ids"}
            },
            "changes": changes,
            "retry_ids": retry_ids,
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


def _run_full_sidebar_scan(config: dict) -> dict:
    initialize()
    scan_id = f"full-sidebar-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    window_state = normalize_wecom_window(config)
    try:
        scan_settings = config.get("sidebar_scan", {})
        _diagnostic_path, payload = inspect_conversation_scan(
            config["application_names"],
            settle_seconds=float(scan_settings.get("settle_seconds", 0.08)),
            overlap_rows=int(scan_settings.get("overlap_rows", 2)),
        )
    finally:
        restore_wecom_window(window_state, config)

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

    if source_total_row_count:
        raw_coverage = len(rows_by_index) / source_total_row_count
        if raw_coverage < MIN_FULL_SCAN_COVERAGE:
            raise RuntimeError(
                "full sidebar scan incomplete: "
                f"observed {len(rows_by_index)} of {source_total_row_count} rows "
                f"({raw_coverage:.1%})"
            )

    payload = {"rows": [rows_by_index[index] for index in sorted(rows_by_index)]}
    candidates = annotate_candidates(conversation_candidates_from_rows(payload), config)
    scan_result = record_scan(candidates, scan_id)
    observed_ids = {candidate["id"] for candidate in candidates}
    included_ids = {
        candidate["id"] for candidate in candidates if not candidate["archive_filter"]["excluded"]
    }
    new_registration_ids = scan_result.get("new_registration_ids", [])

    coverage = scan_coverage(scan_id)
    new_registration_ids = [
        conversation_id
        for conversation_id in new_registration_ids
        if conversation_id in included_ids
    ]
    report = {
        "scan_id": scan_id,
        "rounds": rounds,
        "raw_row_count": len(rows_by_index),
        "source_total_row_count": source_total_row_count,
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
    }
    report_path = DIAGNOSTICS_DIR / f"{scan_id}.json"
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


def command_summarize(conversation_id: str) -> int:
    config = load_config()
    archive_path = EXPORTS_DIR / "conversations" / conversation_id / "archive.md"
    if not archive_path.exists():
        raise RuntimeError("export the conversation before summarizing it")
    output_path = archive_path.parent / "summary.md"
    result = summarize_archive(str(archive_path), str(output_path), config["openclaw"])
    print(
        json.dumps(
            {"conversation_id": conversation_id, "summary": result["output"]},
            ensure_ascii=False,
            indent=2,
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
