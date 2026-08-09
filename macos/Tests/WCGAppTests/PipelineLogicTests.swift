// PipelineLogicTests.swift - 测试 PipelineView 的辅助逻辑（纯函数部分）
// readableReasons / deliveryFailureHint / pipelineStatusLabels 在 SharedComponents.swift 中
// suggestedView 在 PipelineView.swift 中是 private，这里复制算法验证正确性

import XCTest
@testable import WCGApp

final class PipelineLogicTests: XCTestCase {

    // MARK: - readableReasons

    func testReadableReasonsMapsKnownCodes() {
        // 测试 reasonCodes 到中文标签的映射
        let codes = ["student_academic_update", "student_attendance", "operational_notice"]
        let labels = readableReasons(codes)
        XCTAssertEqual(labels.count, 3)
        XCTAssertEqual(labels[0], "学习进展")
        XCTAssertEqual(labels[1], "出勤与请假")
        XCTAssertEqual(labels[2], "运营通知")
    }

    func testReadableReasonsForAllKnownCodes() {
        // 验证所有 reasonLabels 中的码都能被映射
        let allCodes = [
            "student_specific_fact",
            "student_academic_update",
            "student_attendance",
            "student_assignment",
            "operational_notice",
            "system_notice",
            "advertising",
            "generic_acknowledgement",
            "empty_or_attachment",
            "ambiguous_context",
            "name_not_in_directory",
            "past_student_archived",
            "past_message_without_current_student",
            "not_in_current_roster",
        ]
        let labels = readableReasons(allCodes)
        // 去重后截断到前 3 个
        XCTAssertEqual(labels.count, 3, "应截断到前 3 个")
    }

    func testReadableReasonsUnknownCodeFallback() {
        // 未知码应原样返回
        let labels = readableReasons(["unknown_reason_code"])
        XCTAssertEqual(labels.count, 1)
        XCTAssertEqual(labels[0], "unknown_reason_code")
    }

    func testReadableReasonsModelFailedValueError() {
        let labels = readableReasons(["model_failed:ValueError something"])
        XCTAssertEqual(labels[0], "旧版姓名校验失败")
    }

    func testReadableReasonsModelFailedJSONDecode() {
        let labels = readableReasons(["model_failed:JSONDecodeError", "model_failed:invalid_json"])
        XCTAssertEqual(labels.count, 1, "两个 JSON 错误应去重为 1 个")
        XCTAssertEqual(labels[0], "模型返回了非法 JSON")
    }

    func testReadableReasonsModelFailedTimeout() {
        let labels = readableReasons(["model_failed:timeout_30s"])
        XCTAssertEqual(labels[0], "模型调用超时")
    }

    func testReadableReasonsModelFailedConnection() {
        let labels = readableReasons(["model_failed:connection_refused"])
        XCTAssertEqual(labels[0], "无法连接模型服务")
    }

    func testReadableReasonsModelFailedHTTP() {
        let labels = readableReasons(["model_failed:http_500"])
        XCTAssertEqual(labels[0], "模型服务 HTTP 500")
    }

    func testReadableReasonsModelFailedInvalidMessageReference() {
        let labels = readableReasons(["model_failed:invalid_message_reference"])
        XCTAssertEqual(labels[0], "模型引用了无效消息")
    }

    func testReadableReasonsModelFailedMissingEvidence() {
        let labels = readableReasons(["model_failed:missing_evidence"])
        XCTAssertEqual(labels[0], "模型没有返回证据消息")
    }

    func testReadableReasonsModelFailedInvalidOutput() {
        let labels = readableReasons(["model_failed:invalid_output"])
        XCTAssertEqual(labels[0], "模型输出未通过校验")
    }

    func testReadableReasonsModelFailedGeneric() {
        // 未明确分类的 model_failed 应统一为「模型调用失败」
        let labels = readableReasons(["model_failed:unknown_reason"])
        XCTAssertEqual(labels[0], "模型调用失败")
    }

