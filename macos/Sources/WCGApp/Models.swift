// Models.swift - API 响应数据模型
// SwiftUI 所使用的 API Codable 结构体

import Foundation

struct BackendIdentity: Codable, Equatable {
    let service: String
    let apiVersion: String
    let appVersion: String
    let pid: Int32
    var preview: Bool? = nil

    func matchesPreviewMode(_ expected: Bool) -> Bool {
        (preview == true) == expected
    }
}

struct OperationalError: Codable, Equatable {
    let code: String?
    let stage: String?
    let scope: String?
    let recoverable: Bool?
    let retryable: Bool?
    let recommendedAction: String?
    let cause: String?
    let nextStep: String?
    let message: String?
}

struct OperationalState: Codable, Equatable {
    let status: String
    let phase: String?
    let progress: Int?
    let error: OperationalError?
}

struct DoctorReport: Codable, Equatable {
    let overallStatus: String
    let observedAt: String
    let checks: [DoctorCheck]
}

struct DoctorCheck: Codable, Equatable, Identifiable {
    let id: String
    let title: String
    let status: String
    let error: OperationalError?
}

// MARK: - 概览

struct ScanRecommendation: Codable, Equatable {
    let recommendedMode: String
    let fullRequired: Bool
    let reasons: [String]
    let lastFullScanAt: String?
    let quickScansSinceFull: Int
    let lastObservedRows: Int?
    let lastTotalRows: Int?
    let lastCoverageRatio: Double?
    let lastScanMode: String?
    let lastScanStatus: String?
    let pendingCount: Int?
}

/// /api/v1/overview 响应
/// 后端返回嵌套结构，此处通过自定义解码映射为 OverviewView 所需的扁平字段
struct OverviewData: Codable {
    let conversations: Int
    let messages: Int
    var messagePackages: Int
    var pendingTriage: Int
    var pendingHandoff: Int
    var openExceptions: Int
    let lastSyncAt: String?
    let safetyMode: String
    let cloudModelEnabled: Bool
    let draftInsertionEnabled: Bool
    let tasks: [TaskInfo]
    let scanRecommendation: ScanRecommendation?

    // 解码用的后端嵌套键
    private enum BackendKeys: String, CodingKey {
        case archive, candidates, sync, tasks, scanRecommendation
        case safetyMode
        case cloudModelEnabled, draftInsertionEnabled
    }

    private enum ArchiveKeys: String, CodingKey {
        case conversations, messages
    }

    private enum SyncKeys: String, CodingKey {
        case startedAt = "started_at"
    }

    // 编码用的扁平键
    enum CodingKeys: String, CodingKey {
        case conversations, messages, messagePackages
        case pendingTriage, pendingHandoff, openExceptions
        case lastSyncAt, safetyMode, cloudModelEnabled, draftInsertionEnabled, tasks
        case scanRecommendation
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: BackendKeys.self)

        // archive.conversations 是 {状态: 数量} 字典，求和得到总会话数
        let archive = try container.nestedContainer(keyedBy: ArchiveKeys.self, forKey: .archive)
        let convDict = try archive.decode([String: Int].self, forKey: .conversations)
        conversations = convDict.values.reduce(0, +)
        messages = try archive.decode(Int.self, forKey: .messages)

        // candidates 是 {状态: 数量} 字典（snake_case 键）
        let candidatesDict = try container.decode([String: Int].self, forKey: .candidates)
        messagePackages = candidatesDict.values.reduce(0, +)
        pendingTriage = candidatesDict["pending_review"] ?? 0
        pendingHandoff = candidatesDict["confirmed"] ?? 0

        // 概览接口不含异常计数，默认 0
        openExceptions = 0

        // sync.started_at 作为最近同步时间
        let sync = try container.nestedContainer(keyedBy: SyncKeys.self, forKey: .sync)
        lastSyncAt = try sync.decodeIfPresent(String.self, forKey: .startedAt)

        safetyMode = try container.decodeIfPresent(String.self, forKey: .safetyMode) ?? ""
        cloudModelEnabled = try container.decodeIfPresent(Bool.self, forKey: .cloudModelEnabled) ?? false
        draftInsertionEnabled = try container.decodeIfPresent(Bool.self, forKey: .draftInsertionEnabled) ?? false
        tasks = try container.decodeIfPresent([TaskInfo].self, forKey: .tasks) ?? []
        scanRecommendation = try container.decodeIfPresent(ScanRecommendation.self, forKey: .scanRecommendation)
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(conversations, forKey: .conversations)
        try container.encode(messages, forKey: .messages)
        try container.encode(messagePackages, forKey: .messagePackages)
        try container.encode(pendingTriage, forKey: .pendingTriage)
        try container.encode(pendingHandoff, forKey: .pendingHandoff)
        try container.encode(openExceptions, forKey: .openExceptions)
        try container.encodeIfPresent(lastSyncAt, forKey: .lastSyncAt)
        try container.encode(safetyMode, forKey: .safetyMode)
        try container.encode(cloudModelEnabled, forKey: .cloudModelEnabled)
        try container.encode(draftInsertionEnabled, forKey: .draftInsertionEnabled)
        try container.encode(tasks, forKey: .tasks)
        try container.encodeIfPresent(scanRecommendation, forKey: .scanRecommendation)
    }
}

// MARK: - 任务

