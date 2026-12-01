import Foundation
import Observation

struct ReviewCandidateList: Codable {
    let sourceId: String
    let candidates: [ReviewWorkflowCandidate]
}

struct ReviewWorkflowCandidate: Codable, Identifiable {
    struct TimeRange: Codable { let start: String?; let end: String? }
    struct Approval: Codable { let fingerprint: String?; let confirmedAt: String? }
    struct Evidence: Codable { let messages: [ReviewMessage] }
    struct DurableState: Codable {
        let packageExists: Bool
        let markerExists: Bool
        let markerValid: Bool
        let evidenceMatches: Bool
        let code: String?
    }
    let id: String
    let sourceId: String
    let status: String
    let conversationId: String
    let conversationTitle: String
    let timeRange: TimeRange
    let unknownDirections: Int
    let fingerprint: String
    let approval: Approval?
    let evidence: Evidence?
    let evidenceError: String?
    let receipt: HandoffReceipt?
    let durableState: DurableState
    let recoverable: Bool
}

struct ReviewMessage: Codable, Identifiable {
    let id: String
    let content: String?
    let direction: String?
    let sentAt: String?
    let timeContext: String?
}

enum ReviewWorkflowAction: String {
    case confirm, publish, recover
    var label: String {
        switch self { case .confirm: "确认这份证据"; case .publish: "发布本地中转包"; case .recover: "恢复未完成发布" }
    }
    func confirmation(for id: String) -> String {
        switch self {
        case .confirm: "CONFIRM_EVIDENCE:\(id)"
        case .publish: "PUBLISH_EVIDENCE:\(id)"
        case .recover: "RECOVER_EVIDENCE:\(id)"
        }
    }
}

struct ReviewWorkflowRequest: Encodable {
    let sourceId: String
    let expectedFingerprint: String
    let confirmation: String
    let dryRun: Bool
}

struct ReviewWorkflowResult: Codable {
    let action: String
    let dryRun: Bool
    let status: String
    let candidate: ReviewWorkflowCandidate
    let publication: HandoffPublishItem?
    let reversibility: String
}

enum ReceiptPresentation {
    static func label(_ receipt: HandoffReceipt?) -> String {
        guard let receipt else { return "等待 ST 回执" }
        switch receipt.status {
        case "accepted", "duplicate":
            if receipt.outcome == "pending_review" { return "ST 已接收 · 待人工审核" }
            if receipt.outcome == "no_value" { return "ST 已处理 · 无入库价值" }
            return "回执结果需核对"
        case "retryable_failure": return "ST 可重试失败 · \(receipt.code ?? "原因未知")"
        case "rejected": return "ST 拒绝 · \(receipt.code ?? "原因未知")"
        default: return "回执状态需核对"
        }
    }
}

@MainActor
protocol ReviewWorkflowAPIClient {
    func fetchReviewCandidates() async throws -> ReviewCandidateList
    func fetchReviewCandidate(id: String) async throws -> ReviewWorkflowCandidate
    func runReviewAction(id: String, action: ReviewWorkflowAction, request: ReviewWorkflowRequest) async throws -> ReviewWorkflowResult
}

@Observable
@MainActor
final class ReviewWorkflowWorkspace {
    private(set) var candidates: [ReviewWorkflowCandidate] = []
    private(set) var selectedID = ""
    private(set) var detail: ReviewWorkflowCandidate?
    private(set) var plan: ReviewWorkflowResult?
    private(set) var pendingAction: ReviewWorkflowAction?
    private(set) var loading = false
    private(set) var busy = false
    private(set) var error: String?
    private(set) var notice: String?
    private(set) var hasLoaded = false
    @ObservationIgnored private let api: any ReviewWorkflowAPIClient
    @ObservationIgnored private var selectionGeneration = 0

    init(api: any ReviewWorkflowAPIClient) { self.api = api }

    func refresh() async {
        guard !busy else { return }
        loading = true
        defer { loading = false }
        do {
            let response = try await api.fetchReviewCandidates()
            candidates = response.candidates
            hasLoaded = true
            error = nil
            if !selectedID.isEmpty {
                if candidates.contains(where: { $0.id == selectedID }) {
                    await select(selectedID)
                } else {
                    selectedID = ""
                    detail = nil
                    cancelPlan()
                }
            }
        } catch { self.error = error.localizedDescription }
    }

    func select(_ id: String) async {
        guard !busy else { return }
        selectionGeneration += 1
        let generation = selectionGeneration
        selectedID = id
        detail = nil
        notice = nil
        error = nil
        cancelPlan()
        do {
            let candidate = try await api.fetchReviewCandidate(id: id)
            guard generation == selectionGeneration else { return }
            detail = candidate
        } catch {
            if generation == selectionGeneration { self.error = error.localizedDescription }
        }
    }

    func prepare(_ action: ReviewWorkflowAction) async {
        guard let detail, !busy else { return }
        busy = true
        defer { busy = false }
        error = nil
        notice = nil
        cancelPlan()
        do {
            let result = try await api.runReviewAction(id: detail.id, action: action, request: ReviewWorkflowRequest(
                sourceId: detail.sourceId, expectedFingerprint: detail.fingerprint, confirmation: "", dryRun: true
            ))
            guard result.dryRun else { throw URLError(.badServerResponse) }
            plan = result
            pendingAction = action
            self.detail = result.candidate
        } catch { self.error = error.localizedDescription }
    }

    /// The view calls this only after the teacher checks the displayed target and plan.
    func applyPreparedAction() async {
        guard let plan, plan.dryRun, let action = pendingAction, !busy else { return }
        busy = true
        defer { busy = false }
        error = nil
        do {
            let candidate = plan.candidate
            let result = try await api.runReviewAction(id: candidate.id, action: action, request: ReviewWorkflowRequest(
                sourceId: candidate.sourceId, expectedFingerprint: candidate.fingerprint,
                confirmation: action.confirmation(for: candidate.id), dryRun: false
            ))
            guard !result.dryRun else { throw URLError(.badServerResponse) }
            detail = result.candidate
            if let index = candidates.firstIndex(where: { $0.id == result.candidate.id }) { candidates[index] = result.candidate }
            notice = result.status == "duplicate" ? "操作已完成，重复调用未新增中转包。" : "已完成：\(action.label)。"
            cancelPlan()
        } catch { self.error = error.localizedDescription }
    }

    func cancelPlan() { plan = nil; pendingAction = nil }
}
