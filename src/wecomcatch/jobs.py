import json
import os
import signal
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .config import load_config
from .control import update_inherited_lease_owner
from .database import status as database_status
from .paths import JOBS_DIR, PROJECT_ROOT, RUNS_DIR, ensure_layout

ACTIVE_JOB_PATH = JOBS_DIR / "active-archive-job.json"


def start_archive_pending_job(
    limit: int = 0,
    conversation_ids=None,
    mode: str = "sync",
    control_lock_fd: int = None,
) -> dict:
    if limit < 0:
        raise RuntimeError("limit must be zero or positive")
    ensure_layout()
    active = _read_json(ACTIVE_JOB_PATH)
    if active and _pid_running(active.get("pid")):
        current = archive_job_status(active)
        current["already_running"] = True
        return current

    job_id = f"archive-pending-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    log_path = JOBS_DIR / f"{job_id}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        "-m",
        "wecomcatch.worker",
        "--limit",
        str(limit),
    ]
    target_ids = list(dict.fromkeys(conversation_ids or []))
    target_path = None
    if target_ids:
        target_path = JOBS_DIR / f"{job_id}-targets.json"
        _write_json(target_path, {"conversation_ids": target_ids})
        command.extend(["--target-file", str(target_path)])
    with log_path.open("ab") as log_handle:
        process = subprocess.Popen(
            command,
            cwd=str(PROJECT_ROOT),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            pass_fds=(control_lock_fd,) if control_lock_fd is not None else (),
        )
    if control_lock_fd is not None:
        update_inherited_lease_owner(control_lock_fd, process.pid, PROJECT_ROOT.name)
    meta = {
        "job_id": job_id,
        "mode": mode,
        "limit": limit,
        "target_count": len(target_ids),
        "target_file": str(target_path) if target_path else None,
        "pid": process.pid,
        "command": command,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "log_path": str(log_path),
        "safety_mode": "no_outbound_communication",
    }
    _write_json(ACTIVE_JOB_PATH, meta)
    _write_json(JOBS_DIR / f"{job_id}.json", meta)
    result = archive_job_status(meta)
    result["started"] = True
    return result


def archive_job_status(meta: dict = None) -> dict:
    ensure_layout()
    meta = meta or _read_json(ACTIVE_JOB_PATH)
    db = database_status()
    if not meta:
        return {
            "job_status": "idle",
            "decision": "start_when_user_requests_archive",
            "database": db,
        }

    running = _pid_running(meta.get("pid"))
    report = _latest_batch_report(meta)
    summary = _summarize_report(report)
    monitor = load_config().get("job_monitor", {})
    poll_seconds = int(monitor.get("poll_seconds", 600))
    default_seconds = int(monitor.get("default_seconds_per_conversation", 240))
    estimate = _estimate(meta, summary, db, default_seconds, running)
    decision = _decision(running, summary, db, meta)
    result = {
        "job_id": meta.get("job_id"),
        "job_status": "running" if running else "exited",
        "pid": meta.get("pid"),
        "started_at": meta.get("started_at"),
        "log_path": meta.get("log_path"),
        "report_path": str(report["path"]) if report else None,
        "batch": summary,
        "database": db,
        "estimate": estimate,
        "poll_after_seconds": poll_seconds,
        "target_count": int(meta.get("target_count") or 0),
        "target_file": meta.get("target_file"),
        "decision": decision,
        "safety_mode": "no_outbound_communication",
    }
    if report and meta.get("report_path") != str(report["path"]):
        meta = {**meta, "report_path": str(report["path"])}
        _write_json(ACTIVE_JOB_PATH, meta)
        _write_json(JOBS_DIR / f"{meta['job_id']}.json", meta)
    return result


def stop_archive_job(job_id: str) -> dict:
    """Request termination of the exact active archive worker process group."""
    meta = _read_json(ACTIVE_JOB_PATH)
    if not meta or meta.get("job_id") != job_id:
        raise RuntimeError("archive job is no longer active")
    pid = meta.get("pid")
    if not isinstance(pid, int) or pid <= 1:
        raise RuntimeError("archive job has no valid process identifier")
    if not _pid_running(pid):
        return {**archive_job_status(meta), "stop_requested": False}
    try:
        os.killpg(pid, signal.SIGINT)
    except ProcessLookupError:
        pass
    except (PermissionError, OSError) as error:
        raise RuntimeError("archive job could not be stopped") from error
    return {**archive_job_status(meta), "stop_requested": True}


def unfinished_target_ids(meta: dict = None) -> list:
    """Return unfinished ids from the most recent targeted sync job."""
    meta = meta or _read_json(ACTIVE_JOB_PATH)
    if not meta or meta.get("mode") != "sync" or not meta.get("target_file"):
        return []
    target_payload = _read_json(Path(meta["target_file"])) or {}
    target_ids = target_payload.get("conversation_ids") or []
    report = _latest_batch_report(meta)
    if not report:
        return list(dict.fromkeys(target_ids))
    completed = {
        task.get("conversation_id")
        for task in report["payload"].get("tasks") or []
        if task.get("status") in {"complete", "client_limit"}
    }
    return [conversation_id for conversation_id in target_ids if conversation_id not in completed]