/// POST /api/v1/tasks/{command} 和 POST /api/v1/summaries/batch 响应
struct TaskInfo: Codable {
    let id: String
    let command: String
    let status: String
    let phase: String?
    let progress: Int?
    let startedAt: String?
    let finishedAt: String?
    let error: String?
    let errorCode: String?
    let targetCount: Int?
    let completedCount: Int?
    let failedCount: Int?
    let failureStrategy: String?
    let restoreUnreadEnabled: Bool?
    let scanMode: String?
    let observedRows: Int?
    let totalRows: Int?
    let coverageRatio: Double?
    let coverageComplete: Bool?
    let stopReason: String?
    let fullScanRecommended: Bool?
    let recommendationReasons: [String]?
    let jobId: String?
    let remainingCount: Int?
    let checkpointCount: Int?
    let pageCount: Int?
    let gatedCount: Int?
    let staleArchivedCount: Int?
    let readyCount: Int?
    let readyRemainingCount: Int?
    let attentionCount: Int?
    let needsAttentionCount: Int?
    let publishedCount: Int?
    let archivedCount: Int?
    let deliveryFailedCount: Int?
    let revisionPendingCount: Int?
    let runId: String?
    let continuous: Bool?
    let stopRequested: Bool?
    let restartable: Bool?
    let result: TaskResult?
    let results: [TaskResultItem]?
    let failures: [TaskFailure]?
    let operationalState: OperationalState?
    var currentTargetTitle: String? = nil
}

/// TaskInfo 仅按关键字段判等：用于 onChange 检测任务列表整体状态变化，
/// 避免对 result/results/failures 等复杂嵌套结构要求 Equatable。
extension TaskInfo: Equatable {
    static func == (lhs: TaskInfo, rhs: TaskInfo) -> Bool {
        lhs.id == rhs.id
            && lhs.status == rhs.status
            && lhs.phase == rhs.phase
            && lhs.progress == rhs.progress
            && lhs.startedAt == rhs.startedAt
            && lhs.finishedAt == rhs.finishedAt
            && lhs.error == rhs.error
            && lhs.errorCode == rhs.errorCode
            && lhs.targetCount == rhs.targetCount
            && lhs.completedCount == rhs.completedCount
            && lhs.failedCount == rhs.failedCount
            && lhs.failureStrategy == rhs.failureStrategy
            && lhs.restoreUnreadEnabled == rhs.restoreUnreadEnabled
            && lhs.scanMode == rhs.scanMode
            && lhs.observedRows == rhs.observedRows
            && lhs.totalRows == rhs.totalRows
            && lhs.coverageRatio == rhs.coverageRatio
            && lhs.coverageComplete == rhs.coverageComplete
            && lhs.stopReason == rhs.stopReason
            && lhs.fullScanRecommended == rhs.fullScanRecommended
            && lhs.recommendationReasons == rhs.recommendationReasons
            && lhs.jobId == rhs.jobId
            && lhs.remainingCount == rhs.remainingCount
            && lhs.checkpointCount == rhs.checkpointCount
            && lhs.pageCount == rhs.pageCount
            && lhs.gatedCount == rhs.gatedCount
            && lhs.staleArchivedCount == rhs.staleArchivedCount
            && lhs.readyCount == rhs.readyCount
            && lhs.readyRemainingCount == rhs.readyRemainingCount
            && lhs.attentionCount == rhs.attentionCount
            && lhs.needsAttentionCount == rhs.needsAttentionCount
            && lhs.publishedCount == rhs.publishedCount
            && lhs.archivedCount == rhs.archivedCount
            && lhs.deliveryFailedCount == rhs.deliveryFailedCount
            && lhs.revisionPendingCount == rhs.revisionPendingCount
            && lhs.runId == rhs.runId
            && lhs.continuous == rhs.continuous
            && lhs.stopRequested == rhs.stopRequested
            && lhs.restartable == rhs.restartable
            && lhs.operationalState == rhs.operationalState
            && lhs.currentTargetTitle == rhs.currentTargetTitle
    }
}

extension TaskInfo {
    var isActive: Bool {
        ["queued", "pending", "running"].contains(status)
    }

    var canStop: Bool {
        isActive && stopRequested != true && phase != "stopping"
    }

    var controlsWeComWindow: Bool {
        isActive && ["sync-start", "direction-repair", "draft-fill"].contains(command)
    }

    var displayTitle: String {
        switch command {
        case "sync-start": return "企微同步"
        case "draft-fill": return "草稿填入"
        case "export": return "归档导出"
        case "roster-gate": return "确定性初筛"
        case "triage-publish": return "LLM 筛选与中转发布"
        case "summarize-batch": return "实验摘要"
        case "semantic-index": return "实验索引"
        default: return command
        }
    }
}

struct TaskResult: Codable {
    let result: String?
}

struct TaskResultItem: Codable {
    let conversationId: String?
    let status: String?
    let summaryId: String?
    let chunkCount: Int?
}

struct TaskFailure: Codable {
    let conversationId: String?
    let error: String?
}

// MARK: - 会话与消息（snake_case）

/// GET /api/v1/conversations 响应数组元素
struct Conversation: Codable, Hashable {
    let id: String
    let title: String?
    let subtitle: String?
    let archiveStatus: String?
    let messageCount: Int?
    let lastArchivedAt: String?
    let lastSeenAt: String?

    enum CodingKeys: String, CodingKey {
        case id, title, subtitle
        case archiveStatus = "archive_status"
        case messageCount = "message_count"
        case lastArchivedAt = "last_archived_at"
        case lastSeenAt = "last_seen_at"
    }
}

// MARK: - 受控草稿操作

/// Student Track 已批准草稿包。SwiftUI 只在内存中解码并回传给本机 API，
/// 不把草稿正文写入日志、参数或本地缓存。
struct StudentTrackDraftPackage: Codable {
    let contractVersion: String
    let packageId: String
    let createdAt: String
    let manifestSha256: String
    let plan: DraftPackagePlan
    let items: [DraftPackageItem]
}

struct DraftPackagePlan: Codable {
    let id: String
    let revision: Int
    let type: String
}

struct DraftPackageItem: Codable {
    let itemId: String
    let studentRef: DraftStudentReference
    let text: String
    let textSha256: String
    let approvedAt: String
}

struct DraftStudentReference: Codable {
    let id: String
    let businessId: String
    let displayName: String
}

struct DraftConversationCandidate: Codable, Hashable {
    let conversationId: String
    let conversationTitle: String?
}

struct DraftPackagePreview: Codable {
    let contractVersion: String
    let packageId: String
    let messageSent: Bool
    var items: [DraftPackagePreviewItem]
    let counts: [String: Int]
}

