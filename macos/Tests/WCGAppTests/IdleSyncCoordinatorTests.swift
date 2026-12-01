import Foundation
import XCTest
@testable import WCGApp

private final class FakeActivityProbe: SystemActivityProbing, @unchecked Sendable {
    var idle: TimeInterval = 0
    var locked: Bool = false
    var wecomRunning: Bool = true

    func idleSeconds() -> TimeInterval { idle }
    func isScreenLocked() -> Bool { locked }
    func isWeComRunning() -> Bool { wecomRunning }
}

@MainActor
private final class FakeIdleSyncDriver: IdleSyncTaskDriver {
    var startCount = 0
    var stoppedTaskIDs: [String] = []
    var busy = false
    var runningTaskID: String?

    private func makeTask(id: String, status: String) throws -> TaskInfo {
        let json = #"{"id":"\#(id)","command":"sync-start","status":"\#(status)"}"#
        return try JSONDecoder().decode(TaskInfo.self, from: Data(json.utf8))
    }

    func startQuickSync() async throws -> TaskInfo {
        startCount += 1
        let id = "auto-sync-\(startCount)"
        runningTaskID = id
        busy = true
        return try makeTask(id: id, status: "running")
    }

    func stopTask(taskId: String) async throws -> TaskInfo {
        stoppedTaskIDs.append(taskId)
        busy = false
        runningTaskID = nil
        return try makeTask(id: taskId, status: "stopped")
    }

    func hasActiveBlockingTask() -> Bool { busy }
    func activeTaskID() -> String? { runningTaskID }
}

@MainActor
final class IdleSyncCoordinatorTests: XCTestCase {
    private var defaults: UserDefaults!
    private var suiteName: String!

    override func setUp() {
        super.setUp()
        suiteName = "wcg.test.idlesync.\(UUID().uuidString)"
        defaults = UserDefaults(suiteName: suiteName)!
    }

    override func tearDown() {
        defaults.removePersistentDomain(forName: suiteName)
        super.tearDown()
    }

    func testStartsQuickSyncWhenIdleAndYieldsImmediatelyWhenUserReturns() async {
        let probe = FakeActivityProbe()
        let driver = FakeIdleSyncDriver()
        let coordinator = IdleSyncCoordinator(
            probe: probe,
            driver: driver,
            defaults: defaults,
            isPreviewMode: false,
            cooldownSeconds: 600
        )
        coordinator.idleThresholdSeconds = 90
        coordinator.enabled = true
        coordinator.stopMonitoring()

        let t0 = Date(timeIntervalSince1970: 1_700_000_000)
        probe.idle = 30
        await coordinator.evaluateOnce(now: t0)
        XCTAssertEqual(coordinator.phase, .userActive)
        XCTAssertEqual(driver.startCount, 0)

        probe.idle = 95
        await coordinator.evaluateOnce(now: t0.addingTimeInterval(65))
        XCTAssertEqual(coordinator.phase, .syncing)
        XCTAssertEqual(driver.startCount, 1)
        XCTAssertEqual(coordinator.activeAutoTaskID, "auto-sync-1")

        // User moves mouse or presses key -> immediately yield and stop task.
        probe.idle = 0.2
        await coordinator.evaluateOnce(now: t0.addingTimeInterval(70))
        XCTAssertEqual(coordinator.phase, .yieldedToUser)
        XCTAssertNil(coordinator.activeAutoTaskID)
        XCTAssertEqual(driver.stoppedTaskIDs, ["auto-sync-1"])

        // Cooldown prevents immediate restart even if user steps away again.
        probe.idle = 120
        await coordinator.evaluateOnce(now: t0.addingTimeInterval(200))
        XCTAssertEqual(coordinator.phase, .coolingDown)
        XCTAssertEqual(driver.startCount, 1)
    }

