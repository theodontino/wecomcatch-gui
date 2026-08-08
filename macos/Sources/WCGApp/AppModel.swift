// AppModel.swift - 全局状态与后端连接管理
// SwiftUI 正式版：优先连接既有回环后端；发布包可启动内置 API-only 后端

import Foundation
import Observation

@Observable
@MainActor
final class AppModel {
    // 后端连接
    var apiBaseURL: URL
    var backendStatus: BackendStatus = .unknown
    var backendIssue: BackendIssue?
    var backendConflict: BackendConflict?
    var lastOverview: OverviewData?

    // 导航
    var currentPage: Page = .overview

    // 任务状态（P1 对接 SSE 后填充）
    var runningTask: RunningTaskInfo?

    // 通知与活动状态：跨页共享，由 SSE 事件流和各页操作更新
    var toastMessage: String?
    var backgroundTasks: [TaskInfo] = []
    var pipelineActivity: PipelineActivityInfo?
    var activePipelineOperation: String?

    let apiClient: APIClient
    private let backendController: any BackendProcessControlling
    private var automaticRestartUsed = false

    // SSE 监听任务句柄，避免重复启动
    private var listenerTask: Task<Void, Never>?
    private var toastTask: Task<Void, Never>?

    init(
        baseURL: URL? = nil,
        environment: [String: String] = ProcessInfo.processInfo.environment,
        backendController: any BackendProcessControlling = BackendProcessController.shared
    ) {
        let resolvedBaseURL = baseURL ?? Self.resolveAPIBaseURL(environment: environment)
        self.apiBaseURL = resolvedBaseURL
        self.apiClient = APIClient(baseURL: resolvedBaseURL)
        self.backendController = backendController
        backendController.unexpectedExitHandler = { [weak self] in
            Task { @MainActor [weak self] in
                await self?.recoverAfterUnexpectedExit()
            }
        }
    }

    /// 开发/测试可用不同 loopback 端口，生产默认仍固定为 3210。
    /// 非 loopback 或非 HTTP(S) 地址一律忽略，避免测试入口扩大网络边界。
    nonisolated static func resolveAPIBaseURL(environment: [String: String]) -> URL {
        let fallback = URL(string: "http://127.0.0.1:3210")!
        guard let rawValue = environment["WCG_API_BASE_URL"]?.trimmingCharacters(in: .whitespacesAndNewlines),
              !rawValue.isEmpty,
              let candidate = URL(string: rawValue),
              ["http", "https"].contains(candidate.scheme?.lowercased() ?? ""),
              ["127.0.0.1", "::1", "localhost"].contains(candidate.host?.lowercased() ?? "")
        else {
            return fallback
        }
        return candidate
    }

    /// 探测后端是否在线，在线则拉取概览数据
    func probeBackend() async {
        backendStatus = .unknown
        backendIssue = nil
        backendConflict = nil
        automaticRestartUsed = false
        do {
            try await connectToBackend()
            markBackendRunning()
        } catch {
            await recoverBackend()
        }
    }

    /// 用户确认后才会结束未知冲突进程；控制器会再次核对 PID，避免复用误杀。
    func resolveBackendConflict() async {
        guard let conflict = backendConflict else { return }
        backendStatus = .recovering
        backendIssue = nil
        let controller = backendController
        let result = await Task.detached(priority: .userInitiated) {
            controller.terminateConflictAndRestart(conflict)
        }.value
        await handleLaunchResult(result)
    }

    private func connectToBackend() async throws {
        let identity = try await apiClient.fetchBackendIdentity()
        guard identity.service == "wecomcatch-gui", identity.apiVersion == "v1" else {
            throw BackendValidationError.incompatibleService
        }
        if let expectedVersion = Bundle.main.object(
            forInfoDictionaryKey: "WCGFullVersion"
        ) as? String,
        !expectedVersion.isEmpty,
        identity.appVersion != expectedVersion {
            throw BackendValidationError.incompatibleService
        }
        try await refreshDashboard()
        _ = backendController.adoptExistingBackend(pid: identity.pid)
    }

    /// 内置进程刚启动时做一次有界就绪等待；不会形成后台轮询。
    private func connectToStartingBackend() async -> Bool {
        let delays: [UInt64] = [80, 160, 320, 640, 1_000, 1_000]
        for delay in delays {
            try? await Task.sleep(nanoseconds: delay * 1_000_000)
            do {
                try await connectToBackend()
                markBackendRunning()
                return true
            } catch {
                continue
            }
        }
        return false
    }

    private func recoverBackend() async {
        backendStatus = .recovering
        backendIssue = nil
        backendConflict = nil
        let controller = backendController
        let result = await Task.detached(priority: .userInitiated) {
            controller.startBundledBackend()
        }.value
        await handleLaunchResult(result)
    }

    private func handleLaunchResult(_ result: BackendLaunchResult) async {
        switch result {
        case .started:
            backendConflict = nil
            if await connectToStartingBackend() { return }
            if !automaticRestartUsed {
                automaticRestartUsed = true
                let controller = backendController
                let retryResult = await Task.detached(priority: .userInitiated) {
                    controller.stop()
                    try? await Task.sleep(nanoseconds: 150_000_000)
                    return controller.startBundledBackend()
                }.value
                await handleLaunchResult(retryResult)
                return
            }
            backendIssue = BackendIssue(
                code: .backendExited,
                message: "本机服务未能完成启动，自动恢复已停止"
            )
            backendStatus = .error
        case .conflict(let conflict):
            backendIssue = nil
            backendConflict = conflict
            backendStatus = .error
        case .failed(let issue):
            backendConflict = nil
            backendIssue = issue
            backendStatus = issue.code == .bundledBackendMissing ? .stopped : .error
        }
    }

