"""Guarded, local-only insertion of a draft into the current WeCom composer."""

import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from .accessibility import conversation_candidates_from_rows, resolve_conversation_candidate
from .config import load_config
from .control import WeComControlLease
from .database import get_conversation_state
from .gui_database import load_settings, save_setting
from .native_helpers import packaged_native_helper
from .navigation import read_conversation_rows, select_existing_conversation
from .paths import BUILD_DIR, PROJECT_ROOT, ensure_layout
from .windowing import normalize_wecom_window

DRAFT_AUTHORIZATION_VERSION = "draft-fill-v1"
MAX_DRAFT_CHARACTERS = 5000
DRAFT_READY_ATTEMPTS = 6
DRAFT_READY_RETRY_SECONDS = 0.4
DRAFT_HELPER_TIMEOUT_SECONDS = 5
DRAFT_RECENT_CONVERSATION_LIMIT = 50
DRAFT_EXTENDED_CONVERSATION_LIMIT = 150
DRAFT_EXPANDED_CONVERSATION_LIMIT = 250
NATIVE_SOURCE = PROJECT_ROOT / "native" / "AXDraft.m"
NATIVE_BINARY = BUILD_DIR / "axdraft"


class DraftOperationError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def _snapshot_failure_message(error: Exception, fallback: str) -> str:
    if "Visible conversation table not found" in str(error):
        return "企业微信消息会话列表当前不可见；请保持企微主窗口停在消息页后重试"
    return fallback


def draft_operation_settings(stored: dict = None) -> dict:
    raw = (stored if stored is not None else load_settings()).get("operations") or {}
    acknowledged = raw.get("draftAuthorizationVersion") == DRAFT_AUTHORIZATION_VERSION and bool(
        raw.get("draftAuthorizedAt")
    )
    return {
        "draftInsertionEnabled": bool(raw.get("draftInsertionEnabled")) and acknowledged,
        "draftAuthorizationVersion": (DRAFT_AUTHORIZATION_VERSION if acknowledged else None),
        "draftAuthorizedAt": raw.get("draftAuthorizedAt") if acknowledged else None,
        "messageSendingEnabled": False,
    }


def save_draft_operation_settings(enabled: bool, acknowledge: bool = False) -> dict:
    stored = load_settings()
    raw = dict(stored.get("operations") or {})
    current = draft_operation_settings(stored)
    acknowledged_at = current.get("draftAuthorizedAt")
    if enabled and not acknowledged_at:
        if not acknowledge:
            raise DraftOperationError(
                "draft_authorization_required",
                "首次启用草稿操作需要确认不会自动发送消息",
            )
        acknowledged_at = datetime.now(timezone.utc).isoformat()
    raw.update(
        {
            "draftInsertionEnabled": bool(enabled),
            "draftAuthorizationVersion": (DRAFT_AUTHORIZATION_VERSION if acknowledged_at else None),
            "draftAuthorizedAt": acknowledged_at,
        }
    )
    save_setting("operations", raw)
    return draft_operation_settings({"operations": raw})


