"""In-process task registry and SSE event fan-out for the local GUI."""

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .operational import public_task
from .paths import PROJECT_ROOT, RUNS_DIR

_PERSISTED_TASK_FIELDS = (
    "id",
    "command",
    "status",
    "phase",
    "progress",
    "startedAt",
    "finishedAt",
    "error",
    "errorCode",
    "jobId",
    "completedCount",
    "failedCount",
    "failureStrategy",
    "restoreUnreadEnabled",
    "scanMode",
    "observedRows",
    "totalRows",
    "coverageRatio",
    "coverageComplete",
    "stopReason",
    "fullScanRecommended",
    "recommendationReasons",
)
_ACTIVE_TASK_STATUSES = {"queued", "pending", "running"}
_TERMINAL_TASK_RETENTION_SECONDS = 15 * 60
_ARCHIVE_STATUS_INTERVAL_SECONDS = 2.0
_ARCHIVE_STATUS_MAX_CONSECUTIVE_FAILURES = 5


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_task_id(value: object) -> bool:
    if not isinstance(value, str) or not value.startswith("task-"):
        return False
    try:
        uuid.UUID(value.removeprefix("task-"))
    except ValueError:
        return False
    return True


class GuiTaskManager:
    def __init__(
        self,
        storage_dir: Optional[Path] = None,
        terminal_retention_seconds: float = _TERMINAL_TASK_RETENTION_SECONDS,
        archive_status_interval_seconds: float = _ARCHIVE_STATUS_INTERVAL_SECONDS,
    ):
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._events = deque(maxlen=500)
        self._tasks = {}
        self._expiry_timers = {}
        self._sequence = 0
        self._storage_dir = storage_dir or RUNS_DIR / "gui-tasks"
        self._terminal_retention_seconds = max(0.0, terminal_retention_seconds)
        self._archive_status_interval_seconds = max(0.01, archive_status_interval_seconds)
        resumed_jobs = self._load_persisted_tasks()
        for task_id, job_id in resumed_jobs:
            self._start_archive_monitor(task_id, job_id)

    def snapshot(self) -> list:
        with self._lock:
            return sorted(
                [public_task(item) for item in self._tasks.values()],
                key=lambda item: item["startedAt"],
                reverse=True,
            )[:20]

    def start_cli_task(
        self,
        command: str,
        *,
        restore_unread: bool = False,
        scan_mode: Optional[str] = None,
    ) -> dict:
        if command not in {"sync-start", "export"}:
            raise ValueError("unsupported GUI task")
        if scan_mode is not None and scan_mode not in {"quick", "full"}:
            raise ValueError("unsupported sidebar scan mode")
        if command != "sync-start" and scan_mode is not None:
            raise ValueError("scan mode is only valid for sync-start")
        with self._lock:
            if any(
                item["status"] in _ACTIVE_TASK_STATUSES and item["command"] == command
                for item in self._tasks.values()
            ):
                raise ValueError(f"{command} is already running")
            self._remove_terminal_tasks_for_command_locked(command)
            task_id = f"task-{uuid.uuid4()}"
            task = {
                "id": task_id,
                "command": command,
                "status": "running",
                "phase": "starting",
                "progress": 2,
                "startedAt": _now(),
                "finishedAt": None,
                "error": None,
                "errorCode": None,
                "restoreUnreadEnabled": bool(restore_unread) if command == "sync-start" else None,
                "scanMode": scan_mode if command == "sync-start" else None,
            }
            self._tasks[task_id] = task
            self._persist_task_locked(task)
            self._emit_locked("task", dict(task))
        thread = threading.Thread(
            target=self._run_cli_task,
            args=(task_id, command, bool(restore_unread), scan_mode),
            daemon=True,
        )
        thread.start()
        return public_task(task)

    def start_summary_task(
        self,
        conversation_ids: list,
        settings: dict,
        acknowledge_external_data: bool,
        force: bool = False,
        start_date: str = "",
    ) -> dict:
        unique_ids = list(dict.fromkeys(conversation_ids))
        if not unique_ids or len(unique_ids) > 50:
            raise ValueError("summary batch must contain between 1 and 50 conversations")
        with self._lock:
            if any(
                item["status"] == "running" and item["command"] == "summarize-batch"
                for item in self._tasks.values()
            ):
                raise ValueError("a summary batch is already running")
            task_id = f"task-{uuid.uuid4()}"
            task = {
                "id": task_id,
                "command": "summarize-batch",
                "status": "running",
                "phase": "planning",
                "progress": 1,
                "startedAt": _now(),
                "finishedAt": None,
                "error": None,
                "errorCode": None,
                "targetCount": len(unique_ids),
                "completedCount": 0,
                "failedCount": 0,
                "failureStrategy": "continue",
            }
            self._tasks[task_id] = task
            self._persist_task_locked(task)
            self._emit_locked("task", dict(task))
        thread = threading.Thread(
            target=self._run_summary_task,
            args=(
                task_id,
                unique_ids,
                settings,
                acknowledge_external_data,
                force,
                start_date,
            ),
            daemon=True,
        )
        thread.start()
        return public_task(task)

    def _run_cli_task(
        self,
        task_id: str,
        command: str,
        restore_unread: bool = False,
        scan_mode: Optional[str] = None,
    ) -> None:
        self._update(task_id, phase="running", progress=15)
        environment = dict(os.environ)
        source_path = str(PROJECT_ROOT / "src")
        environment["PYTHONPATH"] = source_path + (
            os.pathsep + environment["PYTHONPATH"] if environment.get("PYTHONPATH") else ""
        )
        if command == "sync-start" and restore_unread:
            environment["WECOMCATCH_RESTORE_UNREAD_V1"] = "1"
        else:
            environment.pop("WECOMCATCH_RESTORE_UNREAD_V1", None)
        if command == "sync-start" and scan_mode in {"quick", "full"}:
            environment["WECOMCATCH_SCAN_MODE"] = scan_mode
        else:
            environment.pop("WECOMCATCH_SCAN_MODE", None)
        try:
            result = subprocess.run(
                [sys.executable, "-m", "wecomcatch.cli", command],
                cwd=str(PROJECT_ROOT),
                env=environment,
                text=True,
                capture_output=True,
                timeout=60 * 60 * 6,
            )
            if result.returncode != 0:
                error_code, error_message = self._classify_cli_failure(result.stderr, command)
                self._update(
                    task_id,
                    status="failed",
                    phase="failed",
                    progress=100,
                    error=error_message,
                    errorCode=error_code,
                    finishedAt=_now(),
                )
                return
            try:
                output = json.loads(result.stdout)
            except json.JSONDecodeError:
                output = {"result": "complete"}
            if command == "sync-start":
                self._update(task_id, **self._scan_metadata_from_output(output, scan_mode))
                archive_job = self._archive_job_from_output(output)
                if archive_job and archive_job.get("job_status") == "running":
                    job_id = archive_job.get("job_id")
                    if not isinstance(job_id, str) or not job_id:
                        raise RuntimeError("archive job has no stable identifier")
                    self._update(
                        task_id,
                        jobId=job_id,
                        status="running",
                        phase="归档进程运行中",
                        progress=self._archive_task_progress(archive_job),
                    )
                    self._monitor_archive_job(task_id, job_id)
                    return
            self._update(
                task_id,
                status="complete",
                phase="complete",
                progress=100,
                result=output,
                finishedAt=_now(),
            )
        except subprocess.TimeoutExpired:
            self._update(
                task_id,
                status="failed",
                phase="failed",
                progress=100,
                error="本地任务运行超时，已安全停止",
                errorCode="task_timeout",
                finishedAt=_now(),
            )
        except OSError:
            self._update(
                task_id,
                status="failed",
                phase="failed",
                progress=100,
                error="无法启动本地任务",
                errorCode="task_start_failed",
                finishedAt=_now(),
            )
        except RuntimeError:
            self._update(
                task_id,
                status="failed",
                phase="failed",
                progress=100,
                error="本地任务失败；请刷新状态后重试",
                errorCode="cli_failed",
                finishedAt=_now(),
            )

    @staticmethod
    def _scan_metadata_from_output(output: object, requested_mode: Optional[str]) -> dict:
        if not isinstance(output, dict):
            return {"scanMode": requested_mode or "full"}
        scan = output.get("scan") if isinstance(output.get("scan"), dict) else {}
        observed_rows = scan.get("observed_rows")
        total_rows = scan.get("total_rows")
        coverage_ratio = scan.get("coverage_ratio")
        if coverage_ratio is None and observed_rows is not None and total_rows:
            try:
                coverage_ratio = max(0.0, min(1.0, int(observed_rows) / int(total_rows)))
            except (TypeError, ValueError, ZeroDivisionError):
                coverage_ratio = None
        result = {
            "scanMode": scan.get("mode") or output.get("scan_mode") or requested_mode or "full",
            "observedRows": observed_rows,
            "totalRows": total_rows,
            "coverageRatio": coverage_ratio,
            "coverageComplete": scan.get("coverage_complete"),
            "stopReason": scan.get("stop_reason"),
            "fullScanRecommended": scan.get("full_scan_recommended"),
            "recommendationReasons": scan.get("recommendation_reasons") or [],
        }
        return {key: value for key, value in result.items() if value is not None}

    @staticmethod
    def _classify_cli_failure(stderr: str, command: str) -> tuple[str, str]:
        """Map private child-process output to a small, privacy-safe error vocabulary."""
        normalized = stderr.casefold()
        if "accessibility" in normalized and (
            "permission" in normalized or "not granted" in normalized
        ):
            return (
                "accessibility_permission_required",
                "需要在系统设置中授予 WCG 辅助功能权限",
            )
        if "wecom" in normalized and ("not found" in normalized or "not running" in normalized):
            return "wecom_not_running", "未找到正在运行的企业微信"
        if "identity changed" in normalized or "reorder" in normalized:
            return "sidebar_scan_reordered", "企业微信会话列表在扫描期间发生变化，任务已安全停止"
        if "conversation" in normalized and (
            "table" in normalized or "list" in normalized or "sidebar" in normalized
        ):
            return "conversation_list_unavailable", "无法读取企业微信会话列表"
        if "sidebar" in normalized and ("incomplete" in normalized or "coverage" in normalized):
            return "sidebar_scan_incomplete", "会话列表扫描覆盖不足，任务已安全停止"
        if "full sidebar scan is required" in normalized:
            return "full_scan_required", "首次建库必须先完成完整概览扫描"
        if "window" in normalized:
            return "window_validation_failed", "企业微信窗口校验失败，任务已安全停止"
        if "lease" in normalized or ("already" in normalized and "running" in normalized):
            return "control_lease_busy", "另一个 WCG 任务正在控制企业微信"
        display_name = "同步" if command == "sync-start" else "导出"
        return "cli_failed", f"{display_name}失败；请刷新状态后重试"

    @staticmethod
    def _archive_job_from_output(output: object) -> Optional[dict]:
        if not isinstance(output, dict):
            return None
        nested = output.get("job")
        if isinstance(nested, dict):
            return nested
        if "job_status" in output:
            return output
        return None

    @staticmethod
    def _archive_task_progress(status: dict) -> int:
        batch = status.get("batch") if isinstance(status.get("batch"), dict) else {}
        total = int(batch.get("task_count") or status.get("target_count") or 0)
        finished = sum(int(batch.get(key) or 0) for key in ("completed", "failed", "partial"))
        if total <= 0:
            return 20
        return min(95, 20 + int(min(total, finished) / total * 75))

    @staticmethod
    def _archive_task_phase(status: dict) -> str:
        batch = status.get("batch") if isinstance(status.get("batch"), dict) else {}
        total = int(batch.get("task_count") or status.get("target_count") or 0)
        finished = sum(int(batch.get(key) or 0) for key in ("completed", "failed", "partial"))
        if total > 0:
            return f"归档进行中 {min(total, finished)}/{total}"
        return "归档进程运行中"

    @staticmethod
    def _archive_task_counts(status: dict) -> tuple[int, int]:
        batch = status.get("batch") if isinstance(status.get("batch"), dict) else {}
        completed = int(batch.get("completed") or 0)
        failed = int(batch.get("failed") or 0) + int(batch.get("partial") or 0)
        return completed, failed

    def _start_archive_monitor(self, task_id: str, job_id: str) -> None:
        thread = threading.Thread(
            target=self._monitor_archive_job,
            args=(task_id, job_id),
            daemon=True,
        )
        thread.start()

    def _monitor_archive_job(self, task_id: str, job_id: str) -> None:
        from .jobs import archive_job_status

        last_visible_state = None
        consecutive_failures = 0
        while True:
            try:
                status = archive_job_status()
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                consecutive_failures += 1
                if consecutive_failures >= _ARCHIVE_STATUS_MAX_CONSECUTIVE_FAILURES:
                    self._update(
                        task_id,
                        status="failed",
                        phase="failed",
                        progress=100,
                        error="归档状态连续不可读，任务已停止；请刷新后重试",
                        errorCode="archive_status_unavailable",
                        finishedAt=_now(),
                    )
                    return
                visible_state = ("归档状态暂不可读，正在自动恢复", None)
                if visible_state != last_visible_state:
                    self._update(
                        task_id,
                        status="running",
                        phase=visible_state[0],
                    )
                    last_visible_state = visible_state
                time.sleep(self._archive_status_interval_seconds)
                continue
            consecutive_failures = 0
            if status.get("job_id") != job_id:
                self._update(
                    task_id,
                    status="failed",
                    phase="failed",
                    progress=100,
                    error="归档任务状态已被另一个任务取代",
                    errorCode="archive_job_replaced",
                    finishedAt=_now(),
                )
                return
            if status.get("job_status") != "running":
                batch = status.get("batch") if isinstance(status.get("batch"), dict) else {}
                completed, failed = self._archive_task_counts(status)
                if batch.get("status") == "complete":
                    self._update(
                        task_id,
                        status="complete",
                        phase="complete",
                        progress=100,
                        completedCount=completed,
                        failedCount=failed,
                        failureStrategy="isolate",
                        finishedAt=_now(),
                    )
                elif batch.get("status") == "partial" and int(batch.get("remaining") or 0) == 0:
                    self._update(
                        task_id,
                        status="partial",
                        phase=f"本轮已处理完；成功 {completed}，失败隔离 {failed}",
                        progress=100,
                        error="失败项已单独保留；再次同步只重试失败项和新变化",
                        errorCode="archive_items_failed",
                        completedCount=completed,
                        failedCount=failed,
                        failureStrategy="isolate",
                        finishedAt=_now(),
                    )
                else:
                    self._update(
                        task_id,
                        status="failed",
                        phase="failed",
                        progress=100,
                        error="同步未完全完成；请检查异常后重试",
                        errorCode="archive_job_incomplete",
                        finishedAt=_now(),
                    )
                return

            visible_state = (
                self._archive_task_phase(status),
                self._archive_task_progress(status),
            )
            if visible_state != last_visible_state:
                completed, failed = self._archive_task_counts(status)
                self._update(
                    task_id,
                    status="running",
                    phase=visible_state[0],
                    progress=visible_state[1],
                    completedCount=completed,
                    failedCount=failed,
                    failureStrategy="isolate",
                )
                last_visible_state = visible_state
            time.sleep(self._archive_status_interval_seconds)

    def _load_persisted_tasks(self) -> list[tuple[str, str]]:
        """Restore safe task metadata and close tasks interrupted by a backend restart."""
        if not self._storage_dir.is_dir():
            return []
        loaded_tasks = []
        resumed_jobs = []
        current_archive_job = None
        for path in self._storage_dir.glob("task-*.json"):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                continue
            if not isinstance(payload, dict):
                continue
            task_id = payload.get("id")
            command = payload.get("command")
            started_at = payload.get("startedAt")
            if not (
                _is_task_id(task_id) and isinstance(command, str) and isinstance(started_at, str)
            ):
                continue
            task = {key: payload.get(key) for key in _PERSISTED_TASK_FIELDS if key in payload}
            if task.get("status") in _ACTIVE_TASK_STATUSES:
                job_id = task.get("jobId")
                if task.get("command") == "sync-start" and isinstance(job_id, str):
                    if current_archive_job is None:
                        from .jobs import archive_job_status

                        try:
                            current_archive_job = archive_job_status()
                        except (OSError, RuntimeError, ValueError, sqlite3.Error):
                            current_archive_job = {}
                    if (
                        current_archive_job.get("job_id") == job_id
                        and current_archive_job.get("job_status") == "running"
                    ):
                        resumed_jobs.append((task_id, job_id))
                    elif not current_archive_job:
                        task["phase"] = "归档状态暂不可读，正在自动恢复"
                        resumed_jobs.append((task_id, job_id))
                    else:
                        self._fail_restarted_task(task)
                else:
                    self._fail_restarted_task(task)
            loaded_tasks.append(task)
        loaded_tasks.sort(key=lambda item: item["startedAt"], reverse=True)
        self._tasks = {task["id"]: task for task in loaded_tasks[:20]}
        for task in loaded_tasks[20:]:
            self._remove_task_locked(task["id"], emit=False)
        for task in list(self._tasks.values()):
            if task.get("status") not in _ACTIVE_TASK_STATUSES:
                self._schedule_expiry_locked(task, emit=False)
        return [item for item in resumed_jobs if item[0] in self._tasks]

    def _fail_restarted_task(self, task: dict) -> None:
        task.update(
            status="failed",
            phase="failed",
            progress=100,
            finishedAt=_now(),
            error="后端已重启，上一次任务已安全中止",
            errorCode="backend_restarted",
        )
        self._persist_task_locked(task)

    def _persist_task_locked(self, task: dict) -> None:
        """Atomically save only fields that cannot contain customer or chat data."""
        task_id = task.get("id")
        if not _is_task_id(task_id):
            return
        safe_task = {key: task.get(key) for key in _PERSISTED_TASK_FIELDS}
        temporary_path = self._storage_dir / f".{task_id}.{uuid.uuid4().hex}.tmp"
        final_path = self._storage_dir / f"{task_id}.json"
        try:
            self._storage_dir.mkdir(parents=True, exist_ok=True)
            temporary_path.write_text(
                json.dumps(safe_task, ensure_ascii=False, sort_keys=True),
                encoding="utf-8",
            )
            os.replace(temporary_path, final_path)
        except (OSError, TypeError, ValueError):
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _run_summary_task(
        self,
        task_id: str,
        conversation_ids: list,
        settings: dict,
        acknowledge_external_data: bool,
        force: bool,
        start_date: str,
    ) -> None:
        from .summary_service import summarize_incremental_conversation

        results = []
        failures = []
        total = len(conversation_ids)
        for index, conversation_id in enumerate(conversation_ids):
            self._update(
                task_id,
                phase=f"summarizing {index + 1}/{total}",
                progress=max(2, int(index / total * 95)),
            )
            try:
                chunk_count = 0
                current_force = force
                while True:
                    result = summarize_incremental_conversation(
                        conversation_id,
                        settings,
                        acknowledge_external_data,
                        force=current_force,
                        start_date=start_date,
                    )
                    current_force = False
                    chunk_count += 1
                    if result["status"] == "unchanged" or not result.get("remainingMessageCount"):
                        break
                    if chunk_count >= 20:
                        raise RuntimeError("conversation exceeds the safe 20-chunk summary limit")
                results.append(
                    {
                        "conversationId": conversation_id,
                        "status": result["status"],
                        "summaryId": (result.get("summary") or {}).get("id"),
                        "chunkCount": chunk_count,
                    }
                )
            except (RuntimeError, ValueError, OSError) as error:
                failures.append(
                    {
                        "conversationId": conversation_id,
                        "error": str(error)[:180],
                    }
                )
            self._update(
                task_id,
                completedCount=len(results),
                failedCount=len(failures),
                progress=max(2, int((index + 1) / total * 95)),
            )
        status = "complete" if not failures else "partial"
        self._update(
            task_id,
            status=status,
            phase=status,
            progress=100,
            results=results,
            failures=failures,
            finishedAt=_now(),
        )

    def _update(self, task_id: str, **changes) -> None:
        with self._lock:
            if task_id not in self._tasks:
                return
            self._tasks[task_id].update(changes)
            self._persist_task_locked(self._tasks[task_id])
            self._emit_locked("task", dict(self._tasks[task_id]))
            if self._tasks[task_id].get("status") not in _ACTIVE_TASK_STATUSES:
                self._schedule_expiry_locked(self._tasks[task_id])

    def _remove_terminal_tasks_for_command_locked(self, command: str) -> None:
        task_ids = [
            task_id
            for task_id, task in self._tasks.items()
            if task.get("command") == command and task.get("status") not in _ACTIVE_TASK_STATUSES
        ]
        for task_id in task_ids:
            self._remove_task_locked(task_id)

    def _schedule_expiry_locked(self, task: dict, emit: bool = True) -> None:
        task_id = task.get("id")
        if not _is_task_id(task_id):
            return
        previous = self._expiry_timers.pop(task_id, None)
        if previous is not None:
            previous.cancel()
        finished_at = task.get("finishedAt")
        try:
            finished = datetime.fromisoformat(finished_at)
            if finished.tzinfo is None:
                finished = finished.replace(tzinfo=timezone.utc)
            elapsed = (
                datetime.now(timezone.utc) - finished.astimezone(timezone.utc)
            ).total_seconds()
        except (TypeError, ValueError):
            elapsed = 0
        remaining = max(0.0, self._terminal_retention_seconds - elapsed)
        if remaining <= 0:
            self._remove_task_locked(task_id, emit=emit)
            return
        timer = threading.Timer(remaining, self._expire_task, args=(task_id,))
        timer.daemon = True
        self._expiry_timers[task_id] = timer
        timer.start()

    def _expire_task(self, task_id: str) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task and task.get("status") not in _ACTIVE_TASK_STATUSES:
                self._remove_task_locked(task_id)

    def _remove_task_locked(self, task_id: str, emit: bool = True) -> None:
        task = self._tasks.pop(task_id, None)
        timer = self._expiry_timers.pop(task_id, None)
        if timer is not None:
            timer.cancel()
        try:
            (self._storage_dir / f"{task_id}.json").unlink(missing_ok=True)
        except OSError:
            pass
        if task is not None and emit:
            self._emit_locked("task-removed", {"id": task_id})

    def _emit_locked(self, event_type: str, data: dict) -> None:
        if event_type == "task":
            data = public_task(data)
        self._sequence += 1
        self._events.append({"id": self._sequence, "type": event_type, "data": data})
        self._condition.notify_all()

    def events_after(self, sequence: int, timeout: float = 15.0) -> list:
        deadline = time.monotonic() + timeout
        with self._condition:
            while not any(item["id"] > sequence for item in self._events):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return []
                self._condition.wait(remaining)
            return [dict(item) for item in self._events if item["id"] > sequence]


TASKS = GuiTaskManager()
