"""In-process task registry and SSE event fan-out for the local GUI."""

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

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
    "targetCount",
    "remainingCount",
    "readyCount",
    "attentionCount",
    "publishedCount",
    "archivedCount",
    "checkpointCount",
    "gatedCount",
    "staleArchivedCount",
    "continuous",
    "runId",
    "stopRequested",
    "restartable",
)
_ACTIVE_TASK_STATUSES = {"queued", "pending", "running"}
_TERMINAL_TASK_RETENTION_SECONDS = 15 * 60
_ARCHIVE_STATUS_INTERVAL_SECONDS = 0.8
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
        self._stop_requests = set()
        self._processes = {}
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
                "phase": "正在扫描企微会话列表…" if command == "sync-start" else "starting",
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

    def start_pipeline_task(
        self,
        command: str,
        runner: Callable[[int], dict],
        *,
        operation_lock,
        continuous: bool = False,
        limit: int = 100,
    ) -> dict:
        """Run checkpointed pipeline work independently of any SwiftUI view.

        ``runner`` performs exactly one durable checkpoint and returns only
        aggregate state. The database remains the source of resume truth; an
        interrupted task is never allowed to replay a model call automatically.
        """
        if command not in {"roster-gate", "triage-publish"}:
            raise ValueError("unsupported pipeline task")
        bounded_limit = max(1, min(int(limit), 10000))
        if not operation_lock.acquire(blocking=False):
            raise ValueError("pipeline_busy")
        try:
            with self._lock:
                if any(
                    item["status"] in _ACTIVE_TASK_STATUSES
                    and item["command"] in {"roster-gate", "triage-publish"}
                    for item in self._tasks.values()
                ):
                    raise ValueError("pipeline_busy")
                self._remove_terminal_tasks_for_command_locked(command)
                task_id = f"task-{uuid.uuid4()}"
                task = {
                    "id": task_id,
                    "command": command,
                    "status": "running",
                    "phase": "starting",
                    "progress": None,
                    "startedAt": _now(),
                    "finishedAt": None,
                    "error": None,
                    "errorCode": None,
                    "targetCount": None
                    if continuous or command == "roster-gate"
                    else bounded_limit,
                    "completedCount": 0,
                    "remainingCount": None,
                    "readyCount": 0,
                    "attentionCount": 0,
                    "publishedCount": 0,
                    "archivedCount": 0,
                    "checkpointCount": 0,
                    "gatedCount": 0,
                    "staleArchivedCount": 0,
                    "continuous": True if command == "roster-gate" else bool(continuous),
                    "failureStrategy": "stop_system_isolate_item",
                    "stopRequested": False,
                    "restartable": True,
                }
                self._tasks[task_id] = task
                if not self._persist_task_locked(task):
                    self._tasks.pop(task_id, None)
                    raise ValueError("task_checkpoint_persist_failed")
                self._emit_locked("task", dict(task))
            thread = threading.Thread(
                target=self._run_pipeline_task,
                args=(
                    task_id,
                    command,
                    runner,
                    operation_lock,
                    bool(continuous),
                    bounded_limit,
                ),
                daemon=True,
            )
            thread.start()
            return public_task(task)
        except Exception:
            operation_lock.release()
            raise

    def start_summary_task(
        self,
        conversation_ids: list,
        settings: dict,
        acknowledge_external_data: bool,
        force: bool = False,
        start_date: str = "",
        scope: str = "feedback_only",
        end_date: str = "",
        focus: str = "",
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
                scope,
                end_date,
                focus,
            ),
            daemon=True,
        )
        thread.start()
        return public_task(task)

    def start_direction_task(
        self, conversation_ids: list, config: dict, embedding_profile: dict = None
    ) -> dict:
        unique_targets = []
        seen_ids = set()
        for value in conversation_ids:
            target = value if isinstance(value, dict) else {"id": value}
            conversation_id = str(target.get("id") or "").strip()
            if conversation_id and conversation_id not in seen_ids:
                unique_targets.append({**target, "id": conversation_id})
                seen_ids.add(conversation_id)
        if not unique_targets or len(unique_targets) > 250:
            raise ValueError("direction repair must contain between 1 and 250 conversations")
        with self._lock:
            if any(
                item["status"] in _ACTIVE_TASK_STATUSES and item["command"] == "direction-repair"
                for item in self._tasks.values()
            ):
                raise ValueError("direction repair is already running")
            task_id = f"task-{uuid.uuid4()}"
            task = {
                "id": task_id,
                "command": "direction-repair",
                "status": "running",
                "phase": "planning",
                "progress": 1,
                "startedAt": _now(),
                "finishedAt": None,
                "error": None,
                "errorCode": None,
                "targetCount": len(unique_targets),
                "completedCount": 0,
                "failedCount": 0,
                "failureStrategy": "continue",
            }
            self._tasks[task_id] = task
            self._persist_task_locked(task)
            self._emit_locked("task", dict(task))
        thread = threading.Thread(
            target=self._run_direction_task,
            args=(task_id, unique_targets, config, embedding_profile),
            daemon=True,
        )
        thread.start()
        return public_task(task)

    def start_index_task(self, profile: dict = None, rebuild: bool = False) -> dict:
        with self._lock:
            if any(
                item["status"] in _ACTIVE_TASK_STATUSES and item["command"] == "semantic-index"
                for item in self._tasks.values()
            ):
                raise ValueError("semantic index update is already running")
            task_id = f"task-{uuid.uuid4()}"
            task = {
                "id": task_id,
                "command": "semantic-index",
                "status": "running",
                "phase": "indexing",
                "progress": 5,
                "startedAt": _now(),
                "finishedAt": None,
                "error": None,
                "errorCode": None,
                "failureStrategy": "degraded",
            }
            self._tasks[task_id] = task
            self._persist_task_locked(task)
            self._emit_locked("task", dict(task))
        thread = threading.Thread(
            target=self._run_index_task,
            args=(task_id, profile, rebuild),
            daemon=True,
        )
        thread.start()
        return public_task(task)

    def _run_index_task(self, task_id: str, profile: dict, rebuild: bool) -> None:
        try:
            from .semantic_search import run_index_update

            result = run_index_update(profile, rebuild=rebuild)
            degraded = result.get("state") not in {"ready", "fts_only"}
            self._update(
                task_id,
                status="partial" if degraded else "complete",
                phase=result.get("state", "complete"),
                progress=100,
                result=result,
                finishedAt=_now(),
            )
        except (OSError, RuntimeError, ValueError, TypeError, AttributeError, sqlite3.Error):
            self._update(
                task_id,
                status="partial",
                phase="degraded",
                progress=100,
                error="语义索引更新失败；全文索引仍可用",
                errorCode="semantic_index_degraded",
                finishedAt=_now(),
            )

    def _run_pipeline_task(
        self,
        task_id: str,
        command: str,
        runner: Callable[[int], dict],
        operation_lock,
        continuous: bool,
        limit: int,
    ) -> None:
        completed = 0
        checkpoints = 0
        gated = 0
        stale_archived = 0
        ready = 0
        attention = 0
        published = 0
        archived = 0
        previous_token = None
        try:
            if not self._pipeline_update(task_id, phase="running", progress=None):
                return
            while True:
                if self._is_stop_requested(task_id):
                    self._finish_stopped_pipeline_task(task_id)
                    return
                if command == "triage-publish" and not continuous and completed >= limit:
                    self._pipeline_update(
                        task_id,
                        status="complete",
                        phase="checkpoint",
                        progress=100,
                        finishedAt=_now(),
                        stopRequested=False,
                    )
                    return

                checkpoint_limit = 5
                if command == "triage-publish" and not continuous:
                    checkpoint_limit = min(checkpoint_limit, max(1, limit - completed))
                result = runner(checkpoint_limit)
                if not isinstance(result, dict):
                    raise RuntimeError("pipeline checkpoint returned invalid state")

                delta = max(0, int(result.get("completedDelta") or 0))
                checkpoints += 1
                completed += delta
                gated += max(0, int(result.get("gatedDelta") or 0))
                stale_archived += max(0, int(result.get("staleArchivedDelta") or 0))
                attention += max(0, int(result.get("attentionDelta") or 0))
                published += max(0, int(result.get("publishedDelta") or 0))
                archived += max(0, int(result.get("archivedDelta") or 0))
                ready = max(0, int(result.get("readyCount") or 0))
                token = result.get("progressToken")
                changes = {
                    "phase": str(result.get("phase") or "checkpoint"),
                    "completedCount": completed,
                    "remainingCount": result.get("remainingCount"),
                    "readyCount": ready,
                    "attentionCount": attention,
                    "publishedCount": published,
                    "archivedCount": archived,
                    "checkpointCount": checkpoints,
                    "gatedCount": gated,
                    "staleArchivedCount": stale_archived,
                    "runId": result.get("runId"),
                    "stopRequested": False,
                }
                if not self._pipeline_update(task_id, **changes):
                    return

                if self._is_stop_requested(task_id):
                    self._finish_stopped_pipeline_task(task_id)
                    return
                has_more = bool(result.get("hasMore"))
                if not has_more:
                    remaining = max(0, int(result.get("remainingCount") or 0))
                    terminal_status = "partial" if remaining else "complete"
                    self._pipeline_update(
                        task_id,
                        status=terminal_status,
                        phase=terminal_status,
                        progress=100,
                        error=("仍有项目需要人工处理；自动流水线已安全停止" if remaining else None),
                        errorCode="pipeline_attention_required" if remaining else None,
                        finishedAt=_now(),
                    )
                    return
                if delta == 0 and token == previous_token:
                    self._pipeline_update(
                        task_id,
                        status="partial",
                        phase="checkpoint_stalled",
                        progress=100,
                        error="流水线检查点没有前进；已保留剩余队列",
                        errorCode="pipeline_checkpoint_stalled",
                        finishedAt=_now(),
                    )
                    return
                previous_token = token
        except Exception as error:  # runner owns typed system/item classification
            code, message = self._pipeline_failure(error, command)
            self._pipeline_update(
                task_id,
                status="failed",
                phase="failed",
                progress=100,
                error=message,
                errorCode=code,
                stopRequested=False,
                restartable=True,
                finishedAt=_now(),
            )
        finally:
            with self._lock:
                self._stop_requests.discard(task_id)
            operation_lock.release()

    def _pipeline_update(self, task_id: str, **changes) -> bool:
        """Persist every visible pipeline checkpoint or fail the task in memory."""
        if self._update(task_id, **changes):
            return True
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return False
            task.update(
                status="failed",
                phase="persistence_failed",
                progress=100,
                finishedAt=_now(),
                error="任务检查点无法安全保存；已停止后续处理",
                errorCode="task_checkpoint_persist_failed",
                stopRequested=False,
                restartable=False,
            )
            self._emit_locked("task", dict(task))
            self._schedule_expiry_locked(task)
        return False

    def _finish_stopped_pipeline_task(self, task_id: str) -> None:
        self._pipeline_update(
            task_id,
            status="stopped",
            phase="stopped",
            progress=100,
            stopReason="teacher_requested",
            stopRequested=False,
            restartable=True,
            finishedAt=_now(),
        )
        with self._lock:
            self._stop_requests.discard(task_id)

    @staticmethod
    def _pipeline_failure(error: Exception, command: str) -> tuple[str, str]:
        detail = getattr(error, "detail", None)
        if isinstance(detail, dict):
            code = str(detail.get("code") or "pipeline_failed")
            message = str(detail.get("message") or "流水线系统错误；已保留剩余队列")
            return code, message[:180]
        code = str(getattr(error, "code", "pipeline_failed"))
        if code.startswith("model_"):
            return code, "模型服务未能完成当前检查点；已保留剩余队列"
        display = "花名册初筛" if command == "roster-gate" else "筛选与发布"
        return code, f"{display}未能完成当前检查点；已保留剩余队列"

    def _finish_stopped_task(self, task_id: str) -> None:
        self._update(
            task_id,
            status="stopped",
            phase="stopped",
            progress=100,
            stopReason="teacher_requested",
            stopRequested=False,
            restartable=True,
            currentTargetTitle=None,
            finishedAt=_now(),
        )
        with self._lock:
            self._stop_requests.discard(task_id)

    def stop_task(self, task_id: str) -> dict:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise ValueError("task not found")
            if task.get("status") not in _ACTIVE_TASK_STATUSES:
                return public_task(task)
            self._stop_requests.add(task_id)
            task["phase"] = "stopping"
            task["stopRequested"] = True
            self._persist_task_locked(task)
            self._emit_locked("task", dict(task))
            return public_task(task)

    def _is_stop_requested(self, task_id: str) -> bool:
        with self._lock:
            return task_id in self._stop_requests

    def _run_direction_task(
        self, task_id: str, conversation_ids: list, config: dict, embedding_profile: dict = None
    ) -> None:
        from .control import WeComControlLease
        from .database import direction_coverage, direction_repair_targets
        from .directions import classify_current_directions
        from .workflow import _select_target_conversation

        results, failures = [], []
        changed_message_ids: set[str] = set()
        total = len(conversation_ids)
        for index, raw_target in enumerate(conversation_ids):
            if self._is_stop_requested(task_id):
                break
            conversation_id = raw_target.get("id") if isinstance(raw_target, dict) else raw_target
            if not isinstance(raw_target, dict) or raw_target.get("row_index") is None:
                candidates = direction_repair_targets([conversation_id])
                raw_target = candidates[0] if candidates else {"id": conversation_id}
            self._update(
                task_id,
                phase=f"repairing directions {index + 1}/{total}",
                progress=max(2, int(index / total * 95)),
            )
            try:
                with WeComControlLease.acquire("direction-repair"):
                    row_index = raw_target.get("row_index")
                    if row_index is None:
                        raise RuntimeError("direction repair target has no current sidebar row")
                    expected = {
                        "id": conversation_id,
                        "title": raw_target.get("title") or "",
                        "subtitle": raw_target.get("subtitle"),
                        "identity_ambiguous": bool(raw_target.get("identity_ambiguous")),
                        "identity_unresolved": bool(raw_target.get("identity_unresolved")),
                    }
                    if expected["identity_ambiguous"] or expected["identity_unresolved"]:
                        raise RuntimeError("direction repair target is not uniquely identifiable")
                    selection = _select_target_conversation(row_index, config, expected)
                    result = classify_current_directions(
                        config,
                        expected,
                        stop_requested=lambda: self._is_stop_requested(task_id),
                    )
                results.append(
                    {
                        "conversationId": conversation_id,
                        "selection": selection,
                        "status": result.get("status"),
                        "coverage": result.get("coverage_after")
                        or direction_coverage(conversation_id),
                    }
                )
                for page in result.get("pages") or []:
                    changed_message_ids.update(
                        (page.get("merge") or {}).get("updated_message_ids") or []
                    )
            except (RuntimeError, ValueError, OSError, sqlite3.Error) as error:
                failures.append({"conversationId": conversation_id, "error": str(error)[:180]})
            self._update(
                task_id,
                completedCount=len(results),
                failedCount=len(failures),
                progress=max(2, int((index + 1) / total * 95)),
            )
        stopped = self._is_stop_requested(task_id)
        incomplete = any(
            item.get("status") != "complete"
            or int((item.get("coverage") or {}).get("text_unknown") or 0) > 0
            for item in results
        )
        status = (
            "partial" if failures or stopped or incomplete or len(results) < total else "complete"
        )
        index_refresh = None
        if changed_message_ids:
            from .gui_database import invalidate_triage_for_messages
            from .semantic_search import run_index_update

            invalidate_triage_for_messages(sorted(changed_message_ids))
            try:
                index_refresh = run_index_update(None)
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                index_refresh = {"state": "degraded", "lastError": "search index refresh failed"}
                status = "partial"
        self._update(
            task_id,
            status=status,
            phase="stopped" if stopped else status,
            progress=100,
            results=results,
            failures=failures,
            stopReason="teacher_requested" if stopped else None,
            errorCode="direction_coverage_incomplete" if status == "partial" else None,
            indexRefresh=index_refresh,
            finishedAt=_now(),
        )
        with self._lock:
            self._stop_requests.discard(task_id)
        if changed_message_ids and embedding_profile:
            self._schedule_semantic_index_refresh(embedding_profile)

    @staticmethod
    def _refresh_semantic_index() -> None:
        try:
            from .gui_database import load_settings
            from .semantic_search import run_index_update

            stored = load_settings()
            assignment = (stored.get("modelAssignments") or {}).get("embeddingProfileId")
            profile = next(
                (
                    item
                    for item in stored.get("modelProfiles") or []
                    if item.get("id") == assignment
                ),
                None,
            )
            run_index_update(profile)
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            # Search is an add-on; a service outage leaves an FTS backlog.
            pass

    @staticmethod
    def _schedule_semantic_index_refresh(profile: dict = None) -> None:
        thread = threading.Thread(
            target=(
                GuiTaskManager._refresh_semantic_index
                if profile is None
                else lambda: GuiTaskManager._refresh_semantic_index_with_profile(profile)
            ),
            daemon=True,
        )
        thread.start()

    @staticmethod
    def _refresh_semantic_index_with_profile(profile: dict = None) -> None:
        try:
            from .semantic_search import run_index_update

            run_index_update(profile)
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            pass

    def _run_cli_task(
        self,
        task_id: str,
        command: str,
        restore_unread: bool = False,
        scan_mode: Optional[str] = None,
    ) -> None:
        self._update(
            task_id,
            phase="正在扫描企微会话列表…" if command == "sync-start" else "running",
            progress=15,
        )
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
            result = self._run_cli_process(
                task_id,
                [sys.executable, "-m", "wecomcatch.cli", command],
                cwd=str(PROJECT_ROOT),
                env=environment,
                timeout=60 * 60 * 6,
            )
            if result is None:
                self._finish_stopped_task(task_id)
                return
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
                self._schedule_semantic_index_refresh()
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

    def _run_cli_process(
        self,
        task_id: str,
        args: list[str],
        *,
        cwd: str,
        env: dict,
        timeout: float,
    ) -> Optional[subprocess.CompletedProcess]:
        """Run a CLI child while retaining a precise, cancellable process handle."""
        process = subprocess.Popen(
            args,
            cwd=cwd,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        with self._lock:
            self._processes[task_id] = process
        deadline = time.monotonic() + max(1.0, float(timeout))
        try:
            while True:
                if self._is_stop_requested(task_id):
                    self._interrupt_process(process)
                    try:
                        process.communicate(timeout=5)
                    except subprocess.TimeoutExpired:
                        self._terminate_process(process)
                        process.communicate(timeout=5)
                    return None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._terminate_process(process)
                    raise subprocess.TimeoutExpired(args, timeout)
                try:
                    stdout, stderr = process.communicate(timeout=min(0.1, remaining))
                    return subprocess.CompletedProcess(
                        args=args,
                        returncode=process.returncode,
                        stdout=stdout,
                        stderr=stderr,
                    )
                except subprocess.TimeoutExpired:
                    continue
        finally:
            with self._lock:
                self._processes.pop(task_id, None)

    @staticmethod
    def _interrupt_process(process) -> None:
        try:
            os.killpg(process.pid, signal.SIGINT)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                process.terminate()
            except (ProcessLookupError, OSError):
                pass

    @staticmethod
    def _terminate_process(process) -> None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                process.terminate()
            except (ProcessLookupError, OSError):
                pass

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

    @staticmethod
    def _resolve_running_target_title(status: dict) -> Optional[str]:
        batch = status.get("batch") if isinstance(status.get("batch"), dict) else {}
        running = batch.get("running_tasks")
        if not isinstance(running, list) or not running or not isinstance(running[0], dict):
            return None
        conversation_id = running[0].get("conversation_id")
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            return None
        try:
            from .database import connect

            with connect() as connection:
                row = connection.execute(
                    "SELECT title FROM conversation_current_state WHERE id = ?",
                    (conversation_id,),
                ).fetchone()
            title = row["title"] if row is not None else None
            if not title:
                return None
            cleaned = " ".join(str(title).split())[:40]
            return cleaned or None
        except Exception:
            return None

    def _start_archive_monitor(self, task_id: str, job_id: str) -> None:
        thread = threading.Thread(
            target=self._monitor_archive_job,
            args=(task_id, job_id),
            daemon=True,
        )
        thread.start()

    def _monitor_archive_job(self, task_id: str, job_id: str) -> None:
        from .jobs import archive_job_status, stop_archive_job

        last_visible_state = None
        consecutive_failures = 0
        stop_signaled = False
        while True:
            if self._is_stop_requested(task_id) and not stop_signaled:
                try:
                    stop_archive_job(job_id)
                except RuntimeError:
                    self._update(
                        task_id,
                        status="failed",
                        phase="stop_failed",
                        progress=100,
                        error="归档任务未能停止；请刷新状态后重试",
                        errorCode="archive_stop_failed",
                        stopRequested=False,
                        restartable=True,
                        currentTargetTitle=None,
                        finishedAt=_now(),
                    )
                    with self._lock:
                        self._stop_requests.discard(task_id)
                    return
                stop_signaled = True
                self._update(
                    task_id,
                    status="running",
                    phase="stopping",
                    stopRequested=True,
                    currentTargetTitle=None,
                )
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
                        currentTargetTitle=None,
                        finishedAt=_now(),
                    )
                    return
                visible_state = ("归档状态暂不可读，正在自动恢复", None, None)
                if visible_state != last_visible_state:
                    self._update(
                        task_id,
                        status="running",
                        phase=visible_state[0],
                        currentTargetTitle=None,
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
                    currentTargetTitle=None,
                    finishedAt=_now(),
                )
                return
            if status.get("job_status") != "running":
                if stop_signaled or self._is_stop_requested(task_id):
                    self._finish_stopped_task(task_id)
                    return
                batch = status.get("batch") if isinstance(status.get("batch"), dict) else {}
                completed, failed = self._archive_task_counts(status)
                self._schedule_semantic_index_refresh()
                if batch.get("status") == "complete":
                    self._update(
                        task_id,
                        status="complete",
                        phase="complete",
                        progress=100,
                        completedCount=completed,
                        failedCount=failed,
                        failureStrategy="isolate",
                        currentTargetTitle=None,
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
                        currentTargetTitle=None,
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
                        currentTargetTitle=None,
                        finishedAt=_now(),
                    )
                return

            batch = status.get("batch") if isinstance(status.get("batch"), dict) else {}
            total = int(batch.get("task_count") or status.get("target_count") or 0)
            current_title = self._resolve_running_target_title(status)
            visible_state = (
                self._archive_task_phase(status),
                self._archive_task_progress(status),
                current_title,
            )
            if visible_state != last_visible_state:
                completed, failed = self._archive_task_counts(status)
                self._update(
                    task_id,
                    status="running",
                    phase=visible_state[0],
                    progress=visible_state[1],
                    targetCount=total or None,
                    completedCount=completed,
                    failedCount=failed,
                    failureStrategy="isolate",
                    currentTargetTitle=current_title,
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
                if task.get("command") in {"roster-gate", "triage-publish"}:
                    self._interrupt_restarted_pipeline_task(task)
                elif task.get("command") == "sync-start" and isinstance(job_id, str):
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

    def _interrupt_restarted_pipeline_task(self, task: dict) -> None:
        task.update(
            status="interrupted",
            phase="interrupted",
            finishedAt=_now(),
            error="后端已重启；已保存检查点，可由教师继续",
            errorCode="backend_restarted",
            stopRequested=False,
            restartable=True,
        )
        self._persist_task_locked(task)

    def _persist_task_locked(self, task: dict) -> bool:
        """Atomically save only fields that cannot contain customer or chat data."""
        task_id = task.get("id")
        if not _is_task_id(task_id):
            return True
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
            return True
        except (OSError, TypeError, ValueError):
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def _run_summary_task(
        self,
        task_id: str,
        conversation_ids: list,
        settings: dict,
        acknowledge_external_data: bool,
        force: bool,
        start_date: str,
        scope: str,
        end_date: str,
        focus: str,
    ) -> None:
        from .gui_database import commit_summary_build, discard_summary_build
        from .summary_service import summarize_incremental_conversation

        results = []
        failures = []
        batch_error_code = None
        total = len(conversation_ids)
        for index, conversation_id in enumerate(conversation_ids):
            if self._is_stop_requested(task_id):
                break
            self._update(
                task_id,
                phase=f"summarizing {index + 1}/{total}",
                progress=max(2, int(index / total * 95)),
            )
            build_id = f"summary-build-{uuid.uuid4()}"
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
                        scope=scope,
                        end_date=end_date,
                        focus=focus,
                        build_id=build_id,
                        defer_commit=True,
                    )
                    current_force = False
                    chunk_count += 1
                    if result["status"] == "unchanged" or not result.get("remainingMessageCount"):
                        break
                    if chunk_count >= 20:
                        raise RuntimeError("conversation exceeds the safe 20-chunk summary limit")
                commit_summary_build(build_id)
                results.append(
                    {
                        "conversationId": conversation_id,
                        "status": result["status"],
                        "summaryId": (result.get("summary") or {}).get("id"),
                        "chunkCount": chunk_count,
                    }
                )
            except (RuntimeError, ValueError, OSError) as error:
                discard_summary_build(build_id)
                failures.append(
                    {
                        "conversationId": conversation_id,
                        "error": str(error)[:180],
                    }
                )
                batch_level_failure = isinstance(error, RuntimeError) and any(
                    marker in str(error).lower()
                    for marker in (
                        "summary model service",
                        "summary model configuration",
                        "service unavailable",
                        "cloud model",
                        "model key is not configured",
                        "model name is not configured",
                        "external data boundary",
                        "authentication",
                        "model base url",
                    )
                )
                self._update(
                    task_id,
                    completedCount=len(results),
                    failedCount=len(failures),
                    progress=max(2, int((index + 1) / total * 95)),
                )
                if batch_level_failure:
                    # Authentication, configuration, and service failures are batch-level;
                    # malformed single-conversation data remains isolated above.
                    batch_error_code = "summary_model_unavailable"
                    break
            self._update(
                task_id,
                completedCount=len(results),
                failedCount=len(failures),
                progress=max(2, int((index + 1) / total * 95)),
            )
        status = "complete" if not failures else "partial"
        if self._is_stop_requested(task_id):
            status = "partial"
        self._update(
            task_id,
            status=status,
            phase=status,
            progress=100,
            results=results,
            failures=failures,
            failureStrategy="stop" if batch_error_code else "isolate",
            errorCode=batch_error_code,
            stopReason="teacher_requested" if self._is_stop_requested(task_id) else None,
            finishedAt=_now(),
        )
        with self._lock:
            self._stop_requests.discard(task_id)

    def _update(self, task_id: str, **changes) -> bool:
        with self._lock:
            if task_id not in self._tasks:
                return False
            self._tasks[task_id].update(changes)
            persisted = self._persist_task_locked(self._tasks[task_id])
            self._emit_locked("task", dict(self._tasks[task_id]))
            if self._tasks[task_id].get("status") not in _ACTIVE_TASK_STATUSES:
                self._schedule_expiry_locked(self._tasks[task_id])
            return persisted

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

    def emit_draft_progress(
        self,
        task_id: str,
        status: str,
        completed: int,
        total: int,
        failed: int = 0,
        phase: str = "",
    ) -> None:
        """Broadcast an ephemeral no-send draft-fill progress event to SSE listeners.

        Never persists to SQLite and never includes draft text or real names.
        """
        safe_total = max(1, int(total))
        safe_completed = max(0, min(int(completed), safe_total))
        safe_failed = max(0, int(failed))
        progress = (
            100
            if status in {"completed", "partial"}
            else min(99, int((safe_completed / safe_total) * 100))
        )
        now = datetime.now(timezone.utc).isoformat()
        payload = {
            "id": task_id,
            "command": "draft-fill",
            "status": status,
            "progress": progress,
            "phase": phase,
            "completedCount": safe_completed,
            "remainingCount": max(0, safe_total - safe_completed),
            "failedCount": safe_failed,
            "canStop": False,
            "createdAt": now,
            "updatedAt": now,
        }
        with self._condition:
            self._emit_locked("task", payload)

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
