// ModelDecodingTests.swift - 测试 Models.swift 中所有 Codable 结构体的 JSON 解码
// 所有数据均为虚构，不含真实业务数据

import XCTest
@testable import WCGApp

final class ModelDecodingTests: XCTestCase {

    // MARK: - OverviewData 解码

    func testOverviewDataDecoding() throws {
        let overview = try decode(sampleOverviewJSON, as: OverviewData.self)

        // archive.conversations 字典求和：10 + 5 + 2 = 17
        XCTAssertEqual(overview.conversations, 17)
        XCTAssertEqual(overview.messages, 1024)

        // candidates 字典
        XCTAssertEqual(overview.messagePackages, 3 + 2 + 8 + 1)  // 14
        XCTAssertEqual(overview.pendingTriage, 3)  // pending_review
        XCTAssertEqual(overview.pendingHandoff, 2)  // confirmed

        // 概览接口不含异常计数，固定 0
        XCTAssertEqual(overview.openExceptions, 0)

        // sync.started_at
        XCTAssertEqual(overview.lastSyncAt, "2024-01-15T08:30:00Z")

        XCTAssertEqual(overview.safetyMode, "strict")
        XCTAssertFalse(overview.cloudModelEnabled)
    }

    func testOverviewDataMinimalDecoding() throws {
        // 验证缺少可选字段时使用默认值
        let overview = try decode(sampleOverviewMinimalJSON, as: OverviewData.self)

        XCTAssertEqual(overview.conversations, 0)
        XCTAssertEqual(overview.messages, 0)
        XCTAssertEqual(overview.messagePackages, 0)
        XCTAssertEqual(overview.pendingTriage, 0)
        XCTAssertEqual(overview.pendingHandoff, 0)
        XCTAssertNil(overview.lastSyncAt)
        XCTAssertEqual(overview.safetyMode, "")
        XCTAssertFalse(overview.cloudModelEnabled)
    }

    func testScanRecommendationDecoding() throws {
        let recommendation = try decode(
            """
            {
              "recommendedMode": "full",
              "fullRequired": false,
              "reasons": ["quick_scan_limit_reached", "total_row_count_changed"],
              "lastFullScanAt": "2026-08-09T08:00:00+08:00",
              "quickScansSinceFull": 10,
              "lastObservedRows": 200,
              "lastTotalRows": 240,
              "lastScanMode": "quick",
              "lastScanStatus": "complete",
              "pendingCount": 3
            }
            """,
            as: ScanRecommendation.self
        )

        XCTAssertEqual(recommendation.recommendedMode, "full")
        XCTAssertFalse(recommendation.fullRequired)
        XCTAssertEqual(recommendation.reasons, ["quick_scan_limit_reached", "total_row_count_changed"])
        XCTAssertEqual(recommendation.quickScansSinceFull, 10)
        XCTAssertEqual(recommendation.lastObservedRows, 200)
        XCTAssertEqual(recommendation.lastTotalRows, 240)
        XCTAssertEqual(recommendation.pendingCount, 3)
    }

    // MARK: - Conversation 解码

    func testConversationDecoding() throws {
        let conv = try decode(sampleConversationJSON, as: Conversation.self)

        XCTAssertEqual(conv.id, "conv-test-001")
        XCTAssertEqual(conv.title, "虚构家长群")
        XCTAssertEqual(conv.subtitle, "三年级二班")
        XCTAssertEqual(conv.archiveStatus, "active")
        XCTAssertEqual(conv.messageCount, 42)
        XCTAssertEqual(conv.lastArchivedAt, "2024-01-10T12:00:00Z")
        XCTAssertEqual(conv.lastSeenAt, "2024-01-15T09:00:00Z")
    }

    func testConversationMinimalDecoding() throws {
        // 验证 last_archived_at=null 等可选字段不报错
        let conv = try decode(sampleConversationMinimalJSON, as: Conversation.self)

        XCTAssertEqual(conv.id, "conv-test-002")
        XCTAssertNil(conv.title)
        XCTAssertNil(conv.subtitle)
        XCTAssertNil(conv.archiveStatus)
        XCTAssertNil(conv.messageCount)
        XCTAssertNil(conv.lastArchivedAt)
        XCTAssertNil(conv.lastSeenAt)
    }

