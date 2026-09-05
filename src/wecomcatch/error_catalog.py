"""Privacy-safe operational error metadata shared by API tasks and Doctor."""

from __future__ import annotations

from typing import Optional

_SPECS = {
    "accessibility_permission_required": (
        "sync",
        True,
        "open_accessibility_settings",
        "当前 WCG App 没有控制企业微信窗口所需的辅助功能权限。",
        "打开系统设置的辅助功能页面，启用当前 WCG App 后重新运行检查。",
    ),
    "accessibility_unavailable": (
        "sync",
        True,
        "show_wecom_window",
        "系统没有提供可用的企业微信辅助功能树。",
        "确认 Mac 已解锁、企业微信主窗口可见，然后重新运行检查。",
    ),
    "wecom_not_running": (
        "sync",
        True,
        "open_wecom",
        "没有找到正在运行的企业微信主进程。",
        "启动并登录企业微信，保持主窗口可见后重试。",
    ),
    "conversation_list_unavailable": (
        "sync",
        True,
        "show_wecom_window",
        "当前无法读取企业微信会话列表。",
        "显示企业微信会话侧栏并检查辅助功能权限后重试。",
    ),
    "sidebar_scan_incomplete": (
        "sync",
        True,
        "retry_full_scan",
        "本轮没有达到完整扫描的安全覆盖门槛。",
        "保持企业微信窗口稳定并等待列表加载完成后重试。",
    ),
    "window_validation_failed": (
        "sync",
        True,
        "retry_sync",
        "扫描期间企业微信窗口或侧栏结构发生了变化。",
        "停止移动或缩放企业微信窗口，然后重新同步。",
    ),
    "control_lease_busy": (
        "sync",
        True,
        "wait_for_current_task",
        "另一个 WCG 任务正在独占控制企业微信。",
        "等待当前任务结束，或退出其他 WCG 实例后重试。",
    ),
    "full_scan_required": (
        "sync",
        True,
        "run_full_scan",
        "当前数据库还没有可用于增量扫描的完整基线。",
        "先运行一次完整概览扫描。",
    ),
    "archive_status_unavailable": (
        "sync",
        True,
        "refresh_task_status",
        "后端暂时无法读取归档任务检查点。",
        "刷新状态；重复出现时重新打开 WCG。",
    ),
    "archive_items_failed": (
        "sync",
        True,
        "review_failed_items",
        "少量项目已被隔离，其余项目已经保留。",
        "查看失败项后再次同步。",
    ),
    "archive_stop_failed": (
        "sync",
        True,
        "refresh_task_status",
        "归档进程没有确认停止请求。",
        "刷新任务状态；仍在运行时先等待当前检查点结束。",
    ),
    "task_timeout": (
        "system",
        True,
        "retry_task",
        "本地任务在限定时间内没有完成。",
        "确认 Mac 未锁屏且依赖窗口可用，然后重试。",
    ),
    "task_start_failed": (
        "startup",
        True,
        "restart_app",
        "WCG 无法启动本地任务进程。",
        "完全退出并重新打开 WCG；重复出现时重新安装同一版本。",
    ),
    "backend_restarted": (
        "startup",
        True,
        "retry_task",
        "任务建立可恢复检查点前，本机后端发生了重启。",
        "重新启动任务；已保存结果不会被删除。",
    ),
    "pipeline_busy": (
        "pipeline",
        True,
        "wait_for_current_task",
        "已有流水线长任务正在运行。",
        "等待当前任务到达终态后再启动新的任务。",
    ),
    "pipeline_checkpoint_stalled": (
        "pipeline",
        True,
        "retry_task",
        "流水线连续检查后没有推进安全检查点。",
        "检查当前错误和队列状态，再由教师重新启动任务。",
    ),
    "model_key_not_configured": (
        "triage",
        True,
        "configure_model_key",
        "当前模型需要凭据，但 Keychain 中没有可用密钥。",
        "在设置中填写当前模型的 API Key 后重试。",
    ),
    "model_not_configured": (
        "triage",
        True,
        "configure_model",
        "当前操作没有可用的模型配置。",
        "在设置中启用并选择模型。",
    ),
    "model_disabled": (
        "triage",
        True,
        "enable_model",
        "当前操作所需的模型功能处于关闭状态。",
        "在设置中启用对应模型配置。",
    ),
    "model_authentication_failed": (
        "triage",
        True,
        "configure_model_key",
        "模型服务拒绝了当前凭据。",
        "检查模型地址和 API Key 后重新启动筛选。",
    ),
    "model_rate_limited": (
        "triage",
        True,
        "retry_task",
        "模型服务暂时限制了请求。",
        "稍后重新启动筛选；未处理队列仍然保留。",
    ),
    "model_service_unavailable": (
        "triage",
        True,
        "retry_task",
        "模型服务当前不可达或不可用。",
        "确认本地模型或网络服务恢复后重新启动筛选。",
    ),
    "model_timeout": (
        "triage",
        True,
        "retry_task",
        "模型没有在限定时间内完成当前项目。",
        "确认模型仍在运行后重新启动筛选。",
    ),
    "model_protocol_rejected": (
        "triage",
        False,
        "configure_model",
        "模型服务不接受当前结构化请求。",
        "检查所选模型的兼容性后再运行。",
    ),
    "model_invalid_response": (
        "triage",
        True,
        "retry_task",
        "模型返回结果未通过结构校验。",
        "检查模型兼容性；修复后重新启动，队列不会丢失。",
    ),
    "model_invalid_message_reference": (
        "triage",
        True,
        "retry_task",
        "模型引用了当前片段之外的消息。",
        "重新启动筛选；重复出现时更换兼容模型。",
    ),
    "model_missing_evidence": (
        "triage",
        True,
        "retry_task",
        "模型结论缺少可验证的消息证据。",
        "重新启动筛选；重复出现时更换兼容模型。",
    ),
    "student_track_roster_not_configured": (
        "student_track",
        True,
        "configure_student_track",
        "Student Track 只读花名册集成尚未启用。",
        "在设置中启用本机 Student Track 集成。",
    ),
    "student_track_token_not_configured": (
        "student_track",
        True,
        "configure_student_track_token",
        "WCG 无法取得 Student Track 只读令牌。",
        "重新填写 Integration Token 并保存。",
    ),
    "student_track_directory_unavailable": (
        "student_track",
        True,
        "retry_directory_refresh",
        "Student Track 未运行、地址不可达或令牌被拒绝。",
        "确认 Student Track 本机服务与令牌后重新更新花名册。",
    ),
    "roster_snapshot_missing": (
        "pipeline",
        True,
        "refresh_directory",
        "当前没有可用的 Student Track 花名册快照。",
        "在处理流水线中更新花名册。",
    ),
    "roster_snapshot_expired": (
        "pipeline",
        True,
        "refresh_directory",
        "当前花名册快照已经超过允许时效。",
        "重新更新花名册后再启动新队列。",
    ),
    "draft_authorization_required": (
        "draft",
        True,
        "authorize_draft_fill",
        "draft-fill-v1 尚未完成一次性无发送授权。",
        "在设置中确认无发送边界并保存授权。",
    ),
    "restore_unread_authorization_required": (
        "sync",
        True,
        "authorize_unread_restore",
        "restore-unread-v1 尚未完成独立授权。",
        "在设置中确认未读恢复边界并保存授权。",
    ),
    "macos_keychain_unavailable": (
        "system",
        True,
        "unlock_keychain",
        "登录钥匙串未解锁或系统拒绝当前 App 访问。",
        "解锁登录钥匙串并允许当前 App 访问。",
    ),
    "csrf_rejected": (
        "system",
        True,
        "restart_app",
        "当前本机安全会话已经失效。",
        "重新打开 WCG 以建立新的本机会话。",
    ),
    "bundled_backend_missing": (
        "startup",
        False,
        "reinstall_app",
        "当前 App 包缺少可执行的内置后端。",
        "重新安装完整的 WCG App。",
    ),
    "data_directory_unavailable": (
        "startup",
        True,
        "repair_data_directory",
        "当前账户无法读取或写入 WCG 数据目录。",
        "检查磁盘空间与目录权限，然后重新打开 WCG。",
    ),
    "exchange_directory_unavailable": (
        "handoff",
        True,
        "repair_exchange_directory",
        "Student Track exchange 目录不可用。",
        "检查 exchange 路径和当前账户权限后重试。",
    ),
    "exchange_not_initialized": (
        "handoff",
        True,
        "publish_handoff_package",
        "exchange 目录尚未创建完整的 v1 子目录。",
        "首次发布 handoff 包时会创建所需目录；发布后重新检查。",
    ),
    "protocol_snapshot_unavailable": (
        "handoff",
        False,
        "reinstall_app",
        "安装包缺少当前跨仓协议快照。",
        "重新安装完整的 WCG App。",
    ),
    "backend_launch_failed": (
        "startup",
        True,
        "restart_app",
        "内置后端未能从当前 App 包启动。",
        "完全退出并重新打开 WCG。",
    ),
    "backend_exited": (
        "startup",
        True,
        "restart_backend",
        "自动恢复后，本机后端仍未保持运行。",
        "重试启动；重复出现时重新安装完整 App。",
    ),
    "process_did_not_exit": (
        "startup",
        True,
        "stop_conflicting_process",
        "占用本机端口的冲突进程仍在运行。",
        "自行退出冲突程序后重试。",
    ),
    "incompatible_service": (
        "startup",
        True,
        "stop_conflicting_process",
        "3210 端口上的服务不是当前兼容的 WCG 后端。",
        "关闭旧版 WCG 或冲突程序后重试。",
    ),
    "api_request_failed": (
        "system",
        True,
        "review_current_state",
        "本机服务拒绝了当前操作。",
        "检查当前页面输入和任务状态后重试。",
    ),
    "operation_failed": (
        "system",
        True,
        "review_current_state",
        "本机操作未能完成。",
        "查看当前状态和错误码后重试。",
    ),
}


