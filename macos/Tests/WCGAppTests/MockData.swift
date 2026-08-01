// MockData.swift - 测试辅助文件
// 集中存放所有测试用的合成 JSON fixture 与 URLProtocol mock
// 所有数据均为虚构，不含真实学生姓名、会话 ID 或消息正文

import Foundation
import XCTest

// MARK: - 合成 JSON Fixture

/// /api/v1/overview 响应：含 archive.conversations 字典、candidates 字典、sync.started_at、safetyMode、cloudModelEnabled、tasks
let sampleOverviewJSON = """
{
  "archive": {
    "conversations": {"active": 10, "archived": 5, "retired": 2},
    "messages": 1024
  },
  "candidates": {
    "pending_review": 3,
    "confirmed": 2,
    "delivered": 8,
    "needs_triage": 1
  },
  "sync": {
    "started_at": "2024-01-15T08:30:00Z"
  },
  "safetyMode": "strict",
  "cloudModelEnabled": false,
  "tasks": [
    {"id": "task-fixture-1", "command": "scan", "status": "running", "phase": "scanning", "progress": 50},
    {"id": "task-fixture-2", "command": "summarize-batch", "status": "done", "phase": "finished", "progress": 100}
  ]
}
"""

/// 不含可选字段的 overview（验证默认值）
let sampleOverviewMinimalJSON = """
{
  "archive": {"conversations": {}, "messages": 0},
  "candidates": {},
  "sync": {}
}
"""

/// 单个会话（snake_case）
let sampleConversationJSON = """
{
  "id": "conv-test-001",
  "title": "虚构家长群",
  "subtitle": "三年级二班",
  "archive_status": "active",
  "message_count": 42,
  "last_archived_at": "2024-01-10T12:00:00Z",
  "last_seen_at": "2024-01-15T09:00:00Z"
}
"""

/// 缺少可选字段的会话
let sampleConversationMinimalJSON = """
{
  "id": "conv-test-002",
  "title": null,
  "subtitle": null,
  "archive_status": null,
  "message_count": null,
  "last_archived_at": null,
  "last_seen_at": null
}
"""

/// 单条消息（snake_case）
let sampleMessageJSON = """
{
  "id": "msg-test-001",
  "sent_at": "2024-01-15T09:30:00Z",
  "time_context": "上午",
  "sender": "张三家长",
  "direction": "inbound",
  "message_type": "text",
  "content": "老师好，今天作业已经完成",
  "confidence": 0.95
}
"""

/// 基础 TaskInfo（含 id/command/status/phase/progress/startedAt/finishedAt/error）
let sampleTaskJSON = """
{
  "id": "task-test-001",
  "command": "scan",
  "status": "running",
  "phase": "scanning",
  "progress": 75,
  "startedAt": "2024-01-15T08:00:00Z",
  "finishedAt": null,
  "error": null
}
"""

/// summarize-batch 专属字段 TaskInfo（targetCount/completedCount/failedCount/results/failures）
let sampleSummarizeBatchTaskJSON = """
{
  "id": "task-sum-001",
  "command": "summarize-batch",
  "status": "done",
  "phase": "finished",
  "progress": 100,
  "startedAt": "2024-01-15T08:00:00Z",
  "finishedAt": "2024-01-15T08:30:00Z",
  "error": null,
  "targetCount": 5,
  "completedCount": 4,
  "failedCount": 1,
  "failureStrategy": "isolate",
  "results": [
    {"conversationId": "conv-test-001", "status": "ok", "summaryId": "sum-001", "chunkCount": 2},
    {"conversationId": "conv-test-002", "status": "ok", "summaryId": "sum-002", "chunkCount": 1}
  ],
  "failures": [
    {"conversationId": "conv-test-003", "error": "模型超时"}
  ]
}
"""

/// 完整的 TriageSegment（含 students/unmatchedStudentNames/reasonCodes/delivery）
let sampleTriageSegmentJSON = """
{
  "id": "seg-test-001",
  "sourceId": "src-test",
  "sourceWatermark": 100,
  "conversationId": "conv-test-001",
  "conversationTitle": "虚构家长群",
  "timeStart": "2024-01-15T09:00:00Z",
  "timeEnd": "2024-01-15T09:30:00Z",
  "messageIds": ["msg-001", "msg-002", "msg-003"],
  "fingerprint": "fp-test-001",
  "decision": "worth_processing",
  "status": "ready_delivery",
  "reasonCodes": ["student_academic_update", "student_attendance"],
  "classifier": "local-llm",
  "modelProfileId": "profile-test",
  "modelName": "虚构模型",
  "directoryVersion": "dir-v1",
  "semesterId": "sem-2024",
  "students": [
    {"id": "stu-001", "studentId": "S001", "name": "张三", "classId": "cls-1", "matchMethod": "name_exact", "matchStatus": "matched"},
    {"id": "stu-002", "studentId": "S002", "name": "李四", "classId": "cls-1", "matchMethod": "name_exact", "matchStatus": "matched"}
  ],
  "unmatchedStudentNames": ["王五"],
  "deferredAt": null,
  "trashedAt": null,
  "delivery": {
    "status": "pending",
    "attemptCount": 0,
    "remoteStatus": null,
    "errorCode": null,
    "updatedAt": "2024-01-15T09:35:00Z"
  },
  "createdAt": "2024-01-15T09:30:00Z",
  "updatedAt": "2024-01-15T09:35:00Z"
}
"""