    // MARK: - Message 解码

    func testMessageDecoding() throws {
        let msg = try decode(sampleMessageJSON, as: Message.self)

        XCTAssertEqual(msg.id, "msg-test-001")
        XCTAssertEqual(msg.sentAt, "2024-01-15T09:30:00Z")
        XCTAssertEqual(msg.timeContext, "上午")
        XCTAssertEqual(msg.sender, "张三家长")
        XCTAssertEqual(msg.direction, "inbound")
        XCTAssertEqual(msg.messageType, "text")
        XCTAssertEqual(msg.content, "老师好，今天作业已经完成")
        XCTAssertEqual(msg.confidence, 0.95)
    }

    // MARK: - TaskInfo 解码

    func testTaskInfoDecoding() throws {
        let task = try decode(sampleTaskJSON, as: TaskInfo.self)

        XCTAssertEqual(task.id, "task-test-001")
        XCTAssertEqual(task.command, "scan")
        XCTAssertEqual(task.status, "running")
        XCTAssertEqual(task.phase, "scanning")
        XCTAssertEqual(task.progress, 75)
        XCTAssertEqual(task.startedAt, "2024-01-15T08:00:00Z")
        XCTAssertNil(task.finishedAt)
        XCTAssertNil(task.error)
    }

    func testFailedTaskErrorCodeDecoding() throws {
        let task = try decode(
            """
            {
              "id": "task-test-failed",
              "command": "sync-start",
              "status": "failed",
              "phase": "failed",
              "progress": 100,
              "error": "需要授予辅助功能权限",
              "errorCode": "accessibility_permission_required"
            }
            """,
            as: TaskInfo.self
        )

        XCTAssertEqual(task.error, "需要授予辅助功能权限")
        XCTAssertEqual(task.errorCode, "accessibility_permission_required")
    }

    func testTaskOperationalStateDecoding() throws {
        let task = try decode(
            """
            {
              "id":"task-operational",
              "command":"sync-start",
              "status":"failed",
              "operationalState":{
                "status":"failed",
                "phase":"sync",
                "progress":100,
                "error":{
                  "code":"accessibility_permission_required",
                  "stage":"sync",
                  "scope":"system",
                  "recoverable":true,
                  "retryable":false,
                  "recommendedAction":"open_accessibility_settings",
                  "cause":"缺少权限",
                  "nextStep":"打开系统设置",
                  "message":"缺少权限"
                }
              }
            }
            """,
            as: TaskInfo.self
        )

        XCTAssertEqual(task.status, "failed")
        XCTAssertEqual(task.operationalState?.status, "failed")
        XCTAssertEqual(task.operationalState?.error?.recommendedAction, "open_accessibility_settings")
    }

    func testSummarizeBatchTaskInfoDecoding() throws {
        // 验证 summarize-batch 专属字段
        let task = try decode(sampleSummarizeBatchTaskJSON, as: TaskInfo.self)

        XCTAssertEqual(task.id, "task-sum-001")
        XCTAssertEqual(task.command, "summarize-batch")
        XCTAssertEqual(task.status, "done")
        XCTAssertEqual(task.targetCount, 5)
        XCTAssertEqual(task.completedCount, 4)
        XCTAssertEqual(task.failedCount, 1)
        XCTAssertEqual(task.failureStrategy, "isolate")

        let results = task.results
        XCTAssertEqual(results?.count, 2)
        XCTAssertEqual(results?[0].conversationId, "conv-test-001")
        XCTAssertEqual(results?[0].status, "ok")
        XCTAssertEqual(results?[0].summaryId, "sum-001")
        XCTAssertEqual(results?[0].chunkCount, 2)

        let failures = task.failures
        XCTAssertEqual(failures?.count, 1)
        XCTAssertEqual(failures?[0].conversationId, "conv-test-003")
        XCTAssertEqual(failures?[0].error, "模型超时")
    }

