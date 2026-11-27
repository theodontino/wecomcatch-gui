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
}