struct DraftPackagePreviewItem: Codable, Identifiable {
    var id: String { itemId }
    let itemId: String
    let studentId: String
    let businessId: String
    let displayName: String
    let textSha256: String
    var conversationId: String?
    let conversationCandidates: [DraftConversationCandidate]
    var status: String

    // 下列字段只存在于 SwiftUI 当前会话状态，不进入原始草稿包。
    var liveRowIndex: Int?
    var liveExpectedSubtitle: String?
    var error: String?
    var errorCode: String?
    var retryable: Bool?
    var mappingDecision: String?
    var useCurrentSelection: Bool?
    var mappingSaved: Bool?
}

struct DraftLiveMatchResponse: Codable {
    let scope: String
    let limit: Int
    let scannedCount: Int
    let totalRowCount: Int
    let matches: [DraftLiveMatch]
}

struct DraftLiveMatch: Codable {
    let conversationId: String
    let status: String
    let rowIndex: Int?
    let expectedSubtitle: String?
}

struct DraftFillResponse: Codable {
    let ok: Bool?
    let conversationId: String?
    let draftLength: Int
    let targetVerified: Bool?
    let teacherVerificationRequired: Bool?
    let messageSent: Bool
    let authorizationVersion: String?
    let mappingSaved: Bool?
    let mappingWarning: String?
}

/// GET /api/v1/conversations/{id}/messages 响应数组元素
enum MessageDirection: String, Codable {
    case incoming
    case outgoing
    case unknown

    init(rawValue: String) {
        switch rawValue.lowercased() {
        case "incoming", "inbound": self = .incoming
        case "outgoing", "outbound": self = .outgoing
        default: self = .unknown
        }
    }

    var displayName: String {
        switch self {
        case .incoming: return "对方"
        case .outgoing: return "我方"
        case .unknown: return "未知"
        }
    }
}

func messageDirectionLabel(_ rawValue: String?) -> String {
    MessageDirection(rawValue: rawValue ?? "").displayName
}

struct Message: Codable {
    let id: String
    let sentAt: String?
    let timeContext: String?
    let sender: String?
    let direction: String?
    let messageType: String?
    let content: String?
    let confidence: Double?

    enum CodingKeys: String, CodingKey {
        case id, sender, direction, content, confidence
        case sentAt = "sent_at"
        case timeContext = "time_context"
        case messageType = "message_type"
    }
}

// MARK: - 消息包

/// GET /api/v1/message-packages 响应
struct MessagePackageResponse: Codable {
    let contractVersion: String
    let source: MessagePackageSource
    let afterWatermark: Int
    let nextWatermark: Int
    let hasMore: Bool
    let packages: [MessagePackage]
    let stats: MessagePackageStats
}

struct MessagePackageSource: Codable {
    let id: String
    let label: String?
    let type: String?
    let accountLabel: String?
}

struct MessagePackage: Codable {
    let id: String
    let sourceId: String?
    let sourceWatermark: Int?
    let conversation: PackageConversation
    let timeRange: PackageTimeRange?
    let completeness: PackageCompleteness?
    let classification: PackageClassification?
    let messages: [PackageMessage]
    let fingerprint: String?
}

struct PackageConversation: Codable {
    let id: String
    let title: String?
}

struct PackageTimeRange: Codable {
    let start: String?
    let end: String?
    let timezone: String?
}

struct PackageCompleteness: Codable {
    let archiveStatus: String?
    let sourceMessageCount: Int?
}

struct PackageClassification: Codable {
    let worthProcessing: Bool?
    let decision: String?
    let reasons: [String]?
    let classifier: String?
}

struct PackageMessage: Codable {
    let id: String?
    let sender: String?
    let direction: String?
    let sentAt: String?
    let timeContext: String?
    let type: String?
    let content: String?
    let confidence: Double?
}

struct MessagePackageStats: Codable {
    let scannedMessages: Int?
    let candidatePackages: Int?
    let returnedPackages: Int?
}

// MARK: - 通讯录

/// GET /api/v1/directory 响应
struct DirectoryResponse: Codable {
    let version: String
    let source: String?
    let scope: DirectoryScope?
    let classes: [DirectoryClass]
    let semesters: [DirectorySemester]
    let sessions: [DirectorySession]
    let students: [DirectoryStudent]
    let cache: DirectoryCacheStatus
}

struct DirectoryScope: Codable {
    let semesterId: String?
    let classId: String?
}

struct DirectoryStudent: Codable {
    let id: String
    let studentId: String?
    let name: String?
    let classId: String?
}

struct DirectoryClass: Codable {
    let id: String?
    let name: String?
}

struct DirectorySemester: Codable {
    let id: String?
    let name: String?
}

struct DirectorySession: Codable {
    let id: String?
    let classId: String?
    let semesterId: String?
}

struct DirectoryCacheStatus: Codable {
    let state: String?
    let ageHours: Double?
    let staleAfterHours: Int?
    let expiresAfterHours: Int?
    let createdAt: String?
}

/// GET /api/v1/directory/refresh-status 响应
struct RosterRefreshStatus: Codable {
    let policy: RosterPolicy
    let lastAttemptAt: String?
    let lastSuccessfulAt: String?
    let lastDirectoryVersion: String?
    let lastError: String?
    let studentCount: Int?
    let newStudentCount: Int?
    let pendingSuggestionCount: Int?
    let suggestions: [BindingSuggestion]
    let cache: DirectoryCacheStatus
}

struct RosterPolicy: Codable {
    let enabled: Bool?
    let bindingMode: String?
}

struct BindingSuggestion: Codable {
    let id: String
    let status: String?
    let sourceId: String?
    let conversationId: String?
    let conversationTitle: String?
    let studentId: String?
    let studentBusinessId: String?
    let studentName: String?
    let snapshotVersion: String?
    let reason: String?
    let createdAt: String?
    let resolvedAt: String?
}