    func testScreenLockPreventsTriggerAndEmergencyStopDisablesCoordinator() async {
        let probe = FakeActivityProbe()
        let driver = FakeIdleSyncDriver()
        let coordinator = IdleSyncCoordinator(
            probe: probe,
            driver: driver,
            defaults: defaults,
            isPreviewMode: false
        )
        coordinator.enabled = true
        coordinator.stopMonitoring()

        probe.idle = 120
        probe.locked = true
        await coordinator.evaluateOnce()
        XCTAssertEqual(coordinator.phase, .screenLocked)
        XCTAssertEqual(driver.startCount, 0)

        probe.locked = false
        await coordinator.evaluateOnce()
        XCTAssertEqual(driver.startCount, 1)

        await coordinator.emergencyStop()
        XCTAssertFalse(coordinator.enabled)
        XCTAssertEqual(coordinator.phase, .pausedByEmergencyStop)
        XCTAssertEqual(driver.stoppedTaskIDs, ["auto-sync-1"])
    }

    func testPreviewModeNeverStartsAutoSync() async {
        let probe = FakeActivityProbe()
        probe.idle = 300
        let driver = FakeIdleSyncDriver()
        let coordinator = IdleSyncCoordinator(
            probe: probe,
            driver: driver,
            defaults: defaults,
            isPreviewMode: true
        )
        coordinator.enabled = true
        await coordinator.evaluateOnce()
        XCTAssertEqual(coordinator.phase, .disabled)
        XCTAssertEqual(driver.startCount, 0)
    }

    func testManualSyncAppliesFullCooldownAfterCompletion() async {
        let probe = FakeActivityProbe()
        let driver = FakeIdleSyncDriver()
        let coordinator = IdleSyncCoordinator(
            probe: probe,
            driver: driver,
            defaults: defaults,
            isPreviewMode: false,
            cooldownSeconds: 600
        )
        coordinator.idleThresholdSeconds = 90
        coordinator.enabled = true
        coordinator.stopMonitoring()

        let t0 = Date(timeIntervalSince1970: 1_700_000_000)
        // 手动同步正在执行时记录活跃期，即使此时键鼠空闲也不抢跑
        driver.busy = true
        probe.idle = 120
        await coordinator.evaluateOnce(now: t0)
        XCTAssertEqual(coordinator.phase, .userActive)
        XCTAssertEqual(driver.startCount, 0)

        // 手动同步在 60 秒后完成（期间未动键鼠），紧接着应当进入冷却而非立刻开启自动扫描
        driver.busy = false
        let tFinish = t0.addingTimeInterval(60)
        coordinator.notifyTaskFinished(taskId: "manual-task", isSyncTask: true, now: tFinish)
        XCTAssertEqual(coordinator.phase, .coolingDown)

        probe.idle = 180
        await coordinator.evaluateOnce(now: tFinish.addingTimeInterval(30))
        XCTAssertEqual(coordinator.phase, .coolingDown)
        XCTAssertEqual(driver.startCount, 0)

        // 超过 600 秒冷却期后才会允许自动触发
        await coordinator.evaluateOnce(now: tFinish.addingTimeInterval(605))
        XCTAssertEqual(coordinator.phase, .syncing)
        XCTAssertEqual(driver.startCount, 1)
    }

    func testEmergencyStopDuringAsyncStartStopsTaskAndNeverEntersSyncing() async {
        let probe = FakeActivityProbe()
        probe.idle = 120
        let driver = DelayedStartDriver()
        let coordinator = IdleSyncCoordinator(
            probe: probe,
            driver: driver,
            defaults: defaults,
            isPreviewMode: false
        )
        coordinator.idleThresholdSeconds = 90
        coordinator.enabled = true
        coordinator.stopMonitoring()

        let evalTask = Task { await coordinator.evaluateOnce() }
        await driver.waitUntilStarted()
        await coordinator.emergencyStop()
        driver.resumeStart()
        await evalTask.value

        XCTAssertFalse(coordinator.enabled)
        XCTAssertEqual(coordinator.phase, .pausedByEmergencyStop)
        XCTAssertNil(coordinator.activeAutoTaskID)
        XCTAssertEqual(driver.stoppedTaskIDs, ["delayed-sync"])
    }