    private func recoverAfterUnexpectedExit() async {
        guard backendStatus == .running else { return }
        if automaticRestartUsed {
            backendIssue = BackendIssue(
                code: .backendExited,
                message: "本机服务再次意外退出，自动恢复已停止"
            )
            backendStatus = .error
            return
        }
        automaticRestartUsed = true
        await recoverBackend()
    }

    private func markBackendRunning() {
        backendIssue = nil
        backendConflict = nil
        backendStatus = .running
        startEventListener()
    }

    /// 显示一条 toast 通知，约 3.6 秒后自动清除
    func notify(_ message: String) {
        toastMessage = message
        toastTask?.cancel()
        let snapshot = message
        toastTask = Task { @MainActor [weak self] in
            try? await Task.sleep(nanoseconds: 3_600_000_000)
            if Task.isCancelled { return }
            if self?.toastMessage == snapshot {
                self?.toastMessage = nil
            }
        }
    }

    /// 同一数据库只允许一个流水线长操作；页面重建不会释放这个租约。
    func beginPipelineOperation(_ operation: String) -> Bool {
        guard activePipelineOperation == nil else { return false }
        activePipelineOperation = operation
        return true
    }

    func endPipelineOperation(_ operation: String) {
        if activePipelineOperation == operation {
            activePipelineOperation = nil
        }
    }

    /// 重新拉取 overview，并从同一响应更新后台任务，避免第二套原始 JSON 请求。
    @discardableResult
    func refreshBackgroundTasks() async -> Bool {
        do {
            try await refreshDashboard()
            return true
        } catch {
            return false
        }
    }

    /// 更新概览本体后，独立补充流水线、中转和异常指标。
    /// 任一附加指标失败都不覆盖已经成功加载的概览数据。
    func refreshDashboard() async throws {
        let overview = try await apiClient.fetchOverview()
        lastOverview = overview
        backgroundTasks = overview.tasks

        async let triageTask = apiClient.fetchTriageProgress()
        async let handoffTask = apiClient.fetchHandoff()
        async let exceptionsTask = apiClient.fetchExceptions(limit: 200)

        if let triage = try? await triageTask {
            let fallback = lastOverview?.pendingTriage ?? 0
            lastOverview?.pendingTriage = triage.pendingTriage ?? fallback
        }
        if let handoff = try? await handoffTask {
            lastOverview?.messagePackages = handoff.publishedCount
            lastOverview?.pendingHandoff = handoff.readyCount
        }
        if let exceptions = try? await exceptionsTask {
            lastOverview?.openExceptions = exceptions.total
        }
    }

    /// 启动 SSE 事件监听器，消费 task 事件并维护 backgroundTasks 前台状态。
    /// listenerTask 已存在时直接返回，避免重复订阅。
    func startEventListener() {
        guard listenerTask == nil else { return }
        let client = apiClient
        listenerTask = Task { @MainActor [weak self] in
            for await event in client.events() {
                if Task.isCancelled { return }
                guard let self else { return }
                self.handleServerEvent(event)
            }
        }
    }

    private func handleServerEvent(_ event: ServerEvent) {
        guard event.event == "task" else { return }
        guard let task = try? JSONDecoder().decode(TaskInfo.self, from: event.data) else { return }
        // 替换同 id 任务，最多保留 20 条
        var updated = [task] + backgroundTasks.filter { $0.id != task.id }
        if updated.count > 20 { updated = Array(updated.prefix(20)) }
        backgroundTasks = updated

        // 终态事件是刷新概览指标的明确触发点；不使用固定轮询，且只补一
        // 次后端快照，确保跨页任务结果能及时反映到概览和异常计数。
        if !["queued", "pending", "running"].contains(task.status) {
            Task { @MainActor [weak self] in
                try? await self?.refreshDashboard()
            }
        }
    }
}

enum BackendStatus: Equatable {
    case unknown
    case recovering
    case running
    case stopped  // 后端未启动，提示用户运行 make gui
    case error

    var label: String {
        switch self {
        case .unknown: "正在连接…"
        case .recovering: "正在恢复…"
        case .running: "已连接"
        case .stopped: "未启动"
        case .error: "连接异常"
        }
    }

    var isOnline: Bool { self == .running }
}

private enum BackendValidationError: Error {
    case incompatibleService
}

/// 11 个页面，处理流水线为一级导航（主工作流）
enum Page: String, CaseIterable, Identifiable {
    case overview
    case pipeline
    case sync
    case conversations
    case handoff
    case exceptions
    case summaries
    case reports
    case packages
    case settings
    case about

    var id: String { rawValue }

    var label: String {
        switch self {
        case .overview: "概览"
        case .pipeline: "处理流水线"
        case .sync: "同步与日志"
        case .conversations: "已归档会话"
        case .handoff: "中转包"
        case .exceptions: "异常中心"
        case .summaries: "摘要"
        case .reports: "报告"
        case .packages: "候选消息包"
        case .settings: "设置"
        case .about: "关于"
        }
    }

    var systemImage: String {
        switch self {
        case .overview: "house"
        case .pipeline: "flowchart.fill"
        case .sync: "arrow.triangle.2.circlepath"
        case .conversations: "message"
        case .handoff: "box"
        case .exceptions: "exclamationmark.triangle"
        case .summaries: "doc.text"
        case .reports: "chart.bar"
        case .packages: "shippingbox"
        case .settings: "gear"
        case .about: "info.circle"
        }
    }
}

struct RunningTaskInfo {
    let command: String
    let startedAt: Date
}
