"""FastAPI application for the loopback-only WeComCatch GUI."""

from __future__ import annotations

import asyncio
import json
import secrets
import sqlite3
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .database import status as archive_status
from .delivery import StudentTrackApiDeliveryAdapter, StudentTrackLegacyJsonAdapter
from .config import load_config, save_conversation_filter
from .directory import StudentTrackApiDirectoryProvider, StudentTrackSQLiteProvider
from .gui_database import (
    create_candidate,
    delete_review_data,
    get_summary_report,
    align_triage_segment,
    get_directory_snapshot,
    initialize_gui_database,
    list_candidates,
    list_conversation_summaries,
    list_directory_snapshots,
    list_mappings,
    list_summary_reports,
    list_triage_segments,
    load_settings,
    purge_terminal_candidates,
    save_directory_snapshot,
    save_mapping,
    save_setting,
    save_triage_segment,
    remembered_student_ids,
    update_candidate_status,
)
from .gui_tasks import TASKS
from .jobs import archive_job_status
from .keychain import ModelKeychain
from .model_extraction import run_openai_compatible_extraction, validate_grounded_evidence
from .message_packages import list_candidate_message_packages
from .paths import DATABASE_PATH, EXPORTS_DIR, PROJECT_ROOT, STUDENT_TRACK_DATABASE_PATH
from .summary_service import (
    export_summary_report,
    generate_period_report,
    incremental_summary_plan,
    list_summary_targets,
)
from .triage import exact_name_candidates, run_semantic_triage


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
    afterWatermark: int = 0
    limit: int = Field(default=100, ge=1, le=100)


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


