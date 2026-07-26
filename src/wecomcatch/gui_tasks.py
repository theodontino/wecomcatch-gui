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

from .paths import PROJECT_ROOT


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class GuiTaskManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._events = deque(maxlen=500)
        self._tasks = {}
        self._sequence = 0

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
            }
            self._tasks[task_id] = task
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
                "targetCount": len(unique_ids),
                "completedCount": 0,
                "failedCount": 0,
                "failureStrategy": "continue",
            }
            self._tasks[task_id] = task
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
                raise RuntimeError(
                    f"{command} failed with exit code {result.returncode}; "
                    "inspect the local task log"
                )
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
                error="local task timed out",
                finishedAt=_now(),
            )
        except OSError:
            self._update(
                task_id,
                status="failed",
                phase="failed",
                progress=100,
                error="local task could not be started",
                finishedAt=_now(),
            )
        except RuntimeError as error:
            self._update(
                task_id,
                status="failed",
                phase="failed",
                progress=100,
                error=str(error)[:180],
                finishedAt=_now(),
            )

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
