// APIClient.swift - HTTP 客户端，对接 FastAPI 后端
// 覆盖 SwiftUI 所需的版本化路由：基础设施（CSRF / Origin / 错误处理）+ SSE + 路由方法

import Foundation

// MARK: - APIClient

/// 与 WCG FastAPI 后端通信的 HTTP 客户端。
///
/// 设计要点：
/// - 所有请求只发往 `127.0.0.1`，Origin 头固定为 baseURL，满足后端 loopback 安全中间件。
/// - 写操作（POST / PUT / PATCH / DELETE）自动附带 CSRF 令牌（`X-CSRF-Token` 头 + `wcc_csrf` cookie）。
/// - 遇 403 时自动刷新 CSRF 令牌并重试一次，避免令牌过期导致整批失败。
/// - 统一解析两种后端错误结构：`{detail: "string"}` 与 `{detail: {code, scope, retryable, message}}`。
/// - SSE 事件流（`/api/v1/events`）支持断线重连与 Last-Event-ID 续传。
final class APIClient {
    let baseURL: URL

    /// 普通请求 session；单个请求会根据操作类型覆盖超时。
    private let session: URLSession
    /// SSE 长连接 session：5s 请求超时，无资源超时
    private let sseSession: URLSession

    /// Origin 头值，固定为 `http://127.0.0.1:3210`，后端写操作必须校验
    private let origin: String

    /// CSRF 令牌，写操作首次执行前从 `/api/v1/security/csrf` 拉取
    private let csrfLock = NSLock()
    private var csrfToken: String?

    init(baseURL: URL) {
        self.baseURL = baseURL

        // 从 baseURL 提取 scheme://host:port 作为 Origin（去掉路径）
        var components = URLComponents(url: baseURL, resolvingAgainstBaseURL: false)
        components?.path = ""
        components?.query = nil
        components?.fragment = nil
        self.origin = components?.url?.absoluteString ?? baseURL.absoluteString

        let config = URLSessionConfiguration.default
        config.timeoutIntervalForRequest = 30
        config.timeoutIntervalForResource = 900
        config.httpShouldSetCookies = true
        config.httpCookieAcceptPolicy = .always
        self.session = URLSession(configuration: config)

        let sseConfig = URLSessionConfiguration.default
        sseConfig.timeoutIntervalForRequest = 60
        sseConfig.timeoutIntervalForResource = .greatestFiniteMagnitude
        sseConfig.httpShouldSetCookies = false
        self.sseSession = URLSession(configuration: sseConfig)
    }

    // MARK: - 基础设施

    func agentActivity() async throws -> AgentActivity {
        try await get("api/v1/agent/activity")
    }
    func postIslandAction<T: Decodable>(_ path: String, _ fields: [String: Any]) async throws -> T {
        try await postRawJSON("api/v1/" + path, bodyData: JSONSerialization.data(withJSONObject: fields))
    }