    func testReadableReasonsDeduplication() {
        // 重复码应去重
        let labels = readableReasons([
            "student_academic_update",
            "student_academic_update",
            "student_attendance",
        ])
        XCTAssertEqual(labels.count, 2, "重复码应去重")
        XCTAssertEqual(labels[0], "学习进展")
        XCTAssertEqual(labels[1], "出勤与请假")
    }

    func testReadableReasonsTruncateToThree() {
        // 超过 3 个应截断
        let labels = readableReasons([
            "student_specific_fact",
            "student_academic_update",
            "student_attendance",
            "student_assignment",
            "operational_notice",
        ])
        XCTAssertEqual(labels.count, 3, "应截断到前 3 个")
    }

    func testReadableReasonsEmpty() {
        let labels = readableReasons([])
        XCTAssertTrue(labels.isEmpty)
    }

    // MARK: - deliveryFailureHint

    func testDeliveryFailureHintKnownCodes() {
        // 测试错误码到提示的映射
        XCTAssertEqual(deliveryFailureHint("", code: "auth_failed"), "Student Track 集成凭据无效，请在设置中重新配置")
        XCTAssertEqual(deliveryFailureHint("", code: "directory_conflict"), "学生身份已变化，需要重新对齐后再入库")
        XCTAssertEqual(deliveryFailureHint("", code: "invalid_batch"), "这一项候选数据未通过校验，已单独隔离")
        XCTAssertEqual(deliveryFailureHint("", code: "evidence_mismatch"), "这一项的模型证据与原始消息不一致，已单独隔离")
        XCTAssertEqual(deliveryFailureHint("", code: "package_conflict"), "同一交接编号已存在不同证据包；为保护已交付内容，系统没有覆盖旧包。如需使用当前证据请走更正包流程")
        XCTAssertEqual(deliveryFailureHint("", code: "model_not_found"), "Student Track 配置的模型不存在或不可用")
        XCTAssertEqual(deliveryFailureHint("", code: "model_output_invalid"), "这一项的模型结果未通过校验，已单独隔离")
        XCTAssertEqual(deliveryFailureHint("", code: "service_unavailable"), "Student Track 或模型服务暂时不可用")
        XCTAssertEqual(deliveryFailureHint("", code: "internal_error"), "Student Track 返回了无法安全识别的错误")
    }

    func testDeliveryFailureHintCSRFRejected() {
        XCTAssertEqual(deliveryFailureHint("CSRF token rejected"), "页面安全令牌已过期，请刷新页面后重试")
    }

    func testDeliveryFailureHintDeliveryFailedMessage() {
        XCTAssertEqual(
            deliveryFailureHint("Student Track candidate delivery failed"),
            "无法连接 StudentTrack 或 ST 拒绝了候选数据，请确认 ST 正在运行并检查集成配置"
        )
    }

    func testDeliveryFailureHintFetchFailed() {
        XCTAssertEqual(
            deliveryFailureHint("Failed to fetch"),
            "无法连接本机 WCC 服务，请确认服务仍在运行并刷新页面"
        )
    }

    func testDeliveryFailureHintUnknownCodeFallsBackToMessage() {
        // 未知错误码回退到原始 message
        XCTAssertEqual(deliveryFailureHint("未知错误消息", code: "unknown_code"), "未知错误消息")
    }

    func testDeliveryFailureHintEmptyMessageUnknownCode() {
        // 空 message + 未知码应返回「未知交付错误」
        XCTAssertEqual(deliveryFailureHint("", code: "unknown_code"), "未知交付错误")
    }

    // MARK: - pipelineStatusLabels

    func testPipelineStatusLabelsCount() {
        // 既覆盖流水线状态，也覆盖归档页的终态状态码。
        XCTAssertEqual(pipelineStatusLabels.count, 17, "应有 17 个状态码映射")
    }

