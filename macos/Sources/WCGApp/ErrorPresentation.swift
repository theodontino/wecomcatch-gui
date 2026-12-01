// ErrorPresentation.swift - 将后端错误转换为可操作的中文原因与解决方案

import Foundation

struct ErrorGuidance: Equatable {
    let summary: String
    let cause: String
    let recovery: String

    var message: String {
        "\(summary)\n原因：\(cause)\n解决：\(recovery)"
    }
}

enum ErrorPresentation {
    static func message(
        statusCode: Int? = nil,
        code: String? = nil,
        rawMessage: String? = nil,
        retryable: Bool? = nil,
        scope: String? = nil,
        structuredCause: String? = nil,
        structuredRecovery: String? = nil
    ) -> String {
        let backendCause = structuredCause?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let backendRecovery = structuredRecovery?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if !backendCause.isEmpty || !backendRecovery.isEmpty {
            let summary = rawMessage?.trimmingCharacters(in: .whitespacesAndNewlines)
            let identifier = code.flatMap { $0.isEmpty ? nil : $0 }.map { "（错误码：\($0)）" } ?? ""
            return ErrorGuidance(
                summary: (summary?.isEmpty == false ? summary! : "操作未完成") + identifier,
                cause: backendCause.isEmpty ? "本机服务没有返回可识别的原因。" : backendCause,
                recovery: backendRecovery.isEmpty ? "检查当前状态后重试。" : backendRecovery
            ).message
        }
        if let guidance = guidance(code: normalizedCode(code, rawMessage: rawMessage)) {
            return guidance.message
        }

        let raw = rawMessage?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let summary = statusCode.map { "操作未完成（HTTP \($0)）" } ?? "操作未完成"
        let cause = raw.isEmpty ? "本机服务没有返回可识别的错误说明。" : raw
        var recovery = retryable == true
            ? "稍后重试；如果重复出现，请完全退出并重新打开 WCG。"
            : "检查当前页面的必填项和运行状态后重试。"
        if statusCode == 401 || statusCode == 403 || scope == "system" && statusCode == 403 {
            recovery = "刷新页面以重新建立本机安全会话；如果仍失败，请完全退出并重新打开 WCG。"
        }
        let identifier = code.flatMap { $0.isEmpty ? nil : $0 }
            .map { "（错误码：\($0)）" } ?? ""
        return ErrorGuidance(summary: summary + identifier, cause: cause, recovery: recovery).message
    }

    static func guidance(code: String?) -> ErrorGuidance? {
        guard let code else { return nil }
        return known[code]
    }

