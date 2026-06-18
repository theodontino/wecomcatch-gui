import argparse
import json
import platform
import shutil
import subprocess
import sys
from datetime import datetime

from . import __version__
from .accessibility import (
    conversation_candidates,
    conversation_candidates_from_rows,
    inspect,
    inspect_conversations,
)
from .batch import archive_pending
from .config import load_config
from .database import detect_and_mark_stale, initialize, merge_messages, rebuild_messages_from_snapshots, record_scan, repair_time_context, replace_discovered_conversations, scan_coverage, status as database_status
from .directions import classify_current_directions
from .extraction import extract_current_conversation
from .exporting import export_completed, refresh_time_context_from_captures
from .filtering import annotate_candidates
from .history import archive_current_history, load_current_to_top
from .jobs import archive_job_status, start_archive_pending_job
from .layout import analyze_layout
from .navigation import scroll_message_history, select_existing_conversation
from .openclaw import summarize_archive
from .planning import bootstrap_plan
from .workflow import archive_conversation_row
from .paths import CONVERSATIONS_DIR, DATABASE_PATH, DIAGNOSTICS_DIR, EXPORTS_DIR, PROJECT_ROOT, RUNS_DIR, ensure_layout


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="wecomcatch")
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("init", help="initialize local directories and database")
    subparsers.add_parser("doctor", help="check the local macOS environment")
    subparsers.add_parser("inspect", help="dump the WeCom Accessibility tree")
    subparsers.add_parser("scan-sessions", help="extract conversation candidates")
    subparsers.add_parser("analyze-layout", help="identify safe and prohibited UI regions")
    subparsers.add_parser("extract-current", help="passively extract the selected conversation")
    select_parser = subparsers.add_parser("select-row", help="select an existing conversation row only")
    select_parser.add_argument("row", type=int)
    scroll_parser = subparsers.add_parser("scroll-messages", help="set guarded message-history scroll position")
    scroll_parser.add_argument("value", type=float)
    subparsers.add_parser("plan-bootstrap", help="create a no-action full archive plan")
    subparsers.add_parser("rebuild-message-index", help="rebuild message index from captured JSONL")
    subparsers.add_parser("archive-current-history", help="archive all loadable history for selected conversation")
    subparsers.add_parser("load-current-to-top", help="fast-load older history for selected conversation")
    subparsers.add_parser("classify-current-directions", help="classify incoming/outgoing messages page by page")
    archive_row_parser = subparsers.add_parser("archive-row", help="archive one existing conversation row and restore selection")
    archive_row_parser.add_argument("row", type=int)
    pending_parser = subparsers.add_parser("archive-pending", help="archive pending conversations with resume support")
    pending_parser.add_argument("--limit", type=int, default=1, help="0 means all pending conversations")
    pending_bg_parser = subparsers.add_parser("archive-pending-bg", help="start a background pending archive job")
    pending_bg_parser.add_argument("--limit", type=int, default=1, help="0 means all pending conversations")
    subparsers.add_parser("archive-job-status", help="show background archive job status")
    subparsers.add_parser("export-completed", help="export completed conversations to JSONL and Markdown")
    subparsers.add_parser("refresh-time-context", help="restore time separators from captured JSONL")
    summarize_parser = subparsers.add_parser("summarize", help="summarize one exported conversation with OpenClaw")
    summarize_parser.add_argument("conversation_id")
    scan_coverage_parser = subparsers.add_parser("scan-coverage", help="show scan coverage report")
    scan_coverage_parser.add_argument("--scan-id", default=None, help="scan id to report on (default: latest)")
    subparsers.add_parser("scan-full-sidebar", help="full sidebar scan: refresh registry without archiving")
    incremental_parser = subparsers.add_parser("check-incremental", help="detect conversations with new messages and mark them pending")
    incremental_parser.add_argument("--auto", action="store_true", help="automatically run scan-sessions and archive-pending after marking")
    subparsers.add_parser("repair-time-context", help="resolve relative time_context to absolute sent_at for all existing messages")
    subparsers.add_parser("status", help="show archive state")
    args = parser.parse_args(argv)

    try:
        return {
            "init": command_init,
            "doctor": command_doctor,
            "inspect": command_inspect,
            "scan-sessions": command_scan_sessions,
            "analyze-layout": command_analyze_layout,
            "extract-current": command_extract_current,
            "select-row": lambda: command_select_row(args.row),
            "scroll-messages": lambda: command_scroll_messages(args.value),
            "plan-bootstrap": command_plan_bootstrap,
            "rebuild-message-index": command_rebuild_message_index,
            "archive-current-history": command_archive_current_history,
            "load-current-to-top": command_load_current_to_top,
            "classify-current-directions": command_classify_current_directions,
            "archive-row": lambda: command_archive_row(args.row),
            "archive-pending": lambda: command_archive_pending(args.limit),
            "archive-pending-bg": lambda: command_archive_pending_bg(args.limit),
            "archive-job-status": command_archive_job_status,
            "export-completed": command_export_completed,
            "refresh-time-context": command_refresh_time_context,
            "scan-coverage": lambda: command_scan_coverage(args.scan_id),
            "scan-full-sidebar": command_scan_full_sidebar,
            "summarize": lambda: command_summarize(args.conversation_id),
            "check-incremental": lambda: command_check_incremental(args.auto),
            "repair-time-context": command_repair_time_context,
            "status": command_status,
        }[args.command]()
    except (RuntimeError, OSError, json.JSONDecodeError) as error:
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