def fill_conversation_draft(
    conversation_id: str,
    text: str,
    config: dict = None,
    *,
    use_current_selection: bool = False,
    live_row_index: int = None,
    live_expected_subtitle: str = None,
) -> dict:
    settings = draft_operation_settings()
    if not settings["draftInsertionEnabled"]:
        raise DraftOperationError("draft_mode_disabled", "草稿操作模式尚未启用")
    draft = _validate_draft(text)
    try:
        target = get_conversation_state(conversation_id)
    except ValueError as error:
        raise DraftOperationError("conversation_not_found", "归档会话不存在") from error
    if target["is_filtered"]:
        raise DraftOperationError("conversation_filtered", "已排除的会话不能填入草稿")
    if not target["title"].strip():
        raise DraftOperationError("conversation_identity_missing", "会话标题不可用")
    if target.get("identity_ambiguous") and not use_current_selection:
        raise DraftOperationError(
            "conversation_identity_ambiguous",
            "存在同名会话；请先在企微手动打开目标会话，再使用当前会话校验",
        )

    config = config or load_config()
    applications = config["application_names"]
    profile = (config.get("source_profile") or {}).get("id") or PROJECT_ROOT.name
    try:
        lease = WeComControlLease.acquire(f"{profile}:draft-fill")
    except RuntimeError as error:
        raise DraftOperationError(
            "wecom_control_busy", "另一个 WCG 任务正在操作企业微信", retryable=True
        ) from error
    with lease:
        try:
            window_state = normalize_wecom_window(config)
        except RuntimeError as error:
            raise DraftOperationError(
                "wecom_window_resize_failed",
                "无法把企微窗口调整到草稿写入所需尺寸",
                retryable=True,
            ) from error
        if window_state and window_state["changed"]:
            time.sleep(0.4)
        if live_row_index is not None and not use_current_selection:
            live_row_index = int(live_row_index)
            if not 0 <= live_row_index < DRAFT_EXPANDED_CONVERSATION_LIMIT:
                raise DraftOperationError(
                    "conversation_not_available",
                    "会话位置超出当前前 250 个会话范围；请重新定位或手动打开",
                    retryable=True,
                )
            live_scope_limit = DRAFT_RECENT_CONVERSATION_LIMIT
            if live_row_index >= DRAFT_EXTENDED_CONVERSATION_LIMIT:
                live_scope_limit = DRAFT_EXPANDED_CONVERSATION_LIMIT
            elif live_row_index >= DRAFT_RECENT_CONVERSATION_LIMIT:
                live_scope_limit = DRAFT_EXTENDED_CONVERSATION_LIMIT
            try:
                payload = read_conversation_rows(
                    applications,
                    visible_only=False,
                    max_rows=live_scope_limit,
                )
            except RuntimeError as error:
                raise DraftOperationError(
                    "conversation_snapshot_failed",
                    f"无法读取企微前 {live_scope_limit} 个会话",
                    retryable=True,
                ) from error
            candidates = conversation_candidates_from_rows(payload)
            if len(_same_title_candidates(candidates, target)) > 1:
                raise DraftOperationError(
                    "conversation_identity_ambiguous",
                    "存在同名会话；请先在企微手动打开目标会话，再使用当前会话校验",
                )
            try:
                current_candidate = resolve_conversation_candidate(candidates, target)
            except RuntimeError as error:
                raise DraftOperationError(
                    "conversation_changed",
                    f"当前前 {live_scope_limit} 个会话已发生变化；请重新定位或手动打开后重试",
                    retryable=True,
                ) from error
            if int(current_candidate["row_index"]) != live_row_index:
                raise DraftOperationError(
                    "conversation_changed",
                    f"当前前 {live_scope_limit} 个会话已发生变化；请重新定位或手动打开后重试",
                    retryable=True,
                )
        if live_row_index is None or use_current_selection:
            try:
                if use_current_selection:
                    payload = read_conversation_rows(applications, visible_only=True)
                else:
                    payload = read_conversation_rows(
                        applications,
                        visible_only=False,
                        max_rows=DRAFT_RECENT_CONVERSATION_LIMIT,
                    )
            except RuntimeError as error:
                raise DraftOperationError(
                    "conversation_snapshot_failed",
                    _snapshot_failure_message(
                        error,
                        "无法读取企微当前可见会话"
                        if use_current_selection
                        else "无法读取企微前 50 个会话",
                    ),
                    retryable=True,
                ) from error
            candidates = conversation_candidates_from_rows(payload)
            if use_current_selection:
                try:
                    _resolve_current_selection(candidates, target)
                except DraftOperationError:
                    raise
                except RuntimeError as error:
                    raise DraftOperationError(
                        "current_conversation_not_target",
                        "请先在企微手动打开目标会话，并保持该会话处于选中状态",
                        retryable=True,
                    ) from error
            else:
                if len(_same_title_candidates(candidates, target)) > 1:
                    raise DraftOperationError(
                        "conversation_identity_ambiguous",
                        "存在同名会话；请先在企微手动打开目标会话，再使用当前会话校验",
                    )
                try:
                    resolved = resolve_conversation_candidate(candidates, target)
                except RuntimeError as error:
                    if _same_title_candidates(candidates, target):
                        raise DraftOperationError(
                            "conversation_identity_ambiguous",
                            "存在同名会话；请先在企微手动打开目标会话，再使用当前会话校验",
                        ) from error
                    resolved = None
                    for row_limit in (
                        DRAFT_EXTENDED_CONVERSATION_LIMIT,
                        DRAFT_EXPANDED_CONVERSATION_LIMIT,
                    ):
                        try:
                            payload = read_conversation_rows(
                                applications,
                                visible_only=False,
                                max_rows=row_limit,
                            )
                        except RuntimeError:
                            if row_limit < DRAFT_EXPANDED_CONVERSATION_LIMIT:
                                continue
                            raise DraftOperationError(
                                "conversation_snapshot_failed",
                                f"无法读取企微前 {row_limit} 个会话",
                                retryable=True,
                            ) from None
                        candidates = conversation_candidates_from_rows(payload)
                        if len(_same_title_candidates(candidates, target)) > 1:
                            raise DraftOperationError(
                                "conversation_identity_ambiguous",
                                "存在同名会话；请先在企微手动打开目标会话，再使用当前会话校验",
                            ) from error
                        try:
                            resolved = resolve_conversation_candidate(candidates, target)
                            break
                        except RuntimeError as expanded_error:
                            if _same_title_candidates(candidates, target):
                                raise DraftOperationError(
                                    "conversation_identity_ambiguous",
                                    "存在同名会话；请先在企微手动打开目标会话，再使用当前会话校验",
                                ) from expanded_error
                    if resolved is None:
                        raise DraftOperationError(
                            "conversation_not_available",
                            "企微前 250 个会话中仍未找到；请在企微中手动打开后重试",
                            retryable=True,
                        ) from error
                if resolved.get("identity_ambiguous"):
                    raise DraftOperationError(
                        "conversation_identity_ambiguous",
                        "存在同名会话；请先在企微手动打开目标会话，再使用当前会话校验",
                    )
                live_row_index = int(resolved["row_index"])
        if not use_current_selection:
            if not 0 <= int(live_row_index) < DRAFT_EXPANDED_CONVERSATION_LIMIT:
                raise DraftOperationError(
                    "conversation_not_available",
                    "会话位置超出当前前 250 个会话范围；请重新定位或手动打开",
                    retryable=True,
                )
            try:
                select_existing_conversation(
                    int(live_row_index),
                    applications,
                    expected_title=target["title"],
                    expected_subtitle=None,
                )
            except RuntimeError as error:
                live_scope_limit = DRAFT_RECENT_CONVERSATION_LIMIT
                if int(live_row_index) >= DRAFT_EXTENDED_CONVERSATION_LIMIT:
                    live_scope_limit = DRAFT_EXPANDED_CONVERSATION_LIMIT
                elif int(live_row_index) >= DRAFT_RECENT_CONVERSATION_LIMIT:
                    live_scope_limit = DRAFT_EXTENDED_CONVERSATION_LIMIT
                raise DraftOperationError(
                    "conversation_changed",
                    f"当前前 {live_scope_limit} 个会话已发生变化；请重新定位或手动打开后重试",
                    retryable=True,
                ) from error
        settle_seconds = float(
            (config.get("conversation_navigation") or {}).get("sidebar_settle_seconds", 0.25)
        )
        time.sleep(settle_seconds)
        result = _fill_current_composer_when_ready(draft, target["title"], applications)
    return {
        "ok": True,
        "conversationId": conversation_id,
        "draftLength": result["draft_length"],
        "targetVerified": False,
        "teacherVerificationRequired": True,
        "messageSent": result["message_sent"],
        "authorizationVersion": DRAFT_AUTHORIZATION_VERSION,
    }


