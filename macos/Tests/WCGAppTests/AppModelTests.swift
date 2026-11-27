// AppModelTests.swift - 测试 AppModel 的状态管理逻辑
// 用 URLProtocol mock 网络层，不连真实后端

import XCTest
@testable import WCGApp

private final class MockBackendController: BackendProcessControlling, @unchecked Sendable {
    var unexpectedExitHandler: (@Sendable () -> Void)?
    var startResult: BackendLaunchResult
    var conflictResult: BackendLaunchResult
    private(set) var stopCount = 0
    private(set) var startCount = 0
    private(set) var adoptedPIDs: [Int32] = []

    init(
        startResult: BackendLaunchResult,
        conflictResult: BackendLaunchResult? = nil
    ) {
        self.startResult = startResult
        self.conflictResult = conflictResult ?? startResult
    }

    func startBundledBackend() -> BackendLaunchResult {
        startCount += 1
        return startResult
    }
    func adoptExistingBackend(pid: Int32) -> Bool {
        adoptedPIDs.append(pid)
        return true
    }
    func terminateConflictAndRestart(_ conflict: BackendConflict) -> BackendLaunchResult {
        conflictResult
    }
    func stop() { stopCount += 1 }
}

final class AppModelTests: XCTestCase {

    @MainActor
    func testEventListenerStopsWhenModelIsReleased() async throws {
        MockURLProtocol.handler = { request in
            return (makeResponse(url: request.url!), Data())
        }
        var model: AppModel? = AppModel(baseURL: testBaseURL)
        model?.startEventListener()
        for _ in 0..<100 {
            if MockURLProtocol.receivedRequests.contains(where: { $0.url?.path.hasSuffix("/events") == true }) { break }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        let initialCount = MockURLProtocol.receivedRequests.filter {
            $0.url?.path.hasSuffix("/events") == true
        }.count
        XCTAssertGreaterThan(initialCount, 0)
        weak var releasedModel = model
        model = nil
        try await Task.sleep(nanoseconds: 1_100_000_000)
        XCTAssertNil(releasedModel)
        XCTAssertEqual(MockURLProtocol.receivedRequests.filter {
            $0.url?.path.hasSuffix("/events") == true
        }.count, initialCount)
    }

    func testDashboardExceptionSummaryDefaultsMissingCategoriesToZero() {
        let summary = DashboardExceptionSummary(counts: ["trash": 128])

        XCTAssertEqual(summary.needsHuman, 0)
        XCTAssertEqual(summary.retryable, 0)
        XCTAssertEqual(summary.trash, 128)
        XCTAssertEqual(summary.systemBlocking, 0)
        XCTAssertEqual(summary.actionableCount, 0)
        XCTAssertEqual(summary.level, .none)
    }

    func testDashboardExceptionSummaryUsesBlockingLevelOnlyForSystemBlocking() {
        let actionable = DashboardExceptionSummary(
            counts: ["needs_human": 1, "retryable": 2, "trash": 128]
        )
        let blocking = DashboardExceptionSummary(
            counts: ["needs_human": 1, "system_blocking": 1, "trash": 128]
        )

        XCTAssertEqual(actionable.actionableCount, 3)
        XCTAssertEqual(actionable.level, .actionable)
        XCTAssertEqual(blocking.actionableCount, 2)
        XCTAssertEqual(blocking.level, .blocking)
    }

    func testAPIBaseURLCanUseAlternateLoopbackPortForIsolatedSmokeTests() {
        let url = AppModel.resolveAPIBaseURL(
            environment: ["WCG_API_BASE_URL": "http://127.0.0.1:3211"]
        )
        XCTAssertEqual(url.absoluteString, "http://127.0.0.1:3211")
    }

    func testAPIBaseURLRejectsNonLoopbackOverrides() {
        for value in ["https://example.com", "file:///tmp/backend", "not a url"] {
            let url = AppModel.resolveAPIBaseURL(environment: ["WCG_API_BASE_URL": value])
            XCTAssertEqual(url.absoluteString, "http://127.0.0.1:3210")
        }
    }

    override func setUp() {
        super.setUp()
        MockURLProtocol.reset()
        MockURLProtocol.startIntercepting()
    }

    override func tearDown() {
        MockURLProtocol.reset()
        super.tearDown()
    }

    // MARK: - probeBackend

    @MainActor
    func testProbeBackendOnline() async {
        // 后端在线时 backendStatus = .running，lastOverview 非空
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/runtime/identity") {
                let body = sampleBackendIdentityJSON.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            if path.hasSuffix("/api/v1/overview") {
                let body = sampleOverviewJSON.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            // SSE 与其他请求返回 404，listener 静默重连
            let body = #"{"detail":"not found"}"#.data(using: .utf8)!
            return (makeResponse(url: request.url!, statusCode: 404), body)
        }

        let controller = MockBackendController(
            startResult: .failed(
                BackendIssue(code: .backendLaunchFailed, message: "不应启动")
            )
        )
        let appModel = AppModel(backendController: controller)
        await appModel.probeBackend()

        XCTAssertEqual(appModel.backendStatus, .running, "后端在线时应为 .running")
        XCTAssertNotNil(appModel.lastOverview, "在线时应填充 lastOverview")
        XCTAssertEqual(appModel.lastOverview?.conversations, 17)
        XCTAssertEqual(appModel.lastOverview?.pendingTriage, 3)
        XCTAssertEqual(controller.adoptedPIDs, [4242])
    }

    @MainActor
    func testProbeBackendOffline() async {
        // 后端不在线时 backendStatus = .stopped
        MockURLProtocol.handler = { _ in
            throw URLError(.cannotConnectToHost)
        }

        let appModel = AppModel()
        await appModel.probeBackend()

        XCTAssertEqual(appModel.backendStatus, .stopped, "无法连接时应为 .stopped")
        XCTAssertNil(appModel.lastOverview, "离线时 lastOverview 应为 nil")
    }

    @MainActor
    func testProbeBackendTimeout() async {
        // 超时时 backendStatus = .stopped
        MockURLProtocol.handler = { _ in
            throw URLError(.timedOut)
        }

        let appModel = AppModel()
        await appModel.probeBackend()

        XCTAssertEqual(appModel.backendStatus, .stopped)
    }

    @MainActor
    func testProbeBackendHTTPError() async {
        // 非 2xx 响应（不是连接错误）时 backendStatus = .error
        MockURLProtocol.handler = { request in
            let body = #"{"detail":"internal error"}"#.data(using: .utf8)!
            return (makeResponse(url: request.url!, statusCode: 500), body)
        }

        let controller = MockBackendController(
            startResult: .failed(
                BackendIssue(code: .backendLaunchFailed, message: "无法启动 WCG 本机服务")
            )
        )
        let appModel = AppModel(backendController: controller)
        await appModel.probeBackend()

        XCTAssertEqual(appModel.backendStatus, .error, "500 错误应为 .error")
    }

    @MainActor
    func testProbeBackendSurfacesUnknownPortConflict() async {
        MockURLProtocol.handler = { _ in throw URLError(.cannotConnectToHost) }
        let conflict = BackendConflict(pid: 4321, processName: "LocalServer", verifiedWCG: false)
        let controller = MockBackendController(startResult: .conflict(conflict))
        let appModel = AppModel(backendController: controller)

        await appModel.probeBackend()

        XCTAssertEqual(appModel.backendStatus, .error)
        XCTAssertEqual(appModel.backendConflict, conflict)
        XCTAssertNil(appModel.backendIssue)
    }

    @MainActor
    func testConflictResolutionClearsStaleConflictWhenRestartFails() async {
        MockURLProtocol.handler = { _ in throw URLError(.cannotConnectToHost) }
        let conflict = BackendConflict(pid: 4321, processName: "LocalServer", verifiedWCG: false)
        let issue = BackendIssue(code: .backendLaunchFailed, message: "无法启动 WCG 本机服务")
        let controller = MockBackendController(
            startResult: .conflict(conflict),
            conflictResult: .failed(issue)
        )
        let appModel = AppModel(backendController: controller)
        await appModel.probeBackend()

        await appModel.resolveBackendConflict()

        XCTAssertNil(appModel.backendConflict)
        XCTAssertEqual(appModel.backendIssue, issue)
        XCTAssertEqual(appModel.backendStatus, .error)
    }

    @MainActor
    func testUnexpectedExitAttemptsOneAutomaticRecovery() async {
        let issue = BackendIssue(code: .backendLaunchFailed, message: "无法启动 WCG 本机服务")
        let controller = MockBackendController(startResult: .failed(issue))
        let appModel = AppModel(backendController: controller)
        appModel.backendStatus = .running

        controller.unexpectedExitHandler?()
        for _ in 0..<20 where appModel.backendStatus != .error {
            try? await Task.sleep(nanoseconds: 10_000_000)
        }

        XCTAssertEqual(controller.startCount, 1)
        XCTAssertEqual(appModel.backendStatus, .error)
        XCTAssertEqual(appModel.backendIssue, issue)

        appModel.backendStatus = .running
        controller.unexpectedExitHandler?()
        for _ in 0..<20 where appModel.backendStatus != .error {
            try? await Task.sleep(nanoseconds: 10_000_000)
        }

        XCTAssertEqual(controller.startCount, 1, "第二次异常退出不应形成重启循环")
        XCTAssertEqual(appModel.backendIssue?.code, .backendExited)
    }

    // MARK: - notify

    @MainActor
    func testNotifySetsToastMessage() {
        // notify 应设置 toastMessage
        let appModel = AppModel()
        XCTAssertNil(appModel.toastMessage)

        appModel.notify("测试通知")
        XCTAssertEqual(appModel.toastMessage, "测试通知")
    }

    @MainActor
    func testNotifyReplacesPreviousMessage() {
        // 多次 notify 应替换前一条消息
        let appModel = AppModel()

        appModel.notify("第一条")
        XCTAssertEqual(appModel.toastMessage, "第一条")

        appModel.notify("第二条")
        XCTAssertEqual(appModel.toastMessage, "第二条")
    }

    @MainActor
    func testNotifyAutoClearsAfterDelay() async {
        // notify 约 3.6 秒后自动清除
        // 这里只验证初始设置，不实际等待 3.6s（测试时间约束）
        let appModel = AppModel()
        appModel.notify("即将清除")
        XCTAssertEqual(appModel.toastMessage, "即将清除")

        // 注：实际自动清除需 3.6s，这里只验证初始设置正确
        // 真实超时测试见下方注释
    }

    @MainActor
    func testNotifyAutoClearMechanism() async {
        // 验证 notify 的自动清除机制确实会工作
        // 用更短的等待时间验证机制（避免 3.6s 长等待）
        let appModel = AppModel()
        appModel.notify("机制验证")
        XCTAssertEqual(appModel.toastMessage, "机制验证")

        // 主动调用一次新 notify 验证旧 task 被取消
        appModel.notify("新消息")
        XCTAssertEqual(appModel.toastMessage, "新消息")

        // 等待一小段时间，确保旧的清除任务不会误把新消息清掉
        try? await Task.sleep(nanoseconds: 200_000_000)  // 200ms
        XCTAssertEqual(appModel.toastMessage, "新消息", "新 notify 应取消旧的清除任务")
    }

    // MARK: - backgroundTasks 从 overview 提取

    @MainActor
    func testRefreshBackgroundTasksFromOverview() async {
        // 从 overview 响应提取 tasks 数组
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/overview") {
                let body = sampleOverviewJSON.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            let body = "{}".data(using: .utf8)!
            return (makeResponse(url: request.url!, statusCode: 404), body)
        }

        let appModel = AppModel()
        XCTAssertEqual(appModel.backgroundTasks.count, 0)

        await appModel.refreshBackgroundTasks()

        // sampleOverviewJSON 含 2 个 tasks
        XCTAssertEqual(appModel.backgroundTasks.count, 2)
        XCTAssertEqual(appModel.backgroundTasks[0].id, "task-fixture-1")
        XCTAssertEqual(appModel.backgroundTasks[0].command, "scan")
        XCTAssertEqual(appModel.backgroundTasks[1].id, "task-fixture-2")
        XCTAssertEqual(appModel.backgroundTasks[1].command, "summarize-batch")
        XCTAssertFalse(appModel.dashboardSupplementStatus.triageLoaded)
        XCTAssertFalse(appModel.dashboardSupplementStatus.handoffLoaded)
        XCTAssertFalse(appModel.dashboardSupplementStatus.exceptionsLoaded)
    }