def command_inspect() -> int:
    config = load_config()
    path, payload = inspect(
        config["application_names"],
        config["accessibility_max_depth"],
        config["accessibility_max_children"],
    )
    print(f"Application: {payload.get('application') or 'not found'}")
    print(f"Accessibility trusted: {payload.get('trusted')}")
    if payload.get("error"):
        print(f"Notice: {payload['error']}")
    print(f"Snapshot: {path}")
    return 0 if payload.get("tree") else 2


def command_scan_sessions() -> int:
    result = _run_session_scan()
    _print_session_scan(result)
    return 0 if result["candidates"] else 2


def _run_session_scan(config: dict = None) -> dict:
    initialize()
    config = config or load_config()
    snapshot_path, payload = inspect_conversations(config["application_names"])
    candidates = annotate_candidates(conversation_candidates_from_rows(payload), config)
    scan_result = record_scan(candidates)
    coverage = scan_coverage(scan_result["scan_id"])
    result_path = DIAGNOSTICS_DIR / f"{scan_result['scan_id']}.json"
    result = {
        "source_snapshot": str(snapshot_path),
        "count": len(candidates),
        "excluded_count": sum(candidate["archive_filter"]["excluded"] for candidate in candidates),
        "scan": scan_result,
        "coverage": coverage,
        "candidates": candidates,
    }
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    result["result_path"] = str(result_path)
    return result


def _print_session_scan(result: dict) -> None:
    scan_result = result["scan"]
    coverage = result["coverage"]
    print(f"Scan: {scan_result['scan_id']}")
    print(f"  Observed:                {coverage['observed_this_scan']}")
    print(f"  Registry total:          {coverage['registry_total']}")
    print(f"  Missing from registry:   {coverage['missing_from_registry']}")
    print(f"  New registrations:       {scan_result['new_registrations']}")
    print(f"  Filtered:                {coverage['filtered_count']}")


def command_scan_coverage(scan_id: str = None) -> int:
    initialize()
    if scan_id is None:
        from .database import connect
        with connect() as connection:
            row = connection.execute(
                "SELECT scan_id FROM conversation_observations GROUP BY scan_id ORDER BY MAX(observed_at) DESC LIMIT 1"
            ).fetchone()
            if row is None:
                print("No scans recorded yet")
                return 2
            scan_id = row[0]
    coverage = scan_coverage(scan_id)
    print(f"Coverage report for: {scan_id}")
    print(f"  Observed this scan:     {coverage['observed_this_scan']}")
    print(f"  Registry total:         {coverage['registry_total']}")
    print(f"  Missing from registry:  {coverage['missing_from_registry']}")
    print(f"  Filtered:               {coverage['filtered_count']}")
    return 0


def command_scan_full_sidebar() -> int:
    import time
    initialize()
    config = load_config()
    scan_id = f"full-sidebar-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    from .navigation import get_conversation_scroll, scroll_conversation_list
    original_position = get_conversation_scroll(config["application_names"])

    # Start from top of sidebar
    scroll_conversation_list(0.0, config["application_names"])
    time.sleep(0.5)

    all_seen = set()
    rounds = 0
    stable_rounds = 0
    max_rounds = 60
    scroll_step = 0.06
    max_stable = 3  # stop after this many consecutive rounds with no new IDs
    bottom_threshold = 0.98
    try:
        while rounds < max_rounds:
            _, payload = inspect_conversations(config["application_names"])
            candidates = annotate_candidates(
                conversation_candidates_from_rows(payload), config
            )
            record_scan(candidates, scan_id)
            round_ids = {c["id"] for c in candidates}
            new_ids = round_ids - all_seen
            current_position = get_conversation_scroll(config["application_names"])
            if new_ids:
                all_seen.update(new_ids)
                stable_rounds = 0
            else:
                if current_position >= bottom_threshold:
                    stable_rounds += 1
                else:
                    stable_rounds = 0
                if (
                    current_position >= bottom_threshold
                    and stable_rounds >= max_stable
                    and rounds > 3
                ):
                    break
            rounds += 1
            if rounds >= max_rounds:
                break
            scroll_conversation_list(
                min(1.0, scroll_step * rounds), config["application_names"]
            )
            time.sleep(0.4)
    finally:
        try:
            scroll_conversation_list(original_position, config["application_names"])
        except Exception:
            pass
    coverage = scan_coverage(scan_id)
    print(f"Full sidebar scan: {scan_id}")
    print(f"  Rounds:                  {rounds}")
    print(f"  Registry total:          {coverage['registry_total']}")
    print(f"  Observed:                {coverage['observed_this_scan']}")
    print(f"  Missing from registry:   {coverage['missing_from_registry']}")
    print(f"  Unique in scan:          {len(all_seen)}")
    print(f"  Filtered:                {coverage['filtered_count']}")
    return 0


