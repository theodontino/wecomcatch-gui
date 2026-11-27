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
    private let previewInfo: [String: Any] = [
        "WCGPreviewMode": true,
        "WCGPreviewDataRoot": "/tmp/wcg-synthetic-preview",
        "WCGPreviewPort": 13_210,
    ]

    func testPreviewRequiresCompleteDedicatedBundleConfiguration() throws {
        let regular = try BackendLaunchConfiguration.resolve(info: [:], bundleIdentifier: "test.wcg")
        XCTAssertFalse(regular.preview)
        XCTAssertEqual(regular.port, 3_210)
        for key in previewInfo.keys {
            var incomplete = previewInfo
            incomplete.removeValue(forKey: key)
            XCTAssertThrowsError(try BackendLaunchConfiguration.resolve(
                info: incomplete, bundleIdentifier: "test.wcg.preview.trial"
            ))
        }
        XCTAssertThrowsError(try BackendLaunchConfiguration.resolve(
            info: previewInfo, bundleIdentifier: "test.wcg"
        ))
        for root in ["relative/root", "/", FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/WCG").path] {
            var invalid = previewInfo
            invalid["WCGPreviewDataRoot"] = root
            XCTAssertThrowsError(try BackendLaunchConfiguration.resolve(
                info: invalid, bundleIdentifier: "test.wcg.preview.trial"
            ))
        }
        for port in [3_210, 0, 65_536] {
            var invalid = previewInfo
            invalid["WCGPreviewPort"] = port
            XCTAssertThrowsError(try BackendLaunchConfiguration.resolve(
                info: invalid, bundleIdentifier: "test.wcg.preview.trial"
            ))
        }
    }

    func testPreviewEnvironmentReplacesInheritedDataPaths() throws {
        let configuration = try BackendLaunchConfiguration.resolve(
            info: previewInfo, bundleIdentifier: "test.wcg.preview.trial"
        )
        let environment = configuration.isolatedEnvironment(inherited: [
            "WECOMCATCH_RUNTIME_DIR": "/synthetic/production/runtime",
            "WECOMCATCH_GUI_DATABASE_PATH": "/synthetic/production/gui.sqlite3",
            "WECOMCATCH_SEMANTIC_DATABASE_PATH": "/synthetic/production/semantic.sqlite3",
            "WECOMCATCH_CONFIG_PATH": "/synthetic/production/config.json",
            "WECOMCATCH_ST_EXCHANGE_ROOT": "/synthetic/production/exchange",
            "WECOMCATCH_API_PORT": "3210", "WCG_API_BASE_URL": "http://127.0.0.1:3210",
            "PATH": "/usr/bin",
        ])
        XCTAssertEqual(environment["WECOMCATCH_PREVIEW"], "1")
        XCTAssertNil(environment["WECOMCATCH_PREVIEW_WORKFLOW"])
        XCTAssertEqual(environment["WECOMCATCH_API_PORT"], "13210")
        XCTAssertNil(environment["WCG_API_BASE_URL"])
        XCTAssertEqual(environment["PATH"], "/usr/bin")
        for key in ["WECOMCATCH_RUNTIME_DIR", "WECOMCATCH_BUILD_DIR", "WECOMCATCH_GUI_DATABASE_PATH",
                    "WECOMCATCH_SEMANTIC_DATABASE_PATH", "WECOMCATCH_CONFIG_PATH", "WECOMCATCH_ST_EXCHANGE_ROOT"] {
            XCTAssertTrue(try XCTUnwrap(environment[key]).hasPrefix(
                try XCTUnwrap(configuration.dataRoot).path + "/"
            ))
        }
        var syntheticInfo = previewInfo
        syntheticInfo["WCGPreviewSyntheticWorkflow"] = true
        let synthetic = try BackendLaunchConfiguration.resolve(info: syntheticInfo, bundleIdentifier: "test.wcg.preview.trial")
        XCTAssertEqual(synthetic.isolatedEnvironment(inherited: [:])["WECOMCATCH_PREVIEW_WORKFLOW"], "1")
    }

    func testInvalidPreviewDoesNotInspectOrTerminateProductionListener() {
        let inspector = FakeProcessInspector()
        inspector.listenerValue = BackendListener(pid: 9001, processName: "Other")
        let controller = BackendProcessController(
            inspector: inspector, info: [:], bundleIdentifier: "test.wcg.preview.trial"
        )
        let expected = BackendIssue(code: .previewConfigurationInvalid, message: "预览配置无效；未连接或启动本机服务")
        XCTAssertEqual(controller.startBundledBackend(), .failed(expected))
        XCTAssertEqual(controller.terminateConflictAndRestart(
            BackendConflict(pid: 9001, processName: "Other", verifiedWCG: false)
        ), .failed(expected))
        XCTAssertTrue(inspector.terminatedPIDs.isEmpty)
    }

    func testPreviewIdentityRejectsRegularBackendAndAcceptsPreviewMarker() throws {
        let regular = try JSONDecoder().decode(BackendIdentity.self, from: Data(
            #"{"service":"wecomcatch-gui","apiVersion":"v1","appVersion":"synthetic","pid":1}"#.utf8
        ))
        XCTAssertFalse(regular.matchesPreviewMode(true))
        XCTAssertTrue(regular.matchesPreviewMode(false))
        var preview = regular
        preview.preview = true
        XCTAssertTrue(preview.matchesPreviewMode(true))
        XCTAssertFalse(preview.matchesPreviewMode(false))
    }

}