/// POST /api/v1/directory/refresh 响应
struct DirectoryRefreshResponse: Codable {
    let policy: RosterPolicy?
    let lastAttemptAt: String?
    let lastSuccessfulAt: String?
    let lastDirectoryVersion: String?
    let lastError: String?
    let studentCount: Int?
    let newStudentCount: Int?
    let pendingSuggestionCount: Int?
    let suggestions: [BindingSuggestion]?
    let cache: DirectoryCacheStatus?
    let suggestionsCreated: Int?
    let automaticBindingsCreated: Int?
    let refreshed: Bool?
    let directoryVersion: String?
}

/// POST /api/v1/directory/binding-suggestions/{id}/accept 响应
struct BindingAcceptResponse: Codable {
    let suggestion: BindingSuggestion
    let mapping: SourceIdentityMapping
}

struct DirectoryMappingRequest: Encodable {
    let studentId: String
    let conversationId: String
}

struct SourceIdentityMapping: Codable {
    let sourceId: String?
    let conversationId: String?
    let conversationTitle: String?
    let studentId: String?
    let studentBusinessId: String?
    let studentName: String?
    let snapshotVersion: String?
    let confirmedAt: String?
    let status: String?
}

// MARK: - 分诊

/// GET /api/v1/triage 响应数组元素
/// 也用于 align、retry 等单条操作返回
struct TriageSegment: Codable {
    let id: String
    let sourceId: String?
    let sourceWatermark: Int?
    let conversationId: String?
    let conversationTitle: String?
    let timeStart: String?
    let timeEnd: String?
    let messageIds: [String]
    let fingerprint: String?
    let decision: String?
    let status: String?
    let reasonCodes: [String]
    let classifier: String?
    let modelProfileId: String?
    let modelName: String?
    let directoryVersion: String?
    let semesterId: String?
    let students: [TriageStudent]
    let unmatchedStudentNames: [String]
    let deferredAt: String?
    let trashedAt: String?
    let delivery: SegmentDelivery?
    let createdAt: String?
    let updatedAt: String?
}

struct TriageStudent: Codable {
    let id: String?
    let studentId: String?
    let name: String?
    let classId: String?
    let matchMethod: String?
    let matchStatus: String?
}

struct SegmentDelivery: Codable {
    let status: String?
    let attemptCount: Int?
    let remoteStatus: String?
    let errorCode: String?
    let updatedAt: String?
}

/// GET /api/v1/triage/progress 响应
struct TriageProgress: Codable {
    let sourceId: String?
    let gatePending: Int?
    let triageWatermarkRemaining: Int?
    let segmentCount: Int?
    let failed: Int?
    let unresolvedLlm: Int?
    let quarantinedDelivery: Int?
    let baselineSecondsPerItem: Double?
    let archiveThresholdMonths: Int?
    let pendingTriage: Int?
    let pendingAlignment: Int?
    let readyDelivery: Int?
    let otherReview: Int?
    let needsTriage: Int?
    let deliveryFailed: Int?
    let archivedOnly: Int?
    let retiredArchived: Int?
    let delivered: Int?
    let operationalState: OperationalState?
}

/// GET /api/v1/triage/incomplete 响应
struct TriageIncompleteSummary: Codable {
    let pendingTriage: Int
    let pendingAlignment: Int
    let readyDelivery: Int
    let otherReview: Int
    let needsTriage: Int
    let deliveryFailed: Int
    let archivedOnly: Int
    let retiredArchived: Int
    let delivered: Int
}

/// POST /api/v1/roster-gate/run 响应
struct RosterGateResult: Codable {
    let sourceId: String?
    let gated: Int?
    let archived: Int?
    let pendingTriage: Int?
    let staleArchived: Int?
    let scopedConversations: Int?
    let startWatermark: Int?
    let nextWatermark: Int?
    let hasMore: Bool?
    let directoryVersion: String?
    let runId: String?
}

/// GET /api/v1/roster-gate/progress 响应
struct RosterGateProgress: Codable {
    let sourceId: String?
    let gatePending: Int?
    let pendingTriage: Int?
    let totalSegments: Int?
}

/// POST /api/v1/triage/run 响应
struct TriageRunResult: Codable {
    let processed: Int
    let segments: [TriageSegment]
    let hasMore: Bool?
    let remainingPending: Int?
    let directoryVersion: String?
    let runId: String?
}

/// POST /api/v1/triage/batch-status 响应
struct BatchStatusResult: Codable {
    let updated: Int
    let status: String?
    let reasonCode: String?
}

/// POST /api/v1/triage/archive-policy 响应
struct ArchivePolicyResponse: Codable {
    let thresholdMonths: Int
}

/// GET /api/v1/triage/retired-eligibility 响应
struct RetiredEligibilityResponse: Codable {
    let thresholdMonths: Int
    let items: [RetiredEligibilityItem]
    let archived: [RetiredStudentIdentity]
}

struct RetiredEligibilityItem: Codable {
    let studentName: String
    let lastMessageAt: String?
    let segmentCount: Int?
    let inCurrentDirectory: Bool?
    let eligible: Bool?
    let reason: String?
}

struct RetiredStudentIdentity: Codable {
    let studentName: String
    let lastMessageAt: String?
    let thresholdMonths: Int?
    let archivedAt: String?
}

/// POST /api/v1/triage/archive-retired 响应
struct ArchiveRetiredResult: Codable {
    let archivedNames: Int?
    let studentNames: [String]?
    let thresholdMonths: Int?
}

/// GET /api/v1/triage/preference-recovery 响应。
struct PreferenceRecoveryPreview: Codable {
    let archived: Int
    let eligible: Int
    let directEligible: Int
    let questionAnswerEligible: Int
    let limit: Int
}

/// POST /api/v1/triage/preference-recovery 响应。
struct PreferenceRecoveryResult: Codable {
    let attempted: Int
    let recovered: Int
    let published: Int
    let unchanged: Int
    let failed: Int
    let remaining: Int
    let errors: [PreferenceRecoveryFailure]
}

struct PreferenceRecoveryFailure: Codable {
    let segmentId: String
    let code: String
}

// MARK: - 中转包