def unstarted_target_ids(meta: dict = None) -> list:
    """Return target ids that the previous worker never reached before stopping."""
    meta = meta or _read_json(ACTIVE_JOB_PATH)
    if not meta or meta.get("mode") != "sync" or not meta.get("target_file"):
        return []
    target_payload = _read_json(Path(meta["target_file"])) or {}
    target_ids = target_payload.get("conversation_ids") or []
    report = _latest_batch_report(meta)
    if not report:
        return list(dict.fromkeys(target_ids))
    attempted = {
        task.get("conversation_id")
        for task in report["payload"].get("tasks") or []
        if task.get("conversation_id")
    }
    return [conversation_id for conversation_id in target_ids if conversation_id not in attempted]


def _summarize_report(report: dict) -> dict:
    if not report:
        return {
            "status": None,
            "task_count": 0,
            "completed": 0,
            "failed": 0,
            "partial": 0,
            "running": 0,
            "remaining": None,
        }
    payload = report["payload"]
    tasks = payload.get("tasks") or []
    completed = sum(item.get("status") in {"complete", "client_limit"} for item in tasks)
    failed = sum(item.get("status") == "failed" for item in tasks)
    partial = sum(item.get("status") == "partial" for item in tasks)
    running = sum(item.get("status") == "running" for item in tasks)
    running_tasks = [
        {
            "conversation_id": item.get("conversation_id"),
            "row_index": item.get("row_index"),
            "report": item.get("report"),
        }
        for item in tasks
        if item.get("status") == "running"
    ]
    task_count = int(payload.get("task_count") or len(tasks))
    remaining = max(0, task_count - completed - failed - partial)
    return {
        "status": payload.get("status"),
        "task_count": task_count,
        "completed": completed,
        "failed": failed,
        "partial": partial,
        "running": running,
        "running_tasks": running_tasks,
        "remaining": remaining,
        "ignored": len(payload.get("ignored") or []),
    }


def _estimate(meta: dict, summary: dict, db: dict, default_seconds: int, running: bool) -> dict:
    started_at = _parse_time(meta.get("started_at"))
    elapsed = max(0, (datetime.now(timezone.utc) - started_at).total_seconds()) if started_at else 0
    pending_count = int((db.get("conversations") or {}).get("pending", 0))
    task_count = summary.get("task_count") or int(meta.get("target_count") or 0) or pending_count
    completed = int(summary.get("completed") or 0)
    failed = int(summary.get("failed") or 0)
    partial = int(summary.get("partial") or 0)
    done = completed + failed + partial
    remaining = summary.get("remaining")
    if remaining is None:
        remaining = max(0, task_count - done)
    if not running and summary.get("status") == "complete" and pending_count > 0:
        remaining = pending_count
    if done > 0:
        seconds_per_task = elapsed / done
        source = "observed_current_job"
    else:
        seconds_per_task = default_seconds
        source = "configured_default"
    remaining_seconds = int(seconds_per_task * remaining)
    return {
        "source": source,
        "elapsed_seconds": int(elapsed),
        "seconds_per_conversation": int(seconds_per_task),
        "remaining_conversations": int(remaining),
        "remaining_seconds": remaining_seconds,
        "remaining_minutes": round(remaining_seconds / 60, 1),
    }


def _decision(running: bool, summary: dict, db: dict, meta: dict = None) -> str:
    if running:
        return "continue_waiting_and_poll"
    if summary.get("status") == "running" or summary.get("running"):
        return "review_incomplete_batch_before_restart"
    if summary.get("status") == "complete":
        if (meta or {}).get("mode") == "sync":
            return "run_export_next"
        pending = int((db.get("conversations") or {}).get("pending", 0))
        if pending > 0:
            return "start_next_archive_pending"
        return "run_export_next"
    if summary.get("failed") or summary.get("partial") or summary.get("status") == "partial":
        return "review_failures_before_restart"
    if summary.get("status") is None:
        return "process_exited_without_batch_report"
    return "inspect_status_before_next_step"


def _latest_batch_report(meta: dict) -> dict:
    explicit = meta.get("report_path")
    if explicit:
        path = Path(explicit)
        if path.exists():
            return {"path": path, "payload": _read_json(path)}
    started_at = _parse_time(meta.get("started_at"))
    candidates = []
    for path in RUNS_DIR.glob("batch-*.json"):
        if started_at:
            modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
            if modified < started_at:
                continue
        payload = _read_json(path)
        if payload:
            candidates.append((path.stat().st_mtime, path, payload))
    if not candidates:
        return None
    _, path, payload = max(candidates, key=lambda item: item[0])
    return {"path": path, "payload": payload}


def _pid_running(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _parse_time(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