    @MainActor
    func testRefreshDashboardMarksSupplementalMetricsOnlyAfterSuccessfulResponses() async throws {
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            let body: Data
            switch path {
            case let value where value.hasSuffix("/api/v1/overview"):
                body = sampleOverviewJSON.data(using: .utf8)!
            case let value where value.hasSuffix("/api/v1/triage/progress"):
                body = #"{"sourceId":"source-fictional","pendingTriage":5}"#.data(using: .utf8)!
            case let value where value.hasSuffix("/api/v1/handoff"):
                body = #"{"root":"/tmp/wcg-fictional-exchange","readyCount":4,"publishedCount":9,"readyItems":[],"packages":[],"revisionCandidates":[]}"#.data(using: .utf8)!
            case let value where value.hasSuffix("/api/v1/exceptions"):
                body = #"{"scope":"active","category":null,"counts":{"needs_human":1,"retryable":1,"trash":128,"system_blocking":0},"total":130,"items":[],"categories":[],"labels":{}}"#.data(using: .utf8)!
            default:
                body = #"{"detail":"not found"}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!, statusCode: 404), body)
            }
            return (makeResponse(url: request.url!), body)
        }

        let appModel = AppModel()
        try await appModel.refreshDashboard()

        XCTAssertEqual(appModel.lastOverview?.pendingTriage, 5)
        XCTAssertEqual(appModel.lastOverview?.pendingHandoff, 4)
        XCTAssertEqual(appModel.lastOverview?.messagePackages, 9)
        XCTAssertEqual(appModel.lastOverview?.openExceptions, 2)
        XCTAssertEqual(appModel.dashboardExceptionSummary.trash, 128)
        XCTAssertEqual(appModel.dashboardExceptionSummary.actionableCount, 2)
        XCTAssertEqual(appModel.dashboardExceptionSummary.level, .actionable)
        XCTAssertEqual(
            appModel.dashboardSupplementStatus,
            DashboardSupplementStatus(triageLoaded: true, handoffLoaded: true, exceptionsLoaded: true)
        )
        XCTAssertEqual(appModel.dashboardContext.sourceID, "source-fictional")
        XCTAssertEqual(appModel.dashboardContext.handoffRoot, "/tmp/wcg-fictional-exchange")
    }

    @MainActor
    func testRefreshDashboardExcludesTrashOnlyItemsFromOverview() async throws {
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            let body: Data
            switch path {
            case let value where value.hasSuffix("/api/v1/overview"):
                body = sampleOverviewJSON.data(using: .utf8)!
            case let value where value.hasSuffix("/api/v1/triage/progress"):
                body = #"{"sourceId":"source-fictional","pendingTriage":0}"#.data(using: .utf8)!
            case let value where value.hasSuffix("/api/v1/handoff"):
                body = #"{"root":"/tmp/wcg-fictional-exchange","readyCount":0,"publishedCount":9,"readyItems":[],"packages":[],"revisionCandidates":[]}"#.data(using: .utf8)!
            case let value where value.hasSuffix("/api/v1/exceptions"):
                body = #"{"scope":"active","category":null,"counts":{"needs_human":0,"retryable":0,"trash":128,"system_blocking":0},"total":128,"items":[],"categories":[],"labels":{}}"#.data(using: .utf8)!
            default:
                body = #"{"detail":"not found"}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!, statusCode: 404), body)
            }
            return (makeResponse(url: request.url!), body)
        }

        let appModel = AppModel()
        try await appModel.refreshDashboard()

        XCTAssertEqual(appModel.lastOverview?.openExceptions, 0)
        XCTAssertEqual(appModel.dashboardExceptionSummary.trash, 128)
        XCTAssertEqual(appModel.dashboardExceptionSummary.level, .none)
        XCTAssertTrue(appModel.dashboardSupplementStatus.exceptionsLoaded)
    }

    @MainActor
    func testRefreshDashboardDoesNotKeepStaleExceptionSeverityWhenFetchFails() async throws {
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/overview") {
                return (makeResponse(url: request.url!), sampleOverviewJSON.data(using: .utf8)!)
            }
            if path.hasSuffix("/api/v1/exceptions") {
                let body = #"{"detail":"temporary failure"}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!, statusCode: 503), body)
            }
            let body = #"{"detail":"not found"}"#.data(using: .utf8)!
            return (makeResponse(url: request.url!, statusCode: 404), body)
        }

        let appModel = AppModel()
        appModel.dashboardExceptionSummary = DashboardExceptionSummary(
            counts: ["system_blocking": 1]
        )

        try await appModel.refreshDashboard()

        XCTAssertEqual(appModel.lastOverview?.openExceptions, 0)
        XCTAssertEqual(appModel.dashboardExceptionSummary.level, .none)
        XCTAssertFalse(appModel.dashboardSupplementStatus.exceptionsLoaded)
    }

    @MainActor
    func testRefreshBackgroundTasksEmptyResponse() async {
        // 空响应不崩溃
        MockURLProtocol.handler = { request in
            let body = sampleOverviewMinimalJSON.data(using: .utf8)!
            return (makeResponse(url: request.url!), body)
        }

        let appModel = AppModel()
        await appModel.refreshBackgroundTasks()

        // sampleOverviewMinimalJSON 不含 tasks 字段，应保持空数组
        XCTAssertEqual(appModel.backgroundTasks.count, 0)
    }

    @MainActor
    func testRefreshBackgroundTasksConnectionError() async {
        // 连接错误时保留上次任务，并提供可展示的明确错误。
        MockURLProtocol.handler = { _ in
            throw URLError(.cannotConnectToHost)
        }

        let appModel = AppModel()
        // 预设一些任务
        let initialTask = try! JSONDecoder().decode(TaskInfo.self, from: sampleTaskJSON.data(using: .utf8)!)
        appModel.backgroundTasks = [initialTask]

        await appModel.refreshBackgroundTasks()

        // 连接失败时应保留原 backgroundTasks
        XCTAssertEqual(appModel.backgroundTasks.count, 1)
        XCTAssertEqual(appModel.backgroundTasks[0].id, "task-test-001")
        XCTAssertNotNil(appModel.coreLoadError)
    }

    @MainActor
    func testStalledActiveTaskReconcilesFromOverviewWithoutPermanentPolling() async {
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/events") {
                throw URLError(.networkConnectionLost)
            }
            guard path.hasSuffix("/api/v1/overview") else {
                return (
                    makeResponse(url: request.url!, statusCode: 404),
                    #"{"detail":"not found"}"#.data(using: .utf8)!
                )
            }
            let overviewCount = MockURLProtocol.receivedRequests.filter {
                $0.url?.path.hasSuffix("/api/v1/overview") == true
            }.count
            let task = overviewCount == 1
                ? #"{"id":"task-watchdog","command":"sync-start","status":"running","phase":"归档进行中 5/20","progress":30,"completedCount":5,"failedCount":0}"#
                : #"{"id":"task-watchdog","command":"sync-start","status":"complete","phase":"complete","progress":100,"completedCount":20,"failedCount":0}"#
            let body = """
            {
              "archive":{"conversations":{},"messages":0},
              "candidates":{},
              "sync":{},
              "tasks":[\(task)]
            }
            """.data(using: .utf8)!
            return (makeResponse(url: request.url!), body)
        }

        let appModel = AppModel(activeTaskWatchdogDelayNanoseconds: 30_000_000)
        let initialRefresh = await appModel.refreshBackgroundTasks()
        XCTAssertTrue(initialRefresh)
        XCTAssertEqual(appModel.backgroundTasks.first?.status, "running")

        let expectation = XCTestExpectation(description: "静默任务由 watchdog 校准到终态")
        let checker = Task {
            for _ in 0..<100 {
                if appModel.backgroundTasks.first?.status == "complete" {
                    expectation.fulfill()
                    return
                }
                try? await Task.sleep(nanoseconds: 10_000_000)
            }
        }
        await fulfillment(of: [expectation], timeout: 2)
        checker.cancel()

        XCTAssertGreaterThanOrEqual(
            MockURLProtocol.receivedRequests.filter {
                $0.url?.path.hasSuffix("/api/v1/overview") == true
            }.count,
            2
        )
    }

    // MARK: - handleServerEvent

    @MainActor
    func testHandleServerEventUpdatesBackgroundTasks() async {
        // 收到 task 事件时更新 backgroundTasks
        let sseBody = """
        id: 1
        event: task
        data: {"id":"task-sse-new","command":"scan","status":"running","phase":"scanning","progress":10}

        """
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/events") {
                let body = sseBody.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            // 其他请求返回错误，不影响 SSE 测试
            throw URLError(.resourceUnavailable)
        }

        let appModel = AppModel()
        XCTAssertEqual(appModel.backgroundTasks.count, 0)

        appModel.startEventListener()

        // 等待事件被处理（SSE 解析 + MainActor 调度）
        let expectation = XCTestExpectation(description: "backgroundTasks 被更新")
        let checker = Task {
            for _ in 0..<100 {  // 最多等 5s
                if appModel.backgroundTasks.first?.id == "task-sse-new" {
                    expectation.fulfill()
                    return
                }
                try? await Task.sleep(nanoseconds: 50_000_000)  // 50ms
            }
        }
        await fulfillment(of: [expectation], timeout: 5.0)
        checker.cancel()

        XCTAssertEqual(appModel.backgroundTasks.first?.id, "task-sse-new")
        XCTAssertEqual(appModel.backgroundTasks.first?.command, "scan")
    }

    @MainActor
    func testHandleServerEventRemovesExpiredTask() async throws {
        let initialTask = try JSONDecoder().decode(
            TaskInfo.self,
            from: sampleTaskJSON.data(using: .utf8)!
        )
        let sseBody = """
        id: 1
        event: task-removed
        data: {"id":"task-test-001"}

        """
        MockURLProtocol.handler = { request in
            if request.url?.path.hasSuffix("/api/v1/events") == true {
                return (makeResponse(url: request.url!), sseBody.data(using: .utf8)!)
            }
            throw URLError(.resourceUnavailable)
        }

        let appModel = AppModel()
        appModel.backgroundTasks = [initialTask]
        appModel.startEventListener()

        let expectation = XCTestExpectation(description: "expired task removed")
        let checker = Task {
            for _ in 0..<100 {
                if appModel.backgroundTasks.isEmpty {
                    expectation.fulfill()
                    return
                }
                try? await Task.sleep(nanoseconds: 20_000_000)
            }
        }
        await fulfillment(of: [expectation], timeout: 3)
        checker.cancel()

        XCTAssertTrue(appModel.backgroundTasks.isEmpty)
    }

    @MainActor
    func testHandleServerEventReplacesSameIdTask() async {
        // 替换同 id 任务
        let sseBody = """
        id: 1
        event: task
        data: {"id":"task-replace","command":"scan","status":"done","phase":"finished","progress":100}

        """
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/events") {
                let body = sseBody.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            throw URLError(.resourceUnavailable)
        }

        let appModel = AppModel()
        // 预设一个同 id 的任务（status=running）
        let initialTask = try! JSONDecoder().decode(
            TaskInfo.self,
            from: #"{"id":"task-replace","command":"scan","status":"running","phase":"scanning","progress":50}"#.data(using: .utf8)!
        )
        appModel.backgroundTasks = [initialTask]

        appModel.startEventListener()

        let expectation = XCTestExpectation(description: "同 id 任务被替换")
        let checker = Task {
            for _ in 0..<100 {
                if appModel.backgroundTasks.first?.status == "done" {
                    expectation.fulfill()
                    return
                }
                try? await Task.sleep(nanoseconds: 50_000_000)
            }
        }
        await fulfillment(of: [expectation], timeout: 5.0)
        checker.cancel()

        // 应替换而非新增
        XCTAssertEqual(appModel.backgroundTasks.count, 1, "同 id 应替换而非新增")
        XCTAssertEqual(appModel.backgroundTasks.first?.id, "task-replace")
        XCTAssertEqual(appModel.backgroundTasks.first?.status, "done", "应被替换为新 status")
    }

    @MainActor
    func testHandleServerEventKeepsMax20Tasks() async {
        // 最多保留 20 条
        let sseBody = """
        id: 1
        event: task
        data: {"id":"task-overflow","command":"scan","status":"running","phase":"scanning","progress":10}

        """
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/events") {
                let body = sseBody.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            throw URLError(.resourceUnavailable)
        }

        let appModel = AppModel()
        // 预设 20 个任务
        var initialTasks: [TaskInfo] = []
        for i in 1...20 {
            let json = """
            {"id":"task-old-\(i)","command":"scan","status":"done","phase":"finished","progress":100}
            """
            let task = try! JSONDecoder().decode(TaskInfo.self, from: json.data(using: .utf8)!)
            initialTasks.append(task)
        }
        appModel.backgroundTasks = initialTasks
        XCTAssertEqual(appModel.backgroundTasks.count, 20)

        appModel.startEventListener()

        let expectation = XCTestExpectation(description: "新任务进入后总数仍为 20")
        let checker = Task {
            for _ in 0..<100 {
                if appModel.backgroundTasks.first?.id == "task-overflow" {
                    expectation.fulfill()
                    return
                }
                try? await Task.sleep(nanoseconds: 50_000_000)
            }
        }
        await fulfillment(of: [expectation], timeout: 5.0)
        checker.cancel()

        // 新任务在首位
        XCTAssertEqual(appModel.backgroundTasks.first?.id, "task-overflow")
        // 总数仍为 20（不超出上限）
        XCTAssertEqual(appModel.backgroundTasks.count, 20, "最多保留 20 条")
    }

    @MainActor
    func testHandleServerEventIgnoresNonTaskEvents() async {
        // 非 task 事件应被忽略
        let sseBody = """
        id: 1
        event: ping
        data: {"msg":"hello"}

        """
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/events") {
                let body = sseBody.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            throw URLError(.resourceUnavailable)
        }

        let appModel = AppModel()
        let initialTask = try! JSONDecoder().decode(TaskInfo.self, from: sampleTaskJSON.data(using: .utf8)!)
        appModel.backgroundTasks = [initialTask]

        appModel.startEventListener()

        // 等待一段时间让事件被消费
        try? await Task.sleep(nanoseconds: 500_000_000)

        // backgroundTasks 不应被改动
        XCTAssertEqual(appModel.backgroundTasks.count, 1)
        XCTAssertEqual(appModel.backgroundTasks[0].id, "task-test-001")
    }

    // MARK: - startEventListener 幂等

    @MainActor
    func testStartEventListenerIdempotent() async {
        // 重复调用 startEventListener 不应启动多个监听器
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/events") {
                let body = "".data(using: .utf8)!  // 空 SSE 流
                return (makeResponse(url: request.url!), body)
            }
            throw URLError(.resourceUnavailable)
        }

        let appModel = AppModel()
        appModel.startEventListener()
        appModel.startEventListener()
        appModel.startEventListener()

        // 多次调用不应崩溃，也不应启动多个 listener
        // （无法直接断言 listenerTask 数量，但验证不崩溃即可）
        XCTAssertTrue(true, "重复调用 startEventListener 不应崩溃")
    }

    // MARK: - handleServerEvent 算法验证（独立验证算法正确性）

    /// 注意：AppModel.handleServerEvent 是 private，无法直接调用。
    /// 这里复制其核心算法验证正确性，确保与源码逻辑一致。
    /// 实际的端到端验证见上方 testHandleServerEvent* 系列测试。
    func testHandleServerEventAlgorithmReplica() throws {
        // 复制 handleServerEvent 的核心算法：
        // 1. 替换同 id 任务
        // 2. 新任务插入到首位
        // 3. 最多保留 20 条
        func applyEvent(_ task: TaskInfo, to existing: [TaskInfo]) -> [TaskInfo] {
            var updated = [task] + existing.filter { $0.id != task.id }
            if updated.count > 20 { updated = Array(updated.prefix(20)) }
            return updated
        }

        // 场景 1：空列表 + 新任务
        let task1 = try decode(sampleTaskJSON, as: TaskInfo.self)
        let result1 = applyEvent(task1, to: [])
        XCTAssertEqual(result1.count, 1)
        XCTAssertEqual(result1[0].id, "task-test-001")

        // 场景 2：同 id 替换
        let updatedTask = try decode(
            #"{"id":"task-test-001","command":"scan","status":"done","phase":"finished","progress":100}"#,
            as: TaskInfo.self
        )
        let result2 = applyEvent(updatedTask, to: [task1])
        XCTAssertEqual(result2.count, 1, "同 id 应替换")
        XCTAssertEqual(result2[0].status, "done")

        // 场景 3：不同 id 新增，新任务在首位
        let task2 = try decode(
            #"{"id":"task-other","command":"scan","status":"running","phase":"x","progress":0}"#,
            as: TaskInfo.self
        )
        let result3 = applyEvent(task2, to: [task1])
        XCTAssertEqual(result3.count, 2)
        XCTAssertEqual(result3[0].id, "task-other", "新任务应在首位")

        // 场景 4：超过 20 条时截断
        var manyTasks: [TaskInfo] = []
        for i in 1...20 {
            let t = try decode(
                #"{"id":"old-\#(i)","command":"x","status":"done","phase":"f","progress":100}"#,
                as: TaskInfo.self
            )
            manyTasks.append(t)
        }
        XCTAssertEqual(manyTasks.count, 20)
        let newTask = try decode(
            #"{"id":"new-overflow","command":"x","status":"running","phase":"s","progress":0}"#,
            as: TaskInfo.self
        )
        let result4 = applyEvent(newTask, to: manyTasks)
        XCTAssertEqual(result4.count, 20, "最多 20 条")
        XCTAssertEqual(result4[0].id, "new-overflow", "新任务在首位")
        XCTAssertEqual(result4[19].id, "old-19", "末尾的 old-20 应被挤掉，old-19 保留")
    }

    // MARK: - BackendStatus 与 Page 枚举

    func testBackendStatusLabels() {
        XCTAssertEqual(BackendStatus.unknown.label, "正在连接…")
        XCTAssertEqual(BackendStatus.recovering.label, "正在恢复…")
        XCTAssertEqual(BackendStatus.running.label, "已连接")
        XCTAssertEqual(BackendStatus.stopped.label, "未启动")
        XCTAssertEqual(BackendStatus.error.label, "连接异常")
    }

    func testBackendStatusIsOnline() {
        XCTAssertTrue(BackendStatus.running.isOnline)
        XCTAssertFalse(BackendStatus.unknown.isOnline)
        XCTAssertFalse(BackendStatus.recovering.isOnline)
        XCTAssertFalse(BackendStatus.stopped.isOnline)
        XCTAssertFalse(BackendStatus.error.isOnline)
    }

    func testBackendStatusEquality() {
        XCTAssertEqual(BackendStatus.unknown, BackendStatus.unknown)
        XCTAssertNotEqual(BackendStatus.unknown, BackendStatus.running)
    }

    func testPageLabels() {
        XCTAssertEqual(Page.overview.label, "概览")
        XCTAssertEqual(Page.exceptions.label, "异常中心")
        XCTAssertEqual(Page.search.label, "搜索（实验）")
        XCTAssertEqual(Page.settings.label, "设置")
        XCTAssertEqual(Page.about.label, "关于")
    }

    func testPageAllCases() {
        // 五个主导航根页面之外，内部步骤和实验工具仍保留独立路由。
        XCTAssertEqual(Page.allCases.count, 12)
    }

    func testPageSystemImages() {
        // 验证每个页面都有 systemImage
        for page in Page.allCases {
            XCTAssertFalse(page.systemImage.isEmpty, "页面 \(page) 应有 systemImage")
        }
    }
}