/// GET /api/v1/handoff 响应
struct HandoffResponse: Codable {
    let root: String?
    let readyCount: Int
    let publishedCount: Int
    let readyItems: [HandoffReadyItem]
    let packages: [HandoffPackage]
    let revisionCapabilityReady: Bool?
    let revisionCandidates: [HandoffRevisionCandidate]
}

struct HandoffReadyItem: Codable {
    let id: String
    let sourceId: String?
    let conversationId: String?
    let conversationTitle: String?
    let messageCount: Int?
    let decision: String?
    let reasonCodes: [String]?
    let students: [TriageStudent]?
    let updatedAt: String?
}

struct HandoffPackage: Codable {
    let packageId: String
    let sourceId: String?
    let conversationId: String?
    let conversationTitle: String?
    let messageCount: Int?
    let producedAt: String?
    let receipt: HandoffReceipt?
    let evidenceFingerprint: String?
}

struct HandoffReceipt: Codable {
    let contractVersion: String?
    let receiptId: String?
    let packageId: String?
    let packageSha256: String?
    let processedAt: String?
    let consumerVersion: String?
    let status: String?
    let outcome: String?
    let code: String?
}

struct HandoffRevisionCandidate: Codable, Identifiable {
    var id: String { packageId }
    let packageId: String
    let rootPackageId: String?
    let parentPackageId: String?
    let revisionNumber: Int?
    let segmentId: String?
    let conversationId: String?
    let conversationTitle: String?
    let fingerprintAlgorithm: String?
    let evidenceFingerprint: String?
    let status: String?
    let packageSha256: String?
    let diffSummary: HandoffRevisionDiffSummary?
    let createdAt: String?
    let updatedAt: String?
    let publishedAt: String?
}

/// `_revision_diff` contains values with different JSON types. Keeping the
/// shape typed prevents one revision from making the whole handoff response
/// undecodable.
struct HandoffRevisionDiffSummary: Codable, Equatable {
    let previousMessageCount: Int?
    let currentMessageCount: Int?
    let addedMessageIds: [String]?
    let removedMessageIds: [String]?
    let timeRangeChanged: Bool?
    let classificationChanged: Bool?
}

/// POST /api/v1/handoff/publish 响应（批量发布）
struct HandoffPublishResult: Codable {
    let published: Int
    let duplicates: Int
    let failed: Int
    let items: [HandoffPublishItem]
    let errors: [HandoffPublishError]
}

/// POST /api/v1/handoff/publish/{segment_id} 响应（单条发布）
typealias HandoffPublishItem = HandoffPublishResultItem

struct HandoffPublishResultItem: Codable {
    let packageId: String
    let sourceId: String?
    let packageSha256: String?
    let status: String?
    let exchangeRoot: String?
}

struct HandoffPublishError: Codable {
    let packageId: String?
    let code: String?
}

/// POST /api/v1/handoff/revisions/{package_id}/publish 响应
struct RevisionPublishResult: Codable {
    let packageId: String
    let sourceId: String?
    let packageSha256: String?
    let status: String?
    let exchangeRoot: String?
    let rootPackageId: String?
    let parentPackageId: String?
    let revisionNumber: Int?
}

// MARK: - 异常

/// GET /api/v1/exceptions 响应
struct ExceptionsResponse: Codable {
    let scope: String
    let category: String?
    let counts: [String: Int]
    let total: Int
    let items: [ExceptionListItem]
    let categories: [String]
    let labels: [String: String]
}

/// 异常列表项（camelCase，来自 _render_exception_row）
struct ExceptionListItem: Codable {
    let id: String?
    let category: String?
    let stage: String?
    let title: String?
    let conversationId: String?
    let decision: String?
    let status: String?
    let reasonCodes: [String]
    let errorCode: String?
    let retryable: Bool?
    let trashable: Bool?
    let deferrable: Bool?
    let recommendedAction: String?
    let categoryLabel: String?
    let students: [ExceptionListStudent]
    let unmatchedStudentNames: [String]
    let messageCount: Int?
    let messageIds: [String]
    let deferredAt: String?
    let trashedAt: String?
    let deliveryErrorCode: String?
    let deliveryAttemptCount: Int?
    let updatedAt: String?
    let createdAt: String?
}

struct ExceptionListStudent: Codable {
    let id: String?
    let name: String?
    let studentId: String?
}

/// POST /api/v1/exceptions/{id}/* 单条操作响应（snake_case 原始数据库行）
struct ExceptionRow: Codable {
    let id: String
    let status: String?
    let decision: String?
    let sourceId: String?
    let conversationId: String?
    let conversationTitle: String?
    let deferredAt: String?
    let trashedAt: String?
    let createdAt: String?
    let updatedAt: String?

    enum CodingKeys: String, CodingKey {
        case id, status, decision
        case sourceId = "source_id"
        case conversationId = "conversation_id"
        case conversationTitle = "conversation_title"
        case deferredAt = "deferred_at"
        case trashedAt = "trashed_at"
        case createdAt = "created_at"
        case updatedAt = "updated_at"
    }
}

/// POST /api/v1/exceptions/{defer|resume|trash|restore} 批量操作响应
struct BatchActionResult: Codable {
    let updated: Int
    let ids: [String]
}

// MARK: - 摘要

/// GET /api/v1/summaries/targets 响应
struct SummaryTargetsResponse: Codable {
    let scope: String
    let validScopes: [String]
    let items: [SummaryTarget]
}

struct SummaryTarget: Codable {
    let conversationId: String?
    let conversationTitle: String?
    let subtitle: String?
    let messageCount: Int?
    let lastMessageAt: String?
    let lastArchivedAt: String?
    let watermarkSequence: Int?
    let newMessageCount: Int?
    let eligibleMessageCount: Int?
    let summary: ConversationSummary?
    let scope: String?
    let inScope: Bool?
    let decision: String?
    let feedbackUse: String?
}

struct SummaryEvidence: Codable, Hashable {
    let messageId: String
    let quote: String
}