def error_detail(
    code: str,
    *,
    message: str = "",
    scope: str = "system",
    retryable: Optional[bool] = None,
    extras: Optional[dict] = None,
) -> dict:
    stage, recoverable, action, cause, next_step = _SPECS.get(code, _SPECS["operation_failed"])
    if code not in _SPECS:
        if code.startswith(("draft_", "composer_", "conversation_", "existing_draft")):
            stage = "draft"
        elif code.startswith(("handoff_", "package_", "revision_", "receipt_", "delivery_")):
            stage = "handoff"
        elif code.startswith(("model_", "roster_", "name_", "directory_")):
            stage = "triage"
        elif code.startswith(("archive_", "sidebar_", "wecom_", "window_", "restore_unread_")):
            stage = "sync"
    detail = {
        "code": code,
        "stage": stage,
        "scope": scope,
        "recoverable": recoverable,
        "retryable": recoverable if retryable is None else bool(retryable),
        "recommendedAction": action,
        "cause": cause,
        "nextStep": next_step,
        "message": message or cause,
    }
    if extras:
        detail.update(extras)
    return detail


def normalize_error_detail(detail: object, status_code: int) -> dict:
    if isinstance(detail, dict):
        code = str(detail.get("code") or "api_request_failed")
        extras = {
            key: value
            for key, value in detail.items()
            if key
            not in {
                "code",
                "message",
                "scope",
                "retryable",
                "stage",
                "recoverable",
                "recommendedAction",
                "cause",
                "nextStep",
            }
        }
        normalized = error_detail(
            code,
            message=str(detail.get("message") or ""),
            scope=str(detail.get("scope") or "system"),
            retryable=detail.get("retryable"),
            extras=extras,
        )
        for key in ("stage", "recoverable", "recommendedAction", "cause", "nextStep"):
            if detail.get(key) not in (None, ""):
                normalized[key] = detail[key]
        return normalized
    return error_detail(
        "api_request_failed",
        message=str(detail or f"HTTP {status_code}"),
        retryable=status_code >= 500 or status_code in {408, 409, 429},
    )


def known_error_codes() -> set[str]:
    return set(_SPECS)