    /// 拉取并缓存 CSRF 令牌；后端同时通过 Set-Cookie 写入 `wcc_csrf`（URLSession 自动存储）
    private func ensureCSRF() async throws {
        if csrfToken != nil { return }
        let url = baseURL.appendingPathComponent("api/v1/security/csrf")
        let (data, response) = try await session.data(from: url)
        guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
            throw APIError.from(statusCode: (response as? HTTPURLResponse)?.statusCode ?? -1, data: data)
        }
        let parsed = try decode(data, as: CSRFResponse.self)
        setCSRF(parsed.token)
    }

    private func getCSRF() -> String? {
        csrfLock.lock(); defer { csrfLock.unlock() }
        return csrfToken
    }

    private func setCSRF(_ token: String?) {
        csrfLock.lock(); defer { csrfLock.unlock() }
        csrfToken = token
    }

    /// 核心请求方法：构建 URL、注入头、发送、校验、处理 CSRF 重试
    private func execute(
        path: String,
        method: String,
        query: [URLQueryItem] = [],
        bodyData: Data? = nil,
        isMutating: Bool = false,
        allowCSRFRetry: Bool = true
    ) async throws -> Data {
        // 写操作需要 CSRF 令牌
        if isMutating {
            try await ensureCSRF()
        }

        var request = URLRequest(url: buildURL(path: path, query: query))
        request.timeoutInterval = requestTimeout(path: path, method: method)
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue(origin, forHTTPHeaderField: "Origin")

        if isMutating, let token = getCSRF() {
            request.setValue(token, forHTTPHeaderField: "X-CSRF-Token")
        }

        if let bodyData {
            request.httpBody = bodyData
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        } else if method != "GET" {
            // 无 body 的 POST/DELETE 发送空 JSON，避免代理与服务端解析异常
            request.httpBody = "{}".data(using: .utf8)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }

        let (data, response) = try await session.data(for: request)
        let http = response as? HTTPURLResponse
        let statusCode = http?.statusCode ?? -1

        // CSRF 过期（403）：刷新令牌后重试一次
        if isMutating, statusCode == 403, allowCSRFRetry {
            setCSRF(nil)
            return try await execute(
                path: path, method: method, query: query,
                bodyData: bodyData, isMutating: isMutating, allowCSRFRetry: false
            )
        }

        guard let http, (200..<300).contains(http.statusCode) else {
            throw APIError.from(statusCode: statusCode, data: data)
        }
        return data
    }

    /// 构建带查询参数的 URL
    private func buildURL(path: String, query: [URLQueryItem]) -> URL {
        var components = URLComponents(url: baseURL, resolvingAgainstBaseURL: false)
        let basePath = components?.percentEncodedPath.trimmingCharacters(in: CharacterSet(charactersIn: "/")) ?? ""
        let childPath = path.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        components?.percentEncodedPath = "/" + ([basePath, childPath]
            .filter { !$0.isEmpty }
            .joined(separator: "/"))
        if !query.isEmpty {
            components?.queryItems = query
        }
        return components?.url ?? baseURL
    }

    private func requestTimeout(path: String, method: String) -> TimeInterval {
        guard method != "GET" else { return 30 }
        let longPrefixes = [
            "api/v1/roster-gate/run",
            "api/v1/directory/refresh",
            "api/v1/triage/run",
            "api/v1/triage/archive-retired",
            "api/v1/handoff/publish",
            "api/v1/summaries/plan",
            "api/v1/reports",
            "api/v1/privacy/",
            "api/v1/tasks/",
            "api/v1/search/query",
        ]
        return longPrefixes.contains(where: path.hasPrefix) ? 900 : 30
    }

    /// JSON 编码请求体（利用 Swift 5.7+ 隐式打开 existential）
    private func encodeBody(_ body: Encodable?) throws -> Data? {
        guard let body else { return nil }
        return try JSONEncoder().encode(body)
    }

    /// JSON 解码响应体
    private func decode<T: Decodable>(_ data: Data, as type: T.Type = T.self) throws -> T {
        do {
            return try JSONDecoder().decode(T.self, from: data)
        } catch {
            throw APIError.decodingError(error)
        }
    }

    // MARK: - 私有泛型请求方法

    private func get<T: Decodable>(_ path: String, query: [URLQueryItem] = []) async throws -> T {
        let data = try await execute(path: path, method: "GET", query: query)
        return try decode(data)
    }

    func post<T: Decodable>(
        _ path: String, body: Encodable? = nil, query: [URLQueryItem] = []
    ) async throws -> T {
        let bodyData = try encodeBody(body)
        let data = try await execute(
            path: path, method: "POST", query: query, bodyData: bodyData, isMutating: true
        )
        return try decode(data)
    }

    /// 保留原始 JSON 字段集合的 POST。用于必须由服务端严格拒绝未知字段的草稿包契约。
    private func postRawJSON<T: Decodable>(_ path: String, bodyData: Data) async throws -> T {
        let data = try await execute(
            path: path, method: "POST", query: [], bodyData: bodyData, isMutating: true
        )
        return try decode(data)
    }

    private func delete<T: Decodable>(
        _ path: String, body: Encodable? = nil
    ) async throws -> T {
        let bodyData = try encodeBody(body)
        let data = try await execute(
            path: path, method: "DELETE", query: [], bodyData: bodyData, isMutating: true
        )
        return try decode(data)
    }

    // MARK: - 1. 安全（1 个路由）

    /// GET /api/v1/security/csrf — 显式拉取 CSRF 令牌（通常由写操作自动触发）
    func fetchCSRF() async throws -> String {
        try await ensureCSRF()
        return getCSRF() ?? ""
    }

    // MARK: - 2. 概览（1 个路由）

    /// GET /api/v1/runtime/identity — 验证 3210 上确实是兼容的 WCG 后端
    func fetchBackendIdentity() async throws -> BackendIdentity {
        try await get("api/v1/runtime/identity")
    }

    /// GET /api/v1/overview
    func fetchOverview() async throws -> OverviewData {
        try await get("api/v1/overview")
    }

    /// GET /api/v1/sync/recommendation — 只读扫描策略建议
    func fetchScanRecommendation() async throws -> ScanRecommendation {
        try await get("api/v1/sync/recommendation")
    }

    // MARK: - 3. 任务与事件（2 个路由）

    /// POST /api/v1/tasks/{command} — 启动 CLI 任务
    func startTask(
        command: String,
        scanMode: String? = nil,
        continuous: Bool? = nil,
        limit: Int? = nil
    ) async throws -> TaskInfo {
        let body = TaskStartBody(
            scanMode: command == "sync-start" ? scanMode : nil,
            continuous: command == "triage-publish" ? continuous : nil,
            limit: command == "triage-publish" ? limit : nil
        )
        return try await post("api/v1/tasks/\(encoded(command))", body: body)
    }

    /// POST /api/v1/tasks/{task_id}/stop — 只请求在后端安全检查点停止。
    func stopTask(taskId: String) async throws -> TaskInfo {
        try await post("api/v1/tasks/\(encoded(taskId))/stop")
    }

    /// GET /api/v1/events — SSE 事件流，支持断线重连与 Last-Event-ID 续传。
    /// 返回的 AsyncStream 在消费方停止迭代时自动取消连接。
    func events() -> AsyncStream<ServerEvent> {
        AsyncStream { continuation in
            let task = Task { [sseSession, baseURL, origin] in
                var lastEventId = 0
                var backoff: TimeInterval = 1.0
                while !Task.isCancelled {
                    do {
                        var request = URLRequest(url: baseURL.appendingPathComponent("api/v1/events"))
                        request.setValue("text/event-stream", forHTTPHeaderField: "Accept")
                        request.setValue(origin, forHTTPHeaderField: "Origin")
                        if lastEventId > 0 {
                            request.setValue(String(lastEventId), forHTTPHeaderField: "Last-Event-ID")
                        }
                        let (bytes, response) = try await sseSession.bytes(for: request)
                        guard let http = response as? HTTPURLResponse,
                              (200..<300).contains(http.statusCode) else {
                            throw APIError.invalidResponse
                        }
                        // 按原始字节切行（AsyncBytes.lines 会跳过空行，导致 SSE 帧在流期间无法及时触发）
                        var decoder = SSEByteStreamDecoder(lastEventId: lastEventId)
                        for try await byte in bytes {
                            if Task.isCancelled { break }
                            if let event = decoder.feed(byte) {
                                lastEventId = decoder.lastEventId
                                continuation.yield(event)
                            }
                        }
                        if !Task.isCancelled, let trailing = decoder.finish() {
                            lastEventId = decoder.lastEventId
                            continuation.yield(trailing)
                        } else {
                            lastEventId = decoder.lastEventId
                        }
                        // 流正常结束（服务端关闭）— 重置退避后重连
                        backoff = 1.0
                    } catch {
                        // 连接异常（URLError / 取消等）— 进入退避重连
                    }
                    if Task.isCancelled { break }
                    try? await Task.sleep(nanoseconds: UInt64(backoff * 1_000_000_000))
                    backoff = min(backoff * 2, 30.0)
                }
                continuation.finish()
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    /// 解析单个 SSE 帧（以空行分隔的行集合），返回 ServerEvent 或 nil（无 data 字段）。
    /// 同时更新 lastEventId 为本帧的 id（如果有效）。
    static func parseSSEFrame(_ lines: [String], lastEventId: inout Int) -> ServerEvent? {
        var currentId = lastEventId
        var eventType = ""
        var dataBuffer = Data()
        var hasData = false

        for line in lines {
            // 注释行（心跳）跳过
            if line.hasPrefix(":") { continue }
            guard let colonIndex = line.firstIndex(of: ":") else { continue }
            let field = String(line[..<colonIndex])
            var value = String(line[line.index(after: colonIndex)...])
            if value.hasPrefix(" ") { value.removeFirst() }
            switch field {
            case "id":
                currentId = Int(value) ?? currentId
            case "event":
                eventType = value
            case "data":
                if hasData { dataBuffer.append(0x0A) } // 多行 data 以换行拼接
                dataBuffer.append(value.data(using: .utf8) ?? Data())
                hasData = true
            default:
                break
            }
        }

        guard hasData else { return nil }
        lastEventId = max(lastEventId, currentId)
        return ServerEvent(
            id: currentId,
            event: eventType.isEmpty ? "message" : eventType,
            data: dataBuffer
        )
    }

    /// 一次性解析完整 SSE 数据流（用于测试和批量处理）。
    /// 按 `\n` 分割行，空行分隔帧，返回所有解析出的事件，并更新 lastEventId。
    static func parseSSEData(_ data: Data, lastEventId: inout Int) -> [ServerEvent] {
        guard let text = String(data: data, encoding: .utf8) else { return [] }
        // 按 \n 分割，保留空行作为帧分隔符
        var events: [ServerEvent] = []
        var frameLines: [String] = []
        for line in text.components(separatedBy: "\n") {
            // 去掉 \r（CRLF 兼容）
            let trimmed = line.hasSuffix("\r") ? String(line.dropLast()) : line
            if trimmed.isEmpty {
                if let event = parseSSEFrame(frameLines, lastEventId: &lastEventId) {
                    events.append(event)
                }
                frameLines = []
            } else {
                frameLines.append(trimmed)
            }
        }
        // 处理最后一个未以空行结尾的帧
        if !frameLines.isEmpty {
            if let event = parseSSEFrame(frameLines, lastEventId: &lastEventId) {
                events.append(event)
            }
        }
        return events
    }

    /// 逐字节增量解析 SSE 流，保留空行（\n\n / \r\n\r\n）作为即时帧分隔符。
    struct SSEByteStreamDecoder {
        var lastEventId: Int
        private var lineBuffer = Data()
        private var frameLines: [String] = []

        init(lastEventId: Int = 0) {
            self.lastEventId = lastEventId
        }

        mutating func feed(_ byte: UInt8) -> ServerEvent? {
            guard byte == 0x0A else {
                lineBuffer.append(byte)
                return nil
            }
            if lineBuffer.last == 0x0D {
                lineBuffer.removeLast()
            }
            let line = String(data: lineBuffer, encoding: .utf8) ?? ""
            lineBuffer.removeAll(keepingCapacity: true)
            if line.isEmpty {
                let event = APIClient.parseSSEFrame(frameLines, lastEventId: &lastEventId)
                frameLines.removeAll(keepingCapacity: true)
                return event
            }
            frameLines.append(line)
            return nil
        }

        mutating func finish() -> ServerEvent? {
            if !lineBuffer.isEmpty {
                if lineBuffer.last == 0x0D {
                    lineBuffer.removeLast()
                }
                let line = String(data: lineBuffer, encoding: .utf8) ?? ""
                lineBuffer.removeAll(keepingCapacity: false)
                if !line.isEmpty {
                    frameLines.append(line)
                }
            }
            guard !frameLines.isEmpty else { return nil }
            let event = APIClient.parseSSEFrame(frameLines, lastEventId: &lastEventId)
            frameLines.removeAll(keepingCapacity: false)
            return event
        }
    }

    // MARK: - 4. 会话、消息与受控草稿

    /// GET /api/v1/conversations
    func fetchConversations(limit: Int = 100, offset: Int = 0) async throws -> [Conversation] {
        try await get("api/v1/conversations", query: [
            URLQueryItem(name: "limit", value: String(limit)),
            URLQueryItem(name: "offset", value: String(offset)),
        ])
    }

    /// 分页读取全部本地归档会话。映射器只读本地归档，不扩大企微实时扫描范围。
    func fetchAllConversations(pageSize: Int = 250) async throws -> [Conversation] {
        let resolvedPageSize = max(1, min(pageSize, 250))
        var offset = 0
        var result: [Conversation] = []

        while true {
            let page = try await fetchConversations(limit: resolvedPageSize, offset: offset)
            result.append(contentsOf: page)
            guard page.count == resolvedPageSize else { return result }
            offset += page.count
        }
    }

    /// GET /api/v1/conversations/{conversation_id}/messages
    func fetchMessages(conversationId: String, limit: Int = 200) async throws -> [Message] {
        try await get(
            "api/v1/conversations/\(encoded(conversationId))/messages",
            query: [URLQueryItem(name: "limit", value: String(limit))]
        )
    }

    /// POST /api/v1/conversations/{conversation_id}/draft — 只填入草稿，永不发送。
    func fillDraft(
        conversationId: String,
        text: String,
        useCurrentSelection: Bool = false,
        liveRowIndex: Int? = nil,
        liveExpectedSubtitle: String = "",
        studentId: String = "",
        mappingDecision: String = "none"
    ) async throws -> DraftFillResponse {
        let response: DraftFillResponse = try await post(
            "api/v1/conversations/\(encoded(conversationId))/draft",
            body: DraftFillRequest(
                text: text,
                useCurrentSelection: useCurrentSelection,
                liveRowIndex: liveRowIndex,
                liveExpectedSubtitle: liveExpectedSubtitle,
                studentId: studentId,
                confirmStudentMapping: false,
                mappingDecision: mappingDecision
            )
        )
        guard response.messageSent == false else {
            throw APIError.draftSendStateViolation
        }
        return response
    }

    /// POST /api/v1/draft-packages/preview — 服务端校验版本、字段与全部哈希。
    func previewDraftPackage(rawJSON: Data) async throws -> DraftPackagePreview {
        try await postRawJSON("api/v1/draft-packages/preview", bodyData: rawJSON)
    }

    /// POST /api/v1/draft-packages/live-match — 一次读取有界企微会话列表。
    func matchLiveDraftConversations(
        conversationIds: [String], scope: String
    ) async throws -> DraftLiveMatchResponse {
        try await post(
            "api/v1/draft-packages/live-match",
            body: DraftLiveMatchRequest(conversationIds: conversationIds, scope: scope)
        )
    }

    // MARK: - 5. 消息包（1 个路由）

    /// GET /api/v1/message-packages
    func fetchMessagePackages(
        afterWatermark: Int = 0,
        limit: Int = 100,
        conversationId: String = "",
        includeLowValue: Bool = false
    ) async throws -> MessagePackageResponse {
        var query: [URLQueryItem] = [
            URLQueryItem(name: "afterWatermark", value: String(afterWatermark)),
            URLQueryItem(name: "limit", value: String(limit)),
            URLQueryItem(name: "includeLowValue", value: String(includeLowValue)),
        ]
        if !conversationId.isEmpty {
            query.append(URLQueryItem(name: "conversationId", value: conversationId))
        }
        return try await get("api/v1/message-packages", query: query)
    }

    // MARK: - 6. 通讯录 / 花名册（5 个路由）

    /// GET /api/v1/directory
    func fetchDirectory(semesterId: String = "", classId: String = "") async throws -> DirectoryResponse {
        var query: [URLQueryItem] = []
        if !semesterId.isEmpty { query.append(URLQueryItem(name: "semesterId", value: semesterId)) }
        if !classId.isEmpty { query.append(URLQueryItem(name: "classId", value: classId)) }
        return try await get("api/v1/directory", query: query)
    }

    /// GET /api/v1/directory/refresh-status
    func fetchRosterRefreshStatus() async throws -> RosterRefreshStatus {
        try await get("api/v1/directory/refresh-status")
    }

    /// POST /api/v1/directory/refresh
    func refreshDirectory() async throws -> DirectoryRefreshResponse {
        try await post("api/v1/directory/refresh")
    }

    /// POST /api/v1/directory/binding-suggestions/{suggestion_id}/accept
    func acceptBindingSuggestion(suggestionId: String) async throws -> BindingAcceptResponse {
        try await post("api/v1/directory/binding-suggestions/\(encoded(suggestionId))/accept")
    }

    /// 人工确认一个 Student Track 学生与本地归档会话的映射。
    func saveDirectoryMapping(studentId: String, conversationId: String) async throws -> SourceIdentityMapping {
        try await post(
            "api/v1/directory/mappings",
            body: DirectoryMappingRequest(studentId: studentId, conversationId: conversationId)
        )
    }

    // MARK: - 7. 分诊（12 个路由）

    /// GET /api/v1/triage
    func fetchTriageSegments(
        status: String = "",
        limit: Int? = nil,
        offset: Int = 0
    ) async throws -> [TriageSegment] {
        var query: [URLQueryItem] = []
        if !status.isEmpty { query.append(URLQueryItem(name: "status", value: status)) }
        if let limit {
            query.append(URLQueryItem(name: "limit", value: String(limit)))
            if offset > 0 { query.append(URLQueryItem(name: "offset", value: String(offset))) }
        }
        return try await get("api/v1/triage", query: query)
    }

    /// GET /api/v1/triage/progress
    func fetchTriageProgress() async throws -> TriageProgress {
        try await get("api/v1/triage/progress")
    }

    /// GET /api/v1/triage/incomplete
    func fetchTriageIncomplete() async throws -> TriageIncompleteSummary {
        try await get("api/v1/triage/incomplete")
    }

    /// POST /api/v1/roster-gate/run — 确定性初筛，按花名册圈定活跃会话
    func runRosterGate() async throws -> RosterGateResult {
        try await post("api/v1/roster-gate/run")
    }

    /// GET /api/v1/roster-gate/progress
    func fetchRosterGateProgress() async throws -> RosterGateProgress {
        try await get("api/v1/roster-gate/progress")
    }

    /// POST /api/v1/triage/run — 语义分诊，消费已入队片段
    func runTriage(
        packageIds: [String] = [],
        afterWatermark: Int? = nil,
        limit: Int = 100
    ) async throws -> TriageRunResult {
        try await post("api/v1/triage/run", body: TriageRunBody(
            packageIds: packageIds,
            afterWatermark: afterWatermark,
            limit: limit
        ))
    }

    /// POST /api/v1/triage/{segment_id}/align — 手动对齐学生身份
    func alignTriageSegment(
        segmentId: String,
        studentIds: [String],
        snapshotVersion: String,
        rememberSource: Bool = false,
        identityKind: String = "conversation",
        identityKey: String = ""
    ) async throws -> TriageSegment {
        try await post("api/v1/triage/\(encoded(segmentId))/align", body: TriageAlignBody(
            studentIds: studentIds,
            snapshotVersion: snapshotVersion,
            rememberSource: rememberSource,
            identityKind: identityKind,
            identityKey: identityKey
        ))
    }

    /// POST /api/v1/triage/{segment_id}/retry — 重试失败的语义分诊
    func retryTriageSegment(segmentId: String) async throws -> TriageSegment {
        try await post("api/v1/triage/\(encoded(segmentId))/retry")
    }

    /// POST /api/v1/triage/batch-status — 批量更新片段状态
    func updateTriageBatchStatus(
        segmentIds: [String],
        status: String,
        reasonCode: String = ""
    ) async throws -> BatchStatusResult {
        try await post("api/v1/triage/batch-status", body: TriageBatchStatusBody(
            segmentIds: segmentIds,
            status: status,
            reasonCode: reasonCode
        ))
    }

    /// POST /api/v1/triage/archive-policy — 设置归档阈值（3 或 6 个月）
    func saveTriageArchivePolicy(thresholdMonths: Int) async throws -> ArchivePolicyResponse {
        try await post("api/v1/triage/archive-policy", body: TriageArchivePolicyBody(
            thresholdMonths: thresholdMonths
        ))
    }

    /// GET /api/v1/triage/retired-eligibility — 查询可归档的离队学生
    func fetchRetiredEligibility(thresholdMonths: Int = 6) async throws -> RetiredEligibilityResponse {
        try await get("api/v1/triage/retired-eligibility", query: [
            URLQueryItem(name: "thresholdMonths", value: String(thresholdMonths)),
        ])
    }

    /// POST /api/v1/triage/archive-retired — 归档离队学生身份
    func archiveRetired(
        studentNames: [String],
        thresholdMonths: Int = 6
    ) async throws -> ArchiveRetiredResult {
        try await post("api/v1/triage/archive-retired", body: RetiredArchiveBody(
            studentNames: studentNames,
            thresholdMonths: thresholdMonths
        ))
    }

    /// GET /api/v1/triage/preference-recovery — 只预览可安全恢复的历史项。
    func previewPreferenceRecovery() async throws -> PreferenceRecoveryPreview {
        try await get("api/v1/triage/preference-recovery")
    }

    /// POST /api/v1/triage/preference-recovery — 固定确认词后最多重筛 25 项。
    func recoverExplicitPreferences(limit: Int = 25) async throws -> PreferenceRecoveryResult {
        try await post(
            "api/v1/triage/preference-recovery",
            body: PreferenceRecoveryRequest(
                confirmation: "REPROCESS_EXPLICIT_PREFERENCES",
                limit: min(max(limit, 1), 25)
            )
        )
    }

    // MARK: - 8. 中转包（4 个路由）

    /// GET /api/v1/handoff
    func fetchHandoff() async throws -> HandoffResponse {
        try await get("api/v1/handoff")
    }

    /// POST /api/v1/handoff/publish — 批量发布就绪片段到中转目录
    func publishHandoff(
        segmentIds: [String] = [],
        limit: Int = 100
    ) async throws -> HandoffPublishResult {
        try await post("api/v1/handoff/publish", body: HandoffPublishBody(
            segmentIds: segmentIds,
            limit: limit
        ))
    }

    /// POST /api/v1/handoff/publish/{segment_id} — 发布单条片段
    func publishHandoffSegment(segmentId: String) async throws -> HandoffPublishItem {
        try await post("api/v1/handoff/publish/\(encoded(segmentId))")
    }

    /// POST /api/v1/handoff/revisions/{package_id}/publish — 发布修订包
    func publishHandoffRevision(
        packageId: String,
        evidenceFingerprint: String
    ) async throws -> RevisionPublishResult {
        try await post("api/v1/handoff/revisions/\(encoded(packageId))/publish", body: HandoffRevisionBody(
            evidenceFingerprint: evidenceFingerprint
        ))
    }

    // MARK: - 9. 异常中心（9 个路由）

    /// GET /api/v1/exceptions
    func fetchExceptions(
        category: String = "",
        scope: String = "active",
        limit: Int = 200
    ) async throws -> ExceptionsResponse {
        var query: [URLQueryItem] = [
            URLQueryItem(name: "scope", value: scope),
            URLQueryItem(name: "limit", value: String(limit)),
        ]
        if !category.isEmpty { query.append(URLQueryItem(name: "category", value: category)) }
        return try await get("api/v1/exceptions", query: query)
    }

    /// POST /api/v1/exceptions/{segment_id}/defer
    func deferException(segmentId: String) async throws -> ExceptionRow {
        try await post("api/v1/exceptions/\(encoded(segmentId))/defer")
    }

    /// POST /api/v1/exceptions/{segment_id}/resume
    func resumeException(segmentId: String) async throws -> ExceptionRow {
        try await post("api/v1/exceptions/\(encoded(segmentId))/resume")
    }

    /// POST /api/v1/exceptions/{segment_id}/trash
    func trashException(segmentId: String) async throws -> ExceptionRow {
        try await post("api/v1/exceptions/\(encoded(segmentId))/trash")
    }

    /// POST /api/v1/exceptions/{segment_id}/restore
    func restoreException(segmentId: String) async throws -> ExceptionRow {
        try await post("api/v1/exceptions/\(encoded(segmentId))/restore")
    }

    /// POST /api/v1/exceptions/defer — 批量暂缓
    func deferExceptions(segmentIds: [String]) async throws -> BatchActionResult {
        try await post("api/v1/exceptions/defer", body: ExceptionSegmentIdsBody(segmentIds: segmentIds))
    }

    /// POST /api/v1/exceptions/resume — 批量恢复
    func resumeExceptions(segmentIds: [String]) async throws -> BatchActionResult {
        try await post("api/v1/exceptions/resume", body: ExceptionSegmentIdsBody(segmentIds: segmentIds))
    }

    /// POST /api/v1/exceptions/trash — 批量丢弃
    func trashExceptions(segmentIds: [String]) async throws -> BatchActionResult {
        try await post("api/v1/exceptions/trash", body: ExceptionSegmentIdsBody(segmentIds: segmentIds))
    }

    /// POST /api/v1/exceptions/restore — 批量还原
    func restoreExceptions(segmentIds: [String]) async throws -> BatchActionResult {
        try await post("api/v1/exceptions/restore", body: ExceptionSegmentIdsBody(segmentIds: segmentIds))
    }

    // MARK: - 10. 摘要（4 个路由）

    /// GET /api/v1/summaries/targets
    func fetchSummaryTargets(limit: Int = 250, scope: String = "feedback_only") async throws -> SummaryTargetsResponse {
        try await get("api/v1/summaries/targets", query: [
            URLQueryItem(name: "limit", value: String(limit)),
            URLQueryItem(name: "scope", value: scope),
        ])
    }

    /// GET /api/v1/summaries
    func fetchSummaries(conversationId: String = "", latestOnly: Bool = true, scope: String = "") async throws -> [ConversationSummary] {
        var query: [URLQueryItem] = [
            URLQueryItem(name: "latestOnly", value: String(latestOnly)),
        ]
        if !conversationId.isEmpty {
            query.append(URLQueryItem(name: "conversationId", value: conversationId))
        }
        if !scope.isEmpty {
            query.append(URLQueryItem(name: "scope", value: scope))
        }
        return try await get("api/v1/summaries", query: query)
    }

    /// POST /api/v1/summaries/plan — 预估摘要批次工作量
    func planSummaryBatch(
        conversationIds: [String],
        force: Bool = false,
        startDate: String = "",
        endDate: String = "",
        scope: String = "feedback_only",
        focus: String = ""
    ) async throws -> SummaryPlan {
        try await post("api/v1/summaries/plan", body: SummaryPlanBody(
            conversationIds: conversationIds,
            force: force,
            startDate: startDate,
            endDate: endDate,
            scope: scope,
            focus: focus
        ))
    }

    /// POST /api/v1/summaries/batch — 启动增量摘要任务
    func startSummaryBatch(
        conversationIds: [String],
        acknowledgeExternalData: Bool,
        force: Bool = false,
        startDate: String = "",
        endDate: String = "",
        scope: String = "feedback_only",
        focus: String = ""
    ) async throws -> TaskInfo {
        try await post("api/v1/summaries/batch", body: SummaryBatchBody(
            conversationIds: conversationIds,
            acknowledgeExternalData: acknowledgeExternalData,
            force: force,
            startDate: startDate,
            endDate: endDate,
            scope: scope,
            focus: focus
        ))
    }

    func fetchSearchIndexStatus() async throws -> SearchIndexStatus {
        try await get("api/v1/search/index-status")
    }

    func checkSearchEmbeddingModel() async throws -> EmbeddingCheckResponse {
        try await post("api/v1/search/embedding/check")
    }

    func fetchDirectionRepairPreview() async throws -> DirectionRepairPreview {
        try await get("api/v1/directions/repair")
    }

    func startDirectionRepair(conversationIds: [String] = []) async throws -> TaskInfo {
        try await post("api/v1/directions/repair", body: DirectionRepairBody(conversationIds: conversationIds))
    }

    func updateSearchIndex(rebuild: Bool = false) async throws -> TaskInfo {
        try await post("api/v1/search/index", body: SearchIndexBody(rebuild: rebuild))
    }

    func search(
        question: String,
        scope: String = "all",
        startDate: String = "",
        endDate: String = "",
        conversationId: String = "",
        history: [SearchHistoryItem] = []
    ) async throws -> SearchResponse {
        try await post("api/v1/search/query", body: SearchQueryBody(
            question: question,
            scope: scope,
            startDate: startDate,
            endDate: endDate,
            conversationId: conversationId,
            history: Array(history.suffix(4))
        ))
    }

    func fetchSavedSearchAnswers(limit: Int = 50) async throws -> [SavedSearchAnswer] {
        try await get("api/v1/search/saved", query: [URLQueryItem(name: "limit", value: String(limit))])
    }

    func saveSearchAnswer(_ body: SavedSearchAnswerBody) async throws -> SavedSearchAnswer {
        try await post("api/v1/search/saved", body: body)
    }

    func deleteSavedSearchAnswer(id: String) async throws -> DeleteResult {
        try await delete("api/v1/search/saved/\(encoded(id))")
    }

    // MARK: - 11. 报告（3 个路由）

    /// GET /api/v1/reports
    func fetchReports(limit: Int = 50) async throws -> [SummaryReport] {
        try await get("api/v1/reports", query: [
            URLQueryItem(name: "limit", value: String(limit)),
        ])
    }

    /// POST /api/v1/reports?scope= — 生成日报或周报
    func createReport(
        periodType: String,
        anchorDate: String,
        scope: String = "feedback_only"
    ) async throws -> SummaryReport {
        try await post("api/v1/reports", body: ReportBody(
            periodType: periodType,
            anchorDate: anchorDate
        ), query: [URLQueryItem(name: "scope", value: scope)])
    }

    /// POST /api/v1/reports/{report_id}/export
    func exportReport(reportId: String) async throws -> ReportExportResult {
        try await post("api/v1/reports/\(encoded(reportId))/export")
    }

    // MARK: - 12. 设置（9 个路由）

    /// GET /api/v1/settings
    func fetchSettings() async throws -> SettingsResponse {
        try await get("api/v1/settings")
    }

    /// POST /api/v1/doctor/run — 只读系统诊断，不扫描聊天或调用外部服务。
    func runDoctor() async throws -> DoctorReport {
        try await post("api/v1/doctor/run")
    }

    func fetchRedactionStatus() async throws -> RedactionStatusResponse {
        try await get("api/v1/privacy/redaction")
    }

    func toggleRedaction(enabled: Bool) async throws -> RedactionStatusResponse {
        try await post("api/v1/privacy/redaction/toggle", body: RedactionToggleRequest(enabled: enabled))
    }

    func rotateRedactionLedger() async throws -> RedactionStatusResponse {
        try await post("api/v1/privacy/redaction/rotate")
    }

    func unmaskRedactionText(_ text: String) async throws -> RedactionUnmaskResponse {
        try await post("api/v1/privacy/redaction/unmask", body: RedactionUnmaskRequest(text: text))
    }

    func fetchLatestPresentedReport(afterId: Int) async throws -> PresentedReportEnvelope {
        try await get(
            "api/v1/privacy/redaction/reports/latest",
            query: [URLQueryItem(name: "afterId", value: String(afterId))]
        )
    }

    /// POST /api/v1/settings/operations — 独立版本化的企微受控操作授权。
    func saveDraftOperations(
        enabled: Bool,
        acknowledgeNoSendBoundary: Bool = false,
        restoreUnreadEnabled: Bool = false,
        acknowledgeRestoreUnreadBoundary: Bool = false
    ) async throws -> DraftOperationSettings {
        try await post(
            "api/v1/settings/operations",
            body: DraftOperationSettingsRequest(
                enabled: enabled,
                acknowledgeNoSendBoundary: acknowledgeNoSendBoundary,
                restoreUnreadEnabled: restoreUnreadEnabled,
                acknowledgeRestoreUnreadBoundary: acknowledgeRestoreUnreadBoundary
            )
        )
    }

    /// POST /api/v1/settings — 保存模型与隐私设置
    func saveSettings(_ request: SettingsSaveRequest) async throws -> SettingsSaveResponse {
        try await post("api/v1/settings", body: request)
    }

    /// POST /api/v1/settings/model-profiles
    func saveModelProfile(_ request: ModelProfileRequest) async throws -> ModelProfileResponse {
        try await post("api/v1/settings/model-profiles", body: request)
    }

    /// POST /api/v1/settings/model-assignments
    func saveModelAssignments(_ request: ModelAssignmentsRequest) async throws -> ModelAssignments {
        try await post("api/v1/settings/model-assignments", body: request)
    }

    /// POST /api/v1/settings/conversation-policy
    func saveConversationPolicy(_ request: ConversationPolicyRequest) async throws -> ConversationPolicy {
        try await post("api/v1/settings/conversation-policy", body: request)
    }

    /// POST /api/v1/settings/student-track
    func saveStudentTrackIntegration(_ request: StudentTrackRequest) async throws -> StudentTrackResponse {
        try await post("api/v1/settings/student-track", body: request)
    }

    /// POST /api/v1/settings/roster-policy
    func saveRosterPolicy(_ request: RosterPolicyRequest) async throws -> RosterPolicy {
        try await post("api/v1/settings/roster-policy", body: request)
    }

    /// POST /api/v1/settings/model-key — 保存模型 API Key 到 Keychain
    func saveModelKey(apiKey: String) async throws -> ModelKeyResponse {
        try await post("api/v1/settings/model-key", body: ApiKeyRequest(apiKey: apiKey))
    }

    /// DELETE /api/v1/settings/model-key — 删除模型 API Key
    func deleteModelKey() async throws -> ModelKeyResponse {
        try await delete("api/v1/settings/model-key")
    }

    // MARK: - 13. 隐私（2 个路由）

    /// POST /api/v1/privacy/export — 导出本地评审数据（不含密钥）
    func exportPrivacyData() async throws -> PrivacyExportResult {
        try await post("api/v1/privacy/export")
    }

    /// DELETE /api/v1/privacy/data — 删除本地评审数据（需确认 "DELETE"）
    func deletePrivacyData(confirmation: String) async throws -> PrivacyDeleteResult {
        try await delete("api/v1/privacy/data", body: DeleteDataRequest(confirmation: confirmation))
    }

    // MARK: - 辅助

    /// URL 路径段百分号编码，防止会话 ID 含特殊字符
    private func encoded(_ value: String) -> String {
        let allowed = CharacterSet.urlPathAllowed.subtracting(CharacterSet(charactersIn: "/%"))
        return value.addingPercentEncoding(withAllowedCharacters: allowed) ?? value
    }
}

// MARK: - 请求体（Models.swift 未定义的内联请求结构）

private struct CSRFResponse: Decodable {
    let token: String
}

private struct TaskStartBody: Encodable {
    let scanMode: String?
    let continuous: Bool?
    let limit: Int?
}

private struct TriageRunBody: Encodable {
    let packageIds: [String]
    let afterWatermark: Int?
    let limit: Int
}

private struct TriageAlignBody: Encodable {
    let studentIds: [String]
    let snapshotVersion: String
    let rememberSource: Bool
    let identityKind: String
    let identityKey: String
}

private struct TriageBatchStatusBody: Encodable {
    let segmentIds: [String]
    let status: String
    let reasonCode: String
}

private struct TriageArchivePolicyBody: Encodable {
    let thresholdMonths: Int
}

private struct RetiredArchiveBody: Encodable {
    let studentNames: [String]
    let thresholdMonths: Int
}

private struct HandoffPublishBody: Encodable {
    let segmentIds: [String]
    let limit: Int
}

private struct HandoffRevisionBody: Encodable {
    let evidenceFingerprint: String
}

private struct SummaryPlanBody: Encodable {
    let conversationIds: [String]
    let force: Bool
    let startDate: String
    let endDate: String
    let scope: String
    let focus: String
}

private struct SummaryBatchBody: Encodable {
    let conversationIds: [String]
    let acknowledgeExternalData: Bool
    let force: Bool
    let startDate: String
    let endDate: String
    let scope: String
    let focus: String
}

private struct SearchIndexBody: Encodable { let rebuild: Bool }

private struct DirectionRepairBody: Encodable { let conversationIds: [String] }

private struct SearchQueryBody: Encodable {
    let question: String
    let scope: String
    let startDate: String
    let endDate: String
    let conversationId: String
    let history: [SearchHistoryItem]
}

private struct ReportBody: Encodable {
    let periodType: String
    let anchorDate: String
}

private struct ExceptionSegmentIdsBody: Encodable {
    let segmentIds: [String]
}

// MARK: - APIError

enum APIError: LocalizedError {
    case invalidResponse
    case draftSendStateViolation
    case httpError(
        statusCode: Int,
        message: String?,
        code: String?,
        retryable: Bool?,
        scope: String?,
        detail: OperationalError?
    )
    case decodingError(Error)

    var code: String? {
        guard case .httpError(_, _, let code, _, _, _) = self else { return nil }
        return code
    }

    var retryable: Bool {
        guard case .httpError(_, _, _, let retryable, _, _) = self else { return false }
        return retryable == true
    }

    var scope: String? {
        guard case .httpError(_, _, _, _, let scope, _) = self else { return nil }
        return scope
    }

    var errorDescription: String? {
        switch self {
        case .invalidResponse:
            return ErrorGuidance(
                summary: "无法读取本机服务响应。",
                cause: "返回格式不符合当前 WCG App 版本。",
                recovery: "完全退出并重新打开 WCG；若仍失败，请重新安装同一版本的完整 App 包。"
            ).message
        case .draftSendStateViolation:
            return ErrorGuidance(
                summary: "草稿操作已安全停止。",
                cause: "接口没有明确确认 messageSent=false。",
                recovery: "不要继续操作该草稿；完全退出并重开 WCG 后再试。"
            ).message
        case .httpError(let statusCode, let message, let code, let retryable, let scope, let detail):
            return ErrorPresentation.message(
                statusCode: statusCode,
                code: code,
                rawMessage: message,
                retryable: retryable,
                scope: scope,
                structuredCause: detail?.cause,
                structuredRecovery: detail?.nextStep
            )
        case .decodingError(let error):
            return ErrorGuidance(
                summary: "页面数据解析失败。",
                cause: "本机服务返回了当前 App 无法识别的数据格式。",
                recovery: "完全退出并重新打开 WCG；若仍失败，请确认 App 与后端来自同一个安装包。"
            ).message + "\n技术信息：\(error.localizedDescription)"
        }
    }

    /// 从后端响应解析错误：统一处理 `{detail: "string"}` 与 `{detail: {code, ...}}`
    static func from(statusCode: Int, data: Data) -> APIError {
        guard let body = try? JSONDecoder().decode(ErrorBody.self, from: data) else {
            return .httpError(statusCode: statusCode, message: nil, code: nil, retryable: nil, scope: nil, detail: nil)
        }
        switch body.detail {
        case .none:
            return .httpError(statusCode: statusCode, message: nil, code: nil, retryable: nil, scope: nil, detail: nil)
        case .string(let message):
            return .httpError(statusCode: statusCode, message: message, code: nil, retryable: nil, scope: nil, detail: nil)
        case .object(let info):
            return .httpError(
                statusCode: statusCode,
                message: info.message,
                code: info.code,
                retryable: info.retryable,
                scope: info.scope,
                detail: info.operationalError
            )
        }
    }

    private struct ErrorBody: Decodable {
        let detail: ErrorDetail?
    }

    /// detail 既可能是字符串（`{detail: "..."}`），也可能是对象（`{detail: {code, message, ...}}`）
    private enum ErrorDetail: Decodable {
        case string(String)
        case object(ErrorDetailObject)

        init(from decoder: Decoder) throws {
            let container = try decoder.singleValueContainer()
            if let string = try? container.decode(String.self) {
                self = .string(string)
            } else if let object = try? container.decode(ErrorDetailObject.self) {
                self = .object(object)
            } else {
                self = .string("未知错误")
            }
        }
    }

    private struct ErrorDetailObject: Decodable {
        let code: String?
        let scope: String?
        let retryable: Bool?
        let message: String?
        let runId: String?
        let stage: String?
        let recoverable: Bool?
        let recommendedAction: String?
        let cause: String?
        let nextStep: String?

        var operationalError: OperationalError {
            OperationalError(
                code: code,
                stage: stage,
                scope: scope,
                recoverable: recoverable,
                retryable: retryable,
                recommendedAction: recommendedAction,
                cause: cause,
                nextStep: nextStep,
                message: message
            )
        }
    }
}

extension APIClient: EvidenceAPIClient {
    func fetchEvidenceStatus() async throws -> EvidenceArchiveStatus {
        try await get("api/v1/evidence/status")
    }

    func fetchEvidencePacket(conversationID: String, filters: EvidenceFilters) async throws -> EvidenceReviewPacket {
        try await get("api/v1/evidence/conversations/\(encoded(conversationID))/packet", query: [
            URLQueryItem(name: "query", value: filters.query),
            URLQueryItem(name: "startDate", value: filters.startDate),
            URLQueryItem(name: "endDate", value: filters.endDate),
        ])
    }

    func fetchEvidenceConversations(
        filters: EvidenceFilters, limit: Int = 250, offset: Int = 0
    ) async throws -> EvidenceConversationPage {
        try await get("api/v1/evidence/conversations", query: evidenceQuery(filters, limit: limit, offset: offset))
    }

    func fetchEvidenceMessages(
        conversationID: String, filters: EvidenceFilters, limit: Int = 300, offset: Int = 0
    ) async throws -> EvidenceMessagePage {
        try await get("api/v1/evidence/conversations/\(encoded(conversationID))/messages", query: evidenceQuery(filters, limit: limit, offset: offset))
    }

    private func evidenceQuery(_ filters: EvidenceFilters, limit: Int, offset: Int) -> [URLQueryItem] {
        var query = [URLQueryItem(name: "limit", value: String(limit)), URLQueryItem(name: "offset", value: String(offset))]
        if !filters.query.isEmpty { query.append(URLQueryItem(name: "query", value: filters.query)) }
        if !filters.startDate.isEmpty { query.append(URLQueryItem(name: "startDate", value: filters.startDate)) }
        if !filters.endDate.isEmpty { query.append(URLQueryItem(name: "endDate", value: filters.endDate)) }
        return query
    }
}

extension APIClient: ReviewWorkflowAPIClient {
    func fetchReviewCandidates() async throws -> ReviewCandidateList {
        try await get("api/v1/review-workflow/candidates")
    }

    func fetchReviewCandidate(id: String) async throws -> ReviewWorkflowCandidate {
        try await get("api/v1/review-workflow/candidates/\(encoded(id))")
    }

    func runReviewAction(id: String, action: ReviewWorkflowAction, request: ReviewWorkflowRequest) async throws -> ReviewWorkflowResult {
        try await post("api/v1/review-workflow/candidates/\(encoded(id))/\(action.rawValue)", body: request)
    }
}

extension APIClient: LocalFilesAPIClient {
    func fetchLocalFiles(
        query: String = "",
        category: String = "",
        limit: Int = 100,
        offset: Int = 0
    ) async throws -> LocalFilePage {
        var items = [
            URLQueryItem(name: "limit", value: String(limit)),
            URLQueryItem(name: "offset", value: String(offset)),
        ]
        if !query.isEmpty { items.append(URLQueryItem(name: "query", value: query)) }
        if !category.isEmpty { items.append(URLQueryItem(name: "category", value: category)) }
        return try await get("api/v1/evidence/files", query: items)
    }

    func fetchLocalFileDetail(fileID: String) async throws -> LocalFileDetail {
        try await get("api/v1/evidence/files/\(encoded(fileID))")
    }
}