def match_recent_conversations(
    conversation_ids: list[str],
    config: dict = None,
    *,
    visible_only: bool = False,
    row_limit: int = None,
    expand_as_needed: bool = False,
) -> dict:
    """Match drafts against the visible area or a bounded sidebar prefix."""
    unique_ids = list(
        dict.fromkeys(str(value).strip() for value in conversation_ids if str(value).strip())
    )
    if not unique_ids or len(unique_ids) > 100:
        raise DraftOperationError(
            "draft_batch_invalid",
            "待定位会话数量必须在 1 到 100 之间",
        )
    if expand_as_needed:
        last_error = None
        last_result = None
        for limit in (
            DRAFT_RECENT_CONVERSATION_LIMIT,
            DRAFT_EXTENDED_CONVERSATION_LIMIT,
            DRAFT_EXPANDED_CONVERSATION_LIMIT,
        ):
            try:
                last_result = match_recent_conversations(
                    unique_ids,
                    config=config,
                    visible_only=False,
                    row_limit=limit,
                )
            except DraftOperationError as error:
                if error.code != "conversation_snapshot_failed":
                    raise
                last_error = error
                continue
            if not any(item.get("status") == "not_found" for item in last_result["matches"]):
                return last_result
        if last_result is not None:
            return last_result
        if last_error is not None:
            raise last_error
        raise AssertionError("unreachable")
    config = config or load_config()
    applications = config["application_names"]
    if visible_only:
        bounded_limit = None
        scope = "visible"
    else:
        bounded_limit = DRAFT_RECENT_CONVERSATION_LIMIT if row_limit is None else int(row_limit)
        if bounded_limit not in {
            DRAFT_RECENT_CONVERSATION_LIMIT,
            DRAFT_EXTENDED_CONVERSATION_LIMIT,
            DRAFT_EXPANDED_CONVERSATION_LIMIT,
        }:
            raise DraftOperationError(
                "draft_batch_invalid",
                "企微会话扫描范围只能是前 50、150 或 250 行",
            )
        scope = {
            DRAFT_RECENT_CONVERSATION_LIMIT: "recent",
            DRAFT_EXTENDED_CONVERSATION_LIMIT: "extended",
            DRAFT_EXPANDED_CONVERSATION_LIMIT: "expanded",
        }[bounded_limit]
    profile = (config.get("source_profile") or {}).get("id") or PROJECT_ROOT.name
    try:
        lease = WeComControlLease.acquire(f"{profile}:draft-match")
    except RuntimeError as error:
        raise DraftOperationError(
            "wecom_control_busy", "另一个 WCG 任务正在操作企业微信", retryable=True
        ) from error
    with lease:
        try:
            payload = read_conversation_rows(
                applications,
                visible_only=visible_only,
                max_rows=bounded_limit,
            )
        except RuntimeError as error:
            raise DraftOperationError(
                "conversation_snapshot_failed",
                _snapshot_failure_message(
                    error,
                    "无法读取企微当前可见会话"
                    if visible_only
                    else f"无法读取企微前 {bounded_limit} 个会话",
                ),
                retryable=True,
            ) from error

    candidates = conversation_candidates_from_rows(payload)
    matches = []
    for conversation_id in unique_ids:
        try:
            target = get_conversation_state(conversation_id)
        except ValueError:
            matches.append({"conversationId": conversation_id, "status": "not_found"})
            continue
        if target.get("is_filtered"):
            matches.append({"conversationId": conversation_id, "status": "not_found"})
            continue
        if target.get("identity_ambiguous") or len(_same_title_candidates(candidates, target)) > 1:
            matches.append({"conversationId": conversation_id, "status": "ambiguous"})
            continue
        try:
            candidate = resolve_conversation_candidate(candidates, target)
        except RuntimeError as error:
            status = "ambiguous" if "ambiguous" in str(error).casefold() else "not_found"
            matches.append({"conversationId": conversation_id, "status": status})
            continue
        matches.append(
            {
                "conversationId": conversation_id,
                "status": "ready",
                "rowIndex": int(candidate["row_index"]),
                "expectedSubtitle": None,
            }
        )
    return {
        "scope": scope,
        "limit": len(candidates) if visible_only else bounded_limit,
        "scannedCount": len(candidates),
        "totalRowCount": int(payload.get("total_row_count") or len(candidates)),
        "matches": matches,
    }


