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
            if any(item["status"] == "running" and item["command"] == command for item in self._tasks.values()):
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
        thread = threading.Thread(
            target=self._run_cli_task, args=(task_id, command), daemon=True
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
            self._update(task_id, status="complete", phase="complete", progress=100, result=output, finishedAt=_now())
        except subprocess.TimeoutExpired:
            self._update(task_id, status="failed", phase="failed", progress=100, error="local task timed out", finishedAt=_now())
        except OSError:
            self._update(task_id, status="failed", phase="failed", progress=100, error="local task could not be started", finishedAt=_now())
        except RuntimeError as error:
            self._update(task_id, status="failed", phase="failed", progress=100, error=str(error)[:180], finishedAt=_now())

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