/// 中转包响应（含 readyItems/packages/revisionCandidates/revisionCapabilityReady）
let sampleHandoffJSON = """
{
  "root": "/tmp/exchange-root",
  "readyCount": 2,
  "publishedCount": 5,
  "readyItems": [
    {
      "id": "seg-test-001",
      "sourceId": "src-test",
      "conversationTitle": "虚构家长群",
      "messageCount": 3,
      "decision": "worth_processing",
      "reasonCodes": ["student_academic_update"],
      "students": [
        {"id": "stu-001", "studentId": "S001", "name": "张三", "classId": "cls-1", "matchMethod": "name_exact", "matchStatus": "matched"}
      ],
      "updatedAt": "2024-01-15T09:35:00Z"
    }
  ],
  "packages": [
    {
      "packageId": "pkg-test-001",
      "sourceId": "src-test",
      "conversationTitle": "虚构家长群",
      "messageCount": 3,
      "producedAt": "2024-01-15T09:40:00Z",
      "receipt": {
        "contractVersion": "wcc.student-track-file.v1",
        "receiptId": "rcpt-001",
        "packageId": "pkg-test-001",
        "packageSha256": "abc123",
        "processedAt": "2024-01-15T09:45:00Z",
        "consumerVersion": "st-1.0",
        "status": "accepted",
        "outcome": "imported",
        "code": null
      },
      "evidenceFingerprint": "fp-pkg-001"
    }
  ],
  "revisionCapabilityReady": true,
  "revisionCandidates": [
    {
      "packageId": "pkg-test-001",
      "rootPackageId": "pkg-test-001",
      "parentPackageId": null,
      "revisionNumber": 1,
      "segmentId": "seg-test-001",
      "fingerprintAlgorithm": "sha256",
      "evidenceFingerprint": "fp-pkg-001",
      "status": "pending",
      "packageSha256": "abc123",
      "diffSummary": {
        "previousMessageCount": 2,
        "currentMessageCount": 3,
        "addedMessageIds": ["msg-003"],
        "removedMessageIds": [],
        "timeRangeChanged": false,
        "classificationChanged": true
      },
      "createdAt": "2024-01-15T09:40:00Z",
      "updatedAt": "2024-01-15T09:45:00Z",
      "publishedAt": null
    }
  ]
}
"""

/// 异常响应（含 counts/items/labels/categories）
let sampleExceptionsJSON = """
{
  "scope": "active",
  "category": null,
  "counts": {
    "pending_alignment": 2,
    "needs_triage": 1,
    "delivery_failed": 1
  },
  "total": 4,
  "items": [
    {
      "id": "exc-001",
      "category": "alignment",
      "stage": "triage",
      "title": "姓名未对齐",
      "conversationId": "conv-test-001",
      "decision": "pending",
      "status": "pending_alignment",
      "reasonCodes": ["name_not_in_directory"],
      "errorCode": null,
      "retryable": true,
      "trashable": false,
      "deferrable": true,
      "recommendedAction": "align",
      "categoryLabel": "姓名对齐",
      "students": [],
      "unmatchedStudentNames": ["王五"],
      "messageCount": 5,
      "messageIds": ["msg-001", "msg-002"],
      "deferredAt": null,
      "trashedAt": null,
      "deliveryErrorCode": null,
      "deliveryAttemptCount": 0,
      "updatedAt": "2024-01-15T10:00:00Z",
      "createdAt": "2024-01-15T09:30:00Z"
    }
  ],
  "categories": ["alignment", "triage", "delivery"],
  "labels": {
    "alignment": "姓名对齐",
    "triage": "模型判定",
    "delivery": "转交异常"
  }
}
"""

