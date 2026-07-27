"""FastAPI application for the loopback-only WeComCatch GUI."""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .config import load_config, save_conversation_filter
from .database import status as archive_status
from .delivery import (
    StudentTrackApiDeliveryAdapter,
    StudentTrackDeliveryError,
    StudentTrackLegacyJsonAdapter,
)
from .directory import StudentTrackApiDirectoryProvider, StudentTrackSQLiteProvider
from .exceptions import (
    CATEGORY_LABELS,
    VALID_CATEGORIES,
    defer_segment,
    defer_segments,
    list_exceptions,
    restore_segment,
    restore_segments,
    resume_segment,
    resume_segments,
    trash_segment,
    trash_segments,
)
from .gui_database import (
    align_triage_segment,
    archive_retired_student_identities,
    batch_update_triage_status,
    create_candidate,
    delete_review_data,
    get_directory_snapshot,
    get_roster_gate_watermark,
    get_summary_report,
    get_triage_segment,
    get_triage_watermark,
    initialize_gui_database,
    latest_open_pipeline_run,
    list_candidates,
    list_conversation_summaries,
    list_directory_snapshots,
    list_mappings,
    list_retired_student_identities,
    list_summary_reports,
    list_triage_segments,
    load_settings,
    purge_terminal_candidates,
    record_pipeline_event,
    remembered_student_ids,
    save_directory_snapshot,
    save_mapping,
    save_roster_gate_watermark,
    save_setting,
    save_source_identity_mapping,
    save_triage_segment,
    save_triage_watermark,
    start_pipeline_run,
    triage_incomplete_summary,
    update_candidate_status,
    update_pipeline_run,
)
from .gui_tasks import TASKS
from .handoff import HandoffError, handoff_overview, publish_ready, publish_segment
from .jobs import archive_job_status
from .keychain import ModelKeychain
from .message_packages import (
    count_candidate_message_packages,
    list_candidate_message_packages,
    load_archived_message_package,
    source_profile,
)
from .model_extraction import run_openai_compatible_extraction, validate_grounded_evidence
from .openai_compat import authentication_required
from .paths import (
    DATABASE_PATH,
    EXPORTS_DIR,
    GUI_DATABASE_PATH,
    PROJECT_ROOT,
    STUDENT_TRACK_DATABASE_PATH,
)
from .summary_service import (
    VALID_SUMMARY_SCOPES,
    export_summary_report,
    generate_period_report,
    incremental_summary_plan,
    list_summary_targets,
)
from .triage import (
    ROSTER_GATE_VERSION,
    exact_name_candidates,
    run_semantic_triage,
)

ALLOWED_ORIGIN = "http://127.0.0.1:3210"
ALLOWED_HOST = "127.0.0.1:3210"
MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
PROXY_HEADERS = {
    "forwarded",
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-real-ip",
}
PIPELINE_OPERATION_LOCK = Lock()