    // MARK: - TriageSegment 解码

    func testTriageSegmentDecoding() throws {
        let seg = try decode(sampleTriageSegmentJSON, as: TriageSegment.self)

        XCTAssertEqual(seg.id, "seg-test-001")
        XCTAssertEqual(seg.sourceId, "src-test")
        XCTAssertEqual(seg.sourceWatermark, 100)
        XCTAssertEqual(seg.conversationId, "conv-test-001")
        XCTAssertEqual(seg.conversationTitle, "虚构家长群")
        XCTAssertEqual(seg.messageIds, ["msg-001", "msg-002", "msg-003"])
        XCTAssertEqual(seg.decision, "worth_processing")
        XCTAssertEqual(seg.status, "ready_delivery")
        XCTAssertEqual(seg.reasonCodes, ["student_academic_update", "student_attendance"])
        XCTAssertEqual(seg.classifier, "local-llm")
        XCTAssertEqual(seg.modelProfileId, "profile-test")
        XCTAssertEqual(seg.directoryVersion, "dir-v1")
        XCTAssertEqual(seg.semesterId, "sem-2024")

        // students
        XCTAssertEqual(seg.students.count, 2)
        XCTAssertEqual(seg.students[0].id, "stu-001")
        XCTAssertEqual(seg.students[0].name, "张三")
        XCTAssertEqual(seg.students[0].studentId, "S001")
        XCTAssertEqual(seg.students[1].name, "李四")

        // unmatchedStudentNames
        XCTAssertEqual(seg.unmatchedStudentNames, ["王五"])

        // delivery
        XCTAssertEqual(seg.delivery?.status, "pending")
        XCTAssertEqual(seg.delivery?.attemptCount, 0)
        XCTAssertNil(seg.delivery?.errorCode)
    }

    // MARK: - HandoffResponse 解码

    func testHandoffResponseDecoding() throws {
        let handoff = try decode(sampleHandoffJSON, as: HandoffResponse.self)

        XCTAssertEqual(handoff.root, "/tmp/exchange-root")
        XCTAssertEqual(handoff.readyCount, 2)
        XCTAssertEqual(handoff.publishedCount, 5)

        // readyItems
        XCTAssertEqual(handoff.readyItems.count, 1)
        XCTAssertEqual(handoff.readyItems[0].id, "seg-test-001")
        XCTAssertEqual(handoff.readyItems[0].conversationId, "conv-test-001")
        XCTAssertEqual(handoff.readyItems[0].conversationTitle, "虚构家长群")
        XCTAssertEqual(handoff.readyItems[0].messageCount, 3)
        XCTAssertEqual(handoff.readyItems[0].decision, "worth_processing")

        // packages
        XCTAssertEqual(handoff.packages.count, 1)
        XCTAssertEqual(handoff.packages[0].packageId, "pkg-test-001")
        XCTAssertEqual(handoff.packages[0].conversationId, "conv-test-001")
        XCTAssertEqual(handoff.packages[0].messageCount, 3)

        // receipt（嵌套在 package 中）
        let receipt = handoff.packages[0].receipt
        XCTAssertEqual(receipt?.status, "accepted")
        XCTAssertEqual(receipt?.receiptId, "rcpt-001")
        XCTAssertEqual(receipt?.packageSha256, "abc123")
        XCTAssertEqual(receipt?.contractVersion, "wcc.student-track-file.v1")

        // revisionCandidates
        XCTAssertEqual(handoff.revisionCapabilityReady, true)
        XCTAssertEqual(handoff.revisionCandidates.count, 1)
        XCTAssertEqual(handoff.revisionCandidates[0].packageId, "pkg-test-001")
        XCTAssertEqual(handoff.revisionCandidates[0].conversationId, "conv-test-001")
        XCTAssertEqual(handoff.revisionCandidates[0].conversationTitle, "虚构家长群")
        XCTAssertEqual(handoff.revisionCandidates[0].revisionNumber, 1)
        XCTAssertEqual(handoff.revisionCandidates[0].diffSummary?.previousMessageCount, 2)
        XCTAssertEqual(handoff.revisionCandidates[0].diffSummary?.currentMessageCount, 3)
        XCTAssertEqual(handoff.revisionCandidates[0].diffSummary?.addedMessageIds, ["msg-003"])
        XCTAssertEqual(handoff.revisionCandidates[0].diffSummary?.classificationChanged, true)
    }

