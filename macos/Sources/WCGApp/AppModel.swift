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
    var coreLoadError: String?
    var agentActivity: AgentActivity?
    var agentNote = ""
    @ObservationIgnored nonisolated(unsafe) var agentMonitor: Task<Void, Never>?

    // 导航
    var currentPage: Page = .overview
    var pendingConversationID: String?
    var pendingMessageID: String?

    // 任务状态（P1 对接 SSE 后填充）
    var runningTask: RunningTaskInfo?

    // 通知与活动状态：跨页共享，由 SSE 事件流和各页操作更新
    var toastMessage: String?
    var backgroundTasks: [TaskInfo] = [] {
        didSet { scheduleActiveTaskWatchdog() }
    }
    var pipelineActivity: PipelineActivityInfo?
    var activePipelineOperation: String?
    var dashboardSupplementStatus = DashboardSupplementStatus()
    var dashboardExceptionSummary = DashboardExceptionSummary()
    var dashboardContext = DashboardContext()
    let draftWorkspace: DraftWorkspace
    let evidenceWorkspace: EvidenceWorkspace
    let localFilesWorkspace: LocalFilesWorkspace
    let reviewWorkflow: ReviewWorkflowWorkspace
    private(set) var idleSync: IdleSyncCoordinator!

    var globalActivity: PipelineActivityInfo? {
        if draftWorkspace.batchBusy {
            return PipelineActivityInfo(
                kind: "draft-fill",
                title: "填写反馈草稿",
                phase: draftWorkspace.progressText ?? "正在填写",
                progress: nil,
                etaSeconds: 0,
                startedAt: nil,
                controlsWeCom: true
            )
        }
        if let pipelineActivity { return pipelineActivity }
        guard let task = activeBackgroundTask else { return nil }
        return PipelineActivityInfo(
            kind: task.command,
            title: taskTitle(task.command),
            phase: task.phase,
            progress: task.progress.map { Double($0) / 100.0 },
            etaSeconds: 0,
            startedAt: nil,
            targetTitle: task.currentTargetTitle,
            controlsWeCom: task.controlsWeComWindow
        )
    }

    var globalActivityDestination: Page {
        if draftWorkspace.batchBusy { return .conversations }
        if pipelineActivity != nil { return .pipeline }
        switch activeBackgroundTask?.command {
        case "roster-gate", "triage-publish": return .pipeline
        case "summarize-batch", "semantic-index": return .summaries
        default: return .sync
        }
    }

    let apiClient: APIClient
    private let backendController: any BackendProcessControlling
    private let launchConfiguration: Result<BackendLaunchConfiguration, BackendIssue>
    private var automaticRestartUsed = false

    // SSE 监听任务句柄，避免重复启动
    // Handles are written on MainActor; deinit only cancels them after model release.
    @ObservationIgnored nonisolated(unsafe) private var listenerTask: Task<Void, Never>?
    @ObservationIgnored nonisolated(unsafe) private var toastTask: Task<Void, Never>?
    @ObservationIgnored nonisolated(unsafe) private var activeTaskWatchdog: Task<Void, Never>?
    private let activeTaskWatchdogDelayNanoseconds: UInt64

    deinit {
        agentMonitor?.cancel()
        listenerTask?.cancel()
        toastTask?.cancel()
        activeTaskWatchdog?.cancel()
    }

    init(
        baseURL: URL? = nil,
        environment: [String: String] = ProcessInfo.processInfo.environment,
        backendController: any BackendProcessControlling = BackendProcessController.shared,
        activeTaskWatchdogDelayNanoseconds: UInt64 = 12_000_000_000,
        bundleInfo: [String: Any] = Bundle.main.infoDictionary ?? [:],
        bundleIdentifier: String? = Bundle.main.bundleIdentifier
    ) {
        let configuration: Result<BackendLaunchConfiguration, BackendIssue>
        do {
            configuration = .success(try BackendLaunchConfiguration.resolve(
                info: bundleInfo, bundleIdentifier: bundleIdentifier
            ))
        } catch let issue as BackendIssue {
            configuration = .failure(issue)
        } catch {
            configuration = .failure(BackendIssue(code: .previewConfigurationInvalid, message: "预览配置无效"))
        }
        self.launchConfiguration = configuration
        let resolvedBaseURL: URL
        switch configuration {
        case .success(let settings) where settings.preview:
            resolvedBaseURL = URL(string: "http://127.0.0.1:\(settings.port)")!
        case .success:
            resolvedBaseURL = baseURL ?? Self.resolveAPIBaseURL(environment: environment)
        case .failure:
            resolvedBaseURL = URL(string: "http://127.0.0.1:0")!
        }
        self.apiBaseURL = resolvedBaseURL
        self.apiClient = APIClient(baseURL: resolvedBaseURL)
        self.draftWorkspace = DraftWorkspace(apiClient: self.apiClient)
        self.evidenceWorkspace = EvidenceWorkspace(apiClient: self.apiClient)
        self.localFilesWorkspace = LocalFilesWorkspace(api: self.apiClient)
        self.reviewWorkflow = ReviewWorkflowWorkspace(api: self.apiClient)
        self.backendController = backendController
        self.activeTaskWatchdogDelayNanoseconds = max(
            10_000_000,
            activeTaskWatchdogDelayNanoseconds
        )
        let isPreview: Bool
        if case .success(let settings) = configuration {
            isPreview = settings.preview
        } else {
            isPreview = false
        }
        self.idleSync = IdleSyncCoordinator(
            driver: AppIdleSyncDriver(appModel: self),
            isPreviewMode: isPreview
        )
        draftWorkspace.notify = { [weak self] message in self?.notify(message) }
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
        if case .failure(let issue) = launchConfiguration {
            backendStatus = .error
            backendIssue = issue
            return
        }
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
        let settings = try launchConfiguration.get()
        let identity = try await apiClient.fetchBackendIdentity()
        guard identity.matchesPreviewMode(settings.preview), identity.service == "wecomcatch-gui", identity.apiVersion == "v1" else {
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
    func refreshCoreOverview() async throws -> OverviewData {
        do {
            let overview = try await apiClient.fetchOverview()
            lastOverview = overview
            backgroundTasks = overview.tasks
            coreLoadError = nil
            return overview
        } catch {
            coreLoadError = error.localizedDescription
            throw error
        }
    }

    @discardableResult
    func refreshBackgroundTasks() async -> Bool {
        do {
            _ = try await refreshCoreOverview()
            return true
        } catch {
            return false
        }
    }

    func trackBackgroundTask(_ task: TaskInfo) {
        var updated = [task] + backgroundTasks.filter { $0.id != task.id }
        if updated.count > 20 { updated = Array(updated.prefix(20)) }
        backgroundTasks = updated
    }

    @discardableResult
    func stopBackgroundTask(_ task: TaskInfo) async -> Bool {
        guard task.canStop else { return false }
        do {
            trackBackgroundTask(try await apiClient.stopTask(taskId: task.id))
            notify("已请求在安全检查点停止任务")
            return true
        } catch {
            notify(error.localizedDescription)
            return false
        }
    }

    /// 启动推荐扫描；推荐接口不可用时安全回退为完整扫描。
    @discardableResult
    func startRecommendedSync() async -> Bool {
        let mode: String
        do {
            let recommendation = try await apiClient.fetchScanRecommendation()
            mode = recommendation.recommendedMode
        } catch {
            mode = "full"
            notify("扫描建议暂不可用，已安全选择完整扫描")
        }
        do {
            let task = try await apiClient.startTask(command: "sync-start", scanMode: mode)
            backgroundTasks = [task] + backgroundTasks.filter { $0.id != task.id }
            currentPage = .sync
            notify(mode == "quick" ? "已启动快速增量同步" : "已启动完整概览同步")
            return true
        } catch {
            notify(error.localizedDescription)
            return false
        }
    }

    /// 显式按指定模式（quick / full）启动同步，不强制切换或弹出主窗口（供菜单栏直达使用）。
    @discardableResult
    func startSync(scanMode: String) async -> Bool {
        guard backendStatus == .running else {
            notify("本机后端尚未就绪，请稍候重试")
            return false
        }
        guard !backgroundTasks.contains(where: { $0.isActive && $0.command == "sync-start" }) else {
            notify("已有同步任务正在运行")
            return false
        }
        do {
            let task = try await apiClient.startTask(command: "sync-start", scanMode: scanMode)
            backgroundTasks = [task] + backgroundTasks.filter { $0.id != task.id }
            notify(scanMode == "quick" ? "已启动快速同步" : "已启动完整同步")
            return true
        } catch {
            notify(error.localizedDescription)
            return false
        }
    }

    /// 更新概览本体后，独立补充流水线、中转和异常指标。
    /// 任一附加指标失败都不覆盖已经成功加载的概览数据。
    func refreshDashboard() async throws {
        _ = try await refreshCoreOverview()
        dashboardSupplementStatus = DashboardSupplementStatus()
        dashboardExceptionSummary = DashboardExceptionSummary()

        async let triageTask = apiClient.fetchTriageProgress()
        async let handoffTask = apiClient.fetchHandoff()
        async let exceptionsTask = apiClient.fetchExceptions(limit: 200)

        if let triage = try? await triageTask {
            let fallback = lastOverview?.pendingTriage ?? 0
            lastOverview?.pendingTriage = triage.pendingTriage ?? fallback
            dashboardSupplementStatus.triageLoaded = true
            if let sourceID = triage.sourceId, !sourceID.isEmpty {
                dashboardContext.sourceID = sourceID
            }
        }
        if let handoff = try? await handoffTask {
            lastOverview?.messagePackages = handoff.publishedCount
            lastOverview?.pendingHandoff = handoff.readyCount
            dashboardSupplementStatus.handoffLoaded = true
            if let root = handoff.root, !root.isEmpty {
                dashboardContext.handoffRoot = root
            }
        }
        if let exceptions = try? await exceptionsTask {
            let summary = DashboardExceptionSummary(counts: exceptions.counts)
            dashboardExceptionSummary = summary
            lastOverview?.openExceptions = summary.actionableCount
            dashboardSupplementStatus.exceptionsLoaded = true
        }
    }

    private var activeBackgroundTask: TaskInfo? {
        backgroundTasks.first(where: \.isActive)
    }

    private func taskTitle(_ command: String) -> String {
        switch command {
        case "sync-start": "正在同步企微归档"
        case "export": "正在导出本地归档"
        case "roster-gate": "正在建立确定性初筛队列"
        case "triage-publish": "正在筛选并发布中转包"
        case "summarize-batch": "正在生成增量摘要"
        default: "后台任务正在运行"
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

    /// 活跃任务正常收到事件时，这个一次性检查会被不断重排而不会发请求。
    /// 只有任务状态超过阈值没有变化时，才重连事件流并补一份权威快照。
    /// 这让 SSE 静默失活可以自愈，同时避免常驻固定轮询。
    private func scheduleActiveTaskWatchdog() {
        activeTaskWatchdog?.cancel()
        guard let activeTask = activeBackgroundTask else {
            activeTaskWatchdog = nil
            return
        }
        let snapshot = ActiveTaskFreshnessSnapshot(task: activeTask)
        let delay = activeTaskWatchdogDelayNanoseconds
        activeTaskWatchdog = Task { @MainActor [weak self] in
            do {
                try await Task.sleep(nanoseconds: delay)
            } catch {
                return
            }
            guard let self,
                  let current = self.activeBackgroundTask,
                  ActiveTaskFreshnessSnapshot(task: current) == snapshot
            else { return }
            self.restartEventListener()
            _ = await self.refreshBackgroundTasks()
        }
    }

    private func restartEventListener() {
        listenerTask?.cancel()
        listenerTask = nil
        startEventListener()
    }

    private func handleServerEvent(_ event: ServerEvent) {
        if event.event == "task-removed",
           let payload = try? JSONDecoder().decode(TaskRemovalEvent.self, from: event.data) {
            backgroundTasks.removeAll { $0.id == payload.id }
            return
        }
        guard event.event == "task" else { return }
        guard let task = try? JSONDecoder().decode(TaskInfo.self, from: event.data) else { return }
        let wasActive = backgroundTasks.first(where: { $0.id == task.id })?.isActive ?? false
        // 替换同 id 任务，最多保留 20 条
        var updated = [task] + backgroundTasks.filter { $0.id != task.id }
        if updated.count > 20 { updated = Array(updated.prefix(20)) }
        backgroundTasks = updated

        // 终态事件是刷新概览指标的明确触发点；不使用固定轮询，且只补一
        // 次后端快照，确保跨页任务结果能及时反映到概览和异常计数。
        if !task.isActive {
            if wasActive || task.command == "draft-fill" {
                let isSuccess = task.status == "completed"
                let detail: String
                if task.command == "draft-fill" {
                    detail = isSuccess ? "已填入(未发送)" : "部分需处理"
                } else if task.status == "stopped" {
                    detail = "已停止"
                } else {
                    detail = isSuccess ? "已完成" : "需检查"
                }
                WCGIslandOverlay.shared.showCompletion(
                    title: task.displayTitle,
                    detail: detail,
                    isSuccess: isSuccess
                )
            }
            idleSync.notifyTaskFinished(taskId: task.id, isSyncTask: task.command == "sync-start")
            Task { @MainActor [weak self] in
                do {
                    try await self?.refreshDashboard()
                } catch {
                    self?.coreLoadError = error.localizedDescription
                }
            }
        }
    }
}

private struct TaskRemovalEvent: Decodable {
    let id: String
}

private struct ActiveTaskFreshnessSnapshot: Equatable {
    let id: String
    let status: String
    let phase: String?
    let currentTargetTitle: String?
    let progress: Int?
    let completedCount: Int?
    let failedCount: Int?
    let remainingCount: Int?
    let checkpointCount: Int?
    let pageCount: Int?
    let gatedCount: Int?
    let publishedCount: Int?
    let attentionCount: Int?
    let stopRequested: Bool?

    init(task: TaskInfo) {
        id = task.id
        status = task.status
        phase = task.phase
        currentTargetTitle = task.currentTargetTitle
        progress = task.progress
        completedCount = task.completedCount
        failedCount = task.failedCount
        remainingCount = task.remainingCount
        checkpointCount = task.checkpointCount
        pageCount = task.pageCount
        gatedCount = task.gatedCount
        publishedCount = task.publishedCount
        attentionCount = task.attentionCount ?? task.needsAttentionCount
        stopRequested = task.stopRequested
    }
}

struct DashboardSupplementStatus: Equatable {
    var triageLoaded = false
    var handoffLoaded = false
    var exceptionsLoaded = false
}

enum DashboardExceptionLevel: Equatable {
    case none
    case actionable
    case blocking
}

struct DashboardExceptionSummary: Equatable {
    let needsHuman: Int
    let retryable: Int
    let trash: Int
    let systemBlocking: Int

    init(counts: [String: Int] = [:]) {
        needsHuman = max(0, counts["needs_human"] ?? 0)
        retryable = max(0, counts["retryable"] ?? 0)
        trash = max(0, counts["trash"] ?? 0)
        systemBlocking = max(0, counts["system_blocking"] ?? 0)
    }

    var actionableCount: Int {
        needsHuman + retryable + systemBlocking
    }

    var level: DashboardExceptionLevel {
        if systemBlocking > 0 { return .blocking }
        if actionableCount > 0 { return .actionable }
        return .none
    }
}

struct DashboardContext: Equatable {
    var sourceID: String?
    var handoffRoot: String?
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

/// 主导航只显示五个根页面；其余页面由根页面内的明确入口打开。
enum Page: String, CaseIterable, Identifiable {
    case overview
    case pipeline
    case sync
    case conversations
    case handoff
    case exceptions
    case summaries
    case search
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
        case .summaries: "摘要（实验）"
        case .search: "搜索（实验）"
        case .reports: "报告（实验）"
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
        case .search: "magnifyingglass"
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