def _exclusive_pipeline_operation(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        if not PIPELINE_OPERATION_LOCK.acquire(blocking=False):
            source_id = source_profile()["id"]
            current = latest_open_pipeline_run(source_id)
            raise HTTPException(
                409,
                {
                    "code": "pipeline_busy",
                    "scope": "system",
                    "retryable": True,
                    "message": "已有流水线任务正在运行",
                    "runId": current["id"] if current else None,
                },
            )
        try:
            return function(*args, **kwargs)
        finally:
            PIPELINE_OPERATION_LOCK.release()

    return wrapped


def _elapsed_ms(started_at: float) -> int:
    return max(0, int(round((perf_counter() - started_at) * 1000)))


def _pipeline_error_code(error: Exception) -> str:
    if isinstance(error, StudentTrackDeliveryError):
        return error.code
    if isinstance(error, HTTPException):
        return f"http_{error.status_code}"
    return type(error).__name__


def _delivery_error_message(code: str) -> str:
    return {
        "auth_failed": "Student Track 集成凭据无效",
        "directory_conflict": "学生身份需要重新对齐",
        "invalid_batch": "当前候选数据未通过入库校验",
        "evidence_mismatch": "模型证据与原始消息不一致",
        "model_not_found": "Student Track 配置的模型不可用",
        "model_output_invalid": "Student Track 模型输出未通过校验",
        "service_unavailable": "Student Track 或其模型服务暂时不可用",
        "internal_error": "Student Track 返回了无法安全识别的错误",
    }.get(code, "Student Track 入库失败")


def _pipeline_run_counts(source_id: str) -> dict:
    counts = triage_incomplete_summary(source_id)
    return {
        "pending_count": counts["pendingTriage"],
        "ready_count": counts["readyDelivery"],
        "archived_count": counts["archivedOnly"] + counts["retiredArchived"],
        "needs_triage_count": counts["needsTriage"],
        "pending_alignment_count": counts["pendingAlignment"],
        "delivered_count": counts["delivered"],
    }


def _ensure_pipeline_run(
    source_id: str,
    trigger: str,
    profile: dict = None,
) -> dict:
    current = latest_open_pipeline_run(source_id)
    if current is not None:
        return current
    profile = profile or {}
    return start_pipeline_run(
        source_id,
        trigger=trigger,
        model_profile_id=profile.get("id") or "",
        model_name=profile.get("model") or "",
    )


def _pipeline_event_metrics(counts: dict) -> dict:
    return {
        "pendingCount": counts["pending_count"],
        "readyCount": counts["ready_count"],
        "archivedCount": counts["archived_count"],
        "needsTriageCount": counts["needs_triage_count"],
        "pendingAlignmentCount": counts["pending_alignment_count"],
        "deliveredCount": counts["delivered_count"],
    }


def _pipeline_has_unresolved_work(counts: dict) -> bool:
    return any(
        (
            counts["pending_count"],
            counts["ready_count"],
            counts["needs_triage_count"],
            counts["pending_alignment_count"],
        )
    )


class SnapshotRequest(BaseModel):
    semesterId: str = ""
    classId: str = ""


class MappingRequest(BaseModel):
    conversationId: str
    conversationTitle: str
    studentId: str
    snapshotVersion: str


class CandidateRequest(BaseModel):
    conversationId: str
    conversationTitle: str
    studentId: Optional[str] = None
    studentBusinessId: Optional[str] = None
    studentName: Optional[str] = None
    sessionCode: Optional[str] = None
    occurredAt: Optional[str] = None
    target: str = "家长"
    summary: str
    confidence: str = "medium"
    evidence: list[dict] = Field(default_factory=list)
    sourceMessageIds: list[str] = Field(default_factory=list)
    modelProvider: str = "deterministic"
    modelName: str = "manual"
    modelVersion: str = "local"
    extractionVersion: str = "1"
    snapshotVersion: Optional[str] = None


class BatchRequest(BaseModel):
    candidateIds: list[str]
    action: str


class ExportRequest(BaseModel):
    candidateIds: Optional[list[str]] = None


class SettingsRequest(BaseModel):
    cloudModelEnabled: bool = False
    provider: str = "openai-compatible"
    baseUrl: str = ""
    model: str = ""
    reasoningEffort: str = "none"
    retentionDays: int = Field(default=90, ge=1, le=3650)
    noticeRead: bool = False


class ApiKeyRequest(BaseModel):
    apiKey: str = Field(min_length=1, max_length=4096)


class ModelExtractionRequest(BaseModel):
    conversationId: str
    messageIds: list[str] = Field(min_length=1, max_length=100)
    sessionCode: str
    acknowledgeExternalData: bool = False


class DeleteDataRequest(BaseModel):
    confirmation: str


class SummaryBatchRequest(BaseModel):
    conversationIds: list[str] = Field(min_length=1, max_length=50)
    acknowledgeExternalData: bool = False
    force: bool = False
    startDate: str = ""


class SummaryPlanRequest(BaseModel):
    conversationIds: list[str] = Field(min_length=1, max_length=50)
    force: bool = False
    startDate: str = ""


class ReportRequest(BaseModel):
    periodType: str
    anchorDate: str


class TriageRequest(BaseModel):
    packageIds: list[str] = Field(default_factory=list, max_length=100)
    afterWatermark: Optional[int] = Field(default=None, ge=0)
    limit: int = Field(default=100, ge=1, le=100)


class HandoffPublishRequest(BaseModel):
    segmentIds: list[str] = Field(default_factory=list, max_length=200)
    limit: int = Field(default=100, ge=1, le=200)


class RetiredArchiveRequest(BaseModel):
    studentNames: list[str] = Field(min_length=1, max_length=500)
    thresholdMonths: int = Field(default=6)


class TriageBatchStatusRequest(BaseModel):
    segmentIds: list[str] = Field(min_length=1, max_length=200)
    status: str = Field(pattern=r"^(archived_only|needs_triage)$")
    reasonCode: str = ""


class TriageArchivePolicyRequest(BaseModel):
    thresholdMonths: int = Field(default=6)


class RosterPolicyRequest(BaseModel):
    enabled: bool = True
    refreshIntervalHours: int = Field(default=24, ge=1, le=168)
    bindingMode: str = "suggest"


class TriageAlignmentRequest(BaseModel):
    studentIds: list[str] = Field(min_length=1, max_length=20)
    snapshotVersion: str
    rememberSource: bool = False
    identityKind: str = "conversation"
    identityKey: str = ""


class ModelProfileRequest(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    baseUrl: str
    model: str
    location: str = "cloud"
    enabled: bool = True
    timeoutSeconds: int = Field(default=60, ge=5, le=120)
    reasoningEffort: str = "none"
    apiKey: str = Field(default="", max_length=4096)


class ModelAssignmentsRequest(BaseModel):
    triageProfileId: Optional[str] = None
    summaryProfileId: Optional[str] = None


class ConversationPolicyRequest(BaseModel):
    enabled: bool = True
    mode: str = "all_except_denylist"
    allowConversationIds: list[str] = Field(default_factory=list)
    denyConversationIds: list[str] = Field(default_factory=list)
    includeTitlePatterns: list[str] = Field(default_factory=list)
    excludeTitlePatterns: list[str] = Field(default_factory=list)
    excludeSubtitlePatterns: list[str] = Field(default_factory=list)


class StudentTrackIntegrationRequest(BaseModel):
    enabled: bool = True
    baseUrl: str = "http://127.0.0.1:3000"
    token: str = Field(default="", max_length=4096)


class ExceptionSegmentIdsRequest(BaseModel):
    segmentIds: list[str] = Field(min_length=1, max_length=200)


def create_app(static_directory: Path = None, allow_test_client: bool = False) -> FastAPI:
    initialize_gui_database()
    app = FastAPI(title="WeComCatch", version=__version__, docs_url=None, redoc_url=None)
    csrf_token = secrets.token_urlsafe(32)
    roster_refresh_task = None

    async def periodic_roster_refresh():
        while True:
            await asyncio.sleep(60)
            try:
                await asyncio.to_thread(_refresh_roster_if_due, False)
            except (RuntimeError, ValueError, sqlite3.Error):
                # Status is persisted by the refresh helper and shown in the GUI.
                pass

    if not allow_test_client:

        @app.on_event("startup")
        async def start_roster_refresh_worker():
            nonlocal roster_refresh_task
            roster_refresh_task = asyncio.create_task(periodic_roster_refresh())

        @app.on_event("shutdown")
        async def stop_roster_refresh_worker():
            if roster_refresh_task is not None:
                roster_refresh_task.cancel()

    @app.middleware("http")
    async def local_security(request: Request, call_next):
        client_host = request.client.host if request.client else ""
        if client_host not in {"127.0.0.1", "::1"} and not (
            allow_test_client and client_host == "testclient"
        ):
            return JSONResponse({"detail": "loopback requests only"}, status_code=403)
        allowed_host = "testserver" if allow_test_client else ALLOWED_HOST
        if request.headers.get("host") != allowed_host:
            return JSONResponse({"detail": "host rejected"}, status_code=403)
        if any(header in request.headers for header in PROXY_HEADERS):
            return JSONResponse({"detail": "forwarded requests are not accepted"}, status_code=403)
        origin = request.headers.get("origin")
        if origin and origin != ALLOWED_ORIGIN:
            return JSONResponse({"detail": "origin rejected"}, status_code=403)
        if request.method in MUTATING_METHODS:
            if origin != ALLOWED_ORIGIN:
                return JSONResponse({"detail": "origin required"}, status_code=403)
            cookie_token = request.cookies.get("wcc_csrf")
            header_token = request.headers.get("x-csrf-token")
            if (
                not cookie_token
                or not secrets.compare_digest(cookie_token, csrf_token)
                or not header_token
                or not secrets.compare_digest(header_token, csrf_token)
            ):
                return JSONResponse({"detail": "CSRF token rejected"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'"
        )
        return response

    @app.get("/api/v1/security/csrf")
    def csrf():
        response = JSONResponse({"token": csrf_token})
        response.set_cookie(
            "wcc_csrf", csrf_token, httponly=True, samesite="strict", secure=False, path="/"
        )
        return response

    @app.get("/api/v1/overview")
    def overview():
        archive = archive_status()
        candidates = list_candidates()
        return {
            "archive": archive,
            "sync": archive_job_status(),
            "candidates": {
                status: sum(item["status"] == status for item in candidates)
                for status in (
                    "pending_mapping",
                    "pending_review",
                    "confirmed",
                    "exported",
                    "ignored",
                )
            },
            "summaries": {
                "conversationCount": len(list_conversation_summaries(latest_only=True)),
                "reportCount": len(list_summary_reports(200)),
            },
            "tasks": TASKS.snapshot(),
            "safetyMode": "no_outbound_communication",
            "cloudModelEnabled": bool(
                load_settings().get("model", {}).get("cloudModelEnabled", False)
            ),
        }

    @app.post("/api/v1/tasks/{command}")
    def start_task(command: str):
        try:
            return TASKS.start_cli_task(command)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @app.get("/api/v1/events")
    def events(request: Request):
        try:
            last_id = int(
                request.headers.get("last-event-id") or request.query_params.get("after") or 0
            )
        except ValueError:
            last_id = 0

        async def stream():
            sequence = last_id
            while not await request.is_disconnected():
                items = await asyncio.to_thread(TASKS.events_after, sequence, 2)
                if not items:
                    yield ": heartbeat\n\n"
                    continue
                for item in items:
                    sequence = item["id"]
                    yield f"id: {sequence}\nevent: {item['type']}\ndata: {json.dumps(item['data'], ensure_ascii=False)}\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream")

    @app.get("/api/v1/conversations")
    def conversations(limit: int = 100, offset: int = 0):
        limit = max(1, min(limit, 250))
        with sqlite3.connect(DATABASE_PATH) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """SELECT id, title, subtitle, archive_status, message_count,
                          last_archived_at, last_seen_at
                   FROM conversation_current_state
                   WHERE is_filtered=0
                   ORDER BY COALESCE(last_seen_at, first_seen_at) DESC
                   LIMIT ? OFFSET ?""",
                (limit, max(0, offset)),
            ).fetchall()
        return [dict(row) for row in rows]

    @app.get("/api/v1/conversations/{conversation_id}/messages")
    def messages(conversation_id: str, limit: int = 200):
        with sqlite3.connect(DATABASE_PATH) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """SELECT id, sent_at, time_context, sender, direction, message_type,
                          content, confidence
                   FROM messages WHERE conversation_id=?
                   ORDER BY sequence_order, created_at LIMIT ?""",
                (conversation_id, max(1, min(limit, 500))),
            ).fetchall()
        return [dict(row) for row in rows]

    @app.get("/api/v1/message-packages")
    def message_packages(
        afterWatermark: int = 0,
        limit: int = 100,
        conversationId: str = "",
        includeLowValue: bool = False,
    ):
        try:
            return list_candidate_message_packages(
                afterWatermark, limit, conversationId, includeLowValue
            )
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/v1/directory")
    def directory(semesterId: str = "", classId: str = ""):
        try:
            return _directory_provider().snapshot(semesterId, classId)
        except (sqlite3.Error, RuntimeError, ValueError) as error:
            raise HTTPException(503, "Student Track directory is unavailable") from error

    @app.get("/api/v1/directory/snapshots")
    def snapshots():
        return list_directory_snapshots()

    @app.post("/api/v1/directory/snapshots")
    def create_snapshot(request: SnapshotRequest):
        try:
            payload = _directory_provider().snapshot(request.semesterId, request.classId)
            return {**save_directory_snapshot(payload), "directory": payload}
        except (sqlite3.Error, ValueError) as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/v1/directory/refresh-status")
    def directory_refresh_status():
        return _roster_refresh_status()

    @app.post("/api/v1/directory/refresh")
    def refresh_directory():
        try:
            return _refresh_roster_if_due(True)
        except (sqlite3.Error, RuntimeError, ValueError) as error:
            raise HTTPException(409, str(error)) from error

    @app.post("/api/v1/directory/binding-suggestions/{suggestion_id}/accept")
    def accept_binding_suggestion(suggestion_id: str):
        stored = load_settings()
        suggestions = stored.get("rosterBindingSuggestions") or []
        suggestion = next(
            (item for item in suggestions if item.get("id") == suggestion_id),
            None,
        )
        if suggestion is None or suggestion.get("status") != "pending":
            raise HTTPException(404, "binding suggestion is no longer pending")
        try:
            snapshot = get_directory_snapshot(suggestion["snapshotVersion"])
            student = next(
                item
                for item in snapshot.get("students") or []
                if item.get("id") == suggestion["studentId"]
            )
            mapping = save_source_identity_mapping(
                suggestion["sourceId"],
                suggestion["conversationId"],
                suggestion["conversationTitle"],
                student,
                snapshot["version"],
            )
            suggestion["status"] = "accepted"
            suggestion["resolvedAt"] = datetime.now(timezone.utc).isoformat()
            save_setting("rosterBindingSuggestions", suggestions)
            return {"suggestion": suggestion, "mapping": mapping}
        except (StopIteration, ValueError) as error:
            raise HTTPException(409, "student is no longer in the current roster") from error

    @app.get("/api/v1/mappings")
    def mappings():
        titles = {item["id"]: item.get("title") or "" for item in conversations(250, 0)}
        return list_mappings(titles)

    @app.post("/api/v1/mappings")
    def create_mapping(request: MappingRequest):
        try:
            return save_mapping(request.model_dump())
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/v1/candidates")
    def candidates(status: str = ""):
        return list_candidates(status)

    @app.get("/api/v1/triage")
    def triage_segments(status: str = ""):
        return list_triage_segments(status)

    @app.get("/api/v1/handoff")
    def local_handoff_overview():
        return handoff_overview()

    @app.post("/api/v1/handoff/publish")
    def publish_local_handoff(request: HandoffPublishRequest):
        try:
            if request.segmentIds:
                results = [publish_segment(segment_id) for segment_id in request.segmentIds]
                return {
                    "published": sum(item["status"] == "published" for item in results),
                    "duplicates": sum(item["status"] == "duplicate" for item in results),
                    "failed": 0,
                    "items": results,
                    "errors": [],
                }
            return publish_ready(request.limit)
        except HandoffError as error:
            raise HTTPException(
                409,
                {
                    "code": error.code,
                    "scope": "item",
                    "retryable": error.code != "package_conflict",
                    "message": str(error),
                },
            ) from error

    @app.post("/api/v1/handoff/publish/{segment_id}")
    def publish_local_handoff_segment(segment_id: str):
        try:
            return publish_segment(segment_id)
        except HandoffError as error:
            raise HTTPException(
                409,
                {
                    "code": error.code,
                    "scope": "item",
                    "retryable": error.code != "package_conflict",
                    "message": str(error),
                },
            ) from error

    @app.get("/api/v1/triage/progress")
    def triage_progress():
        source_id = source_profile()["id"]
        segments = list_triage_segments()
        source_segments = [item for item in segments if item["sourceId"] == source_id]
        gate_remaining = count_candidate_message_packages(get_roster_gate_watermark(source_id))
        triage_remaining = count_candidate_message_packages(get_triage_watermark(source_id))
        failures = [
            item
            for item in source_segments
            if any(str(reason).startswith("model_failed") for reason in item["reasonCodes"])
        ]
        incomplete = triage_incomplete_summary(source_id)
        return {
            "sourceId": source_id,
            "gatePending": gate_remaining,
            "triageWatermarkRemaining": triage_remaining,
            "segmentCount": len(source_segments),
            "failed": len(failures),
            "unresolvedLlm": incomplete["needsTriage"],
            "quarantinedDelivery": incomplete["deliveryFailed"],
            "baselineSecondsPerItem": 3.0,
            "archiveThresholdMonths": _triage_archive_threshold(),
            **incomplete,
        }

    @app.post("/api/v1/roster-gate/run")
    @_exclusive_pipeline_operation
    def run_roster_gate():
        """One-click scoped gate — only ST-roster conversations with 3-month activity.

        Finds conversations that (a) title-match a roster name or have a valid
        identity mapping AND (b) have messages within the last 90 days.
        All packages from these conversations go directly to pending_triage.
        """
        started_at = perf_counter()
        source_id = source_profile()["id"]
        stored = load_settings()
        assignments = stored.get("modelAssignments") or {}
        profile = next(
            (
                item
                for item in _model_profiles(stored)
                if item.get("id") == assignments.get("triageProfileId")
            ),
            {},
        )
        run = start_pipeline_run(
            source_id,
            trigger="gui",
            model_profile_id=profile.get("id") or "",
            model_name=profile.get("model") or "",
        )
        try:
            snapshot = _directory_provider().snapshot()
            save_directory_snapshot(snapshot)
            roster_names = [
                str(s.get("name") or "").strip()
                for s in snapshot.get("students") or []
                if s.get("name")
            ]
            cutoff = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()

            # Collect candidate conversation IDs
            candidate_ids: set[str] = set()
            with sqlite3.connect(DATABASE_PATH) as archive_conn:
                archive_conn.row_factory = sqlite3.Row
                for name in roster_names:
                    for row in archive_conn.execute(
                        "SELECT id FROM conversation_current_state WHERE title LIKE ?",
                        (f"%{name}%",),
                    ).fetchall():
                        candidate_ids.add(row["id"])
            # Also add from source_identity_mappings (gui DB)
            with sqlite3.connect(GUI_DATABASE_PATH) as gui_conn:
                gui_conn.row_factory = sqlite3.Row
                mapped_rows = gui_conn.execute(
                    "SELECT DISTINCT conversation_id FROM source_identity_mappings WHERE status='valid'"
                ).fetchall()
                candidate_ids.update(row["conversation_id"] for row in mapped_rows)
            # Filter by 3-month activity in archive
            active_ids: list[str] = []
            with sqlite3.connect(DATABASE_PATH) as archive_conn:
                archive_conn.row_factory = sqlite3.Row
                for cid in candidate_ids:
                    row = archive_conn.execute(
                        "SELECT MAX(created_at) AS last_at FROM messages WHERE conversation_id=?",
                        (cid,),
                    ).fetchone()
                    if row and row["last_at"] and str(row["last_at"]) >= cutoff:
                        active_ids.append(cid)
            if not active_ids:
                save_roster_gate_watermark(source_id, get_roster_gate_watermark(source_id))
                duration_ms = _elapsed_ms(started_at)
                counts = _pipeline_run_counts(source_id)
                update_pipeline_run(
                    run["id"],
                    "checkpoint" if _pipeline_has_unresolved_work(counts) else "noop",
                    gated_count=0,
                    duration_delta_ms=duration_ms,
                    **counts,
                )
                record_pipeline_event(
                    "roster_gate",
                    "noop",
                    source_id=source_id,
                    run_id=run["id"],
                    duration_ms=duration_ms,
                    metrics={
                        **_pipeline_event_metrics(counts),
                        "gatedCount": 0,
                        "scopedConversationCount": 0,
                    },
                )
                return {
                    "sourceId": source_id,
                    "gated": 0,
                    "archived": 0,
                    "pendingTriage": 0,
                    "scopedConversations": 0,
                    "directoryVersion": snapshot["version"],
                    "runId": run["id"],
                }
            start_watermark = get_roster_gate_watermark(source_id)
            package_result = list_candidate_message_packages(
                start_watermark,
                limit=500,
                include_low_value=True,
                scope_conversation_ids=active_ids,
            )
            packages = package_result["packages"]
            pending = 0
            for package in packages:
                remembered = remembered_student_ids(
                    package["sourceId"],
                    package["conversation"]["id"],
                    package["conversation"].get("title") or "",
                    [item.get("sender") or "" for item in package.get("messages") or []],
                )
                candidates = exact_name_candidates(package, snapshot, remembered)
                save_triage_segment(
                    package,
                    {
                        "decision": "student_related",
                        "studentNames": [s["name"] for s in candidates["students"]],
                        "unmatchedStudentNames": candidates["ambiguousNames"],
                        "relevantMessageIds": [
                            str(item.get("id") or "")
                            for item in package.get("messages") or []
                            if item.get("id")
                        ],
                        "reasonCodes": ["roster_gate_pass"],
                        "classifier": ROSTER_GATE_VERSION,
                        "modelProfileId": None,
                        "modelName": None,
                    },
                    snapshot,
                    override_status="pending_triage",
                )
                pending += 1
            # Clean up stale segments: archive existing in-pool segments whose
            # conversation is no longer in scope (student left roster or inactive).
            stale_archived = 0
            stale_statuses = {"pending_triage", "pending_alignment", "other_review", "needs_triage"}
            with sqlite3.connect(GUI_DATABASE_PATH) as gui_conn:
                gui_conn.row_factory = sqlite3.Row
                placeholders = ",".join("?" for _ in stale_statuses)
                stale_params = tuple(stale_statuses)
                for row in gui_conn.execute(
                    f"SELECT id, conversation_id FROM triage_segments WHERE status IN ({placeholders})",
                    stale_params,
                ).fetchall():
                    if row["conversation_id"] not in active_ids:
                        gui_conn.execute(
                            "UPDATE triage_segments SET status='archived_only', updated_at=? WHERE id=?",
                            (datetime.now(timezone.utc).isoformat(), row["id"]),
                        )
                        stale_archived += 1

            next_watermark = save_roster_gate_watermark(source_id, package_result["nextWatermark"])
            response = {
                "sourceId": source_id,
                "gated": pending,
                "archived": 0,
                "pendingTriage": pending,
                "staleArchived": stale_archived,
                "scopedConversations": len(active_ids),
                "startWatermark": start_watermark,
                "nextWatermark": next_watermark,
                "hasMore": package_result["hasMore"],
                "directoryVersion": snapshot["version"],
                "runId": run["id"],
            }
            duration_ms = _elapsed_ms(started_at)
            counts = _pipeline_run_counts(source_id)
            update_pipeline_run(
                run["id"],
                "checkpoint" if _pipeline_has_unresolved_work(counts) else "noop",
                gated_count=pending,
                duration_delta_ms=duration_ms,
                **counts,
            )
            record_pipeline_event(
                "roster_gate",
                "completed" if pending or stale_archived else "noop",
                source_id=source_id,
                run_id=run["id"],
                item_count=pending,
                duration_ms=duration_ms,
                metrics={
                    **_pipeline_event_metrics(counts),
                    "gatedCount": pending,
                    "staleArchivedCount": stale_archived,
                    "scopedConversationCount": len(active_ids),
                    "hasMore": bool(package_result["hasMore"]),
                },
            )
            return response
        except (RuntimeError, ValueError, sqlite3.Error) as error:
            duration_ms = _elapsed_ms(started_at)
            error_code = _pipeline_error_code(error)
            record_pipeline_event(
                "roster_gate",
                "failed",
                source_id=source_id,
                run_id=run["id"],
                duration_ms=duration_ms,
                error_code=error_code,
            )
            update_pipeline_run(
                run["id"],
                "failed",
                failed_delta=1,
                duration_delta_ms=duration_ms,
                error_code=error_code,
                **_pipeline_run_counts(source_id),
            )
            raise HTTPException(409, str(error)) from error

    @app.get("/api/v1/roster-gate/progress")
    def roster_gate_progress():
        source_id = source_profile()["id"]
        gate_remaining = count_candidate_message_packages(get_roster_gate_watermark(source_id))
        source_segments = [item for item in list_triage_segments() if item["sourceId"] == source_id]
        pending = sum(1 for item in source_segments if item["status"] == "pending_triage")
        return {
            "sourceId": source_id,
            "gatePending": gate_remaining,
            "pendingTriage": pending,
            "totalSegments": len(source_segments),
        }

    @app.post("/api/v1/triage/archive-policy")
    def save_triage_archive_policy(request: TriageArchivePolicyRequest):
        if request.thresholdMonths not in {3, 6}:
            raise HTTPException(400, "thresholdMonths must be 3 or 6")
        value = {"thresholdMonths": request.thresholdMonths}
        save_setting("triageArchivePolicy", value)
        return value

    @app.get("/api/v1/triage/retired-eligibility")
    def retired_eligibility(thresholdMonths: int = 6):
        if thresholdMonths not in {3, 6}:
            raise HTTPException(400, "thresholdMonths must be 3 or 6")
        try:
            return {
                "thresholdMonths": thresholdMonths,
                "items": _retired_identity_eligibility(thresholdMonths),
                "archived": list_retired_student_identities(),
            }
        except (RuntimeError, ValueError, sqlite3.Error) as error:
            raise HTTPException(409, str(error)) from error

    @app.post("/api/v1/triage/archive-retired")
    def archive_retired(request: RetiredArchiveRequest):
        if request.thresholdMonths not in {3, 6}:
            raise HTTPException(400, "thresholdMonths must be 3 or 6")
        try:
            eligibility = {
                item["studentName"]: item
                for item in _retired_identity_eligibility(request.thresholdMonths)
            }
            names = list(
                dict.fromkeys(name.strip() for name in request.studentNames if name.strip())
            )
            invalid = [
                name
                for name in names
                if name not in eligibility or not eligibility[name]["eligible"]
            ]
            if invalid:
                raise ValueError("archive conditions are not satisfied: " + "、".join(invalid[:8]))
            result = archive_retired_student_identities(
                [eligibility[name] for name in names],
                request.thresholdMonths,
            )
            return {**result, "thresholdMonths": request.thresholdMonths}
        except (RuntimeError, ValueError, sqlite3.Error) as error:
            raise HTTPException(409, str(error)) from error

    @app.post("/api/v1/triage/run")
    @_exclusive_pipeline_operation
    def run_triage(request: TriageRequest):
        """Run semantic triage on roster-gate-passing segments only."""
        started_at = perf_counter()
        source_id = source_profile()["id"]
        stored = load_settings()
        profiles = _model_profiles(stored)
        assignments = stored.get("modelAssignments") or {}
        profile = next(
            (item for item in profiles if item.get("id") == assignments.get("triageProfileId")),
            None,
        )
        run = _ensure_pipeline_run(source_id, "api-recovery", profile)
        if profile is None:
            duration_ms = _elapsed_ms(started_at)
            record_pipeline_event(
                "semantic_triage",
                "blocked",
                source_id=source_id,
                run_id=run["id"],
                duration_ms=duration_ms,
                error_code="model_not_configured",
            )
            update_pipeline_run(
                run["id"],
                "failed",
                failed_delta=1,
                duration_delta_ms=duration_ms,
                error_code="model_not_configured",
                **_pipeline_run_counts(source_id),
            )
            raise HTTPException(409, "a semantic triage model profile must be selected")
        try:
            snapshot = _directory_provider().snapshot()
            save_directory_snapshot(snapshot)
            pending = [
                item
                for item in list_triage_segments(status="pending_triage")
                if item["sourceId"] == source_id
            ]
            requested = set(request.packageIds)
            targets = [item for item in pending if not requested or item["id"] in requested][
                : request.limit
            ]
            output = []
            for segment in targets:
                try:
                    package = load_archived_message_package(
                        segment["messageIds"], segment["conversationId"]
                    )
                except ValueError:
                    continue
                remembered = remembered_student_ids(
                    segment["sourceId"],
                    segment["conversationId"],
                    segment["conversationTitle"],
                    [item.get("sender") or "" for item in package.get("messages") or []],
                )
                candidates = exact_name_candidates(package, snapshot, remembered)
                result = run_semantic_triage(
                    profile,
                    package,
                    candidates["students"],
                    fallback_profiles=profiles,
                )
                result["ambiguousNames"] = candidates["ambiguousNames"]
                output.append(save_triage_segment(package, result, snapshot))
            processed = len(output)
            if processed:
                max_watermark = max(item.get("sourceWatermark") or 0 for item in output)
                save_triage_watermark(source_id, max_watermark)
            response = {
                "processed": processed,
                "segments": output,
                "hasMore": len(pending) > len(targets),
                "remainingPending": max(0, len(pending) - len(targets)),
                "directoryVersion": snapshot["version"],
                "runId": run["id"],
            }
            duration_ms = _elapsed_ms(started_at)
            counts = _pipeline_run_counts(source_id)
            failure_count = sum(item["status"] == "needs_triage" for item in output)
            run_status = "checkpoint" if _pipeline_has_unresolved_work(counts) else "completed"
            update_pipeline_run(
                run["id"],
                run_status,
                processed_delta=processed,
                failed_delta=0,
                duration_delta_ms=duration_ms,
                **counts,
            )
            record_pipeline_event(
                "semantic_triage",
                "checkpoint"
                if _pipeline_has_unresolved_work(counts)
                else ("completed" if processed else "noop"),
                source_id=source_id,
                run_id=run["id"],
                item_count=processed,
                duration_ms=duration_ms,
                metrics={
                    **_pipeline_event_metrics(counts),
                    "processedCount": processed,
                    "remainingCount": response["remainingPending"],
                    "unresolvedItemCount": failure_count,
                    "hasMore": response["hasMore"],
                },
            )
            return response
        except (RuntimeError, ValueError, sqlite3.Error) as error:
            duration_ms = _elapsed_ms(started_at)
            error_code = _pipeline_error_code(error)
            record_pipeline_event(
                "semantic_triage",
                "failed",
                source_id=source_id,
                run_id=run["id"],
                duration_ms=duration_ms,
                error_code=error_code,
            )
            update_pipeline_run(
                run["id"],
                "failed",
                failed_delta=1,
                duration_delta_ms=duration_ms,
                error_code=error_code,
                **_pipeline_run_counts(source_id),
            )
            raise HTTPException(409, str(error)) from error

    @app.post("/api/v1/triage/{segment_id}/align")
    def align_segment(segment_id: str, request: TriageAlignmentRequest):
        started_at = perf_counter()
        source_id = source_profile()["id"]
        run = _ensure_pipeline_run(source_id, "manual-recovery")
        try:
            result = align_triage_segment(
                segment_id,
                request.studentIds,
                request.snapshotVersion,
                request.rememberSource,
                request.identityKind,
                request.identityKey,
            )
            duration_ms = _elapsed_ms(started_at)
            counts = _pipeline_run_counts(source_id)
            update_pipeline_run(
                run["id"],
                "checkpoint" if _pipeline_has_unresolved_work(counts) else "completed",
                duration_delta_ms=duration_ms,
                **counts,
            )
            record_pipeline_event(
                "manual_alignment",
                "completed",
                source_id=source_id,
                run_id=run["id"],
                item_count=1,
                duration_ms=duration_ms,
                metrics={
                    **_pipeline_event_metrics(counts),
                    "studentCount": len(request.studentIds),
                    "rememberSource": request.rememberSource,
                    "resultingStatus": result["status"],
                },
            )
            return result
        except ValueError as error:
            duration_ms = _elapsed_ms(started_at)
            error_code = _pipeline_error_code(error)
            record_pipeline_event(
                "manual_alignment",
                "failed",
                source_id=source_id,
                run_id=run["id"],
                duration_ms=duration_ms,
                error_code=error_code,
            )
            update_pipeline_run(
                run["id"],
                "failed",
                failed_delta=1,
                duration_delta_ms=duration_ms,
                error_code=error_code,
                **_pipeline_run_counts(source_id),
            )
            raise HTTPException(400, str(error)) from error

    @app.post("/api/v1/triage/{segment_id}/retry")
    def retry_triage_segment(segment_id: str):
        started_at = perf_counter()
        source_id = source_profile()["id"]
        stored = load_settings()
        profiles = _model_profiles(stored)
        assignments = stored.get("modelAssignments") or {}
        profile = next(
            (item for item in profiles if item.get("id") == assignments.get("triageProfileId")),
            None,
        )
        run = _ensure_pipeline_run(source_id, "manual-recovery", profile)
        if profile is None:
            duration_ms = _elapsed_ms(started_at)
            record_pipeline_event(
                "triage_retry",
                "blocked",
                source_id=source_id,
                run_id=run["id"],
                duration_ms=duration_ms,
                error_code="model_not_configured",
            )
            update_pipeline_run(
                run["id"],
                "failed",
                failed_delta=1,
                duration_delta_ms=duration_ms,
                error_code="model_not_configured",
                **_pipeline_run_counts(source_id),
            )
            raise HTTPException(409, "a semantic triage model profile must be selected")
        try:
            segment = get_triage_segment(segment_id)
            if segment["status"] != "needs_triage":
                raise ValueError("only unresolved triage segments can be retried")
            package = load_archived_message_package(
                segment["messageIds"], segment["conversationId"]
            )
            snapshot = _directory_provider().snapshot()
            save_directory_snapshot(snapshot)
            remembered = remembered_student_ids(
                package["sourceId"],
                package["conversation"]["id"],
                package["conversation"].get("title") or "",
                [item.get("sender") or "" for item in package.get("messages") or []],
            )
            candidates = exact_name_candidates(package, snapshot, remembered)
            result = run_semantic_triage(
                profile,
                package,
                candidates["students"],
                fallback_profiles=profiles,
            )
            result["ambiguousNames"] = candidates["ambiguousNames"]
            saved = save_triage_segment(package, result, snapshot)
            duration_ms = _elapsed_ms(started_at)
            counts = _pipeline_run_counts(source_id)
            unresolved = saved["status"] == "needs_triage"
            update_pipeline_run(
                run["id"],
                "checkpoint" if _pipeline_has_unresolved_work(counts) else "completed",
                processed_delta=1,
                failed_delta=0,
                duration_delta_ms=duration_ms,
                **counts,
            )
            record_pipeline_event(
                "triage_retry",
                "blocked" if unresolved else "completed",
                source_id=source_id,
                run_id=run["id"],
                item_count=1,
                duration_ms=duration_ms,
                metrics={
                    **_pipeline_event_metrics(counts),
                    "processedCount": 1,
                    "unresolvedItemCount": 1 if unresolved else 0,
                    "resultingStatus": saved["status"],
                },
            )
            return saved
        except (RuntimeError, ValueError, sqlite3.Error) as error:
            duration_ms = _elapsed_ms(started_at)
            error_code = _pipeline_error_code(error)
            record_pipeline_event(
                "triage_retry",
                "failed",
                source_id=source_id,
                run_id=run["id"],
                duration_ms=duration_ms,
                error_code=error_code,
            )
            update_pipeline_run(
                run["id"],
                "failed",
                failed_delta=1,
                duration_delta_ms=duration_ms,
                error_code=error_code,
                **_pipeline_run_counts(source_id),
            )
            raise HTTPException(409, str(error)) from error

    @app.post("/api/v1/triage/{segment_id}/deliver")
    def deliver_segment(segment_id: str):
        started_at = perf_counter()
        source_id = source_profile()["id"]
        run = _ensure_pipeline_run(source_id, "manual-delivery")
        try:
            stored = load_settings().get("studentTrack") or {}
            if not stored.get("enabled") or not ModelKeychain("student-track-integration").exists():
                raise RuntimeError("Student Track API integration is not configured")
            result = StudentTrackApiDeliveryAdapter(
                stored.get("baseUrl") or "http://127.0.0.1:3000",
                ModelKeychain("student-track-integration").load(),
            ).deliver(segment_id)
            duration_ms = _elapsed_ms(started_at)
            counts = _pipeline_run_counts(source_id)
            update_pipeline_run(
                run["id"],
                "checkpoint" if _pipeline_has_unresolved_work(counts) else "completed",
                duration_delta_ms=duration_ms,
                **counts,
            )
            record_pipeline_event(
                "student_track_delivery",
                "completed",
                source_id=source_id,
                run_id=run["id"],
                item_count=1,
                duration_ms=duration_ms,
                metrics={
                    **_pipeline_event_metrics(counts),
                    "draftCount": len(result.get("drafts") or []),
                    "resultingStatus": "delivered",
                },
            )
            return result
        except StudentTrackDeliveryError as error:
            duration_ms = _elapsed_ms(started_at)
            record_pipeline_event(
                "student_track_delivery",
                "blocked" if error.scope == "system" else "failed",
                source_id=source_id,
                run_id=run["id"],
                duration_ms=duration_ms,
                error_code=error.code,
            )
            update_pipeline_run(
                run["id"],
                "failed" if error.scope == "system" else "checkpoint",
                failed_delta=1,
                duration_delta_ms=duration_ms,
                error_code=error.code,
                **_pipeline_run_counts(source_id),
            )
            status = (
                409
                if error.code == "directory_conflict"
                else (422 if error.scope == "item" else 503)
            )
            raise HTTPException(
                status,
                {
                    "code": error.code,
                    "scope": error.scope,
                    "retryable": error.retryable,
                    "message": _delivery_error_message(error.code),
                },
            ) from error
        except (ValueError, RuntimeError) as error:
            duration_ms = _elapsed_ms(started_at)
            error_code = _pipeline_error_code(error)
            record_pipeline_event(
                "student_track_delivery",
                "failed",
                source_id=source_id,
                run_id=run["id"],
                duration_ms=duration_ms,
                error_code=error_code,
            )
            update_pipeline_run(
                run["id"],
                "failed",
                failed_delta=1,
                duration_delta_ms=duration_ms,
                error_code=error_code,
                **_pipeline_run_counts(source_id),
            )
            raise HTTPException(409, "Student Track delivery validation failed") from error

    @app.post("/api/v1/triage/batch-status")
    def update_triage_batch_status(request: TriageBatchStatusRequest):
        started_at = perf_counter()
        source_id = source_profile()["id"]
        run = _ensure_pipeline_run(source_id, "manual-recovery")
        try:
            result = batch_update_triage_status(
                request.segmentIds,
                request.status,
                request.reasonCode,
            )
            duration_ms = _elapsed_ms(started_at)
            counts = _pipeline_run_counts(source_id)
            update_pipeline_run(
                run["id"],
                "checkpoint" if _pipeline_has_unresolved_work(counts) else "completed",
                duration_delta_ms=duration_ms,
                **counts,
            )
            record_pipeline_event(
                "batch_status_update",
                "completed",
                source_id=source_id,
                run_id=run["id"],
                item_count=result["updated"],
                duration_ms=duration_ms,
                metrics={
                    **_pipeline_event_metrics(counts),
                    "resultingStatus": result["status"],
                },
            )
            return result
        except ValueError as error:
            duration_ms = _elapsed_ms(started_at)
            error_code = _pipeline_error_code(error)
            record_pipeline_event(
                "batch_status_update",
                "failed",
                source_id=source_id,
                run_id=run["id"],
                duration_ms=duration_ms,
                error_code=error_code,
            )
            update_pipeline_run(
                run["id"],
                "failed",
                failed_delta=1,
                duration_delta_ms=duration_ms,
                error_code=error_code,
                **_pipeline_run_counts(source_id),
            )
            raise HTTPException(400, str(error)) from error

    @app.get("/api/v1/triage/incomplete")
    def triage_incomplete():
        return triage_incomplete_summary(source_profile()["id"])

    @app.get("/api/v1/exceptions")
    def exceptions(
        category: str = "",
        scope: str = "active",
        limit: int = 200,
    ):
        try:
            result = list_exceptions(category=category, scope=scope, limit=limit)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        return {
            **result,
            "categories": sorted(VALID_CATEGORIES),
            "labels": {key: CATEGORY_LABELS[key] for key in sorted(VALID_CATEGORIES)},
        }

    @app.post("/api/v1/exceptions/{segment_id}/defer")
    def defer_exception(segment_id: str):
        try:
            return defer_segment(segment_id)
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.post("/api/v1/exceptions/{segment_id}/resume")
    def resume_exception(segment_id: str):
        try:
            return resume_segment(segment_id)
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.post("/api/v1/exceptions/{segment_id}/trash")
    def trash_exception(segment_id: str):
        try:
            return trash_segment(segment_id)
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.post("/api/v1/exceptions/{segment_id}/restore")
    def restore_exception(segment_id: str):
        try:
            return restore_segment(segment_id)
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.post("/api/v1/exceptions/defer")
    def defer_exceptions_bulk(request: ExceptionSegmentIdsRequest):
        try:
            return defer_segments(request.segmentIds)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/v1/exceptions/resume")
    def resume_exceptions_bulk(request: ExceptionSegmentIdsRequest):
        try:
            return resume_segments(request.segmentIds)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/v1/exceptions/trash")
    def trash_exceptions_bulk(request: ExceptionSegmentIdsRequest):
        try:
            return trash_segments(request.segmentIds)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/v1/exceptions/restore")
    def restore_exceptions_bulk(request: ExceptionSegmentIdsRequest):
        try:
            return restore_segments(request.segmentIds)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/v1/candidates")
    def new_candidate(request: CandidateRequest):
        try:
            payload = request.model_dump()
            selected_messages = _load_messages(request.conversationId, request.sourceMessageIds)
            payload["evidence"] = validate_grounded_evidence(
                selected_messages, payload.get("evidence") or []
            )
            return create_candidate(payload)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/v1/extractions/openai-compatible")
    def model_extraction(request: ModelExtractionRequest):
        conversation_title = _conversation_title(request.conversationId)
        mapping = next(
            (
                item
                for item in list_mappings({request.conversationId: conversation_title})
                if item["conversationId"] == request.conversationId and item["status"] == "valid"
            ),
            None,
        )
        if mapping is None:
            raise HTTPException(400, "a valid manual contact mapping is required")
        selected_messages = _load_messages(request.conversationId, request.messageIds)
        model_settings = load_settings().get("model", {})
        try:
            extracted = run_openai_compatible_extraction(
                model_settings, selected_messages, request.acknowledgeExternalData
            )
            return create_candidate(
                {
                    "conversationId": request.conversationId,
                    "conversationTitle": conversation_title,
                    "studentId": mapping["studentId"],
                    "studentBusinessId": mapping["studentBusinessId"],
                    "studentName": mapping["studentName"],
                    "sessionCode": request.sessionCode,
                    "occurredAt": next(
                        (
                            item.get("sent_at")
                            for item in reversed(selected_messages)
                            if item.get("sent_at")
                        ),
                        None,
                    ),
                    "summary": extracted["summary"],
                    "confidence": extracted["confidence"],
                    "evidence": extracted["evidence"],
                    "sourceMessageIds": request.messageIds,
                    "modelProvider": "openai-compatible",
                    "modelName": model_settings.get("model") or "",
                    "modelVersion": "configured",
                    "extractionVersion": "1",
                    "snapshotVersion": mapping["snapshotVersion"],
                }
            )
        except RuntimeError as error:
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/v1/candidates/batch")
    def candidate_batch(request: BatchRequest):
        status_by_action = {
            "confirm": "confirmed",
            "ignore": "ignored",
            "requeue": "pending_review",
        }
        if request.action not in status_by_action:
            raise HTTPException(400, "unsupported batch action")
        try:
            return update_candidate_status(request.candidateIds, status_by_action[request.action])
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/v1/summaries/targets")
    def summary_targets(limit: int = 250, scope: str = "feedback_only"):
        try:
            return {
                "scope": scope,
                "validScopes": list(VALID_SUMMARY_SCOPES),
                "items": list_summary_targets(limit, scope),
            }
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/v1/summaries")
    def summaries(conversationId: str = "", latestOnly: bool = True):
        return list_conversation_summaries(conversationId, latestOnly)

    @app.post("/api/v1/summaries/plan")
    def summary_plan(request: SummaryPlanRequest):
        output = []
        try:
            for conversation_id in dict.fromkeys(request.conversationIds):
                plan = incremental_summary_plan(conversation_id, request.force, request.startDate)
                output.append(
                    {
                        "conversationId": conversation_id,
                        "conversationTitle": plan["conversationTitle"],
                        "pendingMessageCount": plan["pendingMessageCount"],
                        "nextChunkMessageCount": len(plan["messages"]),
                        "remainingMessageCount": plan["remainingMessageCount"],
                        "estimatedModelCalls": plan["estimatedChunkCount"],
                        "invalidationReason": plan["invalidationReason"],
                        "previousSummaryId": plan["previousSummaryId"],
                    }
                )
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        return {
            "conversationCount": len(output),
            "items": output,
            "estimatedModelCalls": sum(item["estimatedModelCalls"] for item in output),
            "failureStrategy": "continue",
        }

    @app.post("/api/v1/summaries/batch")
    def start_summary_batch(request: SummaryBatchRequest):
        model_settings = load_settings().get("model", {})
        if not model_settings.get("cloudModelEnabled"):
            raise HTTPException(409, "cloud model is disabled")
        if not request.acknowledgeExternalData:
            raise HTTPException(400, "external data boundary acknowledgement is required")
        if authentication_required(model_settings.get("baseUrl")) and not ModelKeychain().exists():
            raise HTTPException(409, "model key is not configured")
        try:
            oversized = []
            for conversation_id in dict.fromkeys(request.conversationIds):
                plan = incremental_summary_plan(conversation_id, request.force, request.startDate)
                if plan["estimatedChunkCount"] > 20:
                    oversized.append(conversation_id)
            if oversized:
                raise ValueError(
                    "summary range exceeds 20 model calls for a conversation; "
                    "choose a later start date"
                )
            return TASKS.start_summary_task(
                request.conversationIds,
                model_settings,
                request.acknowledgeExternalData,
                request.force,
                request.startDate,
            )
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @app.get("/api/v1/reports")
    def reports(limit: int = 50):
        return list_summary_reports(limit)

    @app.post("/api/v1/reports")
    def create_report(request: ReportRequest, scope: str = "feedback_only"):
        try:
            return generate_period_report(request.periodType, request.anchorDate, scope)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/v1/reports/{report_id}/export")
    def export_report(report_id: str):
        try:
            return export_summary_report(get_summary_report(report_id))
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.post("/api/v1/student-track/export/preview")
    def export_preview(request: ExportRequest):
        return StudentTrackLegacyJsonAdapter().preview(request.candidateIds)

    @app.post("/api/v1/student-track/export")
    def export_candidates(request: ExportRequest):
        try:
            return StudentTrackLegacyJsonAdapter().export(request.candidateIds)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/v1/settings")
    def settings():
        stored = load_settings()
        return {
            "model": {
                "cloudModelEnabled": False,
                "provider": "openai-compatible",
                "baseUrl": "",
                "model": "",
                "reasoningEffort": "none",
                **(stored.get("model") or {}),
            },
            "privacy": stored.get("privacy", {"retentionDays": 90, "noticeRead": False}),
            "paths": {
                "archiveDatabase": str(DATABASE_PATH),
                "studentTrackDatabase": str(STUDENT_TRACK_DATABASE_PATH),
            },
            "keychainConfigured": ModelKeychain().exists(),
            "modelAuthenticationRequired": authentication_required(
                (stored.get("model") or {}).get("baseUrl")
            ),
            "modelProfiles": [
                {**profile, "keychainConfigured": ModelKeychain(profile["id"]).exists()}
                for profile in _model_profiles(stored)
            ],
            "modelAssignments": stored.get(
                "modelAssignments",
                {
                    "triageProfileId": None,
                    "summaryProfileId": None,
                },
            ),
            "conversationPolicy": _conversation_policy_response(),
            "studentTrack": {
                **stored.get(
                    "studentTrack", {"enabled": False, "baseUrl": "http://127.0.0.1:3000"}
                ),
                "tokenConfigured": ModelKeychain("student-track-integration").exists(),
            },
            "rosterPolicy": _roster_policy(stored),
        }

    @app.post("/api/v1/settings/model-profiles")
    def save_model_profile(request: ModelProfileRequest):
        stored = load_settings()
        profiles = stored.get("modelProfiles") or []
        if request.location not in {"local", "cloud"}:
            raise HTTPException(400, "model location must be local or cloud")
        if request.reasoningEffort not in {"auto", "none", "low", "medium", "high"}:
            raise HTTPException(400, "unsupported reasoning effort")
        profile = request.model_dump(exclude={"apiKey"})
        profiles = [item for item in profiles if item.get("id") != request.id] + [profile]
        save_setting("modelProfiles", profiles)
        if request.apiKey:
            ModelKeychain(request.id).save(request.apiKey)
        return {**profile, "keychainConfigured": ModelKeychain(request.id).exists()}

    @app.post("/api/v1/settings/model-assignments")
    def save_model_assignments(request: ModelAssignmentsRequest):
        profiles = load_settings().get("modelProfiles") or []
        ids = {item.get("id") for item in profiles}
        values = request.model_dump()
        if any(value and value not in ids for value in values.values()):
            raise HTTPException(400, "assigned model profile does not exist")
        save_setting("modelAssignments", values)
        return values

    @app.post("/api/v1/settings/conversation-policy")
    def save_conversation_policy(request: ConversationPolicyRequest):
        if request.mode not in {"all_except_denylist", "allowlist_only"}:
            raise HTTPException(400, "unsupported conversation policy mode")
        payload = {
            "enabled": request.enabled,
            "mode": request.mode,
            "allow_conversation_ids": list(dict.fromkeys(request.allowConversationIds)),
            "deny_conversation_ids": list(dict.fromkeys(request.denyConversationIds)),
            "include_title_patterns": request.includeTitlePatterns,
            "exclude_title_patterns": request.excludeTitlePatterns,
            "exclude_subtitle_patterns": request.excludeSubtitlePatterns,
        }
        try:
            return save_conversation_filter(payload)
        except (OSError, ValueError, RuntimeError) as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/v1/settings/student-track")
    def save_student_track_integration(request: StudentTrackIntegrationRequest):
        if not request.baseUrl.startswith(("http://127.0.0.1:", "http://localhost:")):
            raise HTTPException(400, "Student Track must use a loopback address")
        value = {"enabled": request.enabled, "baseUrl": request.baseUrl.rstrip("/")}
        save_setting("studentTrack", value)
        if request.token:
            ModelKeychain("student-track-integration").save(request.token)
        return {**value, "tokenConfigured": ModelKeychain("student-track-integration").exists()}

    @app.post("/api/v1/settings/roster-policy")
    def save_roster_policy(request: RosterPolicyRequest):
        if request.bindingMode not in {"suggest", "auto_exact"}:
            raise HTTPException(400, "bindingMode must be suggest or auto_exact")
        value = request.model_dump()
        save_setting("rosterPolicy", value)
        return value

    @app.post("/api/v1/settings")
    def update_settings(request: SettingsRequest):
        if request.reasoningEffort not in {"auto", "none", "low", "medium", "high"}:
            raise HTTPException(400, "unsupported reasoning effort")
        model = {
            "cloudModelEnabled": request.cloudModelEnabled,
            "provider": request.provider,
            "baseUrl": request.baseUrl.strip(),
            "model": request.model.strip(),
            "reasoningEffort": request.reasoningEffort,
        }
        if request.cloudModelEnabled and (not model["baseUrl"] or not model["model"]):
            raise HTTPException(400, "cloud model requires a base URL and model name")
        save_setting("model", model)
        save_setting(
            "privacy",
            {
                "retentionDays": request.retentionDays,
                "noticeRead": request.noticeRead,
            },
        )
        purged = purge_terminal_candidates(request.retentionDays)
        return {
            "model": model,
            "privacy": {"retentionDays": request.retentionDays, "noticeRead": request.noticeRead},
            "purged": purged,
        }

    @app.post("/api/v1/settings/model-key")
    def save_model_key(request: ApiKeyRequest):
        try:
            ModelKeychain().save(request.apiKey)
        except (OSError, RuntimeError) as error:
            raise HTTPException(503, "macOS Keychain is unavailable") from error
        return {"configured": True}

    @app.delete("/api/v1/settings/model-key")
    def delete_model_key():
        try:
            ModelKeychain().delete()
        except (OSError, RuntimeError) as error:
            raise HTTPException(503, "macOS Keychain is unavailable") from error
        return {"configured": False}

    @app.post("/api/v1/privacy/export")
    def export_private_data():
        from datetime import datetime

        export_dir = EXPORTS_DIR / "privacy"
        export_dir.mkdir(parents=True, exist_ok=True)
        path = export_dir / f"wecomcatch-gui-data-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        payload = {
            "formatVersion": "wecomcatch-private-export-v1",
            "candidates": list_candidates(),
            "conversationSummaries": list_conversation_summaries(latest_only=False),
            "summaryReports": list_summary_reports(10000),
            "mappings": list_mappings(),
            "directorySnapshots": list_directory_snapshots(),
            "settings": load_settings(),
            "secretsIncluded": False,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return {"path": str(path), "secretsIncluded": False}

    @app.delete("/api/v1/privacy/data")
    def delete_private_data(request: DeleteDataRequest):
        if request.confirmation != "DELETE":
            raise HTTPException(400, "type DELETE to confirm local review-data deletion")
        return {
            "deleted": delete_review_data(),
            "archivePreserved": True,
            "studentTrackPreserved": True,
        }

    if static_directory is None:
        static_directory = PROJECT_ROOT / "web" / "dist"
    if static_directory.exists():
        app.mount("/", StaticFiles(directory=static_directory, html=True), name="web")

    return app


