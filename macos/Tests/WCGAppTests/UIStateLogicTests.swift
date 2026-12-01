import XCTest
@testable import WCGApp

final class UIStateLogicTests: XCTestCase {
    func testMinimumWindowAndTaskErrorsRemainReadable() {
        XCTAssertEqual(WindowLayout.minimumWidth, 1120)
        XCTAssertEqual(WindowLayout.minimumHeight, 680)
        XCTAssertGreaterThan(WindowLayout.defaultWidth, WindowLayout.minimumWidth)
        XCTAssertGreaterThan(WindowLayout.defaultHeight, WindowLayout.minimumHeight)

        let message = ErrorPresentation.message(
            code: "sidebar_scan_incomplete",
            rawMessage: "会话列表扫描覆盖不足"
        )
        XCTAssertTrue(message.contains("原因："))
        XCTAssertTrue(message.contains("解决："))
        XCTAssertTrue(message.contains("保持企业微信主窗口可见"))
    }

    func testConversationSelectionClearsWhenFilterHidesSelection() {
        XCTAssertTrue(
            ConversationSelectionPolicy.shouldClear(
                selectedID: "conversation-selected",
                visibleIDs: ["conversation-other"]
            )
        )
        XCTAssertFalse(
            ConversationSelectionPolicy.shouldClear(
                selectedID: "conversation-selected",
                visibleIDs: ["conversation-selected", "conversation-other"]
            )
        )
        XCTAssertFalse(
            ConversationSelectionPolicy.shouldClear(
                selectedID: nil,
                visibleIDs: []
            )
        )
    }

    func testDraftRetryPolicyKeepsAmbiguousIdentityManualOnly() {
        XCTAssertTrue(DraftRetryPolicy.allowsAutomaticRetry(for: "conversation_not_available"))
        XCTAssertTrue(DraftRetryPolicy.allowsAutomaticRetry(for: "conversation_snapshot_failed"))
        XCTAssertTrue(DraftRetryPolicy.allowsAutomaticRetry(for: "current_conversation_not_target"))
        XCTAssertTrue(DraftRetryPolicy.allowsManualSelection(for: "conversation_not_available"))
        XCTAssertTrue(DraftRetryPolicy.allowsManualSelection(for: "current_conversation_not_target"))
        XCTAssertTrue(DraftRetryPolicy.allowsManualSelection(for: "conversation_identity_ambiguous"))
        XCTAssertTrue(DraftRetryPolicy.allowsManualSelection(for: "student_mapping_missing"))
        XCTAssertTrue(
            DraftRetryPolicy.offersAutomaticRetry(
                for: "current_conversation_not_target",
                retryable: true
            )
        )
        XCTAssertFalse(
            DraftRetryPolicy.offersAutomaticRetry(
                for: "current_conversation_not_target",
                retryable: false
            )
        )
        XCTAssertTrue(
            DraftRetryPolicy.shouldRunAutomaticRetry(
                for: "current_conversation_not_target",
                retryable: true,
                useCurrentSelection: false
            )
        )
        XCTAssertFalse(
            DraftRetryPolicy.shouldRunAutomaticRetry(
                for: "current_conversation_not_target",
                retryable: true,
                useCurrentSelection: true
            )
        )
        XCTAssertFalse(DraftRetryPolicy.allowsAutomaticRetry(for: "conversation_identity_ambiguous"))
        XCTAssertFalse(DraftRetryPolicy.allowsAutomaticRetry(for: "student_mapping_missing"))
        XCTAssertFalse(DraftRetryPolicy.allowsAutomaticRetry(for: "existing_draft_present"))
    }

    func testAutomaticRetryRunsAtMostOnce() async {
        var attempts: [String] = []
        let final = await OneAutomaticRetry.run(
            firstAttempt: {
                attempts.append("first")
                return "retryable_failure"
            },
            shouldRetry: { $0 == "retryable_failure" },
            retryAttempt: {
                attempts.append("retry")
                return "retryable_failure"
            }
        )
        XCTAssertEqual("retryable_failure", final)
        XCTAssertEqual(["first", "retry"], attempts)
    }

