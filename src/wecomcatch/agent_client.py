"""Local WCG evidence and explicitly confirmed review workflow client."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from http.cookiejar import CookieJar
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import (
    HTTPCookieProcessor,
    HTTPRedirectHandler,
    ProxyHandler,
    Request,
    build_opener,
)

from . import __version__
from .agent_compact import fetch_messages_command, format_compact
from .agent_redact import redact_payload, redaction_enabled_by_env
from .agent_redact_vault import resolve_conversation_alias, unmask_text

SERVICE = "wecomcatch-gui"
API_VERSION = "v1"
IDENTITY_PATH = "/api/v1/runtime/identity"
_ALLOWED = re.compile(
    r"^/api/v1/(?:runtime/identity|privacy/redaction|sync/recommendation|evidence/status|evidence/files(?:/[^/]+)?|"
    r"evidence/conversations(?:/[^/]+/(?:messages|packet|files))?|"
    r"student-photo-handoffs(?:/[^/]+/content)?|"
    r"security/csrf|review-workflow/candidates(?:/[^/]+)?)$"
)

_POST_ALLOWED = re.compile(
    r"^/api/v1/(?:review-workflow/candidates/[^/]+/(?:confirm|publish|recover)|"
    r"doctor/run|attachments/(?:prepare|current)|workflows/(?:run|status|stop)|dingtalk|library/(?:search|action)|reminders|evidence/files/[^/]+/stage|tasks/sync-start|tasks/[^/]+/stop|"
    r"draft-packages/(?:preview|live-match)|conversations/[^/]+/draft|"
    r"privacy/redaction/present-report|student-photo-handoffs)$"
)
_WRITE_COMMANDS = {"confirm", "publish", "recover"}
_ACTION_COMMANDS = {
    "sync-start",
    "sync-stop",
    "draft-fill",
    "draft-package",
    "present-report",
    "photo-handoff",
}

_DRAFT_ITEM_ERRORS = {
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


class AgentError(Exception):
    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code, self.message, self.retryable = code, message, retryable

    def as_dict(self):
        return {"code": self.code, "message": self.message, "retryable": self.retryable}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class AgentClient:
    def __init__(self, port: int = 3210):
        if not isinstance(port, int) or not 1 <= port <= 65535:
            raise AgentError("agent_invalid_arguments", "Port must be between 1 and 65535.")
        self.base_url = f"http://127.0.0.1:{port}"
        self.cookies = CookieJar()
        self.opener = build_opener(
            ProxyHandler({}), _NoRedirect(), HTTPCookieProcessor(self.cookies)
        )
        self.redaction_enforced = False

    def _get(self, path: str, params: dict | None = None):
        if not _ALLOWED.fullmatch(path):
            raise AgentError("agent_route_not_allowed", "Route is not allowed for GET.")
        url = self.base_url + path
        if params:
            url += "?" + urlencode(params)
        return self._send(Request(url, method="GET"))

    def _send(self, request: Request, timeout: int = 10):
        try:
            with self.opener.open(request, timeout=timeout) as response:
                headers = getattr(response, "headers", None)
                if headers is not None and hasattr(headers, "get"):
                    flag = headers.get("X-WCG-Agent-Redaction")
                    if flag is not None:
                        self.redaction_enforced = str(flag).strip() == "1"
                return json.load(response)
        except HTTPError as error:
            if 300 <= error.code < 400:
                error.close()
                raise AgentError(
                    "agent_redirect_refused", "Backend redirects are not allowed."
                ) from error
            try:
                detail = json.load(error).get("detail", {})
            except (ValueError, AttributeError):
                detail = {}
            finally:
                error.close()
            code = detail.get("code", "") if isinstance(detail, dict) else ""
            if not isinstance(code, str):
                code = ""
            # Never echo untrusted HTTP content, URLs, request strings, or stack traces.
            messages = {
                "workflow_invalid": "Invalid workflow scope. Fetch requires a single WeCom target.",
                "workflow_changed": "Review the selected conversation or archive first.",
                "workflow_undated": "The current backend does not support date filtering for this source.",
                "fetch_busy": "Desktop or attachment task is busy.",
                "fetch_disabled": "Enable attachment fetching in the WCG menu first.",
                "tray_invalid": "Select 1–20 indexed documents, images, media or ZIP files up to 256 MiB.",
                "reminder_disabled": "Enable Agent reminders in WCG and use its bundled backend.",
                "reminder_invalid": "Check key, title, revision and ISO timestamp with timezone.",
                "reminder_busy": "A reminder operation is in progress.",
                "reminder_conflict": "Check permission and list again before retrying.",
                "reminder_unknown": "Unknown outcome. List before retrying.",
                "library_busy": "Index is running.",
                "library_changed": "File changed or unavailable. Refresh the index.",
                "library_missing": "File not indexed.",
                "library_feature_missing": "Visual features unavailable.",
                "evidence_invalid_date": "Dates must use valid YYYY-MM-DD values.",
                "evidence_invalid_date_range": "Start date must not follow end date.",
                "evidence_conversation_not_found": "Conversation was not found or is filtered.",
                "evidence_file_not_found": "Local WeCom file was not found.",
                "evidence_archive_unavailable": "Local archive is unavailable.",
                "csrf_rejected": "Backend rejected local request authentication.",
                "preview_read_only": "Preview mode permits only read-only operations.",
                "full_scan_required": "A full sidebar scan baseline is required before quick mode.",
                "draft_operation_disabled": "Enable draft-fill-v1 authorization in WCG settings first.",
                "draft_mode_disabled": "Enable draft-fill-v1 authorization in WCG settings first.",
                "draft_authorization_required": "Enable draft-fill-v1 authorization in WCG settings first.",
                "input_not_empty": "Target WeCom input box already has a draft; refused to overwrite.",
                "existing_draft_present": "Target WeCom input box already has a draft; refused to overwrite.",
                "conversation_ambiguous": "Multiple WeCom chats share this title; select manually in WeCom.",
                "duplicate_conversation_title": "Multiple WeCom chats share this title; select manually in WeCom.",
                "conversation_not_found": "Target conversation was not found in WeCom.",
                "conversation_identity_missing": "Target conversation identity is unavailable; review its mapping.",
                "conversation_identity_ambiguous": "Target conversation identity is ambiguous; review its mapping.",
                "conversation_not_available": "Target conversation is not currently available in WeCom.",
                "conversation_changed": "Target conversation changed after preview; preview again.",
                "current_conversation_not_target": "Current WeCom conversation does not match the reviewed target.",
                "conversation_mismatch": "Focused WeCom conversation does not match the reviewed target.",
                "target_not_found": "Target conversation was not found in WeCom.",
                "target_mismatch": "Focused WeCom chat did not match target; retry or select manually.",
                "composer_not_found": "WeCom message input box was not found or window is minimized.",
                "wecom_busy": "Another WCG operation currently controls WeCom.",
                "wecom_control_busy": "Another WCG operation currently controls WeCom.",
                "wecom_not_found": "WeCom desktop window is not running or not visible.",
                "accessibility_unavailable": "macOS Accessibility permission is required for WCG.",
                "wecom_window_resize_failed": "Failed to normalize WeCom window size; bring WeCom to front.",
                "draft_helper_timeout": "Timed out interacting with WeCom draft input; retry.",
                "draft_helper_missing": "Bundled WeCom draft helper is missing; run doctor.",
                "draft_helper_build_failed": "Failed to build WeCom draft helper; run doctor.",
                "draft_empty": "Draft text cannot be empty.",
                "draft_invalid": "Draft text contains unsupported control characters.",
                "draft_too_long": "Draft text exceeds maximum allowed length.",
                "draft_package_incompatible": "Student Track draft package version is not supported.",
                "draft_package_invalid": "Student Track draft package is invalid.",
                "draft_package_hash_mismatch": "Student Track draft package integrity check failed.",
                "student_mapping_missing": "Student has no confirmed WeCom conversation mapping.",
                "student_mapping_ambiguous": "Student has multiple confirmed WeCom conversation mappings.",
                "student_mapping_changed": "Student conversation mapping changed; preview again.",
                "student_mapping_conflict": "Student conversation mapping conflicts with another reviewed item.",
            }
            for issue in (
                "permission",
                "notRunning",
                "ambiguousWindow",
                "unsupportedLayout",
                "missingProfile",
                "selectionChanged",
                "missingTarget",
                "notScrollable",
                "ambiguousComposer",
                "existingDraft",
                "draftRejected",
                "draftUncertain",
                "unreadTarget",
                "helperMissing",
                "helperFailed",
                "timeout",
                "controlBusy",
                "disabled",
                "stopped",
                "profileChanged",
                "noSelection",
                "noMessages",
            ):
                messages["ding_" + issue] = (
                    "Check DingTalk and WCG notch permissions. Do not automatically retry a draft."
                )
            workflow_codes = {
                "segment_not_found",
                "source_mismatch",
                "conversation_filtered",
                "segment_paused",
                "invalid_state",
                "evidence_changed",
                "confirmation_required",
                "approval_required",
                "package_conflict",
                "preview_read_only",
                "pipeline_busy",
            }
            if code in workflow_codes or (
                code.startswith("review_workflow_")
                and code.removeprefix("review_workflow_") in workflow_codes
            ):
                messages[code] = (
                    "Local review workflow rejected the operation; review its current state."
                )
            retryable = (
                error.code >= 500
                or detail.get("retryable") is True
                or code
                in {
                    "wecom_busy",
                    "wecom_control_busy",
                    "draft_helper_timeout",
                    "wecom_window_resize_failed",
                    "target_mismatch",
                }
            )
            if code in messages:
                raise AgentError(code, messages[code], retryable) from error
            raise AgentError(
                "agent_backend_error", "Backend request failed.", error.code >= 500
            ) from error
        except (URLError, TimeoutError, OSError) as error:
            raise AgentError(
                "agent_backend_unavailable", "WCG backend is unavailable.", True
            ) from error
        except (ValueError, UnicodeError) as error:
            raise AgentError(
                "agent_invalid_response", "Backend returned an invalid response."
            ) from error

    def _post(self, path: str, body: dict, timeout: int = 10):
        if not _POST_ALLOWED.fullmatch(path):
            raise AgentError("agent_route_not_allowed", "Route is not allowed for POST.")
        csrf = self._get("/api/v1/security/csrf")
        token = csrf.get("token") if isinstance(csrf, dict) else None
        cookie = next(
            (
                item
                for item in self.cookies
                if item.name == "wcc_csrf" and item.domain == "127.0.0.1" and item.path == "/"
            ),
            None,
        )
        if not isinstance(token, str) or not token or cookie is None or cookie.value != token:
            raise AgentError(
                "agent_csrf_unavailable", "Backend local authentication is unavailable."
            )
        return self._send(
            Request(
                self.base_url + path,
                data=json.dumps(body).encode("utf-8"),
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "Origin": self.base_url,
                    "X-CSRF-Token": token,
                },
            ),
            timeout=timeout,
        )

    def workflow(self, command: str, candidate_id: str = "", body: dict | None = None):
        if command not in {"review-list", "review", *_WRITE_COMMANDS}:
            raise AgentError("agent_invalid_arguments", "Unknown review workflow command.")
        path = "/api/v1/review-workflow/candidates"
        if command != "review-list":
            if not candidate_id or candidate_id in {".", ".."}:
                raise AgentError("agent_invalid_arguments", "A candidate ID is required.")
            path += "/" + quote(candidate_id, safe="")
        self.verify_identity()
        if command in _WRITE_COMMANDS:
            if body is None or body == {"dryRun": True}:
                candidate = self._get(path)
                if not isinstance(candidate, dict) or any(
                    not isinstance(candidate.get(key), str) or not candidate[key]
                    for key in ("sourceId", "fingerprint")
                ):
                    raise AgentError(
                        "agent_invalid_response", "Backend returned an invalid candidate."
                    )
                body = {
                    "sourceId": candidate["sourceId"],
                    "expectedFingerprint": candidate["fingerprint"],
                    "dryRun": True,
                }
            return self._post(path + "/" + command, body)
        return self._get(path)

    def verify_identity(self):
        identity = self._get(IDENTITY_PATH)
        if not isinstance(identity, dict) or any(
            identity.get(key) != expected
            for key, expected in (
                ("service", SERVICE),
                ("apiVersion", API_VERSION),
                ("appVersion", __version__),
            )
        ):
            raise AgentError(
                "agent_wrong_runtime", "Backend runtime identity does not match this WCG client."
            )
        return identity

    def present_report(self, title: str, markdown: str) -> dict:
        self.verify_identity()
        return self._post(
            "/api/v1/privacy/redaction/present-report",
            {"title": title, "markdown": markdown},
        )

    def ding(self, operation, **params):
        self.verify_identity()
        return self._post("/api/v1/dingtalk", dict(action=operation, **params), timeout=40)

    def action(
        self,
        command: str,
        target: str = "",
        *,
        apply: bool = False,
        mode: str = "quick",
        body: dict | None = None,
    ):
        self.verify_identity()
        if command == "sync-start":
            if mode not in {"quick", "full"}:
                raise AgentError("agent_invalid_arguments", "Sync mode must be quick or full.")
            if not apply:
                rec = self._get("/api/v1/sync/recommendation")
                return {
                    "action": "sync-start",
                    "dryRun": True,
                    "scanMode": mode,
                    "recommendation": rec,
                    "noOutboundCommunication": True,
                }
            return self._post("/api/v1/tasks/sync-start", {"scanMode": mode})
        if command == "sync-stop":
            if not target or target in {".", ".."}:
                raise AgentError("agent_invalid_arguments", "A task ID is required.")
            if not apply:
                return {"action": "sync-stop", "dryRun": True, "taskId": target}
            return self._post(f"/api/v1/tasks/{quote(target, safe='')}/stop", {})
        if command == "draft-fill":
            if not target or target in {".", ".."}:
                raise AgentError("agent_invalid_arguments", "A conversation ID is required.")
            if not apply:
                self._get(
                    f"/api/v1/evidence/conversations/{quote(target, safe='')}/messages",
                    {"limit": 1, "offset": 0},
                )
                return {
                    "action": "draft-fill",
                    "dryRun": True,
                    "conversationId": target,
                    "noSend": True,
                    "requiresDraftFillAuth": True,
                }
            assert body is not None
            return self._post(
                f"/api/v1/conversations/{quote(target, safe='')}/draft",
                {"text": body["text"]},
                timeout=45,
            )
        if command == "photo-handoff":
            if not target or target in {".", ".."} or not isinstance(body, dict):
                raise AgentError(
                    "agent_invalid_arguments", "A file ID and student ID are required."
                )
            student_id = body.get("studentId")
            if not isinstance(student_id, str) or not student_id.strip():
                raise AgentError("agent_invalid_arguments", "A student ID is required.")
            file_detail = self._get(f"/api/v1/evidence/files/{quote(target, safe='')}")
            record = file_detail.get("file") if isinstance(file_detail, dict) else None
            if not isinstance(record, dict) or record.get("category") != "image":
                raise AgentError("agent_invalid_arguments", "Selected local file must be an image.")
            if not apply:
                return {
                    "action": "photo-handoff",
                    "dryRun": True,
                    "fileId": target,
                    "studentId": student_id,
                    "title": record.get("title"),
                    "requiresTeacherConfirmation": True,
                    "messageSent": False,
                }
            return self._post(
                "/api/v1/student-photo-handoffs",
                {
                    "fileId": target,
                    "studentId": student_id,
                    "teacherConfirmedSelection": True,
                },
            )
        raise AgentError("agent_invalid_arguments", "Unknown action command.")

    def draft_package(
        self,
        package: dict,
        *,
        apply: bool = False,
        item_ids: list[str] | None = None,
    ):
        self.verify_identity()
        preview = self._post("/api/v1/draft-packages/preview", package)
        if not isinstance(preview, dict) or preview.get("packageId") != package.get("packageId"):
            raise AgentError("agent_invalid_response", "Backend returned an invalid draft preview.")
        preview_items = preview.get("items")
        package_items = package.get("items")
        if not isinstance(preview_items, list) or not isinstance(package_items, list):
            raise AgentError("agent_invalid_response", "Backend returned an invalid draft preview.")
        package_by_id = {
            item.get("itemId"): item
            for item in package_items
            if isinstance(item, dict) and isinstance(item.get("itemId"), str)
        }
        selected = set(package_by_id if item_ids is None else item_ids)
        if not selected or selected - set(package_by_id):
            raise AgentError("agent_invalid_arguments", "Selected draft item IDs are invalid.")
        if not apply:
            return {
                "action": "draft-package",
                "dryRun": True,
                "packageId": preview["packageId"],
                "preview": preview,
                "selectedItemIds": sorted(selected),
                "noSend": True,
                "requiresDraftFillAuth": True,
            }

        preview_by_id = {
            item.get("itemId"): item
            for item in preview_items
            if isinstance(item, dict) and isinstance(item.get("itemId"), str)
        }
        ready = [
            item
            for item_id, item in preview_by_id.items()
            if item_id in selected
            and item.get("status") == "ready"
            and isinstance(item.get("conversationId"), str)
        ]
        conversation_ids = [item["conversationId"] for item in ready]
        live_by_id = {}
        if conversation_ids:
            live = self._post(
                "/api/v1/draft-packages/live-match",
                {"conversationIds": conversation_ids, "scope": "auto"},
                timeout=45,
            )
            matches = live.get("matches") if isinstance(live, dict) else None
            if not isinstance(matches, list):
                raise AgentError("agent_invalid_response", "Backend returned invalid live matches.")
            live_by_id = {
                item.get("conversationId"): item
                for item in matches
                if isinstance(item, dict) and isinstance(item.get("conversationId"), str)
            }

        ready_total = sum(
            1
            for item_id in sorted(selected)
            if (preview_by_id.get(item_id) or {}).get("status") == "ready"
            and isinstance(
                live_by_id.get((preview_by_id.get(item_id) or {}).get("conversationId")), dict
            )
            and live_by_id[(preview_by_id.get(item_id) or {}).get("conversationId")].get("status")
            == "ready"
        )
        draft_batch_id = f"draft-pkg-{str(package.get('packageId') or 'batch')[:24]}"
        draft_batch_index = 0
        results = []
        for item_id in sorted(selected):
            preview_item = preview_by_id.get(item_id)
            source_item = package_by_id[item_id]
            if not preview_item:
                raise AgentError("agent_invalid_response", "Draft preview omitted a selected item.")
            if preview_item.get("status") != "ready":
                results.append(
                    {
                        "itemId": item_id,
                        "status": "needs_attention",
                        "code": str(preview_item.get("status") or "mapping_unavailable"),
                        "conversationId": None,
                        "messageSent": False,
                    }
                )
                continue
            conversation_id = preview_item.get("conversationId")
            live_item = live_by_id.get(conversation_id)
            if not isinstance(live_item, dict) or live_item.get("status") != "ready":
                results.append(
                    {
                        "itemId": item_id,
                        "status": "needs_attention",
                        "code": str(
                            (live_item or {}).get("status") or "conversation_not_available"
                        ),
                        "conversationId": conversation_id,
                        "messageSent": False,
                    }
                )
                continue
            draft_batch_index += 1
            try:
                filled = self._post(
                    f"/api/v1/conversations/{quote(conversation_id, safe='')}/draft",
                    {
                        "studentId": preview_item.get("studentId"),
                        "text": source_item.get("text"),
                        "liveRowIndex": live_item.get("rowIndex"),
                        "liveExpectedSubtitle": live_item.get("subtitle") or "",
                        "batchId": draft_batch_id,
                        "batchIndex": draft_batch_index,
                        "batchTotal": max(ready_total, draft_batch_index),
                    },
                    timeout=45,
                )
                if not isinstance(filled, dict) or filled.get("messageSent") is not False:
                    raise AgentError(
                        "agent_invalid_response", "Draft result did not preserve no-send."
                    )
                results.append(
                    {
                        "itemId": item_id,
                        "status": "filled",
                        "conversationId": conversation_id,
                        "messageSent": False,
                    }
                )
            except AgentError as error:
                if error.code not in _DRAFT_ITEM_ERRORS:
                    raise
                results.append(
                    {
                        "itemId": item_id,
                        "status": "needs_attention",
                        "code": error.code,
                        "retryable": error.retryable,
                        "conversationId": conversation_id,
                        "messageSent": False,
                    }
                )
        return {
            "action": "draft-package",
            "dryRun": False,
            "packageId": preview["packageId"],
            "results": results,
            "counts": {
                "filled": sum(item["status"] == "filled" for item in results),
                "needsAttention": sum(item["status"] == "needs_attention" for item in results),
            },
            "messageSent": False,
            "noSend": True,
        }

    def request(self, command: str, conversation_id: str = "", **params):
        if command == "status":
            path = "/api/v1/evidence/status"
        elif command == "sync-status":
            path = "/api/v1/sync/recommendation"
        elif command == "doctor":
            self.verify_identity()
            return self._post("/api/v1/doctor/run", {}, timeout=45)
        elif command == "file-stage" and conversation_id:
            if conversation_id in {".", ".."}:
                raise AgentError("agent_invalid_arguments", "A file ID is required.")
            self.verify_identity()
            return self._post(f"/api/v1/evidence/files/{quote(conversation_id, safe='')}/stage", {})
        elif command == "photo-handoffs":
            path = "/api/v1/student-photo-handoffs"
        elif command == "search":
            path = "/api/v1/evidence/conversations"
        elif command == "files":
            path = "/api/v1/evidence/files"
        elif command == "file" and conversation_id:
            if conversation_id in {".", ".."}:
                raise AgentError("agent_invalid_arguments", "A file ID is required.")
            path = f"/api/v1/evidence/files/{quote(conversation_id, safe='')}"
        elif command == "conversation-files" and conversation_id:
            if conversation_id in {".", ".."}:
                raise AgentError("agent_invalid_arguments", "A conversation ID is required.")
            path = f"/api/v1/evidence/conversations/{quote(conversation_id, safe='')}/files"
        elif command in {"messages", "packet"} and conversation_id:
            if conversation_id in {".", ".."}:
                raise AgentError("agent_invalid_arguments", "A conversation ID is required.")
            path = f"/api/v1/evidence/conversations/{quote(conversation_id, safe='')}/{command}"
        else:
            raise AgentError("agent_invalid_arguments", "Unknown command or missing target ID.")
        self.verify_identity()
        return self._get(path, params)


def capabilities() -> dict:
    return {
        "service": SERVICE,
        "apiVersion": API_VERSION,
        "appVersion": __version__,
        "commands": [
            "collect",
            "research",
            "follow-up",
            "attachments",
            "tray",
            "ding",
            "mcp",
            "library",
            "reminders",
            "capabilities",
            "status",
            "sync-status",
            "doctor",
            "search",
            "messages",
            "packet",
            "files",
            "file",
            "file-stage",
            "photo-handoffs",
            "photo-handoff",
            "conversation-files",
            "sync-start",
            "sync-stop",
            "draft-fill",
            "draft-package",
            "present-report",
            "review-list",
            "review",
            "confirm",
            "publish",
            "recover",
        ],
        "defaultReadOnly": True,
        "dryRunCommands": [
            "collect",
            "attachments",
            "tray",
            "ding",
            "library",
            "reminders",
            "confirm",
            "publish",
            "recover",
            "sync-start",
            "sync-stop",
            "draft-fill",
            "draft-package",
            "photo-handoff",
        ],
        "explicitApplyCommands": [
            "collect",
            "attachments",
            "tray",
            "ding",
            "library",
            "reminders",
            "confirm",
            "publish",
            "recover",
            "sync-start",
            "sync-stop",
            "draft-fill",
            "draft-package",
        ],
        "reversibility": {
            "ding": "Separate DingTalk archive, skips unread rows; draft requires current verified empty composer, no send.",
            "confirm": "local approval; evidence changes invalidate approval",
            "publish": "immutable local package; no remote delivery",
            "recover": "reconcile existing package and receipt; no resend",
            "sync-start": "reads WeCom sidebar/messages; no outbound communication",
            "sync-stop": "requests graceful stop at next safe checkpoint",
            "draft-fill": "fills empty WeCom input box only; never sends or overwrites",
            "draft-package": "validates approved ST drafts and fills only uniquely mapped empty composers; never sends",
            "photo-handoff": "stages one teacher-confirmed cached image for Student Track pull; never changes WeCom",
        },
        "readOnly": False,
        "readOnlyCommands": [
            "research",
            "follow-up",
            "capabilities",
            "status",
            "sync-status",
            "doctor",
            "search",
            "messages",
            "packet",
            "files",
            "file",
            "file-stage",
            "photo-handoffs",
            "conversation-files",
            "review-list",
            "review",
        ],
        "defaultPort": 3210,
        "host": "127.0.0.1",
        "packet": {"maxHits": 200, "maxContext": 1000, "contextRadius": 2},
    }


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise AgentError(
            "agent_invalid_arguments", "Invalid command arguments. Use --help for usage."
        )


def _parser():
    parser = _Parser(
        prog="wcg-agent",
        description="Local WCG evidence and review workflow; writes default to dry run. Does not start WCG.",
        epilog="Apply reads JSON stdin with sourceId, expectedFingerprint and exact confirmation token; no request body arguments.",
    )
    parser.add_argument(
        "--port", type=int, default=3210, help="Loopback backend port (default: 3210)"
    )
    parser.add_argument(
        "--compact", action="store_true", help="Compact SHA256-free text output for read commands"
    )
    parser.add_argument(
        "--redact",
        action="store_true",
        help="Mask personal names/IDs on output and restore on draft-fill",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("research", "follow-up", "collect"):
        flow = commands.add_parser(name, help="Scoped deterministic evidence workflow")
        flow.add_argument("--source", choices=["wecom", "dingtalk"], default="wecom")
        flow.add_argument("--target", action="append", default=[])
        flow.add_argument("--query", default="")
        flow.add_argument("--days", type=int, default=0)
        flow.add_argument("--start-date", default="")
        flow.add_argument("--end-date", default="")
        flow.add_argument("--offset", type=int, default=0)
        flow.add_argument("--tail", type=int, default=12)
        if name == "collect":
            flow.add_argument("--fetch", action="store_true")
            flow.add_argument("--live", action="store_true")
            flow.add_argument("--apply", action="store_true")
            actions = flow.add_mutually_exclusive_group()
            actions.add_argument("--status", action="store_true")
            actions.add_argument("--stop", action="store_true")
    tray = commands.add_parser(
        "tray",
        aliases=["attachments"],
        help="Prepare indexed files, copy to the clipboard or reveal in Finder",
    )
    tray.add_argument("ids", nargs="*")
    tray.add_argument(
        "--paths-stdin",
        action="store_true",
        help="Read a JSON array of explicit local file paths instead of library IDs",
    )
    tray.add_argument(
        "--output", choices=["prepare", "copy", "copy-image", "reveal"], default="prepare"
    )
    tray.add_argument("--apply", action="store_true")
    commands.add_parser("mcp", help="Serve local read-only MCP tools over stdio")
    ding = commands.add_parser(
        "ding", help="DingTalk archive and explicitly authorized current-chat drafts"
    )
    ding.add_argument(
        "operation",
        choices=[
            "status",
            "probe",
            "catalog",
            "sync",
            "stop",
            "search",
            "messages",
            "packet",
            "files",
            "draft",
        ],
    )
    ding.add_argument("--mode", choices=["current", "quick", "full", "resume"], default="current")
    ding.add_argument("--target", default="")
    ding.add_argument("--query", default="")
    ding.add_argument(
        "--pages",
        type=int,
        help="Page limit per chat (1–500). Defaults: current 1, quick 10, full/resume 500.",
    )
    ding.add_argument("--limit", type=int, default=50)
    ding.add_argument("--offset", type=int, default=0)
    ding.add_argument("--apply", action="store_true")
    library = commands.add_parser("library", help="Local content index; changes require --apply")
    library.add_argument("operation", choices=["search", "start", "stop", "archive"])
    library.add_argument(
        "--view", choices=["all", "images", "duplicates", "archive", "versions"], default="all"
    )
    library.add_argument("--query", default="")
    library.add_argument("--offset", type=int, default=0)
    library.add_argument("--id", default="", help="Reference for similar images or archive target")
    library.add_argument("--apply", action="store_true")
    reminders = commands.add_parser(
        "reminders", help="WCG reminders. Provide JSON on stdin for changes."
    )
    reminders.add_argument(
        "operation", choices=["list", "create", "complete", "reopen", "reschedule"]
    )
    reminders.add_argument("--apply", action="store_true")
    commands.add_parser("capabilities", help="Offline capability description")
    for read_name, read_help in (
        ("status", "Actual unfiltered archive counts and freshness"),
        ("sync-status", "Read-only sync recommendation and baseline freshness"),
        ("doctor", "Run runtime, Accessibility, WeCom, and exchange diagnostics"),
    ):
        sub = commands.add_parser(read_name, help=read_help)
        sub.add_argument("--compact", action="store_true", dest="sub_compact")
        sub.add_argument("--redact", action="store_true", dest="sub_redact")
    for name in ("search", "messages", "packet", "conversation-files"):
        command = commands.add_parser(name)
        if name == "messages":
            command.add_argument("conversation_id", nargs="+")
            command.add_argument("--tail", type=int, default=0)
        elif name != "search":
            command.add_argument("conversation_id")
        command.add_argument("--query", default="")
        command.add_argument("--start-date", default="")
        command.add_argument("--end-date", default="")
        command.add_argument("--compact", action="store_true", dest="sub_compact")
        command.add_argument("--redact", action="store_true", dest="sub_redact")
        if name in {"search", "messages"}:
            command.add_argument("--limit", type=int, default=250 if name == "search" else 300)
            command.add_argument("--offset", type=int, default=0)
    files_cmd = commands.add_parser(
        "files", help="List and search local WeCom files with chat correlation"
    )
    files_cmd.add_argument("--query", default="")
    files_cmd.add_argument("--extension", default="")
    files_cmd.add_argument("--category", default="")
    files_cmd.add_argument("--conversation-id", default="")
    files_cmd.add_argument("--start-date", default="")
    files_cmd.add_argument("--end-date", default="")
    files_cmd.add_argument("--limit", type=int, default=100)
    files_cmd.add_argument("--offset", type=int, default=0)
    files_cmd.add_argument("--compact", action="store_true", dest="sub_compact")
    files_cmd.add_argument("--redact", action="store_true", dest="sub_redact")
    file_cmd = commands.add_parser(
        "file", help="Inspect one local WeCom file and its matched chat positions with context"
    )
    file_cmd.add_argument("file_id")
    file_cmd.add_argument("--compact", action="store_true", dest="sub_compact")
    file_cmd.add_argument("--redact", action="store_true", dest="sub_redact")
    stage_cmd = commands.add_parser(
        "file-stage", help="APFS zero-space clone a cached WeCom file into readable exports dir"
    )
    stage_cmd.add_argument("file_id")
    stage_cmd.add_argument("--compact", action="store_true", dest="sub_compact")
    photo_handoffs_cmd = commands.add_parser(
        "photo-handoffs", help="List teacher-confirmed student photo candidates for Student Track"
    )
    photo_handoffs_cmd.add_argument("--compact", action="store_true", dest="sub_compact")
    photo_handoff_cmd = commands.add_parser(
        "photo-handoff", help="Prepare one cached WeCom image for a confirmed Student Track student"
    )
    photo_handoff_cmd.add_argument("file_id")
    photo_handoff_cmd.add_argument("student_id")
    photo_handoff_mode = photo_handoff_cmd.add_mutually_exclusive_group()
    photo_handoff_mode.add_argument("--dry-run", action="store_true")
    photo_handoff_mode.add_argument("--apply", action="store_true")
    sync_start_cmd = commands.add_parser(
        "sync-start", help="Plan or start a guarded WeCom sidebar sync (dry run by default)"
    )
    sync_start_cmd.add_argument("--mode", choices=("quick", "full"), default="quick")
    sync_start_mode = sync_start_cmd.add_mutually_exclusive_group()
    sync_start_mode.add_argument("--dry-run", action="store_true")
    sync_start_mode.add_argument("--apply", action="store_true")

    sync_stop_cmd = commands.add_parser(
        "sync-stop", help="Plan or request graceful stop for an active sync task"
    )
    sync_stop_cmd.add_argument("task_id")
    sync_stop_mode = sync_stop_cmd.add_mutually_exclusive_group()
    sync_stop_mode.add_argument("--dry-run", action="store_true")
    sync_stop_mode.add_argument("--apply", action="store_true")

    draft_cmd = commands.add_parser(
        "draft-fill",
        help="Plan or fill a guarded no-send draft via JSON stdin (dry run by default)",
    )
    draft_cmd.add_argument("conversation_id")
    draft_cmd.add_argument("--redact", action="store_true", dest="sub_redact")
    draft_mode = draft_cmd.add_mutually_exclusive_group()
    draft_mode.add_argument("--dry-run", action="store_true")
    draft_mode.add_argument("--apply", action="store_true")
    package_cmd = commands.add_parser(
        "draft-package",
        help="Preview or fill an approved ST no-send draft package via JSON stdin",
    )
    package_mode = package_cmd.add_mutually_exclusive_group()
    package_mode.add_argument("--dry-run", action="store_true")
    package_mode.add_argument("--apply", action="store_true")
    present_cmd = commands.add_parser(
        "present-report",
        help="Render a pseudonymized Markdown report locally in WCG without echoing real names",
    )
    present_cmd.add_argument("--title", default="本地真名报告")
    commands.add_parser("review-list", help="List local review candidates")
    review = commands.add_parser("review", help="Read candidate evidence, approval and receipt")
    review.add_argument("candidate_id")
    for name in ("confirm", "publish", "recover"):
        command = commands.add_parser(
            name,
            help="Plan local " + name + " (dry run by default)",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog=(
                f"Example stdin for {name} synthetic-candidate --apply:\n"
                '{"sourceId":"synthetic-source","expectedFingerprint":"synthetic-fingerprint",'
                f'"confirmation":"{name.upper()}_EVIDENCE:synthetic-candidate"' + "}\n"
                "Replace fake values with the reviewed candidate values."
            ),
        )
        command.add_argument("candidate_id")
        mode = command.add_mutually_exclusive_group()
        mode.add_argument(
            "--dry-run", action="store_true", help="Plan without changing local state (default)"
        )
        mode.add_argument(
            "--apply", action="store_true", help="Apply using explicit confirmation JSON from stdin"
        )
    return parser


def _apply_body(command: str, candidate_id: str) -> dict:
    if sys.stdin.isatty():
        raise AgentError(
            "agent_confirmation_required", "--apply requires confirmation JSON on stdin."
        )
    try:
        body = json.load(sys.stdin)
    except (ValueError, OSError, EOFError):
        raise AgentError(
            "agent_confirmation_required", "--apply requires confirmation JSON on stdin."
        ) from None
    keys = {"sourceId", "expectedFingerprint", "confirmation"}
    if (
        not isinstance(body, dict)
        or set(body) != keys
        or any(not isinstance(body[key], str) or not body[key] for key in keys)
    ):
        raise AgentError(
            "agent_confirmation_required",
            "Provide sourceId, expectedFingerprint and confirmation strings.",
        )
    if body["confirmation"] != f"{command.upper()}_EVIDENCE:{candidate_id}":
        raise AgentError(
            "agent_confirmation_required", "Exact action and candidate confirmation is required."
        )
    return {**body, "dryRun": False}


def _action_apply_body(command: str, target: str) -> dict:
    if sys.stdin.isatty():
        raise AgentError(
            "agent_confirmation_required", "--apply requires confirmation JSON on stdin."
        )
    try:
        body = json.load(sys.stdin)
    except (ValueError, OSError, EOFError):
        raise AgentError(
            "agent_confirmation_required", "--apply requires confirmation JSON on stdin."
        ) from None
    if not isinstance(body, dict):
        raise AgentError("agent_confirmation_required", "Invalid confirmation JSON object.")
    if command == "draft-fill":
        expected = f"FILL_DRAFT:{target}"
        if (
            set(body) != {"text", "confirmation"}
            or not isinstance(body["text"], str)
            or not body["text"].strip()
            or body["confirmation"] != expected
        ):
            raise AgentError(
                "agent_confirmation_required",
                "Provide non-empty text and exact FILL_DRAFT:<conversation_id> confirmation on stdin.",
            )
        return {"text": body["text"]}
    prefix = "START_SYNC" if command == "sync-start" else "STOP_SYNC"
    expected = f"{prefix}:{target}"
    if set(body) != {"confirmation"} or body.get("confirmation") != expected:
        raise AgentError(
            "agent_confirmation_required",
            f"Provide exact {prefix}:<target> confirmation on stdin.",
        )
    return {}


def _draft_package_stdin(apply: bool) -> tuple[dict, list[str] | None]:
    if sys.stdin.isatty():
        raise AgentError("agent_confirmation_required", "Draft package JSON is required on stdin.")
    try:
        body = json.load(sys.stdin)
    except (ValueError, OSError, EOFError):
        raise AgentError(
            "agent_confirmation_required", "Draft package JSON is required on stdin."
        ) from None
    if not apply:
        if (
            not isinstance(body, dict)
            or body.get("contractVersion") != "student-track.wecom-draft-package.v1"
        ):
            raise AgentError("agent_invalid_arguments", "Provide one ST draft package JSON object.")
        return body, None
    if (
        not isinstance(body, dict)
        or not {"package", "confirmation"} <= set(body)
        or set(body) - {"package", "itemIds", "confirmation"}
    ):
        raise AgentError(
            "agent_confirmation_required",
            "Provide package, optional itemIds and exact confirmation.",
        )
    package = body.get("package")
    if not isinstance(package, dict) or not isinstance(package.get("packageId"), str):
        raise AgentError("agent_confirmation_required", "Provide a valid package object.")
    if body.get("confirmation") != f"FILL_DRAFT_PACKAGE:{package['packageId']}":
        raise AgentError(
            "agent_confirmation_required",
            "Exact FILL_DRAFT_PACKAGE:<package_id> confirmation is required.",
        )
    item_ids = body.get("itemIds")
    if item_ids is not None and (
        not isinstance(item_ids, list)
        or not item_ids
        or any(not isinstance(item, str) or not item for item in item_ids)
        or len(set(item_ids)) != len(item_ids)
    ):
        raise AgentError(
            "agent_confirmation_required", "itemIds must be a non-empty unique string list."
        )
    return package, item_ids


def _strict_unmask_draft_text(text: str) -> str:
    result = unmask_text(text)
    if result["unresolvedTokens"]:
        raise AgentError(
            "redaction_unresolved_token",
            "Unresolved pseudonym tokens remain in draft text.",
        )
    return result["text"]


def _present_report_stdin(default_title: str) -> tuple[str, str]:
    if sys.stdin.isatty():
        raise AgentError("agent_invalid_arguments", "Report Markdown is required on stdin.")
    raw = sys.stdin.read()
    if not raw.strip():
        raise AgentError("agent_invalid_arguments", "Report Markdown cannot be empty.")
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and isinstance(parsed.get("markdown"), str):
            return str(parsed.get("title") or default_title), parsed["markdown"]
    except ValueError:
        pass
    return default_title, raw


def _handoff(client, args):
    import subprocess
    from pathlib import Path

    from .attachment_output import materialize
    from .paths import RUNTIME_DIR

    try:
        if args.paths_stdin:
            if args.ids or sys.stdin.isatty() or args.output == "prepare":
                raise ValueError
            paths = json.load(sys.stdin)
            if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
                raise ValueError
            items = [{"path": p} for p in paths]
        else:
            identity = client.verify_identity()
            if identity.get("preview"):
                raise AgentError("preview_read_only", "Attachments unavailable in preview.")
            summary = client._post(
                "/api/v1/attachments/prepare", {"ids": args.ids, "apply": args.apply}, timeout=60
            )
            if not args.apply or args.output == "prepare":
                return summary
            batch = client._post("/api/v1/attachments/current", {})["tray"]
            if not batch or batch["id"] != summary["trayId"]:
                raise ValueError
            items = batch["items"]
        folder = Path.home() / "Library" / "Caches" / "WCG" / "materialized"
        if not args.apply or os.environ.get("WECOMCATCH_TEST_ISOLATION") == "1":
            folder = RUNTIME_DIR / "materialized"
        result = materialize(items, args.output, args.apply, folder)
        if not args.paths_stdin:
            result["duplicates"] += summary["duplicates"]
        return result
    except (KeyError, ValueError, TypeError, OSError, subprocess.SubprocessError) as error:
        raise AgentError(
            "attachment_failed", "Check file version, selection, format, size and native helper."
        ) from error


def _ding(client, args):
    operation = args.operation
    params = dict(
        mode=args.mode,
        target=args.target,
        query=args.query,
        limit=args.limit,
        offset=args.offset,
        apply=args.apply,
    )
    if args.pages is not None:
        params["pages"] = args.pages
    if args.apply:
        if operation not in {"draft", "sync", "catalog"}:
            raise AgentError("agent_invalid_arguments", "This operation does not accept --apply.")
        try:
            fields = json.load(sys.stdin) if not sys.stdin.isatty() else None
        except (ValueError, OSError):
            fields = None
        expected = {"confirmation", "text"} if operation == "draft" else {"confirmation"}
        if not isinstance(fields, dict) or set(fields) != expected:
            raise AgentError("agent_confirmation_required", "Supply exact confirmation on stdin.")
        params.update(fields)
    return client.ding(operation, **params)


def _workspace(client, args, redact):
    op = args.operation
    if args.apply and op in ("list", "search"):
        raise AgentError("agent_invalid_arguments", "Read operations do not accept --apply.")
    body = {"action": op}
    if args.command == "reminders" and op != "list":
        try:
            fields = json.load(sys.stdin) if not sys.stdin.isatty() else None
        except (OSError, ValueError):
            fields = None
        if not isinstance(fields, dict) or set(fields) - {
            "key",
            "title",
            "due",
            "revision",
            "confirmation",
        }:
            raise AgentError("agent_invalid_arguments", "Provide a reminder JSON object on stdin.")
        body.update(fields, apply=args.apply)
    elif args.command == "library" and op != "search":
        if op == "archive" and not re.fullmatch("[0-9a-f]{64}", args.id):
            raise AgentError("agent_invalid_arguments", "Select an indexed item with --id.")
        body["id"] = args.id
        if not args.apply:
            return {**body, "dryRun": True}
    client.verify_identity()
    if args.command == "reminders":
        data = client._post("/api/v1/reminders", body, timeout=16)
    elif op == "search":
        data = client._post(
            "/api/v1/library/search",
            dict(query=args.query, view=args.view, similar=args.id, offset=args.offset),
        )
    else:
        data = client._post("/api/v1/library/action", body, timeout=60)
        data.pop("path", None)
    if redact or client.redaction_enforced:
        from .agent_redact_vault import redact_text_global

        for item in data.get("items", []):
            if item.get("title"):
                item["title"] = redact_text_global(item["title"])
            item.pop("snippet", None)
    return data


def main(argv=None) -> int:
    try:
        args = _parser().parse_args(argv)
        use_compact = bool(getattr(args, "compact", False) or getattr(args, "sub_compact", False))
        use_redact = bool(
            getattr(args, "redact", False)
            or getattr(args, "sub_redact", False)
            or redaction_enabled_by_env()
        )
        read_only_compact = {
            "status",
            "sync-status",
            "doctor",
            "search",
            "messages",
            "packet",
            "files",
            "file",
            "file-stage",
            "photo-handoffs",
            "conversation-files",
        }
        if use_compact and args.command not in read_only_compact:
            raise AgentError(
                "agent_invalid_arguments", "--compact is only supported on read commands."
            )
        client = AgentClient(args.port)
        if args.command == "mcp":
            from .mcp_server import serve

            return serve(client)
        if args.command in {"research", "follow-up", "collect"}:
            client.verify_identity()
            if getattr(args, "stop", False) or getattr(args, "status", False):
                data = client._post("/api/v1/workflows/" + ("stop" if args.stop else "status"), {})
            else:
                apply = getattr(args, "apply", False)
                data = client._post(
                    "/api/v1/workflows/run",
                    dict(
                        workflow=args.command,
                        source=args.source,
                        targets=[
                            resolve_conversation_alias(t) if args.source == "wecom" else t
                            for t in args.target
                        ],
                        query=args.query,
                        days=args.days,
                        startDate=args.start_date,
                        endDate=args.end_date,
                        offset=args.offset,
                        tail=args.tail,
                        apply=apply,
                        confirmation="COLLECT" if apply else "",
                        fetch=getattr(args, "fetch", False),
                        live=getattr(args, "live", False),
                    ),
                    timeout=90,
                )
        elif args.command in {"tray", "attachments"}:
            data = _handoff(client, args)
        elif args.command == "ding":
            data = _ding(client, args)
        elif args.command == "capabilities":
            data = capabilities()
            data["port"] = args.port
        elif args.command in ("reminders", "library"):
            data = _workspace(client, args, use_redact)
        elif args.command in _ACTION_COMMANDS:
            if args.command == "present-report":
                title, markdown = _present_report_stdin(args.title)
                data = client.present_report(title, markdown)
            elif args.command == "draft-package":
                package, item_ids = _draft_package_stdin(args.apply)
                if args.apply:
                    client.verify_identity()
                    if use_redact or client.redaction_enforced:
                        items = package.get("items")
                        if isinstance(items, list):
                            package = {
                                **package,
                                "items": [
                                    {**it, "text": _strict_unmask_draft_text(it["text"])}
                                    if isinstance(it, dict) and isinstance(it.get("text"), str)
                                    else it
                                    for it in items
                                ],
                            }
                data = client.draft_package(package, apply=args.apply, item_ids=item_ids)
            elif args.command == "sync-start":
                target = args.mode
                body = _action_apply_body("sync-start", target) if args.apply else None
                data = client.action("sync-start", mode=args.mode, apply=args.apply, body=body)
            elif args.command == "sync-stop":
                body = _action_apply_body("sync-stop", args.task_id) if args.apply else None
                data = client.action("sync-stop", args.task_id, apply=args.apply, body=body)
            elif args.command == "photo-handoff":
                data = client.action(
                    "photo-handoff",
                    args.file_id,
                    apply=args.apply,
                    body={"studentId": args.student_id},
                )
            else:
                resolved_cid = resolve_conversation_alias(args.conversation_id)
                body = (
                    _action_apply_body("draft-fill", args.conversation_id) if args.apply else None
                )
                client.verify_identity()
                if (use_redact or client.redaction_enforced) and body is not None:
                    body = {"text": _strict_unmask_draft_text(body["text"])}
                data = client.action("draft-fill", resolved_cid, apply=args.apply, body=body)
        elif args.command in {"review-list", "review", *_WRITE_COMMANDS}:
            candidate_id = getattr(args, "candidate_id", "")
            body = None
            if args.command in _WRITE_COMMANDS:
                body = _apply_body(args.command, candidate_id) if args.apply else {"dryRun": True}
            data = client.workflow(args.command, candidate_id, body)
        elif args.command == "files":
            params = {
                "query": args.query,
                "extension": args.extension,
                "category": args.category,
                "conversationId": resolve_conversation_alias(args.conversation_id),
                "startDate": args.start_date,
                "endDate": args.end_date,
                "limit": args.limit,
                "offset": args.offset,
            }
            data = client.request("files", **params)
        elif args.command == "file":
            data = client.request("file", args.file_id)
        elif args.command == "file-stage":
            data = client.request("file-stage", args.file_id)
        elif args.command == "photo-handoffs":
            data = client.request("photo-handoffs")
        elif args.command == "messages":
            cids = [resolve_conversation_alias(c) for c in args.conversation_id]
            if len(cids) == 1 and args.tail <= 0 and not use_compact:
                data = client.request(
                    "messages",
                    cids[0],
                    query=args.query,
                    startDate=args.start_date,
                    endDate=args.end_date,
                    limit=args.limit,
                    offset=args.offset,
                )
            else:
                if args.tail < 0:
                    raise AgentError("agent_invalid_arguments", "--tail must be non-negative.")
                for cid in cids:
                    if not cid or cid in {".", ".."}:
                        raise AgentError(
                            "agent_invalid_arguments", "A conversation ID is required."
                        )
                data = fetch_messages_command(
                    client,
                    cids,
                    query=args.query,
                    start_date=args.start_date,
                    end_date=args.end_date,
                    limit=args.limit,
                    offset=args.offset,
                    tail=args.tail,
                )
        else:
            params = {}
            if args.command not in {"status", "sync-status", "doctor"}:
                params = {
                    "query": args.query,
                    "startDate": args.start_date,
                    "endDate": args.end_date,
                }
                if args.command == "search":
                    params.update(limit=args.limit, offset=args.offset)
            raw_cid = getattr(args, "conversation_id", "")
            data = client.request(args.command, resolve_conversation_alias(raw_cid), **params)
        redact_commands = read_only_compact | {"review-list", "review", "draft-package"}
        if (use_redact or client.redaction_enforced) and args.command in redact_commands:
            cid_val = getattr(args, "conversation_id", "")
            first_raw = cid_val[0] if isinstance(cid_val, list) and cid_val else str(cid_val)
            first_cid = resolve_conversation_alias(first_raw)
            data = redact_payload(args.command, data, conversation_id=first_cid)
        if use_compact:
            print(format_compact(args.command, data))
            return 0
        result, code = {"ok": True, "data": data}, 0
    except AgentError as error:
        result, code = {"ok": False, "error": error.as_dict()}, 2
    print(json.dumps(result, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
