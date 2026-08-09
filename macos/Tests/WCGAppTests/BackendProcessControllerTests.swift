import Foundation
import XCTest
@testable import WCGApp

private final class FakeProcessInspector: BackendProcessInspecting {
    var listenerValue: BackendListener?
    var runningPIDs: Set<Int32> = []
    var terminatedPIDs: [Int32] = []

    func listener(on port: Int) -> BackendListener? { listenerValue }
    func executablePath(for pid: Int32) -> String? { nil }
    func terminate(pid: Int32) -> Bool {
        terminatedPIDs.append(pid)
        runningPIDs.remove(pid)
        return true
    }
    func isRunning(pid: Int32) -> Bool { runningPIDs.contains(pid) }
}

final class BackendProcessControllerTests: XCTestCase {
    func testLsofMachineOutputParsingUsesSafeNameAndPID() {
        let listener = SystemBackendProcessInspector.parseListener(
            "p4321\ncLocal/Server🔥\n"
        )

        XCTAssertEqual(listener, BackendListener(pid: 4321, processName: "LocalServer"))
    }

    func testExecutableVerificationRequiresExactCanonicalPath() {
        let expected = URL(fileURLWithPath: "/Applications/WCG.app/Contents/Resources/Backend/WCGBackend")

        XCTAssertTrue(
            BackendProcessController.executablePath(expected.path, matches: expected)
        )
        XCTAssertFalse(
            BackendProcessController.executablePath(
                "/tmp/WCGBackend", matches: expected
            )
        )
    }

    func testConfirmedConflictRevalidatesPIDBeforeTermination() {
        let inspector = FakeProcessInspector()
        inspector.listenerValue = BackendListener(pid: 9002, processName: "Other")
        let controller = BackendProcessController(inspector: inspector)
        let stale = BackendConflict(pid: 9001, processName: "Old", verifiedWCG: false)

        _ = controller.terminateConflictAndRestart(stale)

        XCTAssertEqual([], inspector.terminatedPIDs)
    }

    func testConfirmedConflictUsesGentleTerminationOnly() {
        let inspector = FakeProcessInspector()
        inspector.listenerValue = BackendListener(pid: 9001, processName: "Other")
        inspector.runningPIDs = [9001]
        let controller = BackendProcessController(inspector: inspector)
        let conflict = BackendConflict(pid: 9001, processName: "Other", verifiedWCG: false)

        _ = controller.terminateConflictAndRestart(conflict)

        XCTAssertEqual([9001], inspector.terminatedPIDs)
        XCTAssertFalse(inspector.runningPIDs.contains(9001))
    }
}