    func testSearchableChoiceFilteringUsesOnlyConfiguredNameOrTitle() {
        let choices = [
            SearchableChoice(
                id: "student-1",
                title: "林同学 · UH001",
                searchText: "林同学",
                subtitle: "一班"
            ),
            SearchableChoice(
                id: "student-2",
                title: "周同学 · UH002",
                searchText: "周同学",
                subtitle: "二班"
            ),
        ]

        XCTAssertEqual(
            ["student-1"],
            SearchableChoiceFiltering.filter(choices, query: "林").map(\.id)
        )
        XCTAssertTrue(
            SearchableChoiceFiltering.filter(choices, query: "UH001").isEmpty,
            "学号只用于展示，不参与名称搜索"
        )
        XCTAssertEqual(2, SearchableChoiceFiltering.filter(choices, query: " ").count)
    }

    func testConversationMapperSearchesUsefulIdentityFieldsWithoutGuessingDuplicates() throws {
        let student = try decode(
            """
            {
              "itemId":"item-1",
              "studentId":"student-1",
              "businessId":"SZS001",
              "displayName":"林同学",
              "textSha256":"synthetic",
              "conversationId":null,
              "conversationCandidates":[],
              "status":"mapping_missing"
            }
            """,
            as: DraftPackagePreviewItem.self
        )
        let otherStudent = try decode(
            """
            {
              "itemId":"item-2",
              "studentId":"student-2",
              "businessId":"SZS002",
              "displayName":"周同学",
              "textSha256":"synthetic",
              "conversationId":null,
              "conversationCandidates":[],
              "status":"mapping_missing"
            }
            """,
            as: DraftPackagePreviewItem.self
        )
        let conversations = [
            Conversation(
                id: "conversation-title",
                title: "林同学家长",
                subtitle: "虚构一班",
                archiveStatus: "complete",
                messageCount: 1,
                lastArchivedAt: nil,
                lastSeenAt: nil
            ),
            Conversation(
                id: "conversation-subtitle",
                title: "虚构家长会话",
                subtitle: "SZS001",
                archiveStatus: "complete",
                messageCount: 1,
                lastArchivedAt: nil,
                lastSeenAt: nil
            ),
            Conversation(
                id: "duplicate-a",
                title: "同名家长",
                subtitle: "账号甲",
                archiveStatus: "complete",
                messageCount: 1,
                lastArchivedAt: nil,
                lastSeenAt: nil
            ),
            Conversation(
                id: "duplicate-b",
                title: "同名家长",
                subtitle: "账号乙",
                archiveStatus: "complete",
                messageCount: 1,
                lastArchivedAt: nil,
                lastSeenAt: nil
            ),
        ]

        XCTAssertEqual(
            ConversationMappingPolicy.filterStudents(
                [student, otherStudent],
                query: "SZS001"
            ).map(\.itemId),
            ["item-1"]
        )
        XCTAssertEqual(
            ConversationMappingPolicy.filterConversations(
                conversations,
                query: "林同学",
                student: student
            ).map(\.id),
            ["conversation-title"]
        )
        XCTAssertEqual(
            ConversationMappingPolicy.filterConversations(
                conversations,
                query: "SZS001",
                student: student
            ).map(\.id),
            ["conversation-subtitle"]
        )
        XCTAssertEqual(
            ConversationMappingPolicy.filterConversations(
                conversations,
                query: "同名家长",
                student: student
            ).map(\.id),
            ["duplicate-a", "duplicate-b"]
        )
        XCTAssertNil(ConversationMappingPolicy.defaultConversationID(for: student))

        var mappingInProgress = student
        mappingInProgress.status = "ready"
        mappingInProgress.mappingSaved = true
        XCTAssertTrue(ConversationMappingPolicy.needsMapper(mappingInProgress))

        mappingInProgress.status = "failed"
        mappingInProgress.retryable = false
        XCTAssertFalse(ConversationMappingPolicy.needsMapper(mappingInProgress))
    }