struct ValuableSummaryFragment: Codable, Hashable {
    let messageId: String
    let reason: String
    let quote: String
}

struct CandidateSummaryAction: Codable, Hashable {
    let action: String
    let dueAt: String?
    let responsibleParty: String
    let evidence: [SummaryEvidence]
}

/// GET /api/v1/summaries 响应数组元素
struct ConversationSummary: Codable {
    let id: String
    let conversationId: String?
    let conversationTitle: String?
    let summary: String?
    let deltaSummary: String?
    let sourceMessageIds: [String]
    let evidence: [SummaryEvidence]
    let firstSequence: Int?
    let lastSequence: Int?
    let firstMessageAt: String?
    let lastMessageAt: String?
    let chunkFingerprint: String?
    let cumulativeFingerprint: String?
    let previousSummaryId: String?
    let modelProvider: String?
    let modelName: String?
    let modelVersion: String?
    let summaryVersion: String?
    let createdAt: String?
    let scope: String?
    let focus: String?
    let valuableFragments: [ValuableSummaryFragment]
    let candidateActions: [CandidateSummaryAction]
    let directionCounts: [String: Int]

    enum CodingKeys: String, CodingKey {
        case id, conversationId, conversationTitle, summary, deltaSummary, sourceMessageIds, evidence
        case firstSequence, lastSequence, firstMessageAt, lastMessageAt
        case chunkFingerprint, cumulativeFingerprint, previousSummaryId
        case modelProvider, modelName, modelVersion, summaryVersion, createdAt
        case scope, focus, valuableFragments, candidateActions, directionCounts
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decode(String.self, forKey: .id)
        conversationId = try container.decodeIfPresent(String.self, forKey: .conversationId)
        conversationTitle = try container.decodeIfPresent(String.self, forKey: .conversationTitle)
        summary = try container.decodeIfPresent(String.self, forKey: .summary)
        deltaSummary = try container.decodeIfPresent(String.self, forKey: .deltaSummary)
        sourceMessageIds = try container.decodeIfPresent([String].self, forKey: .sourceMessageIds) ?? []
        if let values = try? container.decode([SummaryEvidence].self, forKey: .evidence) {
            evidence = values
        } else if let legacy = try? container.decode([String: String].self, forKey: .evidence) {
            evidence = legacy.map { SummaryEvidence(messageId: $0.key, quote: $0.value) }
        } else {
            evidence = []
        }
        firstSequence = try container.decodeIfPresent(Int.self, forKey: .firstSequence)
        lastSequence = try container.decodeIfPresent(Int.self, forKey: .lastSequence)
        firstMessageAt = try container.decodeIfPresent(String.self, forKey: .firstMessageAt)
        lastMessageAt = try container.decodeIfPresent(String.self, forKey: .lastMessageAt)
        chunkFingerprint = try container.decodeIfPresent(String.self, forKey: .chunkFingerprint)
        cumulativeFingerprint = try container.decodeIfPresent(String.self, forKey: .cumulativeFingerprint)
        previousSummaryId = try container.decodeIfPresent(String.self, forKey: .previousSummaryId)
        modelProvider = try container.decodeIfPresent(String.self, forKey: .modelProvider)
        modelName = try container.decodeIfPresent(String.self, forKey: .modelName)
        modelVersion = try container.decodeIfPresent(String.self, forKey: .modelVersion)
        summaryVersion = try container.decodeIfPresent(String.self, forKey: .summaryVersion)
        createdAt = try container.decodeIfPresent(String.self, forKey: .createdAt)
        scope = try container.decodeIfPresent(String.self, forKey: .scope)
        focus = try container.decodeIfPresent(String.self, forKey: .focus)
        valuableFragments = try container.decodeIfPresent([ValuableSummaryFragment].self, forKey: .valuableFragments) ?? []
        candidateActions = try container.decodeIfPresent([CandidateSummaryAction].self, forKey: .candidateActions) ?? []
        directionCounts = try container.decodeIfPresent([String: Int].self, forKey: .directionCounts) ?? [:]
    }
}

/// POST /api/v1/summaries/plan 响应
struct SummaryPlan: Codable {
    let conversationCount: Int
    let items: [SummaryPlanItem]
    let estimatedModelCalls: Int?
    let failureStrategy: String?
}

struct SummaryPlanItem: Codable {
    let conversationId: String?
    let conversationTitle: String?
    let pendingMessageCount: Int?
    let eligibleMessageCount: Int?
    let nextChunkMessageCount: Int?
    let remainingMessageCount: Int?
    let estimatedModelCalls: Int?
    let invalidationReason: String?
    let previousSummaryId: String?
    let scope: String?
    let endDate: String?
    let focus: String?
    let poolFingerprint: String?
}

// MARK: - 报告

/// GET /api/v1/reports 响应数组元素，也是 POST /api/v1/reports 响应
struct SummaryReport: Codable, Hashable {
    let id: String
    let periodType: String?
    let periodStart: String?
    let periodEnd: String?
    let timezone: String?
    let title: String?
    let contentMarkdown: String?
    let summaryIds: [String]
    let sourceFingerprint: String?
    let createdAt: String?
    let scope: String?
}

/// POST /api/v1/reports/{id}/export 响应
struct ReportExportResult: Codable {
    let markdownPath: String?
    let jsonPath: String?
}

struct SearchIndexStatus: Codable {
    let state: String
    let total: Int
    let ftsCount: Int
    let vectorCount: Int
    let pending: Int
    let embeddingModel: String?
    let embeddingDimension: Int?
    let vectorBackend: String?
    let lastIndexedAt: String?
    let lastError: String?
}

struct EmbeddingCheckResponse: Codable {
    let status: String
    let modelKey: String?
    let loaded: Bool
    let embeddingDimension: Int?
    let lastError: String?
}

struct DirectionCoverage: Codable {
    let textTotal: Int?
    let textKnown: Int?
    let textUnknown: Int?
    let nonTextTotal: Int?

