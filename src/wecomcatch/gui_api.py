"""FastAPI application for the loopback-only SwiftUI control plane."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import Optional

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .agent_workflows import register_workflows
from .config import load_config, save_conversation_filter
from .database import direction_coverage, direction_repair_targets
from .database import status as archive_status
from .diagnostics import run_doctor
from .dingtalk import register_ding
from .directory import StudentTrackApiDirectoryProvider, validate_student_track_base_url
from .draft_packages import (
    DraftPackageError,
    assert_draft_student_mapping,
    preview_draft_package,
)
from .drafting import (
    DraftOperationError,
    draft_operation_settings,
    fill_conversation_draft,
    match_recent_conversations,
    save_draft_operation_settings,
)
from .error_catalog import error_detail, normalize_error_detail
from .evidence_browser import register_evidence_routes
from .exceptions import (
    CATEGORY_LABELS,
    VALID_CATEGORIES,
    ExceptionActionError,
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
from .feedback_triage import (
    explicit_feedback_preference_message_ids,
    feedback_preference_question_answer_pairs,
    feedback_use_from_reason_codes,
    is_grounded_feedback_preference_answer,
)
from .gui import api_port
from .gui_database import (
    align_triage_segment,
    archive_retired_student_identities,
    batch_update_triage_status,
    delete_review_data,
    delete_saved_search_answer,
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
    list_saved_search_answers,
    list_summary_reports,
    list_triage_segment_references,
    list_triage_segments,
    load_settings,
    purge_terminal_candidates,
    record_pipeline_event,
    remembered_student_ids,
    save_directory_snapshot,
    save_roster_gate_watermark,
    save_search_answer,
    save_setting,
    save_source_identity_mapping,
    save_triage_segment,
    save_triage_watermark,
    start_pipeline_run,
    triage_incomplete_summary,
    triage_totals,
    update_pipeline_run,
    valid_source_identity_mapping_count,
    valid_source_identity_student_ids,
)
from .gui_tasks import TASKS
from .handoff import (
    HandoffError,
    detect_revision_candidates,
    handoff_overview,
    publish_ready,
    publish_revision,
    publish_segment,
)
from .jobs import archive_job_status
from .keychain import ModelKeychain
from .library import register_library
from .local_files import register_local_file_routes
from .message_packages import (
    MessagePackageError,
    count_candidate_message_packages,
    list_candidate_message_packages,
    load_archived_message_package,
    source_profile,
)
from .openai_compat import authentication_required, is_loopback_http
from .operational import operational_state
from .paths import (
    DATABASE_PATH,
    EXPORTS_DIR,
    GUI_DATABASE_PATH,  # noqa: F401 - isolated tests and compatibility patches use this seam
    WECOM_LOCAL_DATA_ROOT,
)
from .reminders import register_reminders
from .review_workflow import preview_workflow_request_allowed, register_review_workflow_routes
from .scan_policy import scan_recommendation
from .semantic_search import answer_search_query, check_embedding_model, clear_index, index_status
from .student_photo_handoff import register_student_photo_handoff_routes
from .summary_service import (
    VALID_SUMMARY_SCOPES,
    export_summary_report,
    generate_period_report,
    incremental_summary_plan,
    list_summary_targets,
)
from .tray import register_tray
from .triage import (
    ROSTER_GATE_VERSION,
    TriageSystemError,
    exact_name_candidates,
    run_semantic_triage,
)
from .unread import (
    RestoreUnreadError,
    save_unread_operation_settings,
    unread_operation_settings,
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
ROSTER_STALE_HOURS = 24
ROSTER_EXPIRED_HOURS = 24 * 7
ROSTER_CONVERSATION_WATERMARKS_SETTING = "rosterGateConversationWatermarksV1"
ITEM_TRIAGE_ERROR_REASONS = {
    "model_invalid_response": "model_failed:invalid_output",
    "model_invalid_message_reference": "model_failed:invalid_message_reference",
    "model_missing_evidence": "model_failed:missing_evidence",
}


@contextmanager
def _connect_archive():
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


@contextmanager
def _connect_gui():
    connection = sqlite3.connect(GUI_DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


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


def _filtered_conversation_ids() -> set[str]:
    with _connect_archive() as connection:
        rows = connection.execute(
            "SELECT id FROM conversation_current_state WHERE is_filtered!=0"
        ).fetchall()
    return {str(row["id"]) for row in rows}


def _require_segment_in_current_scope(segment_id: str, source_id: str = "") -> dict:
    current_source_id = source_id or source_profile()["id"]
    try:
        segment = get_triage_segment(segment_id, source_id=current_source_id)
    except ValueError as error:
        raise HTTPException(
            404,
            {
                "code": "segment_not_found",
                "scope": "item",
                "retryable": False,
                "message": "当前来源中不存在该项目",
            },
        ) from error
    if segment["conversationId"] in _filtered_conversation_ids():
        raise HTTPException(
            409,
            {
                "code": "conversation_filtered",
                "scope": "item",
                "retryable": False,
                "message": "已过滤会话不能进入筛选或中转流程",
            },
        )
    return segment


def _require_segments_in_current_scope(segment_ids: list[str], source_id: str) -> list[dict]:
    filtered_ids = _filtered_conversation_ids()
    segments = []
    for segment_id in segment_ids:
        try:
            segment = get_triage_segment(segment_id, source_id=source_id)
        except ValueError as error:
            raise HTTPException(
                404,
                {
                    "code": "segment_not_found",
                    "scope": "item",
                    "retryable": False,
                    "message": "当前来源中不存在该项目",
                },
            ) from error
        if segment["conversationId"] in filtered_ids:
            raise HTTPException(
                409,
                {
                    "code": "conversation_filtered",
                    "scope": "item",
                    "retryable": False,
                    "message": "已过滤会话不能进入筛选或中转流程",
                },
            )
        segments.append(segment)
    return segments


def _isolate_triage_item(segment: dict, reason_code: str) -> dict:
    batch_update_triage_status(
        [segment["id"]],
        "needs_triage",
        reason_code,
        expected_source_id=segment["sourceId"],
    )
    return get_triage_segment(segment["id"], source_id=segment["sourceId"])


def _complete_isolated_triage_retry(
    segment: dict,
    reason_code: str,
    source_id: str,
    run_id: str,
    started_at: float,
) -> dict:
    saved = _isolate_triage_item(segment, reason_code)
    duration_ms = _elapsed_ms(started_at)
    counts = _pipeline_run_counts(source_id)
    update_pipeline_run(
        run_id,
        "checkpoint",
        processed_delta=1,
        failed_delta=1,
        duration_delta_ms=duration_ms,
        **counts,
    )
    record_pipeline_event(
        "triage_retry",
        "blocked",
        source_id=source_id,
        run_id=run_id,
        item_count=1,
        duration_ms=duration_ms,
        error_code=reason_code,
        metrics={
            **_pipeline_event_metrics(counts),
            "processedCount": 1,
            "unresolvedItemCount": 1,
            "resultingStatus": saved["status"],
        },
    )
    return saved


def _elapsed_ms(started_at: float) -> int:
    return max(0, int(round((perf_counter() - started_at) * 1000)))


def _pipeline_error_code(error: Exception) -> str:
    if isinstance(error, HTTPException):
        detail = error.detail
        if isinstance(detail, dict) and detail.get("code"):
            return str(detail["code"])
        return f"http_{error.status_code}"
    return str(getattr(error, "code", type(error).__name__))


def _triage_error_detail(error: TriageSystemError) -> dict:
    return {
        "code": error.code,
        "scope": error.scope,
        "retryable": error.retryable,
        "message": str(error),
    }


def _pipeline_run_counts(source_id: str) -> dict:
    counts = triage_incomplete_summary(
        source_id,
        active_only=True,
        excluded_conversation_ids=_filtered_conversation_ids(),
    )
    return {
        "pending_count": counts["pendingTriage"],
        "ready_count": counts["readyDelivery"],
        "archived_count": counts["archivedOnly"] + counts["retiredArchived"],
        "needs_triage_count": counts["needsTriage"] + counts["deliveryFailed"],
        "pending_alignment_count": counts["pendingAlignment"] + counts["otherReview"],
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


def _roster_conversation_watermarks(stored: dict, source_id: str) -> dict[str, int]:
    payload = stored.get(ROSTER_CONVERSATION_WATERMARKS_SETTING) or {}
    sources = payload.get("sources") if isinstance(payload, dict) else {}
    raw = sources.get(source_id) if isinstance(sources, dict) else {}
    if not isinstance(raw, dict):
        return {}
    result = {}
    for conversation_id, watermark in raw.items():
        try:
            result[str(conversation_id)] = max(0, int(watermark))
        except (TypeError, ValueError):
            continue
    return result


def _initial_roster_conversation_watermark(source_id: str, conversation_id: str) -> int:
    """Bridge existing global-cursor installs into per-conversation checkpoints."""
    with _connect_gui() as connection:
        row = connection.execute(
            """SELECT MAX(source_watermark) AS source_watermark
               FROM triage_segments WHERE source_id=? AND conversation_id=?""",
            (source_id, conversation_id),
        ).fetchone()
    return int(row["source_watermark"] or 0)


def _save_roster_conversation_watermarks(source_id: str, cursors: dict[str, int]) -> None:
    stored = load_settings()
    payload = stored.get(ROSTER_CONVERSATION_WATERMARKS_SETTING) or {}
    sources = dict(payload.get("sources") or {}) if isinstance(payload, dict) else {}
    sources[source_id] = {
        str(conversation_id): max(0, int(watermark))
        for conversation_id, watermark in cursors.items()
    }
    save_setting(
        ROSTER_CONVERSATION_WATERMARKS_SETTING,
        {"version": 1, "sources": sources},
    )


def _archive_stale_roster_segments(source_id: str, active_ids: set[str]) -> int:
    """Remove no-longer-scoped work before the publish task can consume it."""
    stale_statuses = {
        "pending_triage",
        "pending_alignment",
        "other_review",
        "needs_triage",
        "ready_delivery",
        "delivery_failed",
    }
    stale_archived = 0
    with _connect_gui() as connection:
        placeholders = ",".join("?" for _ in stale_statuses)
        rows = connection.execute(
            f"""SELECT id, conversation_id FROM triage_segments
                WHERE status IN ({placeholders}) AND source_id=?
                  AND deferred_at IS NULL AND trashed_at IS NULL""",
            (*tuple(stale_statuses), source_id),
        ).fetchall()
        now = datetime.now(timezone.utc).isoformat()
        for row in rows:
            if row["conversation_id"] in active_ids:
                continue
            connection.execute(
                "UPDATE triage_segments SET status='archived_only', updated_at=? WHERE id=?",
                (now, row["id"]),
            )
            stale_archived += 1
    return stale_archived


def _existing_triage_fingerprints(fingerprints: list[str]) -> set[str]:
    unique = list(dict.fromkeys(item for item in fingerprints if item))
    if not unique:
        return set()
    placeholders = ",".join("?" for _ in unique)
    with _connect_gui() as connection:
        rows = connection.execute(
            f"SELECT fingerprint FROM triage_segments WHERE fingerprint IN ({placeholders})",
            unique,
        ).fetchall()
    return {str(row["fingerprint"]) for row in rows}


def _scan_recommendation_response(recommendation: dict) -> dict:
    """Expose only aggregate scan policy state to the SwiftUI client."""
    return {
        "recommendedMode": recommendation.get("recommended_mode", "full"),
        "fullRequired": bool(recommendation.get("full_required")),
        "reasons": list(recommendation.get("reasons") or []),
        "lastFullScanAt": recommendation.get("last_full_scan_at"),
        "quickScansSinceFull": int(recommendation.get("quick_scans_since_full") or 0),
        "lastObservedRows": recommendation.get("last_observed_rows"),
        "lastTotalRows": recommendation.get("last_total_rows"),
        "lastCoverageRatio": recommendation.get("last_coverage_ratio"),
        "lastScanMode": recommendation.get("last_scan_mode"),
        "lastScanStatus": recommendation.get("last_scan_status"),
        "pendingCount": recommendation.get("pending_count"),
    }


def _safe_scan_recommendation() -> dict:
    try:
        return scan_recommendation(load_config())
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        return {
            "recommended_mode": "full",
            "full_required": True,
            "reasons": ["recommendation_unavailable"],
            "last_full_scan_at": None,
            "quick_scans_since_full": 0,
            "last_observed_rows": None,
            "last_total_rows": None,
            "last_coverage_ratio": None,
            "last_scan_mode": None,
            "last_scan_status": None,
            "pending_count": None,
        }


class RedactionTogglePayload(BaseModel):
    enabled: bool


class RedactionUnmaskPayload(BaseModel):
    text: str


class RedactionPresentReportPayload(BaseModel):
    title: str = "本地真名报告"
    markdown: str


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


class DraftOperationSettingsRequest(BaseModel):
    enabled: bool
    acknowledgeNoSendBoundary: bool = False
    restoreUnreadEnabled: Optional[bool] = None
    acknowledgeRestoreUnreadBoundary: bool = False


class DraftFillRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    useCurrentSelection: bool = False
    liveRowIndex: Optional[int] = Field(default=None, ge=0, lt=250)
    liveExpectedSubtitle: str = Field(default="", max_length=512)
    studentId: str = Field(default="", max_length=128)
    confirmStudentMapping: bool = False
    mappingDecision: str = Field(default="none", pattern="^(none|once|remember)$")
    batchId: Optional[str] = Field(default=None, max_length=64)
    batchIndex: Optional[int] = Field(default=None, ge=1, le=500)
    batchTotal: Optional[int] = Field(default=None, ge=1, le=500)


class DirectoryMappingRequest(BaseModel):
    studentId: str = Field(min_length=1, max_length=128)
    conversationId: str = Field(min_length=1, max_length=256)


class DraftLiveMatchRequest(BaseModel):
    conversationIds: list[str] = Field(min_length=1, max_length=100)
    scope: str = Field(default="visible", pattern="^(visible|recent|extended|expanded|auto)$")


class DeleteDataRequest(BaseModel):
    confirmation: str


class SummaryBatchRequest(BaseModel):
    conversationIds: list[str] = Field(min_length=1, max_length=50)
    acknowledgeExternalData: bool = False
    force: bool = False
    startDate: str = ""
    endDate: str = ""
    scope: str = "feedback_only"
    focus: str = Field(default="", max_length=1000)


class SummaryPlanRequest(BaseModel):
    conversationIds: list[str] = Field(min_length=1, max_length=50)
    force: bool = False
    startDate: str = ""
    endDate: str = ""
    scope: str = "feedback_only"
    focus: str = Field(default="", max_length=1000)


class ReportRequest(BaseModel):
    periodType: str
    anchorDate: str


class TriageRequest(BaseModel):
    packageIds: list[str] = Field(default_factory=list, max_length=100)
    afterWatermark: Optional[int] = Field(default=None, ge=0)
    limit: int = Field(default=100, ge=1, le=100)


class PreferenceRecoveryRequest(BaseModel):
    confirmation: str
    limit: int = Field(default=25, ge=1, le=25)


class HandoffPublishRequest(BaseModel):
    segmentIds: list[str] = Field(default_factory=list, max_length=200)
    limit: int = Field(default=100, ge=1, le=200)


class HandoffRevisionPublishRequest(BaseModel):
    evidenceFingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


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
    capability: str = "chat"
    autoLoad: bool = False
    managementBaseUrl: Optional[str] = None
    enabled: bool = True
    timeoutSeconds: int = Field(default=60, ge=5, le=120)
    reasoningEffort: str = "none"
    apiKey: str = Field(default="", max_length=4096)


class ModelAssignmentsRequest(BaseModel):
    triageProfileId: Optional[str] = None
    summaryProfileId: Optional[str] = None
    embeddingProfileId: Optional[str] = None
    searchAnswerProfileId: Optional[str] = None


class SearchIndexRequest(BaseModel):
    rebuild: bool = False


class SearchQueryRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    scope: str = "all"
    startDate: str = ""
    endDate: str = ""
    conversationId: str = ""
    history: list[dict] = Field(default_factory=list, max_length=4)


class SavedSearchAnswerRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    retrievalQuery: str = ""
    answer: str = ""
    status: str = "retrieval_only"
    filters: dict = Field(default_factory=dict)
    citations: list[dict] = Field(default_factory=list)
    evidence: list[dict] = Field(default_factory=list)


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


class TaskStartRequest(BaseModel):
    scanMode: Optional[str] = Field(default=None, pattern="^(quick|full)$")
    continuous: Optional[bool] = None
    limit: Optional[int] = Field(default=None, ge=1, le=10000)


class DirectionRepairRequest(BaseModel):
    conversationIds: list[str] = Field(default_factory=list, max_length=250)


DIRECTION_REPAIR_BATCH_SIZE = 250


def create_app(static_directory: Path = None, allow_test_client: bool = False) -> FastAPI:
    # `static_directory` remains accepted for source compatibility with older
    # test harnesses. The SwiftUI-era backend is API-only and never mounts it.
    del static_directory
    initialize_gui_database()
    app = FastAPI(title="WeComCatch", version=__version__, docs_url=None, redoc_url=None)
    register_evidence_routes(app, lambda: DATABASE_PATH)
    library = register_library(app, lambda: DATABASE_PATH, lambda: WECOM_LOCAL_DATA_ROOT)
    ding = register_ding(app, lambda: DATABASE_PATH)
    tray = register_tray(app, library)
    workflows = register_workflows(app, library, ding)

    @app.get("/api/v1/agent/activity")
    def agent_activity():
        return {
            "ding": ding.progress(),
            "library": library.progress(),
            "fetch": workflows.status(),
            "trayID": tray.current["id"] if tray.current else None,
        }

    register_reminders(app)
    register_local_file_routes(
        app,
        lambda: DATABASE_PATH,
        lambda: WECOM_LOCAL_DATA_ROOT,
        lambda: GUI_DATABASE_PATH,
    )
    register_student_photo_handoff_routes(
        app,
        lambda: GUI_DATABASE_PATH,
        lambda: DATABASE_PATH,
        lambda: WECOM_LOCAL_DATA_ROOT,
    )
    register_review_workflow_routes(app, _exclusive_pipeline_operation)
    csrf_token = secrets.token_urlsafe(32)
    configured_port = api_port()
    configured_host = f"127.0.0.1:{configured_port}"
    configured_origin = f"http://127.0.0.1:{configured_port}"

    @app.exception_handler(StarletteHTTPException)
    async def structured_http_error(_request: Request, error: StarletteHTTPException):
        if error.status_code == 404 and error.detail == "Not Found":
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        return JSONResponse(
            {"detail": normalize_error_detail(error.detail, error.status_code)},
            status_code=error.status_code,
            headers=error.headers,
        )

    @app.middleware("http")
    async def local_security(request: Request, call_next):
        client_host = request.client.host if request.client else ""
        if client_host not in {"127.0.0.1", "::1"} and not (
            allow_test_client and client_host == "testclient"
        ):
            return JSONResponse(
                {
                    "detail": error_detail(
                        "api_request_failed", message="loopback requests only", retryable=False
                    )
                },
                status_code=403,
            )
        allowed_host = "testserver" if allow_test_client else configured_host
        if request.headers.get("host") != allowed_host:
            return JSONResponse(
                {
                    "detail": error_detail(
                        "api_request_failed", message="host rejected", retryable=False
                    )
                },
                status_code=403,
            )
        if any(header in request.headers for header in PROXY_HEADERS):
            return JSONResponse(
                {
                    "detail": error_detail(
                        "api_request_failed",
                        message="forwarded requests are not accepted",
                        retryable=False,
                    )
                },
                status_code=403,
            )
        origin = request.headers.get("origin")
        if origin and origin != configured_origin:
            return JSONResponse(
                {
                    "detail": error_detail(
                        "csrf_rejected", message="origin rejected", retryable=True
                    )
                },
                status_code=403,
            )
        if request.method in MUTATING_METHODS:
            if os.environ.get("WECOMCATCH_PREVIEW") == "1" and not (
                request.method == "POST"
                and preview_workflow_request_allowed(request.url.path, source_profile()["id"])
            ):
                return JSONResponse(
                    {
                        "detail": error_detail(
                            "preview_read_only",
                            message="当前为归档副本试用，只允许检索、上下文与本机复核材料导出",
                            retryable=False,
                        )
                    },
                    status_code=403,
                )
            if origin != configured_origin:
                return JSONResponse(
                    {
                        "detail": error_detail(
                            "csrf_rejected", message="origin required", retryable=True
                        )
                    },
                    status_code=403,
                )
            cookie_token = request.cookies.get("wcc_csrf")
            header_token = request.headers.get("x-csrf-token")
            if (
                not cookie_token
                or not secrets.compare_digest(cookie_token, csrf_token)
                or not header_token
                or not secrets.compare_digest(header_token, csrf_token)
            ):
                return JSONResponse(
                    {
                        "detail": error_detail(
                            "csrf_rejected", message="CSRF token rejected", retryable=True
                        )
                    },
                    status_code=403,
                )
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

    @app.get("/api/v1/runtime/identity")
    def runtime_identity(response: Response):
        from .agent_redact_vault import is_agent_redaction_enforced

        response.headers["X-WCG-Agent-Redaction"] = "1" if is_agent_redaction_enforced() else "0"
        identity = {
            "service": "wecomcatch-gui",
            "apiVersion": "v1",
            "appVersion": __version__,
            "pid": os.getpid(),
        }
        if os.environ.get("WECOMCATCH_PREVIEW") == "1":
            identity["preview"] = True
        return identity

    @app.post("/api/v1/doctor/run")
    def doctor():
        return run_doctor()

    @app.get("/api/v1/privacy/redaction")
    def privacy_redaction_status():
        from .agent_redact_vault import redaction_status, sync_ledger_from_archive

        sync_ledger_from_archive(DATABASE_PATH)
        return redaction_status()

    @app.post("/api/v1/privacy/redaction/toggle")
    def privacy_redaction_toggle(payload: RedactionTogglePayload):
        from .agent_redact_vault import set_agent_redaction_enforced, sync_ledger_from_archive

        sync_ledger_from_archive(DATABASE_PATH)
        return set_agent_redaction_enforced(payload.enabled)

    @app.post("/api/v1/privacy/redaction/rotate")
    def privacy_redaction_rotate():
        from .agent_redact_vault import redaction_status, rotate_ledger

        rotate_ledger(DATABASE_PATH)
        return redaction_status()

    @app.post("/api/v1/privacy/redaction/unmask")
    def privacy_redaction_unmask(payload: RedactionUnmaskPayload):
        from .agent_redact_vault import sync_ledger_from_archive, unmask_text

        ledger = sync_ledger_from_archive(DATABASE_PATH)
        return unmask_text(payload.text, ledger)

    @app.post("/api/v1/privacy/redaction/present-report")
    def privacy_redaction_present_report(payload: RedactionPresentReportPayload):
        from .agent_redact_vault import enqueue_presented_report

        title = str(payload.title or "本地真名报告")[:120]
        return enqueue_presented_report(title, payload.markdown, DATABASE_PATH)

    @app.get("/api/v1/privacy/redaction/reports/latest")
    def privacy_redaction_latest_report(afterId: int = 0):
        from .agent_redact_vault import latest_presented_report

        return {"report": latest_presented_report(after_id=max(0, int(afterId)))}

    @app.get("/api/v1/overview")
    def overview():
        archive = archive_status()
        candidates = list_candidates()
        recommendation = _safe_scan_recommendation()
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
            "draftInsertionEnabled": draft_operation_settings().get("draftInsertionEnabled", False),
            "cloudModelEnabled": bool(
                load_settings().get("model", {}).get("cloudModelEnabled", False)
            ),
            "scanRecommendation": _scan_recommendation_response(recommendation),
        }

    @app.get("/api/v1/sync/recommendation")
    def sync_recommendation():
        return _scan_recommendation_response(_safe_scan_recommendation())

    @app.post("/api/v1/tasks/{command}")
    def start_task(command: str, payload: Optional[TaskStartRequest] = None):
        try:
            if command in {"roster-gate", "triage-publish"}:
                if payload is not None and payload.scanMode is not None:
                    raise HTTPException(400, "scan mode is only valid for sync-start")
                continuous = (
                    True
                    if command == "roster-gate"
                    else bool(payload.continuous)
                    if payload is not None
                    else False
                )
                limit = payload.limit if payload is not None and payload.limit is not None else 100
                if command == "roster-gate":
                    runner = _roster_gate_task_checkpoint
                else:
                    runner = _triage_publish_task_checkpoint
                return TASKS.start_pipeline_task(
                    command,
                    runner,
                    operation_lock=PIPELINE_OPERATION_LOCK,
                    continuous=continuous,
                    limit=limit,
                )
            restore_unread = unread_operation_settings().get("restoreUnreadEnabled", False)
            kwargs = {"restore_unread": restore_unread}
            scan_mode = payload.scanMode if payload is not None else None
            if command == "sync-start" and scan_mode == "quick":
                recommendation = _safe_scan_recommendation()
                if recommendation["full_required"]:
                    raise HTTPException(
                        409,
                        {
                            "code": "full_scan_required",
                            "scope": "system",
                            "retryable": False,
                            "message": "首次建库必须先完成完整概览扫描",
                        },
                    )
            if command == "sync-start" and scan_mode is not None:
                kwargs["scan_mode"] = scan_mode
            elif command != "sync-start" and scan_mode is not None:
                raise HTTPException(400, "scan mode is only valid for sync-start")
            if payload is not None and (
                payload.continuous is not None or payload.limit is not None
            ):
                raise HTTPException(400, "pipeline options require a pipeline task")
            return TASKS.start_cli_task(command, **kwargs)
        except ValueError as error:
            if str(error) == "pipeline_busy":
                raise HTTPException(
                    409,
                    {
                        "code": "pipeline_busy",
                        "scope": "system",
                        "retryable": True,
                        "message": "已有流水线任务正在运行",
                    },
                ) from error
            if str(error) == "task_checkpoint_persist_failed":
                raise HTTPException(
                    409,
                    {
                        "code": "task_checkpoint_persist_failed",
                        "scope": "system",
                        "retryable": True,
                        "message": "流水线任务无法安全保存，未开始执行",
                    },
                ) from error
            raise HTTPException(409, str(error)) from error

    @app.post("/api/v1/tasks/{task_id}/stop")
    def stop_task(task_id: str):
        try:
            return TASKS.stop_task(task_id)
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.get("/api/v1/directions/repair")
    def direction_repair_preview():
        rows = direction_repair_targets()
        items = []
        for row in rows:
            coverage = direction_coverage(row["id"])
            if int(coverage.get("text_unknown") or 0):
                items.append(
                    {
                        "conversationId": row["id"],
                        "conversationTitle": row["title"] or "",
                        "subtitle": row.get("subtitle"),
                        "rowIndex": row.get("row_index"),
                        "identityAmbiguous": bool(row.get("identity_ambiguous")),
                        "identityUnresolved": bool(row.get("identity_unresolved")),
                        "coverage": coverage,
                        "unknownTextMessages": int(coverage.get("text_unknown") or 0),
                    }
                )
        return {
            "conversationCount": len(items),
            "unknownTextMessages": sum(item["unknownTextMessages"] for item in items),
            "estimatedWork": sum(item["unknownTextMessages"] for item in items),
            "items": items,
            "status": "ready" if items else "complete",
        }

    @app.post("/api/v1/directions/repair")
    def start_direction_repair(request: DirectionRepairRequest):
        preview = direction_repair_preview()
        requested_ids = list(dict.fromkeys(request.conversationIds))
        automatic_batch = not requested_ids
        ids = requested_ids or [item["conversationId"] for item in preview["items"]]
        if automatic_batch:
            ids = ids[:DIRECTION_REPAIR_BATCH_SIZE]
        if not ids:
            return {"status": "complete", "conversationCount": 0, "unknownTextMessages": 0}
        try:
            embedding_profile = _assigned_model_profile(load_settings(), "embeddingProfileId")
            targets = direction_repair_targets(ids)
            target_by_id = {item["id"]: item for item in targets}
            if any(conversation_id not in target_by_id for conversation_id in ids):
                raise ValueError("direction repair target is no longer available")
            task = TASKS.start_direction_task(
                [target_by_id[conversation_id] for conversation_id in ids],
                load_config(),
                embedding_profile,
            )
            if automatic_batch:
                return {
                    **task,
                    "batchConversationCount": len(ids),
                    "remainingConversationCount": max(0, len(preview["items"]) - len(ids)),
                }
            return task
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
        with _connect_archive() as connection:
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
        with _connect_archive() as connection:
            state = connection.execute(
                "SELECT is_filtered FROM conversation_current_state WHERE id=?",
                (conversation_id,),
            ).fetchone()
            if state is None or bool(state["is_filtered"]):
                raise HTTPException(404, "conversation not found")
            rows = connection.execute(
                """SELECT id, sent_at, time_context, sender,
                          COALESCE(direction, 'unknown') AS direction, message_type,
                          content, confidence
                   FROM messages WHERE conversation_id=?
                   ORDER BY sequence_order, created_at LIMIT ?""",
                (conversation_id, max(1, min(limit, 500))),
            ).fetchall()
        return [dict(row) for row in rows]

    @app.post("/api/v1/conversations/{conversation_id}/draft")
    def fill_draft(conversation_id: str, request: DraftFillRequest):
        draft_total = int(request.batchTotal or 1)
        draft_index = min(int(request.batchIndex or 1), draft_total)
        draft_task_id = request.batchId or f"draft-fill-{secrets.token_hex(5)}"
        TASKS.emit_draft_progress(
            task_id=draft_task_id,
            status="running",
            completed=max(0, draft_index - 1),
            total=draft_total,
            phase=f"正在填入第 {draft_index}/{draft_total} 条草稿（未发送）",
        )
        try:
            source_id = source_profile()["id"]
            pending_mapping = None
            mapping_decision = (
                "remember"
                if request.confirmStudentMapping and request.mappingDecision == "none"
                else request.mappingDecision
            )
            if request.studentId:
                try:
                    assert_draft_student_mapping(
                        request.studentId,
                        conversation_id,
                        source_id=source_id,
                        allow_explicit_ambiguous=(
                            request.useCurrentSelection and mapping_decision != "none"
                        ),
                        excluded_conversation_ids=_filtered_conversation_ids(),
                    )
                except DraftPackageError as error:
                    if (
                        error.code
                        not in {
                            "student_mapping_missing",
                            "student_mapping_ambiguous",
                            "student_mapping_changed",
                        }
                        or not request.useCurrentSelection
                        or mapping_decision == "none"
                    ):
                        raise
                    pending_mapping = _prepare_explicit_draft_mapping(
                        request.studentId, conversation_id
                    )
                if request.useCurrentSelection and mapping_decision != "none":
                    pending_mapping = pending_mapping or _prepare_explicit_draft_mapping(
                        request.studentId, conversation_id
                    )
            result = fill_conversation_draft(
                conversation_id,
                request.text,
                use_current_selection=request.useCurrentSelection,
                live_row_index=request.liveRowIndex,
                live_expected_subtitle=request.liveExpectedSubtitle or None,
            )
            if pending_mapping and mapping_decision == "remember":
                try:
                    save_source_identity_mapping(
                        **pending_mapping,
                        replace_student_conversations=True,
                    )
                    result["mappingSaved"] = True
                except (sqlite3.Error, ValueError):
                    result["mappingSaved"] = False
                    result["mappingWarning"] = "草稿已填入，但会话映射保存失败"
            if draft_index >= draft_total:
                TASKS.emit_draft_progress(
                    task_id=draft_task_id,
                    status="completed",
                    completed=draft_total,
                    total=draft_total,
                    phase=f"草稿已填入 {draft_total}/{draft_total} 条（未发送）",
                )
            else:
                TASKS.emit_draft_progress(
                    task_id=draft_task_id,
                    status="running",
                    completed=draft_index,
                    total=draft_total,
                    phase=f"已填入 {draft_index}/{draft_total} 条草稿（未发送）",
                )
            return result
        except (DraftOperationError, DraftPackageError) as error:
            TASKS.emit_draft_progress(
                task_id=draft_task_id,
                status="failed" if draft_index >= draft_total else "running",
                completed=draft_index if draft_index < draft_total else max(0, draft_index - 1),
                total=draft_total,
                failed=1,
                phase=f"第 {draft_index}/{draft_total} 条草稿需人工处理",
            )
            status = (
                400 if error.code in {"draft_empty", "draft_invalid", "draft_too_long"} else 409
            )
            scope = (
                "item"
                if error.code
                in {
                    "conversation_filtered",
                    "conversation_not_found",
                    "conversation_identity_missing",
                    "conversation_identity_ambiguous",
                    "conversation_not_available",
                    "conversation_changed",
                    "current_conversation_not_target",
                    "existing_draft_present",
                    "composer_not_found",
                    "conversation_mismatch",
                    "draft_helper_timeout",
                    "student_mapping_missing",
                    "student_mapping_ambiguous",
                    "student_mapping_changed",
                    "student_mapping_conflict",
                }
                else "system"
            )
            raise HTTPException(
                status,
                {
                    "code": error.code,
                    "message": str(error),
                    "scope": scope,
                    "retryable": error.retryable,
                },
            ) from error

    @app.post("/api/v1/draft-packages/live-match")
    def match_live_draft_conversations(request: DraftLiveMatchRequest):
        try:
            if request.scope == "visible":
                return match_recent_conversations(request.conversationIds, visible_only=True)
            if request.scope == "auto":
                return match_recent_conversations(
                    request.conversationIds,
                    expand_as_needed=True,
                )
            row_limit = {
                "recent": 50,
                "extended": 150,
                "expanded": 250,
            }[request.scope]
            return match_recent_conversations(
                request.conversationIds,
                visible_only=False,
                row_limit=row_limit,
            )
        except DraftOperationError as error:
            raise HTTPException(
                409,
                {
                    "code": error.code,
                    "message": str(error),
                    "scope": "system",
                    "retryable": error.retryable,
                },
            ) from error

    @app.post("/api/v1/draft-packages/preview")
    def preview_draft_package_route(request: dict):
        try:
            return preview_draft_package(
                request,
                source_id=source_profile()["id"],
                excluded_conversation_ids=_filtered_conversation_ids(),
            )
        except DraftPackageError as error:
            raise HTTPException(
                400,
                {
                    "code": error.code,
                    "message": str(error),
                    "scope": "system",
                    "retryable": False,
                },
            ) from error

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
            return _cached_directory_snapshot(semesterId, classId)
        except ValueError:
            return {
                "version": "",
                "source": "student-track-api-cache",
                "scope": {"semesterId": semesterId or None, "classId": classId or None},
                "classes": [],
                "semesters": [],
                "sessions": [],
                "students": [],
                "cache": _directory_cache_status(),
            }

    @app.get("/api/v1/directory/refresh-status")
    def directory_refresh_status():
        return _roster_refresh_status()

    @app.post("/api/v1/directory/refresh")
    def refresh_directory():
        try:
            return _refresh_roster()
        except (sqlite3.Error, RuntimeError, ValueError) as error:
            raise HTTPException(409, _directory_refresh_error_detail(error)) from error

    @app.post("/api/v1/directory/mappings")
    def save_directory_mapping(request: DirectoryMappingRequest):
        try:
            mapping = _prepare_explicit_draft_mapping(
                request.studentId,
                request.conversationId,
            )
            return save_source_identity_mapping(
                **mapping,
                replace_student_conversations=True,
            )
        except DraftPackageError as error:
            raise HTTPException(
                409,
                {
                    "code": error.code,
                    "message": str(error),
                    "scope": "item",
                    "retryable": False,
                },
            ) from error
        except ValueError as error:
            raise HTTPException(
                409,
                error_detail("roster_snapshot_missing", retryable=True),
            ) from error

    @app.post("/api/v1/directory/binding-suggestions/{suggestion_id}/accept")
    def accept_binding_suggestion(suggestion_id: str):
        source_id = source_profile()["id"]
        stored = load_settings()
        suggestions = stored.get("rosterBindingSuggestions") or []
        suggestion = next(
            (
                item
                for item in suggestions
                if item.get("id") == suggestion_id and item.get("sourceId") == source_id
            ),
            None,
        )
        if suggestion is None or suggestion.get("status") != "pending":
            raise HTTPException(404, "binding suggestion is no longer pending")
        if suggestion.get("conversationId") in _filtered_conversation_ids():
            raise HTTPException(
                409,
                {
                    "code": "conversation_filtered",
                    "scope": "item",
                    "retryable": False,
                    "message": "已过滤会话不能建立花名册绑定",
                },
            )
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

    @app.get("/api/v1/triage")
    def triage_segments(status: str = "", limit: int = 0, offset: int = 0):
        if limit < 0 or limit > 500 or offset < 0:
            raise HTTPException(422, "triage pagination is out of range")
        source_id = source_profile()["id"]
        filtered = _filtered_conversation_ids()
        items = [
            item
            for item in list_triage_segments(status=status, source_id=source_id)
            if item["conversationId"] not in filtered
        ]
        return items[offset : offset + limit] if limit else items[offset:]

    @app.get("/api/v1/handoff")
    @_exclusive_pipeline_operation
    def local_handoff_overview():
        return handoff_overview(
            source_id=source_profile()["id"],
            excluded_conversation_ids=_filtered_conversation_ids(),
        )

    @app.post("/api/v1/handoff/publish")
    @_exclusive_pipeline_operation
    def publish_local_handoff(request: HandoffPublishRequest):
        source_id = source_profile()["id"]
        try:
            if request.segmentIds:
                _require_segments_in_current_scope(request.segmentIds, source_id)
                revision_segment_ids = {
                    item["segmentId"]
                    for item in detect_revision_candidates(
                        segment_ids=set(request.segmentIds),
                        source_id=source_id,
                    )
                }
                results, errors = [], []
                for segment_id in request.segmentIds:
                    if segment_id in revision_segment_ids:
                        errors.append(
                            {
                                "packageId": segment_id,
                                "code": "revision_requires_confirmation",
                            }
                        )
                        continue
                    try:
                        results.append(publish_segment(segment_id, expected_source_id=source_id))
                    except HandoffError as error:
                        errors.append({"packageId": segment_id, "code": error.code})
                filtered_ids = _filtered_conversation_ids()
                return {
                    "published": sum(item["status"] == "published" for item in results),
                    "duplicates": sum(item["status"] == "duplicate" for item in results),
                    "failed": len(errors),
                    "attempted": len(results) + len(errors),
                    "blockedRevisions": len(revision_segment_ids),
                    "remainingReady": sum(
                        not item.get("deferredAt")
                        and not item.get("trashedAt")
                        and item.get("conversationId") not in filtered_ids
                        for item in list_triage_segment_references(
                            {"ready_delivery"}, source_id=source_id
                        )
                    ),
                    "items": results,
                    "errors": errors,
                }
            return publish_ready(
                request.limit,
                source_id=source_id,
                excluded_conversation_ids=_filtered_conversation_ids(),
            )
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
    @_exclusive_pipeline_operation
    def publish_local_handoff_segment(segment_id: str):
        source_id = source_profile()["id"]
        try:
            _require_segment_in_current_scope(segment_id, source_id)
            if detect_revision_candidates(segment_ids={segment_id}, source_id=source_id):
                raise HandoffError(
                    "revision_requires_confirmation",
                    "changed evidence must be published through its revision candidate",
                )
            return publish_segment(segment_id, expected_source_id=source_id)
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

    @app.post("/api/v1/handoff/revisions/{package_id}/publish")
    @_exclusive_pipeline_operation
    def publish_local_handoff_revision(
        package_id: str,
        payload: HandoffRevisionPublishRequest,
    ):
        source_id = source_profile()["id"]
        try:
            return publish_revision(
                package_id,
                expected_fingerprint=payload.evidenceFingerprint,
                expected_source_id=source_id,
            )
        except HandoffError as error:
            raise HTTPException(
                409,
                {
                    "code": error.code,
                    "scope": "item",
                    "retryable": error.code
                    not in {
                        "package_conflict",
                        "revision_capability_missing",
                    },
                    "message": str(error),
                },
            ) from error

    @app.get("/api/v1/triage/progress")
    def triage_progress():
        source_id = source_profile()["id"]
        # Roster gating now has one cursor per conversation. A single global
        # count can under-report backfilled conversations, so do not publish a
        # false zero until an exact scoped aggregate is available.
        gate_remaining = None
        triage_remaining = count_candidate_message_packages(get_triage_watermark(source_id))
        totals = triage_totals(source_id)
        incomplete = triage_incomplete_summary(
            source_id,
            active_only=True,
            excluded_conversation_ids=_filtered_conversation_ids(),
        )
        result = {
            "sourceId": source_id,
            "gatePending": gate_remaining,
            "triageWatermarkRemaining": triage_remaining,
            **totals,
            "unresolvedLlm": incomplete["needsTriage"],
            "quarantinedDelivery": incomplete["deliveryFailed"],
            "baselineSecondsPerItem": 3.0,
            "archiveThresholdMonths": _triage_archive_threshold(),
            **incomplete,
        }
        pending = sum(
            int(result.get(key) or 0)
            for key in (
                "pendingTriage",
                "readyDelivery",
                "needsTriage",
                "pendingAlignment",
                "deliveryFailed",
                "otherReview",
            )
        )
        result["operationalState"] = operational_state(
            {
                "status": "running" if pending else "idle",
                "phase": "pipeline",
                "progress": None,
            }
        )
        return result

    def _run_roster_gate_checkpoint(checkpoint_limit: int):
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
        run = _ensure_pipeline_run(source_id, "gui", profile)
        try:
            snapshot = _require_cached_directory(for_new_queue=True)
            # Keep this guard local to the mutating checkpoint as well as in the
            # cache helper. No stale cleanup or cursor write may happen if an
            # empty provider response is ever passed through by another caller.
            if not snapshot.get("students"):
                raise RuntimeError("roster_snapshot_empty")
            roster_names = [
                str(s.get("name") or "").strip()
                for s in snapshot.get("students") or []
                if s.get("name")
            ]
            roster_student_ids = {
                str(student.get("id") or "")
                for student in snapshot.get("students") or []
                if student.get("id")
            }
            cutoff = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()

            # Collect candidate conversation IDs
            candidate_ids: set[str] = set()
            with _connect_archive() as archive_conn:
                for name in roster_names:
                    for row in archive_conn.execute(
                        """SELECT id FROM conversation_current_state
                           WHERE title LIKE ? AND is_filtered=0""",
                        (f"%{name}%",),
                    ).fetchall():
                        candidate_ids.add(row["id"])
            # A remembered conversation remains in scope only while its exact
            # Student Track identity is still in this source's current roster.
            if roster_student_ids:
                with _connect_gui() as gui_conn:
                    placeholders = ",".join("?" for _ in roster_student_ids)
                    mapped_rows = gui_conn.execute(
                        f"""SELECT DISTINCT conversation_id FROM source_identity_mappings
                            WHERE status='valid' AND source_id=?
                              AND student_id IN ({placeholders})""",
                        (source_id, *tuple(roster_student_ids)),
                    ).fetchall()
                    candidate_ids.update(row["conversation_id"] for row in mapped_rows)
            # Filter by 3-month activity in archive
            active_ids: list[str] = []
            with _connect_archive() as archive_conn:
                for cid in candidate_ids:
                    row = archive_conn.execute(
                        """SELECT 1 AS active FROM messages m
                           JOIN conversation_current_state c ON c.id=m.conversation_id
                           WHERE m.conversation_id=? AND c.is_filtered=0
                             AND datetime(COALESCE(NULLIF(m.sent_at, ''), m.created_at))
                                 >= datetime(?)
                           LIMIT 1""",
                        (cid, cutoff),
                    ).fetchone()
                    if row and row["active"]:
                        active_ids.append(cid)

            active_id_set = set(active_ids)
            stale_archived = _archive_stale_roster_segments(source_id, active_id_set)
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
                        "staleArchivedCount": stale_archived,
                        "scopedConversationCount": 0,
                    },
                )
                return {
                    "sourceId": source_id,
                    "gated": 0,
                    "archived": 0,
                    "pendingTriage": 0,
                    "staleArchived": stale_archived,
                    "scopedConversations": 0,
                    "hasMore": False,
                    "directoryVersion": snapshot["version"],
                    "runId": run["id"],
                }

            cursors = _roster_conversation_watermarks(stored, source_id)
            bounded_limit = max(1, min(int(checkpoint_limit), 250))
            packages = []
            start_watermark = 0
            selected_index = -1
            for index, conversation_id in enumerate(sorted(active_ids)):
                if conversation_id not in cursors:
                    cursors[conversation_id] = _initial_roster_conversation_watermark(
                        source_id,
                        conversation_id,
                    )
                conversation_start = cursors[conversation_id]
                current = list_candidate_message_packages(
                    conversation_start,
                    limit=max(1, bounded_limit - len(packages)),
                    include_low_value=True,
                    scope_conversation_ids=[conversation_id],
                )
                cursors[conversation_id] = int(current["nextWatermark"])
                if selected_index < 0:
                    start_watermark = conversation_start
                selected_index = index
                packages.extend(current["packages"])
                if current["hasMore"] or len(packages) >= bounded_limit:
                    break

            if selected_index < 0:
                raise RuntimeError("roster gate did not produce a checkpoint")
            existing_fingerprints = _existing_triage_fingerprints(
                [str(package.get("fingerprint") or "") for package in packages]
            )
            pending = 0
            for package in packages:
                if package.get("fingerprint") in existing_fingerprints:
                    continue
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

            _save_roster_conversation_watermarks(source_id, cursors)
            next_watermark = save_roster_gate_watermark(
                source_id,
                max(cursors.get(conversation_id, 0) for conversation_id in active_ids),
            )
            has_more = selected_index < len(active_ids) - 1 or (
                selected_index >= 0 and bool(current["hasMore"])
            )
            checkpoint_token = (
                len(active_ids),
                sum(cursors.get(conversation_id, 0) for conversation_id in active_ids),
                max(cursors.get(conversation_id, 0) for conversation_id in active_ids),
            )
            response = {
                "sourceId": source_id,
                "gated": pending,
                "archived": 0,
                "pendingTriage": pending,
                "staleArchived": stale_archived,
                "scopedConversations": len(active_ids),
                "startWatermark": start_watermark,
                "nextWatermark": next_watermark,
                "hasMore": has_more,
                "checkpointToken": ":".join(str(item) for item in checkpoint_token),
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
                    "hasMore": has_more,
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
            if str(error) in {"roster_snapshot_empty", "roster_snapshot_expired"}:
                raise HTTPException(
                    409,
                    {
                        "code": str(error),
                        "scope": "system",
                        "retryable": True,
                        "message": "花名册快照不可用于创建新队列，旧队列和水位已保留",
                    },
                ) from error
            raise HTTPException(409, str(error)) from error

    @app.post("/api/v1/roster-gate/run")
    @_exclusive_pipeline_operation
    def run_roster_gate():
        return _run_roster_gate_checkpoint(250)

    def _roster_gate_task_checkpoint(checkpoint_limit: int) -> dict:
        result = _run_roster_gate_checkpoint(checkpoint_limit)
        has_more = bool(result.get("hasMore"))
        return {
            "completedDelta": int(result.get("gated") or 0) + int(result.get("staleArchived") or 0),
            "gatedDelta": int(result.get("gated") or 0),
            "staleArchivedDelta": int(result.get("staleArchived") or 0),
            "remainingCount": None if has_more else 0,
            "readyCount": int(result.get("pendingTriage") or 0),
            "hasMore": has_more,
            "progressToken": result.get("checkpointToken") or result.get("nextWatermark"),
            "runId": result.get("runId"),
            "phase": "roster_gate_checkpoint" if has_more else "roster_gate_complete",
        }

    @app.get("/api/v1/roster-gate/progress")
    def roster_gate_progress():
        source_id = source_profile()["id"]
        totals = triage_totals(source_id)
        incomplete = triage_incomplete_summary(
            source_id,
            active_only=True,
            excluded_conversation_ids=_filtered_conversation_ids(),
        )
        return {
            "sourceId": source_id,
            "gatePending": None,
            "pendingTriage": incomplete["pendingTriage"],
            "totalSegments": totals["segmentCount"],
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
    @_exclusive_pipeline_operation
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
            error = TriageSystemError(
                "model_not_configured",
                "a semantic triage model profile must be selected",
                retryable=False,
            )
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
            raise HTTPException(409, _triage_error_detail(error))
        try:
            snapshot = _require_cached_directory()
            pending = sorted(
                (
                    item
                    for item in list_triage_segments(status="pending_triage", source_id=source_id)
                    if not item.get("deferredAt") and not item.get("trashedAt")
                ),
                key=lambda item: (int(item.get("sourceWatermark") or 0), item["id"]),
            )
            requested = set(request.packageIds)
            targets = [item for item in pending if not requested or item["id"] in requested][
                : request.limit
            ]
            output = []
            for segment in targets:
                try:
                    package = load_archived_message_package(
                        segment.get("inputMessageIds") or segment["messageIds"],
                        segment["conversationId"],
                        source_id=segment["sourceId"],
                    )
                except MessagePackageError as error:
                    if error.code == "conversation_filtered":
                        batch_update_triage_status(
                            [segment["id"]],
                            "archived_only",
                            error.code,
                            expected_source_id=source_id,
                        )
                        saved = get_triage_segment(segment["id"], source_id=source_id)
                    else:
                        saved = _isolate_triage_item(segment, error.code)
                    output.append(saved)
                    if not requested:
                        save_triage_watermark(source_id, int(segment.get("sourceWatermark") or 0))
                    continue
                remembered = remembered_student_ids(
                    segment["sourceId"],
                    segment["conversationId"],
                    segment["conversationTitle"],
                    [item.get("sender") or "" for item in package.get("messages") or []],
                )
                candidates = exact_name_candidates(package, snapshot, remembered)
                try:
                    result = run_semantic_triage(
                        profile,
                        package,
                        candidates["students"],
                        fallback_profiles=profiles,
                    )
                except TriageSystemError as error:
                    reason_code = ITEM_TRIAGE_ERROR_REASONS.get(error.code)
                    if reason_code is None:
                        raise
                    saved = _isolate_triage_item(segment, reason_code)
                    output.append(saved)
                    if not requested:
                        save_triage_watermark(source_id, int(segment.get("sourceWatermark") or 0))
                    continue
                result["ambiguousNames"] = candidates["ambiguousNames"]
                saved = save_triage_segment(package, result, snapshot)
                output.append(saved)
                # A checkpoint advances only after the current item is durably saved.
                # If the next model call fails, that item and every later item remain
                # pending and the cursor never jumps across them.
                if not requested:
                    save_triage_watermark(source_id, int(saved.get("sourceWatermark") or 0))
            processed = len(output)
            remaining_pending = sum(
                item["sourceId"] == source_id
                and not item.get("deferredAt")
                and not item.get("trashedAt")
                for item in list_triage_segments(status="pending_triage", source_id=source_id)
            )
            response = {
                "processed": processed,
                "segments": output,
                "hasMore": remaining_pending > 0,
                "remainingPending": remaining_pending,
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
                failed_delta=failure_count,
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
        except TriageSystemError as error:
            duration_ms = _elapsed_ms(started_at)
            record_pipeline_event(
                "semantic_triage",
                "failed",
                source_id=source_id,
                run_id=run["id"],
                duration_ms=duration_ms,
                error_code=error.code,
            )
            update_pipeline_run(
                run["id"],
                "failed",
                failed_delta=1,
                duration_delta_ms=duration_ms,
                error_code=error.code,
                **_pipeline_run_counts(source_id),
            )
            raise HTTPException(409, _triage_error_detail(error)) from error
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

    def _triage_publish_task_state(source_id: str) -> dict:
        filtered_ids = _filtered_conversation_ids()
        counts = triage_incomplete_summary(
            source_id,
            active_only=True,
            excluded_conversation_ids=filtered_ids,
        )
        active_references = [
            item
            for item in list_triage_segment_references(
                {"pending_triage", "ready_delivery"}, source_id=source_id
            )
            if not item.get("deferredAt")
            and not item.get("trashedAt")
            and item.get("conversationId") not in filtered_ids
        ]
        pending = sum(item["status"] == "pending_triage" for item in active_references)
        ready_references = [
            item for item in active_references if item["status"] == "ready_delivery"
        ]
        revision_ids = (
            {
                item["segmentId"]
                for item in detect_revision_candidates(
                    segment_ids={item["id"] for item in ready_references},
                    source_id=source_id,
                )
            }
            if ready_references
            else set()
        )
        actionable = [item for item in ready_references if item["id"] not in revision_ids]
        attention_count = sum(
            int(counts.get(key) or 0)
            for key in ("needsTriage", "pendingAlignment", "deliveryFailed", "otherReview")
        )
        remaining_count = pending + len(ready_references) + attention_count
        return {
            "counts": {**counts, "pendingTriage": pending},
            "readyReferences": ready_references,
            "actionable": actionable,
            "revisionCount": len(revision_ids),
            "attentionCount": attention_count + len(revision_ids),
            "remainingCount": remaining_count,
            "hasMore": pending > 0 or bool(actionable),
        }

    def _triage_publish_task_checkpoint(checkpoint_limit: int) -> dict:
        source_id = source_profile()["id"]
        before = _triage_publish_task_state(source_id)
        targets = before["actionable"][: max(1, min(int(checkpoint_limit), 5))]
        run = _ensure_pipeline_run(source_id, "background-task")
        if targets:
            published = 0
            attention = 0
            for target in targets:
                try:
                    result = publish_segment(target["id"], expected_source_id=source_id)
                    if result.get("status") in {"published", "duplicate"}:
                        published += 1
                except HandoffError as error:
                    if error.code == "unsupported_contract":
                        raise
                    if error.code == "segment_paused":
                        continue
                    attention += 1
                    current = get_triage_segment(target["id"], source_id=source_id)
                    if current["status"] == "ready_delivery":
                        batch_update_triage_status(
                            [target["id"]],
                            "needs_triage",
                            f"handoff_{error.code}",
                            expected_source_id=source_id,
                        )
            after = _triage_publish_task_state(source_id)
            return {
                "completedDelta": len(targets),
                "publishedDelta": published,
                "attentionDelta": attention,
                "remainingCount": after["remainingCount"],
                "readyCount": len(after["readyReferences"]),
                "hasMore": after["hasMore"],
                "progressToken": (
                    f"{get_triage_watermark(source_id)}:"
                    f"{after['remainingCount']}:{len(after['readyReferences'])}"
                ),
                "runId": run["id"],
                "phase": "publishing_handoff",
            }

        if int(before["counts"]["pendingTriage"]) > 0:
            result = run_triage.__wrapped__(TriageRequest(limit=checkpoint_limit))
            statuses = [item.get("status") or "" for item in result.get("segments") or []]
            attention = sum(
                status in {"needs_triage", "pending_alignment", "other_review"}
                for status in statuses
            )
            archived = sum(status in {"archived_only", "retired_archived"} for status in statuses)
            completed = sum(status != "ready_delivery" for status in statuses)
            after = _triage_publish_task_state(source_id)
            return {
                "completedDelta": completed,
                "attentionDelta": attention,
                "archivedDelta": archived,
                "remainingCount": after["remainingCount"],
                "readyCount": len(after["readyReferences"]),
                "hasMore": after["hasMore"],
                "progressToken": (
                    f"{get_triage_watermark(source_id)}:"
                    f"{after['remainingCount']}:{len(after['readyReferences'])}"
                ),
                "runId": result.get("runId") or run["id"],
                "phase": "semantic_triage",
            }

        return {
            "completedDelta": 0,
            "attentionDelta": before["attentionCount"],
            "remainingCount": before["remainingCount"],
            "readyCount": len(before["readyReferences"]),
            "hasMore": False,
            "progressToken": get_triage_watermark(source_id),
            "runId": run["id"],
            "phase": "complete",
        }

    @app.post("/api/v1/triage/{segment_id}/align")
    @_exclusive_pipeline_operation
    def align_segment(segment_id: str, request: TriageAlignmentRequest):
        started_at = perf_counter()
        source_id = source_profile()["id"]
        _require_segment_in_current_scope(segment_id, source_id)
        run = _ensure_pipeline_run(source_id, "manual-recovery")
        try:
            result = align_triage_segment(
                segment_id,
                request.studentIds,
                request.snapshotVersion,
                request.rememberSource,
                request.identityKind,
                request.identityKey,
                expected_source_id=source_id,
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
    @_exclusive_pipeline_operation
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
        segment = _require_segment_in_current_scope(segment_id, source_id)
        run = _ensure_pipeline_run(source_id, "manual-recovery", profile)
        if profile is None:
            error = TriageSystemError(
                "model_not_configured",
                "a semantic triage model profile must be selected",
                retryable=False,
            )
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
            raise HTTPException(409, _triage_error_detail(error))
        try:
            if segment["status"] != "needs_triage":
                raise ValueError("only unresolved triage segments can be retried")
            try:
                package = load_archived_message_package(
                    segment.get("inputMessageIds") or segment["messageIds"],
                    segment["conversationId"],
                    source_id=segment["sourceId"],
                )
            except MessagePackageError as error:
                return _complete_isolated_triage_retry(
                    segment,
                    error.code,
                    source_id,
                    run["id"],
                    started_at,
                )
            snapshot = _require_cached_directory()
            remembered = remembered_student_ids(
                package["sourceId"],
                package["conversation"]["id"],
                package["conversation"].get("title") or "",
                [item.get("sender") or "" for item in package.get("messages") or []],
            )
            candidates = exact_name_candidates(package, snapshot, remembered)
            try:
                result = run_semantic_triage(
                    profile,
                    package,
                    candidates["students"],
                    fallback_profiles=profiles,
                )
            except TriageSystemError as error:
                reason_code = ITEM_TRIAGE_ERROR_REASONS.get(error.code)
                if reason_code is None:
                    raise
                return _complete_isolated_triage_retry(
                    segment,
                    reason_code,
                    source_id,
                    run["id"],
                    started_at,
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
        except TriageSystemError as error:
            duration_ms = _elapsed_ms(started_at)
            record_pipeline_event(
                "triage_retry",
                "failed",
                source_id=source_id,
                run_id=run["id"],
                duration_ms=duration_ms,
                error_code=error.code,
            )
            update_pipeline_run(
                run["id"],
                "failed",
                failed_delta=1,
                duration_delta_ms=duration_ms,
                error_code=error.code,
                **_pipeline_run_counts(source_id),
            )
            raise HTTPException(409, _triage_error_detail(error)) from error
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

    @app.get("/api/v1/triage/preference-recovery")
    def preview_explicit_preference_recovery():
        try:
            source_id = source_profile()["id"]
            snapshot = _require_cached_directory()
            filtered_ids = _filtered_conversation_ids()
            archived_total = sum(
                item["conversationId"] not in filtered_ids
                for item in list_triage_segment_references({"archived_only"}, source_id=source_id)
            )
            direct = _explicit_preference_recovery_candidates(snapshot, source_id)
            exchanges = _question_answer_preference_recovery_candidates(snapshot, source_id)
            eligible = _merge_preference_recovery_candidates(direct, exchanges)
            return {
                "archived": archived_total,
                "eligible": len(eligible),
                "directEligible": len(direct),
                "questionAnswerEligible": len(exchanges),
                "limit": 25,
            }
        except (RuntimeError, ValueError, sqlite3.Error) as error:
            raise HTTPException(409, str(error)) from error

    @app.post("/api/v1/triage/preference-recovery")
    @_exclusive_pipeline_operation
    def recover_explicit_preferences(request: PreferenceRecoveryRequest):
        if request.confirmation != "REPROCESS_EXPLICIT_PREFERENCES":
            raise HTTPException(400, "confirmation_required")
        stored = load_settings()
        profiles = _model_profiles(stored)
        assignments = stored.get("modelAssignments") or {}
        profile = next(
            (item for item in profiles if item.get("id") == assignments.get("triageProfileId")),
            None,
        )
        if profile is None:
            raise HTTPException(409, "a semantic triage model profile must be selected")
        try:
            source_id = source_profile()["id"]
            snapshot = _require_cached_directory()
            targets = _preference_recovery_candidates(snapshot, source_id)[: request.limit]
            recovered = published = unchanged = failed = 0
            errors = []
            for target in targets:
                try:
                    result = run_semantic_triage(
                        profile,
                        target["package"],
                        target["students"],
                        fallback_profiles=profiles,
                    )
                    result["ambiguousNames"] = []
                    feedback_use = feedback_use_from_reason_codes(
                        result.get("reasonCodes") or [], result.get("decision") or ""
                    )
                    if target.get("kind") == "question_answer":
                        if (
                            not feedback_use
                            or feedback_use.get("category") != "feedback-preference"
                        ):
                            unchanged += 1
                            continue
                        # The exchange was reconstructed from one confirmed current-roster
                        # identity. Preserve both sides so ST can interpret a terse answer.
                        result["studentNames"] = [target["students"][0]["name"]]
                        result["unmatchedStudentNames"] = []
                        result["relevantMessageIds"] = [
                            item["id"] for item in target["package"].get("messages") or []
                        ]
                    saved = save_triage_segment(target["package"], result, snapshot)
                    if saved["status"] == "ready_delivery":
                        recovered += 1
                        delivery = publish_segment(saved["id"], expected_source_id=source_id)
                        if delivery["status"] in {"published", "duplicate"}:
                            published += 1
                    elif saved["status"] == "archived_only":
                        unchanged += 1
                    else:
                        failed += 1
                except TriageSystemError:
                    raise
                except (HandoffError, RuntimeError, ValueError, sqlite3.Error) as error:
                    failed += 1
                    errors.append(
                        {
                            "segmentId": target["segmentId"],
                            "code": getattr(error, "code", type(error).__name__),
                        }
                    )
            remaining = len(_preference_recovery_candidates(snapshot, source_id))
            return {
                "attempted": len(targets),
                "recovered": recovered,
                "published": published,
                "unchanged": unchanged,
                "failed": failed,
                "remaining": remaining,
                "errors": errors,
            }
        except TriageSystemError as error:
            raise HTTPException(409, _triage_error_detail(error)) from error
        except (RuntimeError, ValueError, sqlite3.Error) as error:
            raise HTTPException(409, str(error)) from error

    @app.post("/api/v1/triage/batch-status")
    @_exclusive_pipeline_operation
    def update_triage_batch_status(request: TriageBatchStatusRequest):
        started_at = perf_counter()
        source_id = source_profile()["id"]
        _require_segments_in_current_scope(request.segmentIds, source_id)
        run = _ensure_pipeline_run(source_id, "manual-recovery")
        try:
            result = batch_update_triage_status(
                request.segmentIds,
                request.status,
                request.reasonCode,
                expected_source_id=source_id,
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
        return triage_incomplete_summary(
            source_profile()["id"],
            active_only=True,
            excluded_conversation_ids=_filtered_conversation_ids(),
        )

    @app.get("/api/v1/exceptions")
    def exceptions(
        category: str = "",
        scope: str = "active",
        limit: int = 200,
    ):
        try:
            result = list_exceptions(
                category=category,
                scope=scope,
                limit=limit,
                source_id=source_profile()["id"],
                excluded_conversation_ids=_filtered_conversation_ids(),
            )
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        return {
            **result,
            "categories": sorted(VALID_CATEGORIES),
            "labels": {key: CATEGORY_LABELS[key] for key in sorted(VALID_CATEGORIES)},
        }

    @app.post("/api/v1/exceptions/{segment_id}/defer")
    @_exclusive_pipeline_operation
    def defer_exception(segment_id: str):
        source_id = source_profile()["id"]
        try:
            _require_segment_in_current_scope(segment_id, source_id)
            return defer_segment(segment_id, expected_source_id=source_id)
        except ExceptionActionError as error:
            raise HTTPException(
                409,
                {
                    "code": error.code,
                    "message": str(error),
                    "scope": error.scope,
                    "retryable": error.retryable,
                },
            ) from error
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.post("/api/v1/exceptions/{segment_id}/resume")
    @_exclusive_pipeline_operation
    def resume_exception(segment_id: str):
        source_id = source_profile()["id"]
        try:
            _require_segment_in_current_scope(segment_id, source_id)
            return resume_segment(segment_id, expected_source_id=source_id)
        except ExceptionActionError as error:
            raise HTTPException(
                409,
                {
                    "code": error.code,
                    "message": str(error),
                    "scope": error.scope,
                    "retryable": error.retryable,
                },
            ) from error
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.post("/api/v1/exceptions/{segment_id}/trash")
    @_exclusive_pipeline_operation
    def trash_exception(segment_id: str):
        source_id = source_profile()["id"]
        try:
            _require_segment_in_current_scope(segment_id, source_id)
            return trash_segment(segment_id, expected_source_id=source_id)
        except ExceptionActionError as error:
            raise HTTPException(
                409,
                {
                    "code": error.code,
                    "message": str(error),
                    "scope": error.scope,
                    "retryable": error.retryable,
                },
            ) from error
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.post("/api/v1/exceptions/{segment_id}/restore")
    @_exclusive_pipeline_operation
    def restore_exception(segment_id: str):
        source_id = source_profile()["id"]
        try:
            _require_segment_in_current_scope(segment_id, source_id)
            return restore_segment(segment_id, expected_source_id=source_id)
        except ExceptionActionError as error:
            raise HTTPException(
                409,
                {
                    "code": error.code,
                    "message": str(error),
                    "scope": error.scope,
                    "retryable": error.retryable,
                },
            ) from error
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

    @app.post("/api/v1/exceptions/defer")
    @_exclusive_pipeline_operation
    def defer_exceptions_bulk(request: ExceptionSegmentIdsRequest):
        source_id = source_profile()["id"]
        try:
            _require_segments_in_current_scope(request.segmentIds, source_id)
            return defer_segments(request.segmentIds, expected_source_id=source_id)
        except ExceptionActionError as error:
            raise HTTPException(
                409,
                {
                    "code": error.code,
                    "message": str(error),
                    "scope": error.scope,
                    "retryable": error.retryable,
                },
            ) from error
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/v1/exceptions/resume")
    @_exclusive_pipeline_operation
    def resume_exceptions_bulk(request: ExceptionSegmentIdsRequest):
        source_id = source_profile()["id"]
        try:
            _require_segments_in_current_scope(request.segmentIds, source_id)
            return resume_segments(request.segmentIds, expected_source_id=source_id)
        except ExceptionActionError as error:
            raise HTTPException(
                409,
                {
                    "code": error.code,
                    "message": str(error),
                    "scope": error.scope,
                    "retryable": error.retryable,
                },
            ) from error
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/v1/exceptions/trash")
    @_exclusive_pipeline_operation
    def trash_exceptions_bulk(request: ExceptionSegmentIdsRequest):
        source_id = source_profile()["id"]
        try:
            _require_segments_in_current_scope(request.segmentIds, source_id)
            return trash_segments(request.segmentIds, expected_source_id=source_id)
        except ExceptionActionError as error:
            raise HTTPException(
                409,
                {
                    "code": error.code,
                    "message": str(error),
                    "scope": error.scope,
                    "retryable": error.retryable,
                },
            ) from error
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/v1/exceptions/restore")
    @_exclusive_pipeline_operation
    def restore_exceptions_bulk(request: ExceptionSegmentIdsRequest):
        source_id = source_profile()["id"]
        try:
            _require_segments_in_current_scope(request.segmentIds, source_id)
            return restore_segments(request.segmentIds, expected_source_id=source_id)
        except ExceptionActionError as error:
            raise HTTPException(
                409,
                {
                    "code": error.code,
                    "message": str(error),
                    "scope": error.scope,
                    "retryable": error.retryable,
                },
            ) from error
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
    def summaries(conversationId: str = "", latestOnly: bool = True, scope: str = ""):
        try:
            return list_conversation_summaries(conversationId, latestOnly, scope)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/v1/summaries/plan")
    def summary_plan(request: SummaryPlanRequest):
        output = []
        try:
            for conversation_id in dict.fromkeys(request.conversationIds):
                plan = incremental_summary_plan(
                    conversation_id,
                    request.force,
                    request.startDate,
                    request.scope,
                    request.endDate,
                    request.focus,
                )
                output.append(
                    {
                        "conversationId": conversation_id,
                        "conversationTitle": plan["conversationTitle"],
                        "pendingMessageCount": plan["pendingMessageCount"],
                        "eligibleMessageCount": plan.get("eligibleMessageCount", 0),
                        "nextChunkMessageCount": len(plan["messages"]),
                        "remainingMessageCount": plan["remainingMessageCount"],
                        "estimatedModelCalls": plan["estimatedChunkCount"],
                        "invalidationReason": plan["invalidationReason"],
                        "previousSummaryId": plan["previousSummaryId"],
                        "scope": plan["scope"],
                        "endDate": plan.get("endDate"),
                        "focus": plan.get("focus"),
                        "poolFingerprint": plan.get("poolFingerprint"),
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
        stored = load_settings()
        model_settings = _assigned_model_settings(stored, "summaryProfileId")
        if not model_settings.get("cloudModelEnabled"):
            raise HTTPException(409, "cloud model is disabled")
        if not request.acknowledgeExternalData:
            raise HTTPException(400, "external data boundary acknowledgement is required")
        keychain = ModelKeychain(model_settings.get("profileId") or "default")
        if authentication_required(model_settings.get("baseUrl")) and not keychain.exists():
            raise HTTPException(409, "model key is not configured")
        try:
            oversized = []
            for conversation_id in dict.fromkeys(request.conversationIds):
                plan = incremental_summary_plan(
                    conversation_id,
                    request.force,
                    request.startDate,
                    request.scope,
                    request.endDate,
                    request.focus,
                )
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
                request.scope,
                request.endDate,
                request.focus,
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

    @app.get("/api/v1/search/index-status")
    def search_index_status():
        return index_status()

    @app.post("/api/v1/search/embedding/check")
    def check_search_embedding_model():
        stored = load_settings()
        profile = _assigned_model_profile(stored, "embeddingProfileId")
        return check_embedding_model(profile)

    @app.post("/api/v1/search/index")
    def update_search_index(request: SearchIndexRequest):
        stored = load_settings()
        profile = _assigned_model_profile(stored, "embeddingProfileId")
        try:
            return TASKS.start_index_task(profile, rebuild=request.rebuild)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @app.post("/api/v1/search/query")
    def search_query(request: SearchQueryRequest):
        stored = load_settings()
        embedding_profile = _assigned_model_profile(stored, "embeddingProfileId")
        answer_profile = _assigned_model_profile(stored, "searchAnswerProfileId")
        filters = {
            "scope": request.scope,
            "startDate": request.startDate,
            "endDate": request.endDate,
            "conversationId": request.conversationId,
        }
        try:
            return answer_search_query(
                request.question,
                filters,
                embedding_profile,
                answer_profile,
                request.history[-4:],
            )
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/v1/search/saved")
    def saved_search_answers(limit: int = 50):
        return list_saved_search_answers(limit)

    @app.post("/api/v1/search/saved")
    def save_search_answer_endpoint(request: SavedSearchAnswerRequest):
        return save_search_answer(request.model_dump())

    @app.delete("/api/v1/search/saved/{answer_id}")
    def delete_search_answer(answer_id: str):
        if not delete_saved_search_answer(answer_id):
            raise HTTPException(404, "saved search answer not found")
        return {"deleted": True}

    @app.post("/api/v1/reports/{report_id}/export")
    def export_report(report_id: str):
        try:
            return export_summary_report(get_summary_report(report_id))
        except ValueError as error:
            raise HTTPException(404, str(error)) from error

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
            },
            "keychainConfigured": ModelKeychain().exists(),
            "modelAuthenticationRequired": authentication_required(
                (stored.get("model") or {}).get("baseUrl")
            ),
            "modelProfiles": [
                {**profile, "keychainConfigured": ModelKeychain(profile["id"]).exists()}
                for profile in _model_profiles(stored)
            ],
            "modelAssignments": {
                "triageProfileId": None,
                "summaryProfileId": None,
                "embeddingProfileId": None,
                "searchAnswerProfileId": None,
                **(stored.get("modelAssignments") or {}),
            },
            "conversationPolicy": _conversation_policy_response(),
            "studentTrack": {
                **stored.get(
                    "studentTrack", {"enabled": False, "baseUrl": "http://127.0.0.1:3000"}
                ),
                "tokenConfigured": ModelKeychain("student-track-integration").exists(),
            },
            "rosterPolicy": _roster_policy(stored),
            "operations": {
                **draft_operation_settings(stored),
                **unread_operation_settings(stored),
            },
        }

    @app.post("/api/v1/settings/operations")
    def save_operation_settings(request: DraftOperationSettingsRequest):
        try:
            current_draft = draft_operation_settings()
            current_unread = unread_operation_settings()
            if (
                request.enabled
                and not current_draft.get("draftAuthorizedAt")
                and not request.acknowledgeNoSendBoundary
            ):
                raise DraftOperationError(
                    "draft_authorization_required",
                    "首次启用草稿操作需要确认不会自动发送消息",
                )
            if (
                request.restoreUnreadEnabled is True
                and not current_unread.get("restoreUnreadAuthorizedAt")
                and not request.acknowledgeRestoreUnreadBoundary
            ):
                raise RestoreUnreadError(
                    "restore_unread_authorization_required",
                    "首次启用未读恢复需要确认 WCG 会操作企微的未读标记",
                )
            save_draft_operation_settings(
                request.enabled,
                acknowledge=request.acknowledgeNoSendBoundary,
            )
            if request.restoreUnreadEnabled is not None:
                save_unread_operation_settings(
                    request.restoreUnreadEnabled,
                    acknowledge=request.acknowledgeRestoreUnreadBoundary,
                )
            stored = load_settings()
            return {
                **draft_operation_settings(stored),
                **unread_operation_settings(stored),
            }
        except (DraftOperationError, RestoreUnreadError) as error:
            raise HTTPException(
                400,
                {
                    "code": error.code,
                    "message": str(error),
                    "scope": "system",
                    "retryable": False,
                },
            ) from error

    @app.post("/api/v1/settings/model-profiles")
    def save_model_profile(request: ModelProfileRequest):
        stored = load_settings()
        profiles = stored.get("modelProfiles") or []
        if request.location not in {"local", "cloud"}:
            raise HTTPException(400, "model location must be local or cloud")
        if request.capability not in {"chat", "embedding"}:
            raise HTTPException(400, "model capability must be chat or embedding")
        if request.capability == "embedding" and request.location != "local":
            raise HTTPException(400, "embedding profiles must be local")
        if request.capability == "embedding" and not is_loopback_http(request.baseUrl):
            raise HTTPException(400, "embedding service address must be loopback HTTP")
        if (
            request.capability == "embedding"
            and request.managementBaseUrl
            and not is_loopback_http(request.managementBaseUrl)
        ):
            raise HTTPException(400, "embedding management address must be loopback HTTP")
        if request.reasoningEffort not in {"auto", "none", "low", "medium", "high"}:
            raise HTTPException(400, "unsupported reasoning effort")
        profile = request.model_dump(exclude={"apiKey"})
        if request.capability == "embedding":
            profile["autoLoad"] = True
            profile["location"] = "local"
        profiles = [item for item in profiles if item.get("id") != request.id] + [profile]
        save_setting("modelProfiles", profiles)
        assignments = dict(stored.get("modelAssignments") or {})
        expected_capabilities = {
            "triageProfileId": "chat",
            "summaryProfileId": "chat",
            "searchAnswerProfileId": "chat",
            "embeddingProfileId": "embedding",
        }
        assignments_changed = False
        for assignment, capability in expected_capabilities.items():
            if assignments.get(assignment) == request.id and (
                request.capability != capability or not request.enabled
            ):
                assignments[assignment] = None
                assignments_changed = True
        if assignments_changed:
            save_setting("modelAssignments", assignments)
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
        by_id = {item.get("id"): item for item in profiles}
        for assignment, capability in (
            ("triageProfileId", "chat"),
            ("summaryProfileId", "chat"),
            ("searchAnswerProfileId", "chat"),
            ("embeddingProfileId", "embedding"),
        ):
            profile = by_id.get(values.get(assignment))
            if profile and (profile.get("capability") or "chat") != capability:
                raise HTTPException(400, f"{assignment} has the wrong model capability")
            if profile and not profile.get("enabled", True):
                raise HTTPException(400, f"{assignment} cannot use a disabled model profile")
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
        try:
            base_url = validate_student_track_base_url(request.baseUrl)
        except ValueError as error:
            raise HTTPException(400, "Student Track must use a loopback address") from error
        value = {"enabled": request.enabled, "baseUrl": base_url}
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
            "savedSearchAnswers": list_saved_search_answers(10000),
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
        deleted = delete_review_data()
        clear_index()
        return {
            "deleted": deleted,
            "archivePreserved": True,
            "studentTrackPreserved": True,
        }

    return app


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
    snapshot = _require_cached_directory()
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
    with _connect_archive() as connection:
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
    saved = stored.get("rosterPolicy") or {}
    return {
        "enabled": True,
        "bindingMode": "suggest",
        **{key: value for key, value in saved.items() if key != "refreshIntervalHours"},
    }


def _roster_refresh_status() -> dict:
    stored = load_settings()
    state = stored.get("rosterRefreshState") or {}
    source_id = source_profile()["id"]
    filtered_ids = _filtered_conversation_ids()
    suggestions = [
        item
        for item in stored.get("rosterBindingSuggestions") or []
        if item.get("sourceId") == source_id and item.get("conversationId") not in filtered_ids
    ]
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
        "cache": _directory_cache_status(),
    }


def _latest_directory_snapshot() -> tuple[dict, dict]:
    snapshots = list_directory_snapshots()
    if not snapshots:
        raise ValueError("roster_snapshot_missing")
    metadata = snapshots[0]
    return get_directory_snapshot(metadata["version"]), metadata


def _prepare_explicit_draft_mapping(student_id: str, conversation_id: str) -> dict:
    snapshot, metadata = _latest_directory_snapshot()
    students = [
        item for item in snapshot.get("students") or [] if str(item.get("id") or "") == student_id
    ]
    if len(students) != 1:
        raise DraftPackageError(
            "student_mapping_missing",
            "该学生不在当前 Student Track 花名册中，不能建立会话映射",
        )
    source_id = source_profile()["id"]
    existing_student_ids = valid_source_identity_student_ids(conversation_id, source_id=source_id)
    if any(item != student_id for item in existing_student_ids):
        raise DraftPackageError(
            "student_mapping_conflict",
            "所选企微会话已经映射到其他学生",
        )
    with _connect_archive() as connection:
        row = connection.execute(
            """SELECT title FROM conversation_current_state
               WHERE id=? AND is_filtered=0""",
            (conversation_id,),
        ).fetchone()
    if row is None or not str(row[0] or "").strip():
        raise DraftPackageError(
            "student_mapping_changed",
            "所选企微会话不在当前可用归档中",
        )
    return {
        "source_id": source_id,
        "conversation_id": conversation_id,
        "conversation_title": str(row[0]),
        "student": students[0],
        "snapshot_version": str(metadata["version"]),
    }


def _directory_cache_status() -> dict:
    try:
        _payload, metadata = _latest_directory_snapshot()
    except ValueError:
        return {
            "state": "missing",
            "ageHours": None,
            "staleAfterHours": ROSTER_STALE_HOURS,
            "expiresAfterHours": ROSTER_EXPIRED_HOURS,
            "createdAt": None,
        }
    created_at = _parse_datetime(metadata.get("createdAt") or "")
    age_hours = (
        max(0.0, (datetime.now(timezone.utc) - created_at).total_seconds() / 3600)
        if created_at
        else float(ROSTER_EXPIRED_HOURS)
    )
    state = (
        "expired"
        if age_hours >= ROSTER_EXPIRED_HOURS
        else "stale"
        if age_hours >= ROSTER_STALE_HOURS
        else "fresh"
    )
    return {
        "state": state,
        "ageHours": round(age_hours, 1),
        "staleAfterHours": ROSTER_STALE_HOURS,
        "expiresAfterHours": ROSTER_EXPIRED_HOURS,
        "createdAt": metadata.get("createdAt"),
    }


def _cached_directory_snapshot(semester_id: str = "", class_id: str = "") -> dict:
    payload, _metadata = _latest_directory_snapshot()
    if not semester_id and not class_id:
        return {**payload, "cache": _directory_cache_status()}
    students = [
        item
        for item in payload.get("students") or []
        if not class_id or item.get("classId") == class_id
    ]
    sessions = [
        item
        for item in payload.get("sessions") or []
        if (not semester_id or item.get("semesterId") == semester_id)
        and (not class_id or item.get("classId") in {None, class_id})
    ]
    return {
        **payload,
        "scope": {"semesterId": semester_id or None, "classId": class_id or None},
        "students": students,
        "sessions": sessions,
        "cache": _directory_cache_status(),
    }


def _require_cached_directory(for_new_queue: bool = False) -> dict:
    try:
        payload, _metadata = _latest_directory_snapshot()
    except ValueError as error:
        raise RuntimeError("roster_snapshot_missing") from error
    cache = _directory_cache_status()
    if for_new_queue and cache["state"] == "expired":
        raise RuntimeError("roster_snapshot_expired")
    if not payload.get("students"):
        raise RuntimeError("roster_snapshot_empty")
    return payload


def _explicit_preference_recovery_candidates(
    snapshot: dict, source_id: str, inspection_limit: int = 5000
) -> list[dict]:
    """Find archived explicit preference replies that map to one current student.

    This is deliberately narrower than the normal semantic pipeline: it only
    rebuilds already archived packages, requires a direct incoming answer, and
    requires one unambiguous student in the current roster snapshot.  The
    caller still reruns the semantic model before publishing a handoff package.
    """
    eligible = []
    filtered_ids = _filtered_conversation_ids()
    references = list_triage_segment_references({"archived_only"}, source_id=source_id)[
        : max(0, inspection_limit)
    ]
    for reference in references:
        if reference["conversationId"] in filtered_ids:
            continue
        try:
            segment = get_triage_segment(reference["id"], source_id=source_id)
            package = load_archived_message_package(
                segment["messageIds"],
                segment["conversationId"],
                source_id=segment["sourceId"],
            )
        except ValueError:
            continue
        if not explicit_feedback_preference_message_ids(package):
            continue
        remembered = remembered_student_ids(
            package["sourceId"],
            package["conversation"]["id"],
            package["conversation"].get("title") or "",
            [item.get("sender") or "" for item in package.get("messages") or []],
        )
        candidates = exact_name_candidates(package, snapshot, remembered)
        if len(candidates["students"]) != 1 or candidates["ambiguousNames"]:
            continue
        eligible.append(
            {
                "segmentId": segment["id"],
                "kind": "direct",
                "package": package,
                "students": candidates["students"],
            }
        )
    return eligible


def _question_answer_preference_recovery_candidates(snapshot: dict, source_id: str) -> list[dict]:
    """Rebuild question-answer evidence pairs missed by normal segmentation.

    A candidate requires one valid current-roster identity for the conversation
    and an explicit teacher preference question.  The next incoming message is
    included as context for the semantic model; no answer meaning is inferred
    by this scanner.
    """
    current_students = {
        str(item.get("id") or ""): item
        for item in snapshot.get("students") or []
        if item.get("rosterStatus") == "ACTIVE" and item.get("id")
    }
    if not current_students:
        return []
    filtered_ids = _filtered_conversation_ids()
    by_conversation: dict[str, set[str]] = {}
    with _connect_gui() as connection:
        for conversation_id, student_id in connection.execute(
            """SELECT conversation_id, student_id
               FROM source_identity_mappings
               WHERE source_id=? AND status='valid'""",
            (source_id,),
        ).fetchall():
            if student_id in current_students and str(conversation_id) not in filtered_ids:
                by_conversation.setdefault(str(conversation_id), set()).add(str(student_id))

    published_preference_message_ids = set()
    completed_fingerprints = set()
    for segment in list_triage_segments(source_id=source_id):
        if segment["conversationId"] in filtered_ids:
            continue
        if segment.get("status") not in {"ready_delivery", "handoff_published"}:
            continue
        completed_fingerprints.add(str(segment.get("fingerprint") or ""))
        if "feedback_category_feedback_preference" in (segment.get("reasonCodes") or []):
            published_preference_message_ids.update(
                str(item) for item in segment.get("messageIds") or []
            )

    eligible = []
    for conversation_id, student_ids in by_conversation.items():
        if len(student_ids) != 1:
            continue
        with _connect_archive() as connection:
            rows = connection.execute(
                """SELECT id, direction, content
                   FROM messages WHERE conversation_id=?
                   ORDER BY sequence_order, sent_at, rowid""",
                (conversation_id,),
            ).fetchall()
        lightweight = {"messages": [dict(row) for row in rows]}
        for question_id, answer_id in feedback_preference_question_answer_pairs(lightweight):
            if answer_id in published_preference_message_ids:
                continue
            try:
                package = load_archived_message_package(
                    [question_id, answer_id],
                    conversation_id,
                    source_id=source_id,
                )
            except ValueError:
                continue
            messages = package.get("messages") or []
            if len(messages) != 2 or not is_grounded_feedback_preference_answer(
                messages[0], messages[1]
            ):
                continue
            if package.get("fingerprint") in completed_fingerprints:
                continue
            student = current_students[next(iter(student_ids))]
            eligible.append(
                {
                    "segmentId": package["id"],
                    "kind": "question_answer",
                    "package": package,
                    "students": [student],
                }
            )
    eligible.sort(
        key=lambda item: (
            item["package"].get("timeRange", {}).get("end") or "",
            item["segmentId"],
        ),
        reverse=True,
    )
    return eligible


def _merge_preference_recovery_candidates(*groups: list[dict]) -> list[dict]:
    merged = {}
    for group in groups:
        for item in group:
            fingerprint = str(item.get("package", {}).get("fingerprint") or item["segmentId"])
            merged.setdefault(fingerprint, item)
    return list(merged.values())


def _preference_recovery_candidates(snapshot: dict, source_id: str) -> list[dict]:
    return _merge_preference_recovery_candidates(
        _explicit_preference_recovery_candidates(snapshot, source_id),
        _question_answer_preference_recovery_candidates(snapshot, source_id),
    )


def _refresh_roster() -> dict:
    stored = load_settings()
    policy = _roster_policy(stored)
    state = stored.get("rosterRefreshState") or {}
    now = datetime.now(timezone.utc)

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
        if not current.get("students"):
            raise RuntimeError("Student Track directory API returned an empty roster")
        save_directory_snapshot(current)
        changes = _reconcile_roster_bindings(
            previous, current, policy["bindingMode"], include_all=True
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


def _directory_refresh_error_detail(error: Exception) -> dict:
    """Return stable, non-sensitive error metadata for the roster UI."""
    message = str(error).strip()
    known = {
        "Student Track roster API is not configured": (
            "student_track_roster_not_configured",
            "Student Track 花名册接口尚未启用",
            False,
        ),
        "Student Track roster API token is not configured": (
            "student_track_token_not_configured",
            "Student Track 花名册令牌未配置",
            False,
        ),
        "Student Track directory API is unavailable": (
            "student_track_directory_unavailable",
            "暂时无法读取 Student Track 花名册",
            True,
        ),
        "macOS Keychain is unavailable": (
            "macos_keychain_unavailable",
            "无法访问 macOS 钥匙串",
            False,
        ),
        "Student Track directory API returned an empty roster": (
            "student_track_directory_empty",
            "Student Track 返回了空花名册，已保留上一次有效快照",
            True,
        ),
    }
    code, public_message, retryable = known.get(
        message,
        ("student_track_directory_unavailable", "暂时无法读取 Student Track 花名册", True),
    )
    return {
        "code": code,
        "message": public_message,
        "scope": "system",
        "retryable": retryable,
    }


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

    source_id = source_profile()["id"]
    filtered_ids = _filtered_conversation_ids()
    archived = [
        item
        for item in list_triage_segments(source_id=source_id)
        if item["status"]
        in {"archived_only", "retired_archived", "ready_delivery", "handoff_published"}
        and item["conversationId"] not in filtered_ids
    ]
    stored = load_settings()
    existing = stored.get("rosterBindingSuggestions") or []
    existing_by_id = {item["id"]: item for item in existing}
    created = []
    automatic = []
    for student in newly_added:
        name = str(student.get("name") or "").strip()
        if not name or name_counts.get(name) != 1:
            continue
        if valid_source_identity_mapping_count(str(student["id"]), source_id=source_id) > 0:
            continue
        candidates = {}
        for segment in archived:
            title_match = name in (segment.get("conversationTitle") or "")
            historical_match = name in (segment.get("unmatchedStudentNames") or [])
            if not title_match and not historical_match:
                continue
            candidate_key = (source_id, segment["conversationId"])
            candidate = candidates.setdefault(
                candidate_key,
                {
                    "segment": segment,
                    "titleMatch": False,
                    "historicalMatch": False,
                },
            )
            candidate["titleMatch"] = candidate["titleMatch"] or title_match
            candidate["historicalMatch"] = candidate["historicalMatch"] or historical_match
        for candidate in candidates.values():
            segment = candidate["segment"]
            title_match = candidate["titleMatch"]
            digest = hashlib.sha256(
                f"{segment['sourceId']}:{segment['conversationId']}:{student['id']}".encode()
            ).hexdigest()[:20]
            suggestion_id = f"roster-bind-{digest}"
            if suggestion_id in existing_by_id:
                continue
            suggestion = {
                "id": suggestion_id,
                "status": "pending",
                "sourceId": source_id,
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
            if binding_mode == "auto_exact" and len(candidates) == 1 and title_match:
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
    if not stored.get("enabled"):
        raise RuntimeError("Student Track roster API is not configured")
    if not ModelKeychain("student-track-integration").exists():
        raise RuntimeError("Student Track roster API token is not configured")
    return StudentTrackApiDirectoryProvider(
        stored.get("baseUrl") or "http://127.0.0.1:3000",
        ModelKeychain("student-track-integration").load(),
    )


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


def _assigned_model_profile(stored: dict, assignment: str) -> Optional[dict]:
    profiles = _model_profiles(stored)
    profile_id = (stored.get("modelAssignments") or {}).get(assignment)
    if not profile_id:
        return None
    return next(
        (item for item in profiles if item.get("id") == profile_id and item.get("enabled", True)),
        None,
    )


def _assigned_model_settings(stored: dict, assignment: str) -> dict:
    """Convert a named profile to the legacy extraction settings shape."""
    profile = _assigned_model_profile(stored, assignment)
    assigned_profile_id = (stored.get("modelAssignments") or {}).get(assignment)
    if profile is None and assignment == "summaryProfileId" and not assigned_profile_id:
        legacy = stored.get("model") or {}
        if legacy.get("baseUrl") and legacy.get("model"):
            return {**legacy, "profileId": "default"}
    if profile is None:
        return {}
    return {
        "profileId": profile.get("id"),
        "cloudModelEnabled": bool(profile.get("enabled", True)),
        "provider": "openai-compatible",
        "baseUrl": profile.get("baseUrl") or "",
        "model": profile.get("model") or "",
        "reasoningEffort": profile.get("reasoningEffort") or "none",
        "timeoutSeconds": profile.get("timeoutSeconds") or 60,
    }


def _model_profiles(stored: dict) -> list:
    profiles = stored.get("modelProfiles") or []
    if profiles:
        return [
            {
                "capability": "chat",
                "autoLoad": False,
                "managementBaseUrl": None,
                **profile,
            }
            for profile in profiles
        ]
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
            "capability": "chat",
            "autoLoad": False,
            "enabled": bool(legacy.get("cloudModelEnabled")),
            "timeoutSeconds": 60,
            "reasoningEffort": legacy.get("reasoningEffort") or "none",
        }
    ]