    func testConversationListRefreshesForEveryCompletedConversationAndStateChange() throws {
        let runningFour = try JSONDecoder().decode(
            TaskInfo.self,
            from: """
            {"id":"task-sync","command":"sync-start","status":"running","completedCount":4,"failedCount":0}
            """.data(using: .utf8)!
        )
        let runningFive = try JSONDecoder().decode(
            TaskInfo.self,
            from: """
            {"id":"task-sync","command":"sync-start","status":"running","completedCount":5,"failedCount":0}
            """.data(using: .utf8)!
        )
        let runningSix = try JSONDecoder().decode(
            TaskInfo.self,
            from: """
            {"id":"task-sync","command":"sync-start","status":"running","completedCount":6,"failedCount":0}
            """.data(using: .utf8)!
        )
        let runningWithFailure = try JSONDecoder().decode(
            TaskInfo.self,
            from: """
            {"id":"task-sync","command":"sync-start","status":"running","completedCount":6,"failedCount":1}
            """.data(using: .utf8)!
        )
        let complete = try JSONDecoder().decode(
            TaskInfo.self,
            from: """
            {"id":"task-sync","command":"sync-start","status":"complete"}
            """.data(using: .utf8)!
        )
        let runningSummary = try JSONDecoder().decode(
            TaskInfo.self,
            from: """
            {"id":"task-summary","command":"summarize-batch","status":"running"}
            """.data(using: .utf8)!
        )

        XCTAssertTrue(
            ConversationRefreshPolicy.shouldRefreshAfterSync(
                oldTasks: [runningFive],
                newTasks: [runningSix]
            )
        )
        XCTAssertTrue(
            ConversationRefreshPolicy.shouldRefreshAfterSync(
                oldTasks: [runningFour],
                newTasks: [runningFive]
            )
        )
        XCTAssertTrue(
            ConversationRefreshPolicy.shouldRefreshAfterSync(
                oldTasks: [runningSix],
                newTasks: [runningWithFailure]
            )
        )
        XCTAssertTrue(
            ConversationRefreshPolicy.shouldRefreshAfterSync(
                oldTasks: [runningSix],
                newTasks: [complete]
            )
        )
        XCTAssertFalse(
            ConversationRefreshPolicy.shouldRefreshAfterSync(
                oldTasks: [runningSummary],
                newTasks: [runningSummary]
            )
        )
    }

    func testSummaryStartRequiresSelectionModelBoundaryAndCredentialWhenNeeded() {
        XCTAssertFalse(startAllowed(selectedCount: 0))
        XCTAssertFalse(startAllowed(modelEnabled: false))
        XCTAssertFalse(startAllowed(acknowledged: false))
        XCTAssertFalse(startAllowed(authenticationRequired: true, keychainReady: false))
        XCTAssertFalse(startAllowed(busy: true))
        XCTAssertTrue(startAllowed(authenticationRequired: false, keychainReady: false))
        XCTAssertTrue(startAllowed(authenticationRequired: true, keychainReady: true))
    }

    func testQuickModeIsDisabledOnlyForConfirmedMissingBaseline() {
        XCTAssertTrue(ScanModePresentation.quickIsAvailable(nil))
        XCTAssertFalse(
            ScanModePresentation.quickIsAvailable(
                ScanRecommendation(
                    recommendedMode: "full",
                    fullRequired: true,
                    reasons: ["no_full_baseline"],
                    lastFullScanAt: nil,
                    quickScansSinceFull: 0,
                    lastObservedRows: nil,
                    lastTotalRows: nil,
                    lastCoverageRatio: nil,
                    lastScanMode: nil,
                    lastScanStatus: nil,
                    pendingCount: nil
                )
            )
        )
        XCTAssertTrue(
            ScanModePresentation.quickIsAvailable(
                ScanRecommendation(
                    recommendedMode: "full",
                    fullRequired: false,
                    reasons: ["archive_incomplete"],
                    lastFullScanAt: "2026-08-09T00:00:00Z",
                    quickScansSinceFull: 1,
                    lastObservedRows: 50,
                    lastTotalRows: 120,
                    lastCoverageRatio: nil,
                    lastScanMode: "quick",
                    lastScanStatus: "complete",
                    pendingCount: 0
                )
            )
        )
    }

    func testArchiveStatusesUseReadableLabelsAndTones() {
        XCTAssertEqual(pipelineStatusLabels["complete"], "已完成")
        XCTAssertEqual(pipelineStatusLabels["client_limit"], "已完成（客户端限制）")
        XCTAssertEqual(pipelineStatusLabels["failed"], "归档失败")
        XCTAssertEqual(archiveStatusTone("complete"), .green)
        XCTAssertEqual(archiveStatusTone("client_limit"), .amber)
        XCTAssertEqual(archiveStatusTone("failed"), .red)
    }

    func testRevisionConfirmationIsNotShownAsGenericDeliveryFailure() {
        let hint = deliveryFailureHint("changed evidence", code: "revision_requires_confirmation")
        XCTAssertTrue(hint.contains("修订"))
        XCTAssertFalse(hint.contains("发布失败"))
    }