    func testYieldingWaitsUntilBackendConfirmsTermination() async {
        let probe = FakeActivityProbe()
        probe.idle = 120
        let driver = SlowStopDriver()
        let coordinator = IdleSyncCoordinator(
            probe: probe,
            driver: driver,
            defaults: defaults,
            isPreviewMode: false
        )
        coordinator.idleThresholdSeconds = 90
        coordinator.enabled = true
        coordinator.stopMonitoring()

        let t0 = Date(timeIntervalSince1970: 1_700_000_000)
        await coordinator.evaluateOnce(now: t0)
        XCTAssertEqual(coordinator.phase, .syncing)

        // 用户移动键鼠，后端返回 stopping（仍活跃）-> 先进入 yielding，而非直接宣告已让权
        probe.idle = 0.2
        await coordinator.evaluateOnce(now: t0.addingTimeInterval(5))
        XCTAssertEqual(coordinator.phase, .yielding)

        // 停止失败场景：再轮询一次不应启动新任务，直到后端事件确认终止
        await coordinator.evaluateOnce(now: t0.addingTimeInterval(7))
        XCTAssertEqual(coordinator.phase, .yielding)
        XCTAssertEqual(driver.startCount, 1)

        driver.busy = false
        coordinator.notifyTaskFinished(taskId: "slow-stop-1", isSyncTask: true, now: t0.addingTimeInterval(8))
        XCTAssertEqual(coordinator.phase, .yieldedToUser)
    }
}

@MainActor
private final class DelayedStartDriver: IdleSyncTaskDriver {
    var stoppedTaskIDs: [String] = []
    private var startWaiter: CheckedContinuation<Void, Never>?
    private var startGate: CheckedContinuation<Void, Never>?

    func startQuickSync() async throws -> TaskInfo {
        startWaiter?.resume()
        startWaiter = nil
        await withCheckedContinuation { continuation in
            startGate = continuation
        }
        let json = #"{"id":"delayed-sync","command":"sync-start","status":"running"}"#
        return try JSONDecoder().decode(TaskInfo.self, from: Data(json.utf8))
    }

    func waitUntilStarted() async {
        if startGate != nil { return }
        await withCheckedContinuation { continuation in
            startWaiter = continuation
        }
    }

    func resumeStart() {
        startGate?.resume()
        startGate = nil
    }

    func stopTask(taskId: String) async throws -> TaskInfo {
        stoppedTaskIDs.append(taskId)
        let json = #"{"id":"\#(taskId)","command":"sync-start","status":"stopped"}"#
        return try JSONDecoder().decode(TaskInfo.self, from: Data(json.utf8))
    }

    func hasActiveBlockingTask() -> Bool { false }
    func activeTaskID() -> String? { nil }
}

@MainActor
private final class SlowStopDriver: IdleSyncTaskDriver {
    var startCount = 0
    var busy = false

    func startQuickSync() async throws -> TaskInfo {
        startCount += 1
        busy = true
        let json = #"{"id":"slow-stop-\#(startCount)","command":"sync-start","status":"running"}"#
        return try JSONDecoder().decode(TaskInfo.self, from: Data(json.utf8))
    }

    func stopTask(taskId: String) async throws -> TaskInfo {
        let json = #"{"id":"\#(taskId)","command":"sync-start","status":"running","phase":"stopping","stopRequested":true}"#
        return try JSONDecoder().decode(TaskInfo.self, from: Data(json.utf8))
    }

    func hasActiveBlockingTask() -> Bool { busy }
    func activeTaskID() -> String? { busy ? "slow-stop-\(startCount)" : nil }
}