    enum CodingKeys: String, CodingKey {
        case textTotal = "text_total"
        case textKnown = "text_known"
        case textUnknown = "text_unknown"
        case nonTextTotal = "non_text_total"
    }
}

struct DirectionRepairItem: Codable, Identifiable {
    let conversationId: String
    let conversationTitle: String
    let subtitle: String?
    let rowIndex: Int?
    let identityAmbiguous: Bool?
    let identityUnresolved: Bool?
    let coverage: DirectionCoverage
    let unknownTextMessages: Int
    var id: String { conversationId }
}

struct DirectionRepairPreview: Codable {
    let conversationCount: Int
    let unknownTextMessages: Int
    let estimatedWork: Int
    let items: [DirectionRepairItem]
    let status: String
}

struct SearchHistoryItem: Codable, Hashable {
    let question: String
    let answer: String
}

struct SearchEvidenceItem: Codable, Hashable {
    let messageId: String
    let conversationId: String
    let content: String
    let sender: String?
    let direction: String?
    let sentAt: String?
    let context: [SearchContextItem]?
    let isContext: Bool?

    enum CodingKeys: String, CodingKey {
        case messageId = "message_id"
        case conversationId = "conversation_id"
        case content, sender, direction, sentAt = "sent_at", context, isContext
    }
}

struct SearchContextItem: Codable, Hashable {
    let messageId: String
    let content: String
    let sender: String?
    let direction: String?
    let sentAt: String?

    enum CodingKeys: String, CodingKey {
        case messageId = "message_id"
        case content, sender, direction, sentAt = "sent_at"
    }
}

struct SearchCitation: Codable, Hashable {
    let ref: String
    let messageId: String
    let quote: String
}

struct SearchResponse: Codable {
    let status: String
    let answer: String?
    let citations: [SearchCitation]
    let effectiveFilters: [String: String?]
    let indexStatus: SearchIndexStatus
    let retrievalQuery: String?
    let items: [SearchEvidenceItem]
    let semanticError: String?
}

struct SavedSearchAnswer: Codable, Identifiable {
    let id: String
    let question: String
    let retrievalQuery: String
    let answer: String
    let status: String
    let filters: [String: String?]
    let citations: [SearchCitation]
    let evidence: [SearchEvidenceItem]
    let createdAt: String
}

struct SavedSearchAnswerBody: Encodable {
    let question: String
    let retrievalQuery: String
    let answer: String
    let status: String
    let filters: [String: String?]
    let citations: [SearchCitation]
    let evidence: [SearchEvidenceItem]
}

struct DeleteResult: Codable {
    let deleted: Bool
}

// MARK: - 设置

/// GET /api/v1/settings 响应
struct SettingsResponse: Codable {
    let model: ModelSettings?
    let privacy: PrivacySettings?
    let paths: SettingsPaths?
    let keychainConfigured: Bool?
    let modelAuthenticationRequired: Bool?
    let modelProfiles: [ModelProfile]?
    let modelAssignments: ModelAssignments?
    let conversationPolicy: ConversationPolicy?
    let studentTrack: StudentTrackConfig?
    let rosterPolicy: RosterPolicy?
    let operations: DraftOperationSettings?
}

struct DraftOperationSettings: Codable, Equatable {
    let draftInsertionEnabled: Bool?
    let draftAuthorizationVersion: String?
    let draftAuthorizedAt: String?
    let messageSendingEnabled: Bool?
    let restoreUnreadEnabled: Bool?
    let restoreUnreadAuthorizationVersion: String?
    let restoreUnreadAuthorizedAt: String?
}

struct DraftOperationSettingsRequest: Encodable {
    let enabled: Bool
    let acknowledgeNoSendBoundary: Bool
    let restoreUnreadEnabled: Bool
    let acknowledgeRestoreUnreadBoundary: Bool
}

struct DraftFillRequest: Encodable {
    let text: String
    let useCurrentSelection: Bool
    let liveRowIndex: Int?
    let liveExpectedSubtitle: String
    let studentId: String
    let confirmStudentMapping: Bool
    let mappingDecision: String
}

struct DraftLiveMatchRequest: Encodable {
    let conversationIds: [String]
    let scope: String
}

struct PreferenceRecoveryRequest: Encodable {
    let confirmation: String
    let limit: Int
}

struct ModelSettings: Codable {
    let cloudModelEnabled: Bool?
    let provider: String?
    let baseUrl: String?
    let model: String?
    let reasoningEffort: String?
}

struct PrivacySettings: Codable {
    let retentionDays: Int?
    let noticeRead: Bool?
}

struct SettingsPaths: Codable {
    let archiveDatabase: String?
}

struct ModelProfile: Codable {
    let id: String
    let name: String?
    let baseUrl: String?
    let model: String?
    let location: String?
    let capability: String?
    let autoLoad: Bool?
    let managementBaseUrl: String?
    let enabled: Bool?
    let timeoutSeconds: Int?
    let reasoningEffort: String?
    let keychainConfigured: Bool?
}

struct ModelAssignments: Codable {
    let triageProfileId: String?
    let summaryProfileId: String?
    let embeddingProfileId: String?
    let searchAnswerProfileId: String?
}

/// 会话过滤策略
/// GET /api/v1/settings 用 camelCase，POST /api/v1/settings/conversation-policy 用 snake_case
/// 通过自定义解码兼容两种格式
struct ConversationPolicy: Codable {
    let enabled: Bool
    let mode: String
    let allowConversationIds: [String]
    let denyConversationIds: [String]
    let includeTitlePatterns: [String]
    let excludeTitlePatterns: [String]
    let excludeSubtitlePatterns: [String]

    // camelCase 键（GET /settings 返回）
    private enum CamelKeys: String, CodingKey {
        case enabled, mode
        case allowConversationIds, denyConversationIds
        case includeTitlePatterns, excludeTitlePatterns, excludeSubtitlePatterns
    }