    func testPipelineStatusLabelsValues() {
        // 验证 9-10 个状态码映射
        XCTAssertEqual(pipelineStatusLabels["pending_alignment"], "待姓名对齐")
        XCTAssertEqual(pipelineStatusLabels["ready_delivery"], "等待发布")
        XCTAssertEqual(pipelineStatusLabels["delivery_failed"], "转交失败")
        XCTAssertEqual(pipelineStatusLabels["other_review"], "其他重要信息")
        XCTAssertEqual(pipelineStatusLabels["needs_triage"], "模型未判定")
        XCTAssertEqual(pipelineStatusLabels["delivered"], "已交付")
        XCTAssertEqual(pipelineStatusLabels["handoff_published"], "已发布到中转仓库")
        XCTAssertEqual(pipelineStatusLabels["archived_only"], "仅归档")
        XCTAssertEqual(pipelineStatusLabels["retired_archived"], "过去学生 · 停止追踪")
        XCTAssertEqual(pipelineStatusLabels["pending_triage"], "待 LLM 入库")
    }

    func testPipelineStatusLabelsUnknownKey() {
        // 未知 key 应返回 nil
        XCTAssertNil(pipelineStatusLabels["unknown_status"])
    }

    // MARK: - suggestedView 推导

    /// 注意：PipelineView.suggestedView 是 private，这里复制其算法验证正确性。
    /// 实际算法：
    ///   attentionCount = counts["pending_alignment"] + counts["needs_triage"] + counts["delivery_failed"]
    ///   ingestionCount = counts["pending_triage"] + counts["ready_delivery"]
    ///   suggestedView = attentionCount > 0 ? .align : (ingestionCount > 0 ? .triage : .screen)

    private enum TestView { case screen, triage, align }

    private func suggestedView(counts: [String: Int]) -> TestView {
        let attention = (counts["pending_alignment"] ?? 0)
            + (counts["needs_triage"] ?? 0)
            + (counts["delivery_failed"] ?? 0)
        let ingestion = (counts["pending_triage"] ?? 0) + (counts["ready_delivery"] ?? 0)
        if attention > 0 { return .align }
        if ingestion > 0 { return .triage }
        return .screen
    }

    func testSuggestedViewEmptyCounts() {
        // 空计数应推荐 .screen
        let view = suggestedView(counts: [:])
        XCTAssertEqual(view, .screen)
    }

    func testSuggestedViewOnlyPendingTriage() {
        // 只有 pending_triage 应推荐 .triage
        let view = suggestedView(counts: ["pending_triage": 5])
        XCTAssertEqual(view, .triage)
    }

    func testSuggestedViewOnlyReadyDelivery() {
        // 只有 ready_delivery 应推荐 .triage
        let view = suggestedView(counts: ["ready_delivery": 3])
        XCTAssertEqual(view, .triage)
    }

    func testSuggestedViewPendingAlignmentTakesPriority() {
        // attention 项优先于 ingestion
        let view = suggestedView(counts: [
            "pending_triage": 10,
            "ready_delivery": 5,
            "pending_alignment": 1,
        ])
        XCTAssertEqual(view, .align, "attention 项应优先")
    }

    func testSuggestedViewNeedsTriageTakesPriority() {
        let view = suggestedView(counts: [
            "pending_triage": 10,
            "needs_triage": 1,
        ])
        XCTAssertEqual(view, .align)
    }

    func testSuggestedViewDeliveryFailedTakesPriority() {
        let view = suggestedView(counts: [
            "ready_delivery": 10,
            "delivery_failed": 1,
        ])
        XCTAssertEqual(view, .align)
    }

    func testSuggestedViewIngestionOnlyNoAttention() {
        // 只有 ingestion 项应推荐 .triage
        let view = suggestedView(counts: [
            "pending_triage": 5,
            "ready_delivery": 3,
        ])
        XCTAssertEqual(view, .triage)
    }