def fill_current_composer(text: str, expected_title: str, application_names: list) -> dict:
    draft = _validate_draft(text)
    title = str(expected_title or "").strip()
    if not title:
        raise DraftOperationError("conversation_identity_missing", "会话标题不可用")
    binary = build_draft_tool()
    try:
        result = subprocess.run(
            [str(binary), "--expected-title", title, *application_names],
            input=draft,
            text=True,
            capture_output=True,
            timeout=DRAFT_HELPER_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise DraftOperationError(
            "draft_helper_timeout",
            "企微输入框响应超时，请保持目标会话打开后重试",
            retryable=True,
        ) from error
    try:
        payload = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as error:
        raise DraftOperationError(
            "draft_helper_invalid_output", "草稿操作器返回了无法识别的结果"
        ) from error
    if result.returncode != 0 or not payload.get("ok"):
        code = payload.get("code") or "draft_fill_failed"
        messages = {
            "existing_draft_present": "企微输入框已有未发送内容，未覆盖原草稿",
            "composer_not_found": "未找到唯一可写的企微输入框；请保持目标会话打开，等待聊天面板加载后重试",
            "conversation_mismatch": "当前企微会话与目标不一致；请保持目标会话选中后重试",
            "accessibility_unavailable": "macOS 辅助功能权限不可用",
            "wecom_not_found": "企业微信未运行",
        }
        raise DraftOperationError(
            code,
            messages.get(code, "未能安全填入企微草稿"),
            retryable=code in {"composer_not_found", "conversation_mismatch"},
        )
    if (
        payload.get("message_sent") is not False
        or payload.get("send_action_available") is not False
    ):
        raise DraftOperationError(
            "draft_helper_unsafe_result",
            "草稿操作器未能明确证明消息保持未发送，已停止操作",
        )
    return payload


def _fill_current_composer_when_ready(
    text: str,
    expected_title: str,
    application_names: list,
) -> dict:
    """Wait briefly for WeCom's CEF conversation pane after a guarded switch."""
    for attempt in range(DRAFT_READY_ATTEMPTS):
        try:
            return fill_current_composer(text, expected_title, application_names)
        except DraftOperationError as error:
            if error.code not in {
                "composer_not_found",
                "conversation_mismatch",
                "draft_helper_timeout",
            }:
                raise
            if attempt + 1 >= DRAFT_READY_ATTEMPTS:
                raise
            time.sleep(DRAFT_READY_RETRY_SECONDS)
    raise AssertionError("unreachable")


def _same_title_candidates(candidates: list, target: dict) -> list:
    expected = " ".join(str(target.get("title") or "").split()).casefold()
    return [
        candidate
        for candidate in candidates
        if " ".join(str(candidate.get("title") or "").split()).casefold() == expected
    ]


def _resolve_current_selection(candidates: list, target: dict) -> dict:
    """Use only the live row the teacher explicitly selected for a duplicate title."""
    same_title = _same_title_candidates(candidates, target)
    selected = [candidate for candidate in same_title if candidate.get("selected")]
    if len(selected) != 1:
        raise DraftOperationError(
            "current_conversation_not_target",
            "请先在企微手动打开目标同名会话，并保持该会话处于选中状态",
            retryable=True,
        )
    return selected[0]


def build_draft_tool() -> Path:
    try:
        packaged = packaged_native_helper("axdraft")
    except RuntimeError as error:
        raise DraftOperationError(
            "draft_helper_missing",
            "内置企微草稿操作器缺失或不可执行",
        ) from error
    if packaged is not None:
        return packaged

    ensure_layout()
    needs_build = (
        not NATIVE_BINARY.exists() or NATIVE_SOURCE.stat().st_mtime > NATIVE_BINARY.stat().st_mtime
    )
    if needs_build:
        result = subprocess.run(
            [
                "clang",
                "-fobjc-arc",
                "-fmodules",
                "-fmodules-cache-path=" + str(BUILD_DIR / "module-cache"),
                "-framework",
                "Foundation",
                "-framework",
                "AppKit",
                "-framework",
                "ApplicationServices",
                str(NATIVE_SOURCE),
                "-o",
                str(NATIVE_BINARY),
            ],
            text=True,
            capture_output=True,
        )
        if result.returncode != 0:
            raise DraftOperationError("draft_helper_build_failed", "无法构建企微草稿操作器")
    return NATIVE_BINARY


def _validate_draft(text: str) -> str:
    if not isinstance(text, str) or not text.strip():
        raise DraftOperationError("draft_empty", "草稿不能为空")
    if "\x00" in text:
        raise DraftOperationError("draft_invalid", "草稿包含不支持的空字符")
    if len(text) > MAX_DRAFT_CHARACTERS:
        raise DraftOperationError("draft_too_long", f"草稿不能超过 {MAX_DRAFT_CHARACTERS} 个字符")
    return text