def _load_messages(conversation_id: str, message_ids: list) -> list:
    unique_ids = list(dict.fromkeys(message_ids))
    if not unique_ids:
        raise ValueError("at least one source message is required")
    placeholders = ",".join("?" for _item in unique_ids)
    with sqlite3.connect(DATABASE_PATH) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            f"SELECT id, content, sent_at FROM messages "
            f"WHERE conversation_id=? AND id IN ({placeholders}) ORDER BY sequence_order, created_at",
            (conversation_id, *unique_ids),
        ).fetchall()
    indexed = {row["id"]: dict(row) for row in rows}
    if any(message_id not in indexed for message_id in unique_ids):
        raise ValueError("source message is outside the selected conversation")
    return [indexed[message_id] for message_id in unique_ids]


def _conversation_title(conversation_id: str) -> str:
    with sqlite3.connect(DATABASE_PATH) as connection:
        row = connection.execute(
            "SELECT title FROM conversation_current_state WHERE id=?", (conversation_id,)
        ).fetchone()
    if row is None:
        raise ValueError("conversation not found")
    return row[0] or ""


def _triage_archive_threshold() -> int:
    value = (load_settings().get("triageArchivePolicy") or {}).get("thresholdMonths", 6)
    return int(value) if int(value) in {3, 6} else 6


