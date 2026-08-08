"""In-process task registry and SSE event fan-out for the local GUI."""

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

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
)
_ACTIVE_TASK_STATUSES = {"queued", "pending", "running"}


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
    def __init__(self, storage_dir: Optional[Path] = None):
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._events = deque(maxlen=500)
        self._tasks = {}
        self._sequence = 0
        self._storage_dir = storage_dir or RUNS_DIR / "gui-tasks"
        self._load_persisted_tasks()

    def snapshot(self) -> list:
        with self._lock:
            return sorted(
                [dict(item) for item in self._tasks.values()],
                key=lambda item: item["startedAt"],
                reverse=True,
            )[:20]

    def start_cli_task(self, command: str) -> dict:
        if command not in {"sync-start", "export"}:
            raise ValueError("unsupported GUI task")
        with self._lock:
            if any(
                item["status"] == "running" and item["command"] == command
                for item in self._tasks.values()
            ):
                raise ValueError(f"{command} is already running")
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
            }
            self._tasks[task_id] = task
            self._persist_task_locked(task)
            self._emit_locked("task", dict(task))
        thread = threading.Thread(target=self._run_cli_task, args=(task_id, command), daemon=True)
        thread.start()
        return dict(task)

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
        return dict(task)

    def _run_cli_task(self, task_id: str, command: str) -> None:
        self._update(task_id, phase="running", progress=15)
        environment = dict(os.environ)
        source_path = str(PROJECT_ROOT / "src")
        environment["PYTHONPATH"] = source_path + (
            os.pathsep + environment["PYTHONPATH"] if environment.get("PYTHONPATH") else ""
        )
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
        if "conversation" in normalized and (
            "table" in normalized or "list" in normalized or "sidebar" in normalized
        ):
            return "conversation_list_unavailable", "无法读取企业微信会话列表"
        if "sidebar" in normalized and ("incomplete" in normalized or "coverage" in normalized):
            return "sidebar_scan_incomplete", "会话列表扫描覆盖不足，任务已安全停止"
        if "window" in normalized:
            return "window_validation_failed", "企业微信窗口校验失败，任务已安全停止"
        if "lease" in normalized or ("already" in normalized and "running" in normalized):
            return "control_lease_busy", "另一个 WCG 任务正在控制企业微信"
        display_name = "同步" if command == "sync-start" else "导出"
        return "cli_failed", f"{display_name}失败；请刷新状态后重试"

    def _load_persisted_tasks(self) -> None:
        """Restore safe task metadata and close tasks interrupted by a backend restart."""
        if not self._storage_dir.is_dir():
            return
        loaded_tasks = []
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
                task.update(
                    status="failed",
                    phase="failed",
                    progress=100,
                    finishedAt=_now(),
                    error="后端已重启，上一次任务已安全中止",
                    errorCode="backend_restarted",
                )
                self._persist_task_locked(task)
            loaded_tasks.append(task)
        loaded_tasks.sort(key=lambda item: item["startedAt"], reverse=True)
        self._tasks = {task["id"]: task for task in loaded_tasks[:20]}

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
            self._tasks[task_id].update(changes)
            self._persist_task_locked(self._tasks[task_id])
            self._emit_locked("task", dict(self._tasks[task_id]))

    def _emit_locked(self, event_type: str, data: dict) -> None:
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