    private static func normalizedCode(_ code: String?, rawMessage: String?) -> String? {
        if let code, !code.isEmpty { return code }
        let raw = (rawMessage ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let exact: [String: String] = [
            "Student Track roster API is not configured": "student_track_roster_not_configured",
            "Student Track roster API token is not configured": "student_track_token_not_configured",
            "Student Track directory API is unavailable": "student_track_directory_unavailable",
            "macOS Keychain is unavailable": "macos_keychain_unavailable",
            "model key is not configured": "model_key_not_configured",
            "cloud model is disabled": "model_disabled",
            "roster_snapshot_missing": "roster_snapshot_missing",
            "roster_snapshot_expired": "roster_snapshot_expired",
            "CSRF token rejected": "csrf_rejected",
            "csrf rejected": "csrf_rejected",
        ]
        if let mapped = exact[raw] { return mapped }
        let lowered = raw.lowercased()
        if lowered.contains("accessibility") &&
            (lowered.contains("permission") || lowered.contains("not granted")) {
            return "accessibility_permission_required"
        }
        return nil
    }

    private static let known: [String: ErrorGuidance] = [
        "approval_required": ErrorGuidance(
            summary: "当前证据还未确认。",
            cause: "本次发布需要教师确认相同的证据版本。",
            recovery: "先查看消息来源与时间，预演证据确认，再明确执行确认。"
        ),
        "evidence_changed": ErrorGuidance(
            summary: "来源证据已变化。",
            cause: "本次计划或确认记录不再对应当前消息版本。",
            recovery: "刷新复核区，重新阅读并确认当前证据，再预演发布。"
        ),
        "confirmation_required": ErrorGuidance(
            summary: "尚未明确确认本次操作。",
            cause: "操作需要与目标候选匹配的确认语义。",
            recovery: "核对计划中的目标、来源和证据，再勾选确认并执行。"
        ),
        "package_conflict": ErrorGuidance(
            summary: "已有不可变中转包发生冲突。",
            cause: "原包内容或完成标记与当前证据不一致；原包已保留。",
            recovery: "停止重复发布，核对已有包和证据；需要修订时走既有修订确认流程。"
        ),
        "preview_read_only": ErrorGuidance(
            summary: "本次操作不在试用范围内。",
            cause: "试用版只允许归档读取与指定合成候选的复核写入。",
            recovery: "在逐项复核区选择合成演练候选；真实采集和其他写操作需另行授权。"
        ),
        "accessibility_permission_required": ErrorGuidance(
            summary: "缺少 macOS 辅助功能权限。",
            cause: "当前 WCG App 未被系统允许控制企业微信窗口。",
            recovery: "打开“系统设置 → 隐私与安全性 → 辅助功能”，启用当前 WCGApp.app；若已有旧条目，请移除后重新添加当前 App，再完全退出并重开 WCG。"
        ),
        "accessibility_unavailable": ErrorGuidance(
            summary: "无法使用 macOS 辅助功能。",
            cause: "系统没有向当前 WCG App 提供可用的企业微信辅助功能树。",
            recovery: "确认 Mac 已解锁、企业微信主窗口可见，并在“系统设置 → 隐私与安全性 → 辅助功能”中启用当前 WCGApp.app。"
        ),
        "student_track_roster_not_configured": ErrorGuidance(
            summary: "Student Track 花名册接口尚未启用。",
            cause: "WCG 设置中的 Student Track 集成处于关闭状态。",
            recovery: "前往“设置 → ST 只读花名册”，启用集成、确认本机地址并保存，然后重新更新花名册。"
        ),
        "student_track_token_not_configured": ErrorGuidance(
            summary: "Student Track 花名册令牌未配置。",
            cause: "WCG 无法从 Keychain 取得 Student Track 只读接口令牌。",
            recovery: "前往“设置 → ST 只读花名册”，重新填写 Integration Token 并保存。"
        ),
        "student_track_directory_unavailable": ErrorGuidance(
            summary: "无法读取 Student Track 花名册。",
            cause: "Student Track 未运行、地址不可达，或令牌被拒绝。",
            recovery: "确认 Student Track 已在设置中的本机地址运行；再检查 Integration Token 后重试。"
        ),
        "macos_keychain_unavailable": ErrorGuidance(
            summary: "无法访问 macOS 钥匙串。",
            cause: "登录钥匙串未解锁，或系统拒绝当前 WCG App 访问凭据。",
            recovery: "解锁登录钥匙串并允许当前 WCG App 访问；仍失败时完全退出并重开 WCG。"
        ),
        "draft_authorization_required": ErrorGuidance(
            summary: "草稿填入尚未授权。",
            cause: "首次启用 draft-fill-v1 时还没有确认无发送边界。",
            recovery: "前往“设置 → 企微草稿填入”，勾选授权说明并保存企微操作授权。"
        ),
        "restore_unread_authorization_required": ErrorGuidance(
            summary: "未读恢复尚未授权。",
            cause: "首次启用 restore-unread-v1 时还没有确认未读标记操作边界。",
            recovery: "前往“设置 → 扫描后恢复未读”，勾选独立授权说明并保存企微操作授权。"
        ),
        "wecom_not_running": ErrorGuidance(
            summary: "未找到正在运行的企业微信。",
            cause: "企业微信未启动、尚未登录，或主窗口当前不可见。",
            recovery: "启动并登录企业微信，保持主窗口可见且 Mac 已解锁，然后重新同步。"
        ),
        "conversation_list_unavailable": ErrorGuidance(
            summary: "无法读取企业微信会话列表。",
            cause: "会话侧栏未显示，或当前 WCG App 没有可用的辅助功能权限。",
            recovery: "打开企业微信主窗口并显示会话侧栏；随后检查 WCG 的辅助功能权限再重试。"
        ),
        "sidebar_scan_incomplete": ErrorGuidance(
            summary: "会话列表扫描覆盖不足，已安全停止。",
            cause: "扫描期间没有连续读取到足够的侧栏行，未达到安全覆盖门槛。",
            recovery: "保持企业微信主窗口可见、Mac 解锁，且不要缩放或拖动侧栏；确认列表加载完成后重试。"
        ),
        "window_validation_failed": ErrorGuidance(
            summary: "企业微信窗口校验失败，已安全停止。",
            cause: "扫描期间窗口尺寸、侧栏结构或当前窗口发生了变化。",
            recovery: "保持企业微信主窗口可见，不要移动、缩放或手动滚动，随后重新同步。"
        ),
        "control_lease_busy": ErrorGuidance(
            summary: "另一个 WCG 任务正在控制企业微信。",
            cause: "为避免两个流程同时移动窗口，当前任务未取得独占控制权。",
            recovery: "等待现有任务结束；若界面没有活动任务，请完全退出其他 WCG 实例后重试。"
        ),
        "full_scan_required": ErrorGuidance(
            summary: "首次建库需要完整概览扫描。",
            cause: "当前数据库还没有成功的完整扫描基线。",
            recovery: "选择“完整概览”完成一次扫描；建立基线后即可自由选择快速增量。"
        ),
        "archive_status_unavailable": ErrorGuidance(
            summary: "无法确认归档任务状态。",
            cause: "后端连续读取不到归档进程的检查点。",
            recovery: "点击“刷新状态”；若仍无变化，请完全退出并重开 WCG，已保存的归档结果不会删除。"
        ),
        "task_timeout": ErrorGuidance(
            summary: "本地任务运行超时，已安全停止。",
            cause: "企业微信或本机归档进程在限定时间内没有完成。",
            recovery: "确认 Mac 未锁屏且企业微信窗口可用，再重试；已完成项目不会重复归档。"
        ),
        "task_start_failed": ErrorGuidance(
            summary: "无法启动本地任务。",
            cause: "WCG 内置后端或任务执行文件不可用。",
            recovery: "完全退出并重新打开当前 WCG App；若仍失败，请重新安装同一版本的完整 App 包。"
        ),
        "backend_restarted": ErrorGuidance(
            summary: "上一次任务因后端重启而中止。",
            cause: "任务尚未建立可恢复的归档进程检查点时，本机服务发生了重启。",
            recovery: "重新启动同步；已保存的会话和已完成归档不会删除。"
        ),
        "pipeline_busy": ErrorGuidance(
            summary: "已有长任务正在运行。",
            cause: "同一时间只允许一个流水线任务修改本地检查点。",
            recovery: "等待当前任务到达检查点或先停止它，再启动新的任务。"
        ),
        "csrf_rejected": ErrorGuidance(
            summary: "页面安全会话已失效。",
            cause: "本机 CSRF 安全令牌已过期或属于旧的后端进程。",
            recovery: "刷新页面；如果仍失败，请完全退出并重新打开 WCG。"
        ),
        "model_key_not_configured": ErrorGuidance(
            summary: "模型凭据尚未配置。",
            cause: "所选远端模型需要 API Key，但 Keychain 中没有对应凭据。",
            recovery: "前往设置，为当前模型配置填写 API Key 并保存后重试。"
        ),
        "model_not_configured": ErrorGuidance(
            summary: "模型尚未配置。",
            cause: "当前操作需要模型，但没有可用的模型配置。",
            recovery: "前往设置启用并选择模型；不需要模型时可继续使用确定性初筛。"
        ),
        "model_disabled": ErrorGuidance(
            summary: "模型功能当前已关闭。",
            cause: "当前操作需要模型，但设置中没有启用对应模型配置。",
            recovery: "前往设置启用并选择模型；不需要模型时可继续使用确定性初筛。"
        ),
        "roster_snapshot_missing": ErrorGuidance(
            summary: "尚无可用的 Student Track 花名册快照。",
            cause: "WCG 还没有成功读取当前花名册。",
            recovery: "在“处理流水线”点击“更新花名册”，确认成功后再启动依赖花名册的操作。"
        ),
        "roster_snapshot_expired": ErrorGuidance(
            summary: "Student Track 花名册快照已过期。",
            cause: "当前快照超过允许时效，不能用于新队列。",
            recovery: "在“处理流水线”重新更新花名册，然后再启动操作。"
        ),
        "archive_items_failed": ErrorGuidance(
            summary: "本轮已完成，但有项目被单独隔离。",
            cause: "少量会话在归档或未读恢复时失败，其余项目已经保留。",
            recovery: "查看失败项后再次同步；系统只重试失败项和新变化，不会重跑已完成项目。"
        ),
        "bundled_backend_missing": ErrorGuidance(
            summary: "WCG 安装包不完整。",
            cause: "App 内缺少可执行的本机后端。",
            recovery: "重新安装完整的 WCGApp.app，不要单独复制 Contents 内的文件。"
        ),
        "data_directory_unavailable": ErrorGuidance(
            summary: "无法访问 WCG 本机数据目录。",
            cause: "当前账户不能创建或写入 WCG 的 Application Support 目录。",
            recovery: "确认磁盘空间和当前账户目录权限正常，然后重新打开 WCG。"
        ),
        "backend_launch_failed": ErrorGuidance(
            summary: "WCG 本机服务无法启动。",
            cause: "内置后端进程未能从当前 App 包启动。",
            recovery: "完全退出并重新打开 WCG；若仍失败，请重新安装完整 App 包。"
        ),
        "backend_exited": ErrorGuidance(
            summary: "WCG 本机服务意外退出。",
            cause: "自动恢复尝试后，内置后端仍未保持运行。",
            recovery: "点击重试；如果再次退出，请重新安装完整 App 包并保留当前数据目录。"
        ),
        "process_did_not_exit": ErrorGuidance(
            summary: "冲突进程尚未结束。",
            cause: "WCG 已发送温和终止请求，但占用本机端口的进程仍在运行。",
            recovery: "保存该程序中的工作并自行退出它，然后返回 WCG 点击重试。"
        ),
        "incompatible_service": ErrorGuidance(
            summary: "本机端口上的服务与当前 WCG 不兼容。",
            cause: "3210 端口运行的是其他版本或其他程序。",
            recovery: "关闭旧版 WCG 或占用 3210 端口的程序，然后重新打开当前 App。"
        ),
    ]
}