def _deterministic_past_archive(
    package: dict,
    candidates: dict,
    threshold_months: int,
) -> Optional[dict]:
    if candidates.get("students") or candidates.get("ambiguousNames"):
        return None
    occurred = _parse_datetime(package.get("timeRange", {}).get("end"))
    if not occurred or occurred > _months_ago(threshold_months):
        return None
    return {
        "decision": "low_value",
        "studentNames": [],
        "unmatchedStudentNames": [],
        "relevantMessageIds": [item["id"] for item in package.get("messages") or []],
        "reasonCodes": ["past_message_without_current_student"],
        "classifier": "deterministic-past-archive-v1",
        "modelProfileId": None,
        "modelName": None,
        "archiveAsPastStudent": True,
    }


def _months_ago(months: int) -> datetime:
    now = datetime.now(timezone.utc)
    month_index = now.year * 12 + now.month - months
    year, zero_based_month = divmod(month_index - 1, 12)
    return now.replace(
        year=year,
        month=zero_based_month + 1,
        day=min(now.day, 28),
    )


def _retired_identity_eligibility(threshold_months: int) -> list:
    snapshot = _directory_provider().snapshot()
    directory_names = {
        str(item.get("name") or "").strip()
        for item in snapshot.get("students") or []
        if str(item.get("name") or "").strip()
    }
    segments = [item for item in list_triage_segments() if item.get("unmatchedStudentNames")]
    names = sorted(
        {name for item in segments for name in item.get("unmatchedStudentNames") or [] if name}
    )
    if not names:
        return []
    last_by_name = {}
    segment_count = {name: 0 for name in names}
    for item in segments:
        for name in item.get("unmatchedStudentNames") or []:
            segment_count[name] = segment_count.get(name, 0) + 1
            parsed = _parse_datetime(item.get("timeEnd"))
            if parsed and parsed > last_by_name.get(
                name, datetime.min.replace(tzinfo=timezone.utc)
            ):
                last_by_name[name] = parsed
    with sqlite3.connect(DATABASE_PATH) as connection:
        rows = connection.execute(
            """SELECT content, sent_at, created_at
               FROM messages WHERE content IS NOT NULL AND content != ''"""
        ).fetchall()
    for content, sent_at, created_at in rows:
        matching = [name for name in names if name in str(content)]
        if not matching:
            continue
        occurred = _parse_datetime(sent_at or created_at)
        if not occurred:
            continue
        for name in matching:
            if occurred > last_by_name.get(name, datetime.min.replace(tzinfo=timezone.utc)):
                last_by_name[name] = occurred
    cutoff = _months_ago(threshold_months)
    output = []
    for name in names:
        last_at = last_by_name.get(name)
        in_directory = name in directory_names
        eligible = bool(last_at and last_at <= cutoff and not in_directory)
        reason = (
            "eligible"
            if eligible
            else (
                "in_current_directory"
                if in_directory
                else "recent_activity"
                if last_at
                else "last_activity_unknown"
            )
        )
        output.append(
            {
                "studentName": name,
                "lastMessageAt": last_at.isoformat() if last_at else "",
                "segmentCount": segment_count.get(name, 0),
                "inCurrentDirectory": in_directory,
                "eligible": eligible,
                "reason": reason,
            }
        )
    return sorted(
        output,
        key=lambda item: (not item["eligible"], item["lastMessageAt"], item["studentName"]),
    )