def command_analyze_layout() -> int:
    config = load_config()
    snapshot_path, payload = inspect(
        config["application_names"],
        config["accessibility_max_depth"],
        config["accessibility_max_children"],
    )
    report = analyze_layout(payload)
    report["source_snapshot"] = str(snapshot_path)
    result_path = DIAGNOSTICS_DIR / f"layout-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    result_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"Report: {result_path}")
    return 0 if report.get("conversation_table") and report.get("message_table") else 2


def command_extract_current() -> int:
    initialize()
    config = load_config()
    snapshot_path, payload = inspect(
        config["application_names"],
        config["accessibility_max_depth"],
        config["accessibility_max_children"],
    )
    result = extract_current_conversation(payload, str(snapshot_path))
    conversation = result["conversation"]
    directory = CONVERSATIONS_DIR / conversation["id"]
    directory.mkdir(parents=True, exist_ok=True)
    output_path = directory / f"snapshot-{datetime.now().strftime('%Y%m%d-%H%M%S')}.jsonl"
    with output_path.open("w", encoding="utf-8") as handle:
        for message in result["messages"]:
            handle.write(json.dumps(message, ensure_ascii=False) + "\n")
    merge_result = merge_messages(result["messages"])
    type_counts = {}
    direction_counts = {}
    for message in result["messages"]:
        type_counts[message["message_type"]] = type_counts.get(message["message_type"], 0) + 1
        direction_counts[message["direction"]] = direction_counts.get(message["direction"], 0) + 1
    print(json.dumps({
        "conversation_id": conversation["id"],
        "message_count": len(result["messages"]),
        "merge": merge_result,
        "type_counts": type_counts,
        "direction_counts": direction_counts,
        "output": str(output_path),
    }, ensure_ascii=False, indent=2))
    return 0


def command_select_row(row: int) -> int:
    config = load_config()
    result = select_existing_conversation(row, config["application_names"])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def command_scroll_messages(value: float) -> int:
    config = load_config()
    result = scroll_message_history(value, config["application_names"])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def command_plan_bootstrap() -> int:
    config = load_config()
    snapshot_path, payload = inspect(
        config["application_names"],
        config["accessibility_max_depth"],
        config["accessibility_max_children"],
    )
    plan = bootstrap_plan(payload, config)
    plan["source_snapshot"] = str(snapshot_path)
    result_path = RUNS_DIR / f"bootstrap-plan-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    result_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "task_count": plan["task_count"],
        "ignored_count": plan["ignored_count"],
        "unread_risk_count": plan["unread_risk_count"],
        "original_selected_row": plan["original_selected_row"],
        "may_change_read_state": plan["may_change_read_state"],
        "plan": str(result_path),
    }, ensure_ascii=False, indent=2))
    return 0


def command_rebuild_message_index() -> int:
    snapshots = []
    for path in sorted(CONVERSATIONS_DIR.glob("*/snapshot-*.jsonl")):
        messages = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
        if messages:
            snapshots.append(messages)
    result = rebuild_messages_from_snapshots(snapshots)
    print(json.dumps({"snapshots": len(snapshots), "merge": result}, ensure_ascii=False, indent=2))
    return 0


def command_archive_current_history() -> int:
    report = archive_current_history(load_config())
    totals = {"inserted": 0, "updated": 0, "matched": 0}
    for capture in report["captures"]:
        for key in totals:
            totals[key] += capture["merge"][key]
    print(json.dumps({
        "conversation_id": report["conversation_id"],
        "status": report["status"],
        "captures": len(report["captures"]),
        "merge_totals": totals,
        "restored_scroll": report.get("restored_scroll"),
        "report": report["report_path"],
    }, ensure_ascii=False, indent=2))
    return 0 if report["status"] in {"complete", "client_limit"} else 2


