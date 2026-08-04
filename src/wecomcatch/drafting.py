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
from .navigation import scan_conversation_rows, select_existing_conversation
from .paths import BUILD_DIR, PROJECT_ROOT, ensure_layout

DRAFT_AUTHORIZATION_VERSION = "draft-fill-v1"
MAX_DRAFT_CHARACTERS = 5000
DRAFT_READY_ATTEMPTS = 6
DRAFT_READY_RETRY_SECONDS = 0.4
NATIVE_SOURCE = PROJECT_ROOT / "native" / "AXDraft.m"
NATIVE_BINARY = BUILD_DIR / "axdraft"


class DraftOperationError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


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
    current = draft_operation_settings(stored)
    acknowledged_at = current.get("draftAuthorizedAt")
    if enabled and not acknowledged_at:
        if not acknowledge:
            raise DraftOperationError(
                "draft_authorization_required",
                "首次启用草稿操作需要确认不会自动发送消息",
            )
        acknowledged_at = datetime.now(timezone.utc).isoformat()
    value = {
        "draftInsertionEnabled": bool(enabled),
        "draftAuthorizationVersion": (DRAFT_AUTHORIZATION_VERSION if acknowledged_at else None),
        "draftAuthorizedAt": acknowledged_at,
    }
    save_setting("operations", value)
    return draft_operation_settings({"operations": value})


def fill_conversation_draft(
    conversation_id: str,
    text: str,
    config: dict = None,
    *,
    use_current_selection: bool = False,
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

    config = config or load_config()
    applications = config["application_names"]
    scan = config.get("sidebar_scan") or {}
    profile = (config.get("source_profile") or {}).get("id") or PROJECT_ROOT.name
    try:
        lease = WeComControlLease.acquire(f"{profile}:draft-fill")
    except RuntimeError as error:
        raise DraftOperationError(
            "wecom_control_busy", "另一个 WCG 任务正在操作企业微信", retryable=True
        ) from error
    with lease:
        try:
            payload = scan_conversation_rows(
                applications,
                settle_seconds=float(scan.get("settle_seconds", 0.08)),
                overlap_rows=int(scan.get("overlap_rows", 2)),
            )
        except RuntimeError as error:
            raise DraftOperationError(
                "wecom_scan_unavailable",
                "当前无法读取企业微信会话列表",
                retryable=True,
            ) from error
        candidates = conversation_candidates_from_rows(payload)
        if use_current_selection:
            resolved = _resolve_current_selection(candidates, target)
        else:
            try:
                resolved = resolve_conversation_candidate(candidates, target)
            except RuntimeError as error:
                if _same_title_candidates(candidates, target):
                    raise DraftOperationError(
                        "conversation_identity_ambiguous",
                        "存在同名会话；请先在企微手动打开目标会话，再使用当前会话校验",
                    ) from error
                raise DraftOperationError(
                    "conversation_not_available",
                    "当前企微侧栏中无法安全定位该会话",
                    retryable=True,
                ) from error
            if resolved.get("identity_ambiguous"):
                raise DraftOperationError(
                    "conversation_identity_ambiguous",
                    "存在同名会话；请先在企微手动打开目标会话，再使用当前会话校验",
                )
            try:
                select_existing_conversation(
                    int(resolved["row_index"]),
                    applications,
                    expected_title=resolved["title"],
                )
            except RuntimeError as error:
                raise DraftOperationError(
                    "conversation_changed",
                    "会话在操作前发生变化，请重试",
                    retryable=True,
                ) from error
        settle_seconds = float(
            (config.get("conversation_navigation") or {}).get("sidebar_settle_seconds", 0.25)
        )
        time.sleep(settle_seconds)
        result = _fill_current_composer_when_ready(draft, resolved["title"], applications)
    return {
        "ok": True,
        "conversationId": conversation_id,
        "draftLength": result["draft_length"],
        "targetVerified": True,
        "messageSent": False,
        "authorizationVersion": DRAFT_AUTHORIZATION_VERSION,
    }


def fill_current_composer(text: str, expected_title: str, application_names: list) -> dict:
    draft = _validate_draft(text)
    title = str(expected_title or "").strip()
    if not title:
        raise DraftOperationError("conversation_identity_missing", "会话标题不可用")
    binary = build_draft_tool()
    result = subprocess.run(
        [str(binary), "--expected-title", title, *application_names],
        input=draft,
        text=True,
        capture_output=True,
        timeout=15,
    )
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
            if error.code not in {"composer_not_found", "conversation_mismatch"}:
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