    // MARK: - ExceptionsResponse 解码

    func testExceptionsResponseDecoding() throws {
        let exc = try decode(sampleExceptionsJSON, as: ExceptionsResponse.self)

        XCTAssertEqual(exc.scope, "active")
        XCTAssertNil(exc.category)
        XCTAssertEqual(exc.counts["pending_alignment"], 2)
        XCTAssertEqual(exc.counts["needs_triage"], 1)
        XCTAssertEqual(exc.counts["delivery_failed"], 1)
        XCTAssertEqual(exc.total, 4)
        XCTAssertEqual(exc.categories, ["alignment", "triage", "delivery"])
        XCTAssertEqual(exc.labels["alignment"], "姓名对齐")
        XCTAssertEqual(exc.labels["delivery"], "转交异常")

        // items
        XCTAssertEqual(exc.items.count, 1)
        let item = exc.items[0]
        XCTAssertEqual(item.id, "exc-001")
        XCTAssertEqual(item.category, "alignment")
        XCTAssertEqual(item.status, "pending_alignment")
        XCTAssertEqual(item.reasonCodes, ["name_not_in_directory"])
        XCTAssertEqual(item.retryable, true)
        XCTAssertEqual(item.trashable, false)
        XCTAssertEqual(item.deferrable, true)
        XCTAssertEqual(item.unmatchedStudentNames, ["王五"])
        XCTAssertEqual(item.messageIds, ["msg-001", "msg-002"])
    }

    // MARK: - SettingsResponse 解码

    func testSettingsResponseDecoding() throws {
        let settings = try decode(sampleSettingsJSON, as: SettingsResponse.self)

        // model
        XCTAssertEqual(settings.model?.cloudModelEnabled, false)
        XCTAssertEqual(settings.model?.provider, "openai")
        XCTAssertEqual(settings.model?.baseUrl, "http://127.0.0.1:11434")
        XCTAssertEqual(settings.model?.model, "虚构模型")
        XCTAssertEqual(settings.model?.reasoningEffort, "low")

        // privacy
        XCTAssertEqual(settings.privacy?.retentionDays, 30)
        XCTAssertEqual(settings.privacy?.noticeRead, true)

        // paths
        XCTAssertEqual(settings.paths?.archiveDatabase, "/tmp/archive.sqlite3")

        // keychainConfigured
        XCTAssertEqual(settings.keychainConfigured, true)

        // modelProfiles
        XCTAssertEqual(settings.modelProfiles?.count, 2)
        XCTAssertEqual(settings.modelProfiles?[0].id, "profile-local")
        XCTAssertEqual(settings.modelProfiles?[0].location, "local")
        XCTAssertEqual(settings.modelProfiles?[1].id, "profile-cloud")
        XCTAssertEqual(settings.modelProfiles?[1].location, "cloud")

        // modelAssignments
        XCTAssertEqual(settings.modelAssignments?.triageProfileId, "profile-local")
        XCTAssertEqual(settings.modelAssignments?.summaryProfileId, "profile-cloud")

        // conversationPolicy
        XCTAssertEqual(settings.conversationPolicy?.enabled, true)
        XCTAssertEqual(settings.conversationPolicy?.mode, "all_except_denylist")
        XCTAssertEqual(settings.conversationPolicy?.denyConversationIds, ["conv-blocked-001"])
        XCTAssertEqual(settings.conversationPolicy?.excludeTitlePatterns, ["广告"])

        // studentTrack
        XCTAssertEqual(settings.studentTrack?.enabled, true)
        XCTAssertEqual(settings.studentTrack?.baseUrl, "http://127.0.0.1:8000")
        XCTAssertEqual(settings.studentTrack?.tokenConfigured, true)

        // rosterPolicy
        XCTAssertEqual(settings.rosterPolicy?.enabled, true)
        XCTAssertEqual(settings.rosterPolicy?.bindingMode, "automatic")
    }