/// 设置响应（含 model/privacy/paths/keychainConfigured/modelProfiles/modelAssignments/conversationPolicy/studentTrack/rosterPolicy）
let sampleSettingsJSON = """
{
  "model": {
    "cloudModelEnabled": false,
    "provider": "openai",
    "baseUrl": "http://127.0.0.1:11434",
    "model": "虚构模型",
    "reasoningEffort": "low"
  },
  "privacy": {
    "retentionDays": 30,
    "noticeRead": true
  },
  "paths": {
    "archiveDatabase": "/tmp/archive.sqlite3"
  },
  "keychainConfigured": true,
  "modelAuthenticationRequired": false,
  "modelProfiles": [
    {
      "id": "profile-local",
      "name": "本地模型",
      "baseUrl": "http://127.0.0.1:11434",
      "model": "虚构本地模型",
      "location": "local",
      "enabled": true,
      "timeoutSeconds": 60,
      "reasoningEffort": "low",
      "keychainConfigured": false
    },
    {
      "id": "profile-cloud",
      "name": "云端备用",
      "baseUrl": "https://api.example.com",
      "model": "虚构云端模型",
      "location": "cloud",
      "enabled": true,
      "timeoutSeconds": 30,
      "reasoningEffort": "medium",
      "keychainConfigured": true
    }
  ],
  "modelAssignments": {
    "triageProfileId": "profile-local",
    "summaryProfileId": "profile-cloud"
  },
  "conversationPolicy": {
    "enabled": true,
    "mode": "all_except_denylist",
    "allowConversationIds": [],
    "denyConversationIds": ["conv-blocked-001"],
    "includeTitlePatterns": [],
    "excludeTitlePatterns": ["广告"],
    "excludeSubtitlePatterns": []
  },
  "studentTrack": {
    "enabled": true,
    "baseUrl": "http://127.0.0.1:8000",
    "tokenConfigured": true
  },
  "rosterPolicy": {
    "enabled": true,
    "bindingMode": "automatic"
  }
}
"""

/// 错误响应：字符串形式
let sampleErrorStringJSON = """
{"detail": "请求参数错误"}
"""

/// 错误响应：对象形式（含 code/scope/retryable/message/runId）
let sampleErrorObjectJSON = """
{
  "detail": {
    "code": "pipeline_busy",
    "scope": "system",
    "retryable": true,
    "message": "已有任务在运行",
    "runId": "run-001"
  }
}
"""

/// 回执：accepted
let sampleReceiptAcceptedJSON = """
{
  "contractVersion": "wcc.student-track-file.v1",
  "receiptId": "rcpt-001",
  "packageId": "pkg-test-001",
  "packageSha256": "abc123",
  "processedAt": "2024-01-15T09:45:00Z",
  "consumerVersion": "st-1.0",
  "status": "accepted",
  "outcome": "imported",
  "code": null
}
"""

/// 回执：duplicate
let sampleReceiptDuplicateJSON = """
{
  "status": "duplicate",
  "code": "package_conflict",
  "outcome": "skipped"
}
"""

/// 回执：rejected
let sampleReceiptRejectedJSON = """
{
  "status": "rejected",
  "code": "evidence_mismatch",
  "outcome": "rejected"
}
"""

/// 回执：retryable_failure
let sampleReceiptRetryableFailureJSON = """
{
  "status": "retryable_failure",
  "code": "service_unavailable",
  "outcome": "failed"
}
"""

/// 空数组响应
let sampleEmptyArrayJSON = "[]"

/// SSE 事件流：含 id:/event:/data: 帧和 heartbeat
let sampleSSEStream = """
: heartbeat

id: 1
event: task
data: {"id":"task-sse-1","command":"scan","status":"running","phase":"scanning","progress":50}

id: 2
event: task
data: {"id":"task-sse-2","command":"summarize-batch","status":"done","phase":"finished","progress":100}

"""

/// 多行 data 的 SSE 帧
let sampleSSEMultilineData = """
id: 3
event: task
data: {"id":"task-sse-3",
data: "command":"scan",
data: "status":"running"}

"""

// MARK: - 解码辅助

/// 将 JSON 字符串解码为指定类型
func decode<T: Decodable>(_ json: String, as type: T.Type = T.self) throws -> T {
    let data = json.data(using: .utf8) ?? Data()
    return try JSONDecoder().decode(T.self, from: data)
}

// MARK: - MockURLProtocol

/// 拦截所有 URLSession 请求的 URLProtocol 子类
/// 通过 swizzle URLSessionConfiguration.default 让自定义 session 也走 mock
final class MockURLProtocol: URLProtocol {
    private static let lock = NSLock()
    private static var _handler: ((URLRequest) throws -> (HTTPURLResponse, Data))?
    private static var _receivedRequests: [URLRequest] = []