def command_load_current_to_top() -> int:
    report = load_current_to_top(load_config())
    print(json.dumps({
        "conversation_id": report.get("conversation_id"),
        "status": report["status"],
        "rounds": len(report["rounds"]),
        "loaded_rounds": sum(item["history_loaded"] for item in report["rounds"]),
        "final_message_count": report.get("final_message_count"),
        "restored_scroll": report.get("restored_scroll"),
        "report": report["report_path"],
    }, ensure_ascii=False, indent=2))
    return 0 if report["status"] in {"complete", "client_limit"} else 2


def command_classify_current_directions() -> int:
    report = classify_current_directions(load_config())
    print(json.dumps({
        "conversation_id": report["conversation_id"],
        "status": report["status"],
        "pages": report["page_count"],
        "covered_source_rows": report.get("covered_source_rows"),
        "direction_counts": report.get("direction_counts"),
        "restored_scroll": report.get("restored_scroll"),
        "report": report["report_path"],
    }, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "complete" else 2


def command_archive_row(row: int) -> int:
    report = archive_conversation_row(row, load_config())
    print(json.dumps({
        "conversation_id": report.get("conversation_id"),
        "status": report["status"],
        "target_row": report["target_row"],
        "restored_row": report.get("restored_row"),
        "direction_counts": report.get("direction_counts"),
        "report": report["report_path"],
    }, ensure_ascii=False, indent=2))
    return 0 if report["status"] in {"complete", "client_limit"} else 2


def command_archive_pending(limit: int) -> int:
    if limit < 0:
        raise RuntimeError("limit must be zero or positive")
    report = archive_pending(limit, load_config())
    print(json.dumps({
        "status": report["status"],
        "task_count": report["task_count"],
        "completed": sum(item["status"] in {"complete", "client_limit"} for item in report["tasks"]),
        "failed": sum(item["status"] == "failed" for item in report["tasks"]),
        "report": report["report_path"],
    }, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "complete" else 2


def command_archive_pending_bg(limit: int) -> int:
    print(json.dumps(start_archive_pending_job(limit), ensure_ascii=False, indent=2))
    return 0


def command_archive_job_status() -> int:
    print(json.dumps(archive_job_status(), ensure_ascii=False, indent=2))
    return 0


def command_export_completed() -> int:
    results = export_completed()
    print(json.dumps({
        "conversation_count": len(results),
        "message_count": sum(item["message_count"] for item in results),
        "exports": results,
    }, ensure_ascii=False, indent=2))
    return 0


def command_refresh_time_context() -> int:
    print(json.dumps(refresh_time_context_from_captures(), ensure_ascii=False, indent=2))
    return 0


def command_summarize(conversation_id: str) -> int:
    config = load_config()
    directory = EXPORTS_DIR / "conversations" / conversation_id
    archive_path = directory / "archive.md"
    if not archive_path.exists():
        raise RuntimeError("export the conversation before summarizing it")
    output_path = directory / "summary.md"
    result = summarize_archive(
        str(archive_path), str(output_path), config["openclaw"]
    )
    print(json.dumps({"conversation_id": conversation_id, "summary": result["output"]}, ensure_ascii=False, indent=2))
    return 0


def command_check_incremental(auto_mode: bool = False) -> int:
    target_ids = []
    if auto_mode:
        print("--- Step 1: scan-sessions ---")
        config = load_config()
        scan_result = _run_session_scan(config)
        _print_session_scan(scan_result)
        if not scan_result["candidates"]:
            return 2
        target_ids.extend(scan_result["scan"].get("new_registration_ids", []))
    print("--- Checking stale conversations ---")
    report = detect_and_mark_stale()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    target_ids.extend(item["id"] for item in report["stale_conversations"])
    target_ids = list(dict.fromkeys(target_ids))
    if auto_mode and target_ids:
        print("--- Step 3: archive-pending ---")
        result = archive_pending(0, config, conversation_ids=target_ids)
        print(json.dumps({
            "archive_status": result["status"],
            "task_count": result["task_count"],
            "target_conversation_ids": target_ids,
            "completed": sum(item.get("status") in {"complete", "client_limit"} for item in result["tasks"]),
            "failed": sum(item.get("status") == "failed" for item in result["tasks"]),
        }, ensure_ascii=False, indent=2))
    return 0


def command_repair_time_context() -> int:
    print("Repairing time_context for all existing messages...")
    report = repair_time_context()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def command_status() -> int:
    print(json.dumps(database_status(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