    // MARK: - 错误响应解码

    func testErrorStringDecoding() {
        // {detail: "string"} 形式
        let error = APIError.from(statusCode: 400, data: sampleErrorStringJSON.data(using: .utf8)!)

        if case let .httpError(statusCode, message, code, retryable, scope, _) = error {
            XCTAssertEqual(statusCode, 400)
            XCTAssertEqual(message, "请求参数错误")
            XCTAssertNil(code)
            XCTAssertNil(retryable)
            XCTAssertNil(scope)
        } else {
            XCTFail("期望 httpError，实际：\(error)")
        }
    }

    func testErrorObjectDecoding() {
        // {detail: {code, scope, retryable, message, runId}} 形式
        let error = APIError.from(statusCode: 409, data: sampleErrorObjectJSON.data(using: .utf8)!)

        if case let .httpError(statusCode, message, code, retryable, scope, _) = error {
            XCTAssertEqual(statusCode, 409)
            XCTAssertEqual(message, "已有任务在运行")
            XCTAssertEqual(code, "pipeline_busy")
            XCTAssertEqual(retryable, true)
            XCTAssertEqual(scope, "system")
        } else {
            XCTFail("期望 httpError，实际：\(error)")
        }
    }

    func testErrorInvalidBody() {
        // 无效 JSON body 应返回无 message 的 httpError
        let error = APIError.from(statusCode: 500, data: "not json".data(using: .utf8)!)

        if case let .httpError(statusCode, message, code, retryable, scope, _) = error {
            XCTAssertEqual(statusCode, 500)
            XCTAssertNil(message)
            XCTAssertNil(code)
            XCTAssertNil(retryable)
            XCTAssertNil(scope)
        } else {
            XCTFail("期望 httpError，实际：\(error)")
        }
    }

    // MARK: - Receipt 解码

    func testReceiptAcceptedDecoding() throws {
        let receipt = try decode(sampleReceiptAcceptedJSON, as: HandoffReceipt.self)
        XCTAssertEqual(receipt.status, "accepted")
        XCTAssertEqual(receipt.outcome, "imported")
        XCTAssertNil(receipt.code)
        XCTAssertEqual(receipt.contractVersion, "wcc.student-track-file.v1")
        XCTAssertEqual(receipt.receiptId, "rcpt-001")
    }

    func testReceiptDuplicateDecoding() throws {
        let receipt = try decode(sampleReceiptDuplicateJSON, as: HandoffReceipt.self)
        XCTAssertEqual(receipt.status, "duplicate")
        XCTAssertEqual(receipt.code, "package_conflict")
        XCTAssertEqual(receipt.outcome, "skipped")
    }

    func testReceiptRejectedDecoding() throws {
        let receipt = try decode(sampleReceiptRejectedJSON, as: HandoffReceipt.self)
        XCTAssertEqual(receipt.status, "rejected")
        XCTAssertEqual(receipt.code, "evidence_mismatch")
        XCTAssertEqual(receipt.outcome, "rejected")
    }

    func testReceiptRetryableFailureDecoding() throws {
        let receipt = try decode(sampleReceiptRetryableFailureJSON, as: HandoffReceipt.self)
        XCTAssertEqual(receipt.status, "retryable_failure")
        XCTAssertEqual(receipt.code, "service_unavailable")
        XCTAssertEqual(receipt.outcome, "failed")
    }

    // MARK: - 空数组处理