    func testSyncTaskShowsPerRunUnreadRestoreState() throws {
        let enabled = try JSONDecoder().decode(
            TaskInfo.self,
            from: """
            {"id":"task-enabled","command":"sync-start","status":"running","restoreUnreadEnabled":true}
            """.data(using: .utf8)!
        )
        let disabled = try JSONDecoder().decode(
            TaskInfo.self,
            from: """
            {"id":"task-disabled","command":"sync-start","status":"running","restoreUnreadEnabled":false}
            """.data(using: .utf8)!
        )

        XCTAssertEqual(ScanModePresentation.unreadRestoreLabel(enabled), "未读恢复：已启用")
        XCTAssertEqual(
            ScanModePresentation.unreadRestoreLabel(disabled),
            "未读恢复：未启用（本轮不会重新标记未读）"
        )
    }

    func testTaskRecommendationShowsReasonsAndCoverageBoundary() throws {
        let task = try JSONDecoder().decode(
            TaskInfo.self,
            from: """
            {
              "id": "task-scan",
              "command": "sync-start",
              "status": "complete",
              "scanMode": "quick",
              "observedRows": 200,
              "totalRows": 240,
              "coverageComplete": false,
              "fullScanRecommended": true,
              "recommendationReasons": ["quick_scan_limit_reached", "total_row_count_changed"]
            }
            """.data(using: .utf8)!
        )

        XCTAssertEqual(ScanModePresentation.coverageLabel(task), "覆盖约 83.3%")
        XCTAssertEqual(
            ScanModePresentation.recommendationText(task),
            "建议完整扫描：快速扫描触及 200 行上限、企微会话总数发生变化"
        )
    }

    func testCoverageLabelShowsObservedPercentageInsteadOfClaimingOneHundredPercent() throws {
        let task = try JSONDecoder().decode(
            TaskInfo.self,
            from: """
            {
              "id":"task-full",
              "command":"sync-start",
              "status":"complete",
              "scanMode":"full",
              "observedRows":568,
              "totalRows":569,
              "coverageRatio":0.9982425307557118,
              "coverageComplete":true
            }
            """.data(using: .utf8)!
        )

        XCTAssertEqual(
            ScanModePresentation.coverageLabel(task),
            "覆盖约 99.8%（达到 90% 门槛）"
        )
    }

    @MainActor
    func testGlobalActivityUsesBackgroundTaskAcrossPagesAndPrioritizesPipeline() throws {
        let appModel = AppModel()
        let summaryTask = try JSONDecoder().decode(
            TaskInfo.self,
            from: sampleSummarizeRunningTaskJSON.data(using: .utf8)!
        )
        appModel.backgroundTasks = [summaryTask]

        XCTAssertEqual(appModel.globalActivity?.kind, "summarize-batch")
        XCTAssertEqual(appModel.globalActivity?.progress, 0.4)
        XCTAssertEqual(appModel.globalActivityDestination, .summaries)

        appModel.pipelineActivity = PipelineActivityInfo(
            kind: "deterministic-screen",
            title: "正在确定性初筛",
            phase: "扫描中",
            progress: nil,
            etaSeconds: 0,
            startedAt: nil
        )

        XCTAssertEqual(appModel.globalActivity?.kind, "deterministic-screen")
        XCTAssertEqual(appModel.globalActivityDestination, .pipeline)
    }

    @MainActor
    func testSyncTaskSurfacesTargetTitleAndWeComControlWarning() throws {
        let appModel = AppModel()
        let syncTask = try JSONDecoder().decode(
            TaskInfo.self,
            from: """
            {
              "id":"sync-live",
              "command":"sync-start",
              "status":"running",
              "phase":"归档进行中 2/5",
              "progress":45,
              "startedAt":"2026-12-01T08:00:00Z",
              "currentTargetTitle":"合成演示群"
            }
            """.data(using: .utf8)!
        )
        appModel.backgroundTasks = [syncTask]

        XCTAssertTrue(syncTask.controlsWeComWindow)
        XCTAssertEqual(appModel.globalActivity?.targetTitle, "合成演示群")
        XCTAssertTrue(appModel.globalActivity?.controlsWeCom == true)
        XCTAssertEqual(appModel.globalActivityDestination, .sync)
    }

    private func startAllowed(
        selectedCount: Int = 1,
        modelEnabled: Bool = true,
        authenticationRequired: Bool = false,
        keychainReady: Bool = true,
        acknowledged: Bool = true,
        busy: Bool = false
    ) -> Bool {
        SummaryStartPolicy.canStart(
            selectedCount: selectedCount,
            modelEnabled: modelEnabled,
            authenticationRequired: authenticationRequired,
            keychainReady: keychainReady,
            acknowledged: acknowledged,
            busy: busy
        )
    }
}