def create_app(static_directory: Path = None, allow_test_client: bool = False) -> FastAPI:
    initialize_gui_database()
    app = FastAPI(title="WeComCatch", version="1.0.0", docs_url=None, redoc_url=None)
    csrf_token = secrets.token_urlsafe(32)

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
            if not cookie_token or not secrets.compare_digest(cookie_token, csrf_token) or not header_token or not secrets.compare_digest(header_token, csrf_token):
                return JSONResponse({"detail": "CSRF token rejected"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'"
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
                for status in ("pending_mapping", "pending_review", "confirmed", "exported", "ignored")
            },
            "summaries": {
                "conversationCount": len(list_conversation_summaries(latest_only=True)),
                "reportCount": len(list_summary_reports(200)),
            },
            "tasks": TASKS.snapshot(),
            "safetyMode": "no_outbound_communication",
            "cloudModelEnabled": bool(load_settings().get("model", {}).get("cloudModelEnabled", False)),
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
            last_id = int(request.headers.get("last-event-id") or request.query_params.get("after") or 0)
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

    @app.post("/api/v1/triage/run")
    def run_triage(request: TriageRequest):
        stored = load_settings()
        profiles = _model_profiles(stored)
        assignments = stored.get("modelAssignments") or {}
        profile = next((
            item for item in profiles if item.get("id") == assignments.get("triageProfileId")
        ), None)
        if profile is None:
            raise HTTPException(409, "a semantic triage model profile must be selected")
        try:
            snapshot = _directory_provider().snapshot()
            save_directory_snapshot(snapshot)
            package_result = list_candidate_message_packages(
                request.afterWatermark, request.limit, include_low_value=True
            )
            requested = set(request.packageIds)
            packages = [
                item for item in package_result["packages"]
                if not requested or item["id"] in requested
            ]
            output = []
            for package in packages:
                remembered = remembered_student_ids(
                    package["sourceId"], package["conversation"]["id"],
                    package["conversation"].get("title") or "",
                    [item.get("sender") or "" for item in package.get("messages") or []],
                )
                candidates = exact_name_candidates(package, snapshot, remembered)
                result = run_semantic_triage(profile, package, candidates["students"])
                result["ambiguousNames"] = candidates["ambiguousNames"]
                output.append(save_triage_segment(package, result, snapshot))
            return {
                "processed": len(output), "segments": output,
                "nextWatermark": package_result["nextWatermark"],
                "directoryVersion": snapshot["version"],
            }
        except (RuntimeError, ValueError, sqlite3.Error) as error:
            raise HTTPException(409, str(error)) from error

    @app.post("/api/v1/triage/{segment_id}/align")
    def align_segment(segment_id: str, request: TriageAlignmentRequest):
        try:
            return align_triage_segment(
                segment_id, request.studentIds, request.snapshotVersion,
                request.rememberSource, request.identityKind, request.identityKey,
            )
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/v1/triage/{segment_id}/deliver")
    def deliver_segment(segment_id: str):
        stored = load_settings().get("studentTrack") or {}
        if not stored.get("enabled") or not ModelKeychain("student-track-integration").exists():
            raise HTTPException(409, "Student Track API integration is not configured")
        try:
            return StudentTrackApiDeliveryAdapter(
                stored.get("baseUrl") or "http://127.0.0.1:3000",
                ModelKeychain("student-track-integration").load(),
            ).deliver(segment_id)
        except (ValueError, RuntimeError) as error:
            raise HTTPException(409, str(error)) from error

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
        mapping = next((
            item for item in list_mappings({request.conversationId: conversation_title})
            if item["conversationId"] == request.conversationId and item["status"] == "valid"
        ), None)
        if mapping is None:
            raise HTTPException(400, "a valid manual contact mapping is required")
        selected_messages = _load_messages(request.conversationId, request.messageIds)
        model_settings = load_settings().get("model", {})
        try:
            extracted = run_openai_compatible_extraction(
                model_settings, selected_messages, request.acknowledgeExternalData
            )
            return create_candidate({
                "conversationId": request.conversationId,
                "conversationTitle": conversation_title,
                "studentId": mapping["studentId"],
                "studentBusinessId": mapping["studentBusinessId"],
                "studentName": mapping["studentName"],
                "sessionCode": request.sessionCode,
                "occurredAt": next((
                    item.get("sent_at") for item in reversed(selected_messages)
                    if item.get("sent_at")
                ), None),
                "summary": extracted["summary"],
                "confidence": extracted["confidence"],
                "evidence": extracted["evidence"],
                "sourceMessageIds": request.messageIds,
                "modelProvider": "openai-compatible",
                "modelName": model_settings.get("model") or "",
                "modelVersion": "configured",
                "extractionVersion": "1",
                "snapshotVersion": mapping["snapshotVersion"],
            })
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
            return update_candidate_status(
                request.candidateIds, status_by_action[request.action]
            )
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/v1/summaries/targets")
    def summary_targets(limit: int = 250):
        return list_summary_targets(limit)

    @app.get("/api/v1/summaries")
    def summaries(conversationId: str = "", latestOnly: bool = True):
        return list_conversation_summaries(conversationId, latestOnly)

    @app.post("/api/v1/summaries/plan")
    def summary_plan(request: SummaryPlanRequest):
        output = []
        try:
            for conversation_id in dict.fromkeys(request.conversationIds):
                plan = incremental_summary_plan(
                    conversation_id, request.force, request.startDate
                )
                output.append({
                    "conversationId": conversation_id,
                    "conversationTitle": plan["conversationTitle"],
                    "pendingMessageCount": plan["pendingMessageCount"],
                    "nextChunkMessageCount": len(plan["messages"]),
                    "remainingMessageCount": plan["remainingMessageCount"],
                    "estimatedModelCalls": plan["estimatedChunkCount"],
                    "invalidationReason": plan["invalidationReason"],
                    "previousSummaryId": plan["previousSummaryId"],
                })
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        return {
            "conversationCount": len(output), "items": output,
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
        if not ModelKeychain().exists():
            raise HTTPException(409, "model key is not configured")
        try:
            oversized = []
            for conversation_id in dict.fromkeys(request.conversationIds):
                plan = incremental_summary_plan(
                    conversation_id, request.force, request.startDate
                )
                if plan["estimatedChunkCount"] > 20:
                    oversized.append(conversation_id)
            if oversized:
                raise ValueError(
                    "summary range exceeds 20 model calls for a conversation; "
                    "choose a later start date"
                )
            return TASKS.start_summary_task(
                request.conversationIds, model_settings,
                request.acknowledgeExternalData, request.force, request.startDate,
            )
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @app.get("/api/v1/reports")
    def reports(limit: int = 50):
        return list_summary_reports(limit)

    @app.post("/api/v1/reports")
    def create_report(request: ReportRequest):
        try:
            return generate_period_report(request.periodType, request.anchorDate)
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
            "model": stored.get("model", {
                "cloudModelEnabled": False,
                "provider": "openai-compatible",
                "baseUrl": "",
                "model": "",
            }),
            "privacy": stored.get("privacy", {"retentionDays": 90, "noticeRead": False}),
            "paths": {
                "archiveDatabase": str(DATABASE_PATH),
                "studentTrackDatabase": str(STUDENT_TRACK_DATABASE_PATH),
            },
            "keychainConfigured": ModelKeychain().exists(),
            "modelProfiles": [
                {**profile, "keychainConfigured": ModelKeychain(profile["id"]).exists()}
                for profile in _model_profiles(stored)
            ],
            "modelAssignments": stored.get("modelAssignments", {
                "triageProfileId": None, "summaryProfileId": None,
            }),
            "conversationPolicy": _conversation_policy_response(),
            "studentTrack": {
                **stored.get("studentTrack", {"enabled": False, "baseUrl": "http://127.0.0.1:3000"}),
                "tokenConfigured": ModelKeychain("student-track-integration").exists(),
            },
        }

    @app.post("/api/v1/settings/model-profiles")
    def save_model_profile(request: ModelProfileRequest):
        stored = load_settings()
        profiles = stored.get("modelProfiles") or []
        if request.location not in {"local", "cloud"}:
            raise HTTPException(400, "model location must be local or cloud")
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
            "enabled": request.enabled, "mode": request.mode,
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

    @app.post("/api/v1/settings")
    def update_settings(request: SettingsRequest):
        model = {
            "cloudModelEnabled": request.cloudModelEnabled,
            "provider": request.provider,
            "baseUrl": request.baseUrl.strip(),
            "model": request.model.strip(),
        }
        if request.cloudModelEnabled and (not model["baseUrl"] or not model["model"]):
            raise HTTPException(400, "cloud model requires a base URL and model name")
        save_setting("model", model)
        save_setting("privacy", {
            "retentionDays": request.retentionDays,
            "noticeRead": request.noticeRead,
        })
        purged = purge_terminal_candidates(request.retentionDays)
        return {"model": model, "privacy": {"retentionDays": request.retentionDays, "noticeRead": request.noticeRead}, "purged": purged}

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
        return {"deleted": delete_review_data(), "archivePreserved": True, "studentTrackPreserved": True}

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
    return [{
        "id": "default", "name": "原摘要模型",
        "baseUrl": legacy.get("baseUrl"), "model": legacy.get("model"),
        "location": "cloud", "enabled": bool(legacy.get("cloudModelEnabled")),
        "timeoutSeconds": 60,
    }]