    /// 请求处理器：返回 (HTTPURLResponse, Data) 或抛错
    static var handler: ((URLRequest) throws -> (HTTPURLResponse, Data))? {
        get { lock.lock(); defer { lock.unlock() }; return _handler }
        set { lock.lock(); defer { lock.unlock() }; _handler = newValue }
    }

    /// 已收到的请求列表（用于断言请求头、方法等）
    static var receivedRequests: [URLRequest] {
        lock.lock(); defer { lock.unlock() }; return _receivedRequests
    }

    /// 重置所有状态
    static func reset() {
        lock.lock(); defer { lock.unlock() }
        _handler = nil
        _receivedRequests = []
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    private var stopped = false
    override func stopLoading() { stopped = true }

    override func startLoading() {
        Self.lock.lock()
        Self._receivedRequests.append(request)
        let handler = Self._handler
        Self.lock.unlock()

        guard let handler else {
            // 无 handler 时返回连接失败
            client?.urlProtocol(self, didFailWithError: URLError(.cannotConnectToHost))
            return
        }
        do {
            let (response, data) = try handler(request)
            let client = self.client
            // 分步异步投递：先发响应头，延迟后发 body，再延迟后发完成。
            // URLSession.bytes(for:) 需要在收到响应头后返回 (AsyncBytes, URLResponse)，
            // 调用方才能开始迭代 bytes.lines；同步或紧邻投递会导致迭代器尚未启动时数据已结束。
            DispatchQueue.global().async { [self] in
                guard !self.stopped else { return }
                client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            }
            DispatchQueue.global().asyncAfter(deadline: .now() + 0.005) { [self] in
                guard !self.stopped else { return }
                client?.urlProtocol(self, didLoad: data)
            }
            DispatchQueue.global().asyncAfter(deadline: .now() + 0.01) { [self] in
                guard !self.stopped else { return }
                client?.urlProtocolDidFinishLoading(self)
            }
        } catch {
            client?.urlProtocol(self, didFailWithError: error)
        }
    }

    /// 启用拦截：swizzle URLSessionConfiguration.default 并注册到 URLProtocol 全局列表
    static func startIntercepting() {
        URLSessionConfiguration.enableMockInterception()
        URLProtocol.registerClass(MockURLProtocol.self)
    }
}

// MARK: - URLSessionConfiguration Swizzling

extension URLSessionConfiguration {
    /// 通过 swizzle 将 MockURLProtocol 注入到 URLSessionConfiguration.default 的 protocolClasses
    /// 这样自定义 URLSession（如 APIClient 内部的 session/sseSession）也会走 mock
    private static let _swizzleOnce: Void = {
        let original = class_getClassMethod(URLSessionConfiguration.self, #selector(getter: URLSessionConfiguration.default))!
        let swizzled = class_getClassMethod(URLSessionConfiguration.self, #selector(swizzledDefault))!
        method_exchangeImplementations(original, swizzled)
    }()

    /// 触发 swizzle（幂等，可多次调用）
    static func enableMockInterception() {
        _ = _swizzleOnce
    }

    /// swizzled 实现：在 default 配置中注入 MockURLProtocol
    /// 注意：调用 swizzledDefault() 实际会调用原始 default（因为实现已被交换）
    @objc class func swizzledDefault() -> URLSessionConfiguration {
        let config = swizzledDefault()
        var protocols = config.protocolClasses ?? []
        if !protocols.contains(where: { $0 == MockURLProtocol.self }) {
            protocols.insert(MockURLProtocol.self, at: 0)
        }
        config.protocolClasses = protocols
        return config
    }
}

// MARK: - 测试用 URL 辅助

/// 构造测试用 HTTPURLResponse
func makeResponse(url: URL, statusCode: Int = 200, headers: [String: String]? = nil) -> HTTPURLResponse {
    HTTPURLResponse(url: url, statusCode: statusCode, httpVersion: "HTTP/1.1", headerFields: headers)!
}

/// 构造测试用 baseURL
let testBaseURL = URL(string: "http://127.0.0.1:3210")!

/// 从 URLRequest 提取 body 数据
/// URLProtocol 拦截时 httpBody 可能被转为 httpBodyStream，需要兼容两种情况
func extractBody(from request: URLRequest) -> Data? {
    if let body = request.httpBody { return body }
    guard let stream = request.httpBodyStream else { return nil }
    stream.open()
    defer { stream.close() }
    var data = Data()
    let bufferSize = 1024
    var buffer = [UInt8](repeating: 0, count: bufferSize)
    while stream.hasBytesAvailable {
        let bytesRead = stream.read(&buffer, maxLength: bufferSize)
        if bytesRead <= 0 { break }
        data.append(buffer, count: bytesRead)
    }
    return data
}