    func testEmptyArrayDecoding() throws {
        // 空 [] 响应能正确解码为空数组
        let conversations: [Conversation] = try decode(sampleEmptyArrayJSON)
        XCTAssertEqual(conversations.count, 0)

        let segments: [TriageSegment] = try decode(sampleEmptyArrayJSON)
        XCTAssertEqual(segments.count, 0)
    }

    // MARK: - 可选字段处理

    func testOptionalFieldsDecoding() throws {
        // 验证缺少可选字段时解码不报错
        let json = """
        {"id": "conv-min"}
        """
        let conv = try decode(json, as: Conversation.self)
        XCTAssertEqual(conv.id, "conv-min")
        XCTAssertNil(conv.title)
        XCTAssertNil(conv.messageCount)
    }

    // MARK: - ConversationPolicy snake_case 兼容

    func testConversationPolicySnakeCaseDecoding() throws {
        // POST /api/v1/settings/conversation-policy 返回 snake_case
        let json = """
        {
          "enabled": true,
          "mode": "allowlist",
          "allow_conversation_ids": ["conv-001"],
          "deny_conversation_ids": [],
          "include_title_patterns": ["家长"],
          "exclude_title_patterns": [],
          "exclude_subtitle_patterns": []
        }
        """
        let policy = try decode(json, as: ConversationPolicy.self)
        XCTAssertEqual(policy.enabled, true)
        XCTAssertEqual(policy.mode, "allowlist")
        XCTAssertEqual(policy.allowConversationIds, ["conv-001"])
        XCTAssertEqual(policy.includeTitlePatterns, ["家长"])
    }

    func testConversationPolicyCamelCaseDecoding() throws {
        // GET /api/v1/settings 返回 camelCase
        let json = """
        {
          "enabled": false,
          "mode": "denylist",
          "allowConversationIds": [],
          "denyConversationIds": ["conv-002"],
          "includeTitlePatterns": [],
          "excludeTitlePatterns": ["测试"],
          "excludeSubtitlePatterns": []
        }
        """
        let policy = try decode(json, as: ConversationPolicy.self)
        XCTAssertEqual(policy.enabled, false)
        XCTAssertEqual(policy.mode, "denylist")
        XCTAssertEqual(policy.denyConversationIds, ["conv-002"])
        XCTAssertEqual(policy.excludeTitlePatterns, ["测试"])
    }

    // MARK: - ConversationSummary 容错解码

    func testConversationSummaryMissingOptionalFields() throws {
        // 验证 sourceMessageIds 和 evidence 缺失时使用默认空集合
        let json = """
        {"id": "sum-001"}
        """
        let summary = try decode(json, as: ConversationSummary.self)
        XCTAssertEqual(summary.id, "sum-001")
        XCTAssertEqual(summary.sourceMessageIds, [])
        XCTAssertEqual(summary.evidence, [:])
    }

    // MARK: - DirectoryResponse 解码

    func testDirectoryResponseDecoding() throws {
        let json = """
        {
          "version": "dir-v1",
          "source": "student-track",
          "scope": {"semesterId": "sem-001", "classId": "cls-001"},
          "classes": [{"id": "cls-001", "name": "三年级二班"}],
          "semesters": [{"id": "sem-001", "name": "2024春季"}],
          "sessions": [{"id": "sess-001", "classId": "cls-001", "semesterId": "sem-001"}],
          "students": [
            {"id": "stu-001", "studentId": "S001", "name": "张三", "classId": "cls-001"}
          ],
          "cache": {
            "state": "fresh",
            "ageHours": 1.5,
            "staleAfterHours": 24,
            "expiresAfterHours": 168,
            "createdAt": "2024-01-15T08:00:00Z"
          }
        }
        """
        let dir = try decode(json, as: DirectoryResponse.self)
        XCTAssertEqual(dir.version, "dir-v1")
        XCTAssertEqual(dir.students.count, 1)
        XCTAssertEqual(dir.students[0].name, "张三")
        XCTAssertEqual(dir.cache.state, "fresh")
        XCTAssertEqual(dir.cache.staleAfterHours, 24)
    }
}