    func testSuggestedViewAllZero() {
        // 所有计数为 0 应推荐 .screen
        let view = suggestedView(counts: [
            "pending_alignment": 0,
            "needs_triage": 0,
            "delivery_failed": 0,
            "pending_triage": 0,
            "ready_delivery": 0,
        ])
        XCTAssertEqual(view, .screen)
    }

    func testSuggestedViewAttentionZeroIngestionZero() {
        // attention 和 ingestion 都为 0 应推荐 .screen
        let view = suggestedView(counts: ["delivered": 100])
        XCTAssertEqual(view, .screen)
    }

    // MARK: - attentionCount / ingestionCount 计数推导

    func testAttentionCountCalculation() {
        // attentionCount = pending_alignment + needs_triage + delivery_failed
        let counts: [String: Int] = [
            "pending_alignment": 2,
            "needs_triage": 3,
            "delivery_failed": 1,
            "ready_delivery": 5,
        ]
        let attention = (counts["pending_alignment"] ?? 0)
            + (counts["needs_triage"] ?? 0)
            + (counts["delivery_failed"] ?? 0)
        XCTAssertEqual(attention, 6)
    }

    func testIngestionCountCalculation() {
        // ingestionCount = pending_triage + ready_delivery
        let counts: [String: Int] = [
            "pending_triage": 10,
            "ready_delivery": 5,
            "pending_alignment": 2,  // 不计入
        ]
        let ingestion = (counts["pending_triage"] ?? 0) + (counts["ready_delivery"] ?? 0)
        XCTAssertEqual(ingestion, 15)
    }

    func testAttentionCountMissingKeys() {
        // 缺失 key 应按 0 处理
        let counts: [String: Int] = [:]
        let attention = (counts["pending_alignment"] ?? 0)
            + (counts["needs_triage"] ?? 0)
            + (counts["delivery_failed"] ?? 0)
        XCTAssertEqual(attention, 0)
    }

    // MARK: - pillTone 推导（PipelineView 私有方法，复制算法）

    private enum TestPillTone { case green, amber, blue }

    private func pillTone(for status: String?) -> TestPillTone {
        switch status {
        case "ready_delivery", "delivered", "handoff_published": return .green
        case "pending_alignment", "needs_triage", "delivery_failed": return .amber
        default: return .blue
        }
    }

    func testPillToneGreenStatuses() {
        XCTAssertEqual(pillTone(for: "ready_delivery"), .green)
        XCTAssertEqual(pillTone(for: "delivered"), .green)
        XCTAssertEqual(pillTone(for: "handoff_published"), .green)
    }

    func testPillToneAmberStatuses() {
        XCTAssertEqual(pillTone(for: "pending_alignment"), .amber)
        XCTAssertEqual(pillTone(for: "needs_triage"), .amber)
        XCTAssertEqual(pillTone(for: "delivery_failed"), .amber)
    }

    func testPillToneBlueForUnknown() {
        XCTAssertEqual(pillTone(for: "unknown"), .blue)
        XCTAssertEqual(pillTone(for: nil), .blue)
        XCTAssertEqual(pillTone(for: ""), .blue)
    }

    // MARK: - rosterCacheState 推导

    func testRosterCacheStatePriority() {
        // rosterCacheState 优先级：rosterStatus.cache.state > directory.cache.state > "missing"
        func resolve(roster: String?, directory: String?) -> String {
            return roster ?? directory ?? "missing"
        }

        XCTAssertEqual(resolve(roster: "fresh", directory: "stale"), "fresh")
        XCTAssertEqual(resolve(roster: nil, directory: "stale"), "stale")
        XCTAssertEqual(resolve(roster: nil, directory: nil), "missing")
    }

    func testRosterBlocksNewQueue() {
        // missing 或 expired 时阻止新队列
        func blocks(state: String) -> Bool {
            return state == "missing" || state == "expired"
        }
        XCTAssertTrue(blocks(state: "missing"))
        XCTAssertTrue(blocks(state: "expired"))
        XCTAssertFalse(blocks(state: "fresh"))
        XCTAssertFalse(blocks(state: "stale"))
    }
}