    // snake_case 键（POST /settings/conversation-policy 返回）
    private enum SnakeKeys: String, CodingKey {
        case enabled, mode
        case allowConversationIds = "allow_conversation_ids"
        case denyConversationIds = "deny_conversation_ids"
        case includeTitlePatterns = "include_title_patterns"
        case excludeTitlePatterns = "exclude_title_patterns"
        case excludeSubtitlePatterns = "exclude_subtitle_patterns"
    }

    init(from decoder: Decoder) throws {
        let camel = try decoder.container(keyedBy: CamelKeys.self)
        let snake = try decoder.container(keyedBy: SnakeKeys.self)
        // `try` 必须覆盖整个 `??` 链，因为 `??` 是 rethrows，
        // 任一操作数可抛错时整条表达式都需要 try 标注。
        enabled = try (camel.decodeIfPresent(Bool.self, forKey: .enabled)
            ?? snake.decodeIfPresent(Bool.self, forKey: .enabled)) ?? false
        mode = try (camel.decodeIfPresent(String.self, forKey: .mode)
            ?? snake.decodeIfPresent(String.self, forKey: .mode)) ?? "all_except_denylist"
        allowConversationIds = try (camel.decodeIfPresent([String].self, forKey: .allowConversationIds)
            ?? snake.decodeIfPresent([String].self, forKey: .allowConversationIds)) ?? []
        denyConversationIds = try (camel.decodeIfPresent([String].self, forKey: .denyConversationIds)
            ?? snake.decodeIfPresent([String].self, forKey: .denyConversationIds)) ?? []
        includeTitlePatterns = try (camel.decodeIfPresent([String].self, forKey: .includeTitlePatterns)
            ?? snake.decodeIfPresent([String].self, forKey: .includeTitlePatterns)) ?? []
        excludeTitlePatterns = try (camel.decodeIfPresent([String].self, forKey: .excludeTitlePatterns)
            ?? snake.decodeIfPresent([String].self, forKey: .excludeTitlePatterns)) ?? []
        excludeSubtitlePatterns = try (camel.decodeIfPresent([String].self, forKey: .excludeSubtitlePatterns)
            ?? snake.decodeIfPresent([String].self, forKey: .excludeSubtitlePatterns)) ?? []
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CamelKeys.self)
        try container.encode(enabled, forKey: .enabled)
        try container.encode(mode, forKey: .mode)
        try container.encode(allowConversationIds, forKey: .allowConversationIds)
        try container.encode(denyConversationIds, forKey: .denyConversationIds)
        try container.encode(includeTitlePatterns, forKey: .includeTitlePatterns)
        try container.encode(excludeTitlePatterns, forKey: .excludeTitlePatterns)
        try container.encode(excludeSubtitlePatterns, forKey: .excludeSubtitlePatterns)
    }
}

struct StudentTrackConfig: Codable {
    let enabled: Bool?
    let baseUrl: String?
    let tokenConfigured: Bool?
}

// MARK: - 设置请求体

/// POST /api/v1/settings 请求体
struct SettingsSaveRequest: Encodable {
    let cloudModelEnabled: Bool
    let provider: String
    let baseUrl: String
    let model: String
    let reasoningEffort: String
    let retentionDays: Int
    let noticeRead: Bool
}

/// POST /api/v1/settings 响应
struct SettingsSaveResponse: Codable {
    let model: ModelSettings?
    let privacy: PrivacySettings?
    let purged: Int?
}

/// POST /api/v1/settings/model-profiles 请求体
struct ModelProfileRequest: Encodable {
    let id: String
    let name: String
    let baseUrl: String
    let model: String
    let location: String
    let capability: String
    let autoLoad: Bool
    let managementBaseUrl: String?
    let enabled: Bool
    let timeoutSeconds: Int
    let reasoningEffort: String
    let apiKey: String
}

/// POST /api/v1/settings/model-profiles 响应
typealias ModelProfileResponse = ModelProfile

/// POST /api/v1/settings/model-assignments 请求体
struct ModelAssignmentsRequest: Encodable {
    let triageProfileId: String?
    let summaryProfileId: String?
    let embeddingProfileId: String?
    let searchAnswerProfileId: String?
}

/// POST /api/v1/settings/conversation-policy 请求体
struct ConversationPolicyRequest: Encodable {
    let enabled: Bool
    let mode: String
    let allowConversationIds: [String]
    let denyConversationIds: [String]
    let includeTitlePatterns: [String]
    let excludeTitlePatterns: [String]
    let excludeSubtitlePatterns: [String]
}

/// POST /api/v1/settings/student-track 请求体
struct StudentTrackRequest: Encodable {
    let enabled: Bool
    let baseUrl: String
    let token: String
}

/// POST /api/v1/settings/student-track 响应
typealias StudentTrackResponse = StudentTrackConfig

/// POST /api/v1/settings/roster-policy 请求体
struct RosterPolicyRequest: Encodable {
    let enabled: Bool
    let bindingMode: String
}

/// POST /api/v1/settings/model-key 请求体
struct ApiKeyRequest: Encodable {
    let apiKey: String
}

/// POST/DELETE /api/v1/settings/model-key 响应
struct ModelKeyResponse: Codable {
    let configured: Bool
}

/// DELETE /api/v1/privacy/data 请求体
struct DeleteDataRequest: Encodable {
    let confirmation: String
}

// MARK: - 隐私

/// POST /api/v1/privacy/export 响应
struct PrivacyExportResult: Codable {
    let path: String?
    let secretsIncluded: Bool?
}

/// DELETE /api/v1/privacy/data 响应
struct PrivacyDeleteResult: Codable {
    let deleted: PrivacyDeletedCounts?
    let archivePreserved: Bool?
    let studentTrackPreserved: Bool?
}

struct PrivacyDeletedCounts: Codable {
    let candidates: Int?
    let mappings: Int?
    let snapshots: Int?
    let summaries: Int?
    let reports: Int?
    let triageSegments: Int?
    let pipelineRuns: Int?
    let pipelineEvents: Int?
    let handoffLineage: Int?
}

// MARK: - SSE

/// SSE 事件
struct ServerEvent: Sendable {
    let id: Int
    let event: String
    let data: Data
}