def _parse_datetime(value: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _roster_policy(stored: dict = None) -> dict:
    stored = stored or load_settings()
    return {
        "enabled": True,
        "refreshIntervalHours": 24,
        "bindingMode": "suggest",
        **(stored.get("rosterPolicy") or {}),
    }


def _roster_refresh_status() -> dict:
    stored = load_settings()
    state = stored.get("rosterRefreshState") or {}
    suggestions = stored.get("rosterBindingSuggestions") or []
    return {
        "policy": _roster_policy(stored),
        "lastAttemptAt": state.get("lastAttemptAt"),
        "lastSuccessfulAt": state.get("lastSuccessfulAt"),
        "lastDirectoryVersion": state.get("lastDirectoryVersion"),
        "lastError": state.get("lastError") or "",
        "studentCount": int(state.get("studentCount") or 0),
        "newStudentCount": int(state.get("newStudentCount") or 0),
        "pendingSuggestionCount": sum(item.get("status") == "pending" for item in suggestions),
        "suggestions": suggestions,
    }


def _refresh_roster_if_due(force: bool = False) -> dict:
    stored = load_settings()
    policy = _roster_policy(stored)
    state = stored.get("rosterRefreshState") or {}
    now = datetime.now(timezone.utc)
    if not force and not policy["enabled"]:
        return {**_roster_refresh_status(), "refreshed": False, "reason": "disabled"}
    last_success = _parse_datetime(state.get("lastSuccessfulAt") or "")
    due_at = (
        last_success + timedelta(hours=int(policy["refreshIntervalHours"]))
        if last_success
        else None
    )
    if not force and due_at and now < due_at:
        return {
            **_roster_refresh_status(),
            "refreshed": False,
            "reason": "not_due",
            "nextRefreshAt": due_at.isoformat(),
        }

    previous = None
    snapshots = list_directory_snapshots()
    if snapshots:
        try:
            previous = get_directory_snapshot(snapshots[0]["version"])
        except ValueError:
            previous = None
    attempt_at = now.isoformat()
    try:
        current = _directory_provider().snapshot()
        save_directory_snapshot(current)
        changes = _reconcile_roster_bindings(
            previous, current, policy["bindingMode"], include_all=force
        )
        state = {
            "lastAttemptAt": attempt_at,
            "lastSuccessfulAt": datetime.now(timezone.utc).isoformat(),
            "lastDirectoryVersion": current["version"],
            "lastError": "",
            "studentCount": len(current.get("students") or []),
            "newStudentCount": changes["newStudentCount"],
        }
        save_setting("rosterRefreshState", state)
        return {
            **_roster_refresh_status(),
            **changes,
            "refreshed": True,
            "directoryVersion": current["version"],
        }
    except (sqlite3.Error, RuntimeError, ValueError) as error:
        save_setting(
            "rosterRefreshState",
            {
                **state,
                "lastAttemptAt": attempt_at,
                "lastError": str(error),
            },
        )
        raise


def _reconcile_roster_bindings(
    previous: Optional[dict],
    current: dict,
    binding_mode: str,
    include_all: bool = False,
) -> dict:
    previous_ids = {str(item.get("id") or "") for item in (previous or {}).get("students") or []}
    current_students = current.get("students") or []
    newly_added = [
        item
        for item in current_students
        if include_all or str(item.get("id") or "") not in previous_ids
    ]
    name_counts = {}
    for item in current_students:
        name = str(item.get("name") or "").strip()
        if name:
            name_counts[name] = name_counts.get(name, 0) + 1

    archived = [
        item
        for item in list_triage_segments()
        if item["status"] in {"archived_only", "retired_archived"}
    ]
    stored = load_settings()
    existing = stored.get("rosterBindingSuggestions") or []
    existing_by_id = {item["id"]: item for item in existing}
    created = []
    automatic = []
    source_id = source_profile()["id"]
    for student in newly_added:
        name = str(student.get("name") or "").strip()
        if not name or name_counts.get(name) != 1:
            continue
        for segment in archived:
            title_match = name in (segment.get("conversationTitle") or "")
            historical_match = name in (segment.get("unmatchedStudentNames") or [])
            if not title_match and not historical_match:
                continue
            digest = hashlib.sha256(
                f"{segment['sourceId']}:{segment['conversationId']}:{student['id']}".encode()
            ).hexdigest()[:20]
            suggestion_id = f"roster-bind-{digest}"
            if suggestion_id in existing_by_id:
                continue
            suggestion = {
                "id": suggestion_id,
                "status": "pending",
                "sourceId": segment.get("sourceId") or source_id,
                "conversationId": segment["conversationId"],
                "conversationTitle": segment["conversationTitle"],
                "studentId": student["id"],
                "studentBusinessId": student.get("studentId") or "",
                "studentName": name,
                "snapshotVersion": current["version"],
                "reason": (
                    "exact_name_in_conversation_title"
                    if title_match
                    else "exact_archived_identity_name"
                ),
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
            if binding_mode == "auto_exact" and title_match:
                save_source_identity_mapping(
                    suggestion["sourceId"],
                    suggestion["conversationId"],
                    suggestion["conversationTitle"],
                    student,
                    current["version"],
                )
                suggestion["status"] = "auto_bound"
                suggestion["resolvedAt"] = datetime.now(timezone.utc).isoformat()
                automatic.append(suggestion)
            else:
                created.append(suggestion)
            existing.append(suggestion)
            existing_by_id[suggestion_id] = suggestion
    save_setting("rosterBindingSuggestions", existing[-1000:])
    return {
        "newStudentCount": sum(
            str(item.get("id") or "") not in previous_ids for item in current_students
        ),
        "suggestionsCreated": len(created),
        "automaticBindingsCreated": len(automatic),
    }


def _directory_provider():
    stored = load_settings().get("studentTrack") or {}
    if stored.get("enabled"):
        if not ModelKeychain("student-track-integration").exists():
            raise RuntimeError("Student Track integration token is not configured")
        return StudentTrackApiDirectoryProvider(
            stored.get("baseUrl") or "http://127.0.0.1:3000",
            ModelKeychain("student-track-integration").load(),
        )
    return StudentTrackSQLiteProvider(STUDENT_TRACK_DATABASE_PATH)


def _conversation_policy_response() -> dict:
    policy = load_config().get("conversation_filter") or {}
    return {
        "enabled": bool(policy.get("enabled", False)),
        "mode": policy.get("mode") or "all_except_denylist",
        "allowConversationIds": policy.get("allow_conversation_ids") or [],
        "denyConversationIds": policy.get("deny_conversation_ids") or [],
        "includeTitlePatterns": policy.get("include_title_patterns") or [],
        "excludeTitlePatterns": policy.get("exclude_title_patterns") or [],
        "excludeSubtitlePatterns": policy.get("exclude_subtitle_patterns") or [],
    }


def _model_profiles(stored: dict) -> list:
    profiles = stored.get("modelProfiles") or []
    if profiles:
        return profiles
    legacy = stored.get("model") or {}
    if not legacy.get("baseUrl") or not legacy.get("model"):
        return []
    return [
        {
            "id": "default",
            "name": "原摘要模型",
            "baseUrl": legacy.get("baseUrl"),
            "model": legacy.get("model"),
            "location": "cloud",
            "enabled": bool(legacy.get("cloudModelEnabled")),
            "timeoutSeconds": 60,
            "reasoningEffort": legacy.get("reasoningEffort") or "none",
        }
    ]
