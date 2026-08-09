import json
from datetime import datetime, timezone

from .accessibility import (
    conversation_candidates_from_rows,
    inspect_conversations,
    resolve_conversation_candidate,
)
from .config import load_config
from .database import pending_conversations, set_conversation_status, update_conversation_row_index
from .filtering import annotate_candidates, conversation_filter
from .navigation import select_existing_conversation
from .paths import RUNS_DIR
from .unread import RestoreUnreadError, restore_conversation_unread, restore_unread_requested
from .windowing import normalize_wecom_window, restore_wecom_window
from .workflow import archive_conversation_row


def _scan_candidates(config: dict) -> tuple:
    path, payload = inspect_conversations(config["application_names"])
    candidates = conversation_candidates_from_rows(payload)
    return path, annotate_candidates(candidates, config)


def archive_pending(limit: int = 1, config: dict = None, conversation_ids=None) -> dict:
    config = config or load_config()
    pending = pending_conversations(0)
    target_ids = set(conversation_ids or [])
    if target_ids:
        pending = [task for task in pending if task["id"] in target_ids]
    ignored = []
    tasks = []
    for task in pending:
        filter_result = conversation_filter(task, config)
        if filter_result["excluded"]:
            set_conversation_status(task["id"], "ignored")
            ignored.append({"conversation_id": task["id"], "reason": filter_result["reason"]})
        else:
            tasks.append(task)
    if limit > 0:
        tasks = tasks[:limit]
    report = {
        "run_id": f"batch-{datetime.now().strftime('%Y%m%d-%H%M%S')}",
        "mode": "bootstrap_pending_conversations",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "requested_limit": limit,
        "requested_conversation_ids": sorted(target_ids),
        "task_count": len(tasks),
        "ignored": ignored,
        "tasks": [],
        "status": "running",
        "safety_mode": "no_outbound_communication",
    }
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = RUNS_DIR / f"{report['run_id']}.json"
    report["report_path"] = str(report_path)
    _persist(report)

    candidates = []
    original_conversation = None
    window_state = None

    consecutive_navigation_failures = 0
    max_consecutive_navigation_failures = int(
        config.get("batch", {}).get("max_consecutive_navigation_failures", 5)
    )
    restore_unread_enabled = restore_unread_requested()
    report["restore_unread"] = {
        "enabled": restore_unread_enabled,
        "authorization_version": "restore-unread-v1" if restore_unread_enabled else None,
        "attempted": 0,
        "restored": 0,
        "already_unread": 0,
        "failed": 0,
    }
    try:
        if tasks:
            window_state = normalize_wecom_window(config)
            report["window_normalization"] = window_state
            candidate_path, candidates = _scan_candidates(config)
            report["conversation_index"] = str(candidate_path)
            original_conversation = next(
                (candidate for candidate in candidates if candidate.get("selected")), None
            )
            _persist(report)
        for task in tasks:
            item = {
                "conversation_id": task["id"],
                "row_index": task["row_index"],
                "status": "running",
            }
            report["tasks"].append(item)
            _persist(report)
            unread_restore_target = None
            try:
                child = None
                for attempt in range(2):
                    try:
                        resolved = resolve_conversation_candidate(candidates, task)
                    except RuntimeError as resolve_error:
                        if "not found in current conversation list" not in str(resolve_error):
                            raise
                        resolved = task
                        item["resolve_fallback"] = str(resolve_error)
                    resolved_row = resolved["row_index"]
                    if resolved_row != task["row_index"]:
                        update_conversation_row_index(task["id"], resolved_row)
                        item["resolved_row"] = resolved_row
                    target = {
                        **resolved,
                        "id": task["id"],
                        "identity_hint": task["identity_hint"],
                        "title": task["title"],
                        "subtitle": task.get("subtitle"),
                        "visible_time": task.get("visible_time"),
                        "identity_ambiguous": task.get("identity_ambiguous", False),
                    }
                    unread_restore_target = {
                        "row_index": resolved_row,
                        "expected_title": task["title"],
                        "expected_subtitle": (
                            resolved.get("subtitle") if resolved.get("identity_ambiguous") else None
                        ),
                    }
                    try:
                        child = archive_conversation_row(
                            resolved_row,
                            config,
                            expected_conversation=target,
                            candidate_snapshot=candidates,
                            restore_original=False,
                        )
                        break
                    except RuntimeError as error:
                        stale_row = "changed before selection" in str(
                            error
                        ) or "preview changed before selection" in str(error)
                        if attempt == 0 and stale_row:
                            refreshed_path, candidates = _scan_candidates(config)
                            item["refreshed_conversation_index"] = str(refreshed_path)
                            continue
                        raise
                if child is None or child.get("conversation_id") != task["id"]:
                    raise RuntimeError("selected conversation identity did not match planned task")
                item["status"] = child["status"]
                item["report"] = child["report_path"]
                consecutive_navigation_failures = 0
            except KeyboardInterrupt:
                item["status"] = "partial"
                report["status"] = "partial"
                _persist(report)
                raise
            except Exception as error:
                item["status"] = "failed"
                item["error"] = str(error)
                try:
                    set_conversation_status(task["id"], "failed")
                    item["failure_checkpoint"] = "saved"
                except Exception:
                    item["failure_checkpoint"] = "failed"
                    report["status"] = "partial"
                    report["stopped_reason"] = "failure_checkpoint_unavailable"
                    _persist(report)
                    break
                if _is_structural_navigation_failure(error):
                    consecutive_navigation_failures += 1
                    if consecutive_navigation_failures >= max_consecutive_navigation_failures:
                        report["status"] = "partial"
                        report["stopped_reason"] = "consecutive_navigation_failures"
                        report["stopped_after_consecutive_failures"] = (
                            consecutive_navigation_failures
                        )
                        _persist(report)
                        break
                else:
                    consecutive_navigation_failures = 0
            finally:
                if (
                    restore_unread_enabled
                    and int(task.get("unread_count_hint") or 0) > 0
                    and unread_restore_target is not None
                ):
                    report["restore_unread"]["attempted"] += 1
                    try:
                        restored = restore_conversation_unread(
                            unread_restore_target["row_index"],
                            config["application_names"],
                            expected_title=unread_restore_target["expected_title"],
                            expected_subtitle=unread_restore_target["expected_subtitle"],
                        )
                        result_key = (
                            "already_unread" if restored.get("already_unread") else "restored"
                        )
                        report["restore_unread"][result_key] += 1
                        item["unread_restore"] = result_key
                    except RestoreUnreadError as restore_error:
                        report["restore_unread"]["failed"] += 1
                        item["unread_restore"] = "failed"
                        item["unread_restore_error_code"] = restore_error.code
                        if item.get("status") not in {"failed", "partial"}:
                            item["status"] = "partial"
            _persist(report)
        failures = sum(item["status"] in {"failed", "partial"} for item in report["tasks"])
        report["status"] = "complete" if failures == 0 else "partial"
    finally:
        if original_conversation is not None:
            try:
                restore_path, restore_candidates = _scan_candidates(config)
                restore_candidate = resolve_conversation_candidate(
                    restore_candidates, original_conversation
                )
                select_existing_conversation(
                    restore_candidate["row_index"],
                    config["application_names"],
                    expected_title=restore_candidate["title"],
                    expected_subtitle=(
                        restore_candidate.get("subtitle")
                        if restore_candidate.get("identity_ambiguous")
                        else None
                    ),
                )
                report["restore_conversation_index"] = str(restore_path)
                report["restored_row"] = restore_candidate["row_index"]
            except Exception as restore_error:
                report["restore_error"] = str(restore_error)
        try:
            restore_wecom_window(window_state, config)
        except Exception as window_restore_error:
            report["window_restore_error"] = str(window_restore_error)
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        _persist(report)
    return report


def _is_structural_navigation_failure(error: Exception) -> bool:
    text = str(error)
    return (
        "Conversation row is outside the guarded table" in text
        or "unable to locate conversation after sidebar scroll" in text
        or "Guarded conversation scrollbar not found" in text
    )


def _persist(report):
    from pathlib import Path

    Path(report["report_path"]).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
