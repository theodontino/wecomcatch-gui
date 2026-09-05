import XCTest
@testable import WCGApp

final class WorkspacePresentationTests: XCTestCase {
    func testMainNavigationContainsOnlyFiveTrustedRoots() {
        XCTAssertEqual(
            Page.visibleSidebarPages,
            [.overview, .pipeline, .conversations, .handoff, .settings]
        )
        XCTAssertTrue(Page.experimentalPages.allSatisfy { !Page.visibleSidebarPages.contains($0) })
        XCTAssertEqual(Page.summaries.sidebarRoot, .settings)
        XCTAssertEqual(Page.search.sidebarRoot, .settings)
        XCTAssertEqual(Page.reports.sidebarRoot, .settings)
    }

    func testExperimentalToolsPreferenceDefaultsOffAndStaysLocal() throws {
        let suiteName = "WCGAppTests.ExperimentalTools.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suiteName))
        defer { defaults.removePersistentDomain(forName: suiteName) }

        XCTAssertFalse(ExperimentalToolsPreference.isEnabled(defaults: defaults))
        defaults.set(true, forKey: ExperimentalToolsPreference.key)
        XCTAssertTrue(ExperimentalToolsPreference.isEnabled(defaults: defaults))
    }

    func testPipelineTaskRecoveryPrefersActiveBackendCheckpoint() throws {
        let terminal = try task(
            #"{"id":"old","command":"triage-publish","status":"interrupted","restartable":true,"remainingCount":9}"#
        )
        let running = try task(
            #"{"id":"current","command":"triage-publish","status":"running","phase":"publishing","checkpointCount":2,"publishedCount":4,"remainingCount":5}"#
        )

        XCTAssertEqual(PipelineTaskRecovery.latest(command: "triage-publish", in: [terminal, running])?.id, "current")
        XCTAssertEqual(PipelineTaskRecovery.active(command: "triage-publish", in: [terminal, running])?.publishedCount, 4)
        XCTAssertEqual(running.checkpointCount, 2)
        XCTAssertFalse(terminal.isActive)
        XCTAssertTrue(terminal.restartable == true)
    }

    func testCoreLoadFailureNeverMasqueradesAsEmptyState() {
        XCTAssertEqual(
            CoreLoadDisposition.resolve(
                isLoading: false,
                hasContent: false,
                errorMessage: "本机服务暂不可用"
            ),
            .failure("本机服务暂不可用")
        )
        XCTAssertEqual(
            CoreLoadDisposition.resolve(
                isLoading: false,
                hasContent: false,
                errorMessage: nil
            ),
            .empty
        )
        XCTAssertEqual(
            CoreLoadDisposition.resolve(
                isLoading: false,
                hasContent: true,
                errorMessage: "刷新失败"
            ),
            .content,
            "刷新失败时应保留上次成功内容"
        )
    }

    func testSettingsCannotSaveBeforeFirstSuccessfulLoad() {
        XCTAssertFalse(SettingsLoadPolicy.canSave(hasConfirmedSettings: false, isSaving: false))
        XCTAssertFalse(SettingsLoadPolicy.canSave(hasConfirmedSettings: true, isSaving: true))
        XCTAssertTrue(SettingsLoadPolicy.canSave(hasConfirmedSettings: true, isSaving: false))
    }

    func testExceptionsFailureCannotRenderAsEmptyWithoutConfirmedResponse() {
        XCTAssertFalse(ExceptionsLoadPolicy.showsContent(hasConfirmedResponse: false))
        XCTAssertFalse(
            ExceptionsLoadPolicy.showsEmptyState(
                hasConfirmedResponse: false,
                itemCount: 0
            )
        )
        XCTAssertTrue(ExceptionsLoadPolicy.showsContent(hasConfirmedResponse: true))
        XCTAssertTrue(
            ExceptionsLoadPolicy.showsEmptyState(
                hasConfirmedResponse: true,
                itemCount: 0
            )
        )
        XCTAssertFalse(
            ExceptionsLoadPolicy.showsEmptyState(
                hasConfirmedResponse: true,
                itemCount: 1
            )
        )
    }

    func testStaleHandoffSnapshotIsReadOnlyAndPublishesOnlyVisibleReadyIDs() {
        XCTAssertFalse(
            HandoffSnapshotPolicy.isWritable(
                hasConfirmedSnapshot: true,
                isLoading: false,
                errorMessage: "刷新失败"
            )
        )
        XCTAssertEqual(
            HandoffSnapshotPolicy.publishableReadyIDs(
                ["ready-a", "ready-b"],
                hasConfirmedSnapshot: true,
                isLoading: false,
                errorMessage: "刷新失败",
                limit: 200
            ),
            []
        )
        XCTAssertTrue(
            HandoffSnapshotPolicy.isWritable(
                hasConfirmedSnapshot: true,
                isLoading: false,
                errorMessage: nil
            )
        )
        XCTAssertEqual(
            HandoffSnapshotPolicy.publishableReadyIDs(
                ["ready-a", "ready-b", "ready-c"],
                hasConfirmedSnapshot: true,
                isLoading: false,
                errorMessage: nil,
                limit: 2
            ),
            ["ready-a", "ready-b"]
        )
    }

    private func task(_ json: String) throws -> TaskInfo {
        try JSONDecoder().decode(TaskInfo.self, from: Data(json.utf8))
    }
}
