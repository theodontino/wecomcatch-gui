"""Guarded restoration of WeCom conversations that were unread before archiving."""

import json
import os
import subprocess
from datetime import datetime, timezone

from .gui_database import load_settings, save_setting
from .navigation import build_navigation_tool

RESTORE_UNREAD_AUTHORIZATION_VERSION = "restore-unread-v1"
RESTORE_UNREAD_ENV = "WECOMCATCH_RESTORE_UNREAD_V1"
RESTORE_UNREAD_TIMEOUT_SECONDS = 8


class RestoreUnreadError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def unread_operation_settings(stored: dict = None) -> dict:
    raw = (stored if stored is not None else load_settings()).get("operations") or {}
    acknowledged = raw.get("restoreUnreadAuthorizationVersion") == (
        RESTORE_UNREAD_AUTHORIZATION_VERSION
    ) and bool(raw.get("restoreUnreadAuthorizedAt"))
    return {
        "restoreUnreadEnabled": bool(raw.get("restoreUnreadEnabled")) and acknowledged,
        "restoreUnreadAuthorizationVersion": (
            RESTORE_UNREAD_AUTHORIZATION_VERSION if acknowledged else None
        ),
        "restoreUnreadAuthorizedAt": raw.get("restoreUnreadAuthorizedAt") if acknowledged else None,
    }


def save_unread_operation_settings(enabled: bool, acknowledge: bool = False) -> dict:
    stored = load_settings()
    raw = dict(stored.get("operations") or {})
    current = unread_operation_settings(stored)
    acknowledged_at = current.get("restoreUnreadAuthorizedAt")
    if enabled and not acknowledged_at:
        if not acknowledge:
            raise RestoreUnreadError(
                "restore_unread_authorization_required",
                "首次启用未读恢复需要确认 WCG 会操作企微的未读标记",
            )
        acknowledged_at = datetime.now(timezone.utc).isoformat()
    raw.update(
        {
            "restoreUnreadEnabled": bool(enabled),
            "restoreUnreadAuthorizationVersion": (
                RESTORE_UNREAD_AUTHORIZATION_VERSION if acknowledged_at else None
            ),
            "restoreUnreadAuthorizedAt": acknowledged_at,
        }
    )
    save_setting("operations", raw)
    return unread_operation_settings({"operations": raw})


def restore_unread_requested() -> bool:
    if os.environ.get(RESTORE_UNREAD_ENV, "").strip() != "1":
        return False
    try:
        return unread_operation_settings().get("restoreUnreadEnabled") is True
    except Exception:
        # A damaged optional-operation setting must never prevent the archive itself.
        return False


def restore_conversation_unread(
    row_index: int,
    application_names: list,
    *,
    expected_title: str,
    expected_subtitle: str = None,
) -> dict:
    """Restore one verified sidebar row to unread without opening or sending anything."""
    if row_index < 0:
        raise RestoreUnreadError("restore_unread_invalid_row", "未读恢复位置无效")
    if not expected_title or not expected_title.strip():
        raise RestoreUnreadError("restore_unread_identity_missing", "未读恢复缺少会话身份")

    # build_navigation_tool resolves the signed packaged helper when running in WCG.app.
    binary = build_navigation_tool()
    arguments = [
        str(binary),
        "--restore-conversation-unread",
        "--conversation-row",
        str(row_index),
        "--expected-title",
        expected_title,
    ]
    if expected_subtitle:
        arguments.extend(["--expected-subtitle", expected_subtitle])
    arguments.extend(application_names)
    try:
        result = subprocess.run(
            arguments,
            text=True,
            capture_output=True,
            timeout=RESTORE_UNREAD_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise RestoreUnreadError(
            "restore_unread_timeout", "企微未读状态恢复超时", retryable=True
        ) from error
    try:
        payload = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as error:
        raise RestoreUnreadError(
            "restore_unread_helper_invalid", "未读恢复工具返回无效结果", retryable=True
        ) from error
    if result.returncode != 0 or not payload.get("ok"):
        code = str(payload.get("code") or "restore_unread_failed")
        raise RestoreUnreadError(code, "企微未读状态恢复失败", retryable=True)
    if payload.get("communication_action") is not False:
        raise RestoreUnreadError(
            "restore_unread_boundary_violation", "未读恢复工具未确认无发送边界"
        )
    return payload
