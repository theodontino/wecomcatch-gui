// APIClientTests.swift - 测试 APIClient 的核心逻辑
// 使用 URLProtocol mock 拦截请求，不连接真实后端

import XCTest
@testable import WCGApp

final class APIClientTests: XCTestCase {

    override func setUp() {
        super.setUp()
        MockURLProtocol.reset()
        MockURLProtocol.startIntercepting()
    }

    override func tearDown() {
        MockURLProtocol.reset()
        super.tearDown()
    }

    func testFetchBackendIdentity() async throws {
        MockURLProtocol.handler = { request in
            let body = sampleBackendIdentityJSON.data(using: .utf8)!
            return (makeResponse(url: request.url!), body)
        }

        let identity = try await APIClient(baseURL: testBaseURL).fetchBackendIdentity()

        XCTAssertEqual(identity.service, "wecomcatch-gui")
        XCTAssertEqual(identity.apiVersion, "v1")
        XCTAssertEqual(identity.appVersion, "0.8.0-beta.1")
        XCTAssertEqual(identity.pid, 4242)
    }

    func testEvidenceStatusUsesReadOnlyRouteAndActualMessageFreshness() async throws {
        MockURLProtocol.handler = { request in
            XCTAssertEqual(request.httpMethod, "GET")
            XCTAssertEqual(request.url?.path, "/api/v1/evidence/status")
            return (makeResponse(url: request.url!), #"{"conversationCount":2,"messageCount":321,"unknownDirectionCount":1,"freshness":{"latestMessageSentAt":"2026-09-06T08:18:00+08:00"}}"#.data(using: .utf8)!)
        }
        let status = try await APIClient(baseURL: testBaseURL).fetchEvidenceStatus()
        XCTAssertEqual(status.messageCount, 321)
        XCTAssertEqual(status.freshness.latestMessageSentAt, "2026-09-06T08:18:00+08:00")
    }

    func testEvidencePacketKeepsAppliedFiltersAndManualReviewBoundary() async throws {
        MockURLProtocol.handler = { request in
            XCTAssertEqual(request.httpMethod, "GET")
            XCTAssertEqual(request.url?.path, "/api/v1/evidence/conversations/synthetic-chat/packet")
            let query = Dictionary(uniqueKeysWithValues: (URLComponents(url: request.url!, resolvingAgainstBaseURL: false)?.queryItems ?? []).map { ($0.name, $0.value ?? "") })
            XCTAssertEqual(query["query"], "schedule & reply")
            XCTAssertEqual(query["startDate"], "2026-09-01")
            XCTAssertEqual(query["endDate"], "2026-09-06")
            return (makeResponse(url: request.url!), ##"{"conversationId":"synthetic-chat","title":"Synthetic","matchCount":1,"contextCount":3,"truncated":false,"manualReview":true,"markdown":"# Review\nSynthetic evidence"}"##.data(using: .utf8)!)
        }
        let packet = try await APIClient(baseURL: testBaseURL).fetchEvidencePacket(
            conversationID: "synthetic-chat", filters: EvidenceFilters(query: "schedule & reply", startDate: "2026-09-01", endDate: "2026-09-06")
        )
        XCTAssertTrue(packet.manualReview)
        XCTAssertEqual(packet.contextCount, 3)
        XCTAssertTrue(packet.markdown.contains("Synthetic evidence"))
    }

    func testRunDoctorDecodesStructuredChecks() async throws {
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                return (
                    makeResponse(url: request.url!),
                    #"{"token":"doctor-token"}"#.data(using: .utf8)!
                )
            }
            XCTAssertTrue(path.hasSuffix("/api/v1/doctor/run"))
            let body = """
            {
              "overallStatus":"attention",
              "observedAt":"2026-08-10T00:00:00Z",
              "checks":[{
                "id":"exchange_protocol",
                "title":"Student Track exchange v1",
                "status":"warning",
                "error":{
                  "code":"exchange_not_initialized",
                  "stage":"handoff",
                  "scope":"system",
                  "recoverable":true,
                  "retryable":true,
                  "recommendedAction":"publish_handoff_package",
                  "cause":"exchange 尚未初始化",
                  "nextStep":"首次发布后重新检查",
                  "message":"exchange 尚未初始化"
                }
              }]
            }
            """.data(using: .utf8)!
            return (makeResponse(url: request.url!), body)
        }

        let report = try await APIClient(baseURL: testBaseURL).runDoctor()

        XCTAssertEqual(report.overallStatus, "attention")
        XCTAssertEqual(report.checks.first?.error?.stage, "handoff")
        XCTAssertEqual(report.checks.first?.error?.recommendedAction, "publish_handoff_package")
    }

    func testSyncStartSendsExplicitScanMode() async throws {
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                return (
                    makeResponse(url: request.url!),
                    #"{"token":"scan-mode-token"}"#.data(using: .utf8)!
                )
            }
            if path.hasSuffix("/api/v1/tasks/sync-start") {
                let body = extractBody(from: request).flatMap { String(data: $0, encoding: .utf8) } ?? ""
                XCTAssertTrue(body.contains(#""scanMode":"quick""#), "body=\(body)")
                return (
                    makeResponse(url: request.url!),
                    #"{"id":"task-quick","command":"sync-start","status":"running"}"#.data(using: .utf8)!
                )
            }
            throw URLError(.resourceUnavailable)
        }

        let task = try await APIClient(baseURL: testBaseURL)
            .startTask(command: "sync-start", scanMode: "quick")

        XCTAssertEqual(task.id, "task-quick")
        XCTAssertEqual(task.scanMode, nil)
    }

    func testTriagePublishStartsBackendTaskWithBoundedOptions() async throws {
        var capturedRequest: URLRequest?
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                return (
                    makeResponse(url: request.url!),
                    #"{"token":"pipeline-token"}"#.data(using: .utf8)!
                )
            }
            capturedRequest = request
            return (
                makeResponse(url: request.url!),
                #"{"id":"task-triage","command":"triage-publish","status":"running","continuous":false,"remainingCount":12}"#.data(using: .utf8)!
            )
        }

        let task = try await APIClient(baseURL: testBaseURL).startTask(
            command: "triage-publish",
            continuous: false,
            limit: 100
        )

        let request = try XCTUnwrap(capturedRequest)
        XCTAssertEqual(request.url?.path, "/api/v1/tasks/triage-publish")
        XCTAssertEqual(request.httpMethod, "POST")
        let body = try XCTUnwrap(extractBody(from: request))
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(json["continuous"] as? Bool, false)
        XCTAssertEqual(json["limit"] as? Int, 100)
        XCTAssertNil(json["scanMode"])
        XCTAssertEqual(task.remainingCount, 12)
    }

    func testStopTaskUsesSafeStopEndpointAndDecodesCheckpointState() async throws {
        var capturedRequest: URLRequest?
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                return (
                    makeResponse(url: request.url!),
                    #"{"token":"stop-token"}"#.data(using: .utf8)!
                )
            }
            capturedRequest = request
            return (
                makeResponse(url: request.url!),
                #"{"id":"task-triage","command":"triage-publish","status":"running","phase":"stopping","stopRequested":true,"remainingCount":7}"#.data(using: .utf8)!
            )
        }

        let task = try await APIClient(baseURL: testBaseURL).stopTask(taskId: "task-triage")

        let request = try XCTUnwrap(capturedRequest)
        XCTAssertEqual(request.url?.path, "/api/v1/tasks/task-triage/stop")
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.value(forHTTPHeaderField: "X-CSRF-Token"), "stop-token")
        XCTAssertEqual(task.phase, "stopping")
        XCTAssertEqual(task.stopRequested, true)
        XCTAssertFalse(task.canStop)
    }

    func testTriageSegmentsSendBoundedPagination() async throws {
        MockURLProtocol.handler = { request in
            let components = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)
            let query = Dictionary(
                uniqueKeysWithValues: (components?.queryItems ?? []).map { ($0.name, $0.value ?? "") }
            )
            XCTAssertEqual(query["status"], "needs_triage")
            XCTAssertEqual(query["limit"], "100")
            XCTAssertEqual(query["offset"], "200")
            return (makeResponse(url: request.url!), "[]".data(using: .utf8)!)
        }

        let result = try await APIClient(baseURL: testBaseURL).fetchTriageSegments(
            status: "needs_triage",
            limit: 100,
            offset: 200
        )

        XCTAssertTrue(result.isEmpty)
    }

    // MARK: - CSRF 机制

    func testCSRFTokenFetchedBeforeWrite() async throws {
        // 验证首次写操作前自动 GET /api/v1/security/csrf
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                let body = #"{"token":"csrf-test-token-123"}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            // 实际写操作返回任务响应
            if path.hasSuffix("/api/v1/tasks/scan") {
                let body = #"{"id":"task-1","command":"scan","status":"running"}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            throw URLError(.resourceUnavailable)
        }

        let client = APIClient(baseURL: testBaseURL)
        _ = try await client.startTask(command: "scan")

        // 验证先调用了 csrf 接口
        let csrfRequest = MockURLProtocol.receivedRequests.first { req in
            (req.url?.path ?? "").hasSuffix("/api/v1/security/csrf")
        }
        XCTAssertNotNil(csrfRequest, "写操作前应自动 GET csrf")
        XCTAssertEqual(csrfRequest?.httpMethod, "GET")
    }

    func testCSRFTokenAddedToWriteHeader() async throws {
        // 验证写操作自动加 x-csrf-token header
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                let body = #"{"token":"header-token-abc"}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            if path.hasSuffix("/api/v1/tasks/scan") {
                // 验证写请求带了 X-CSRF-Token
                XCTAssertEqual(request.value(forHTTPHeaderField: "X-CSRF-Token"), "header-token-abc")
                let body = #"{"id":"task-1","command":"scan","status":"running"}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            throw URLError(.resourceUnavailable)
        }

        let client = APIClient(baseURL: testBaseURL)
        _ = try await client.startTask(command: "scan")

        // 也从 receivedRequests 列表里再验证一次
        let writeRequest = MockURLProtocol.receivedRequests.first { req in
            (req.url?.path ?? "").hasSuffix("/api/v1/tasks/scan")
        }
        XCTAssertEqual(writeRequest?.value(forHTTPHeaderField: "X-CSRF-Token"), "header-token-abc")
    }

    func testCSRF403Retry() async throws {
        // 验证收到 403 时自动刷新 token 重试一次
        var csrfFetchCount = 0
        var writeAttemptCount = 0

        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                csrfFetchCount += 1
                let token = csrfFetchCount == 1 ? "first-token" : "second-token"
                let body = "{\"token\":\"\(token)\"}".data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            if path.hasSuffix("/api/v1/tasks/scan") {
                writeAttemptCount += 1
                if writeAttemptCount == 1 {
                    // 第一次写返回 403
                    let body = #"{"detail":"csrf rejected"}"#.data(using: .utf8)!
                    return (makeResponse(url: request.url!, statusCode: 403), body)
                }
                // 重试后成功
                let body = #"{"id":"task-1","command":"scan","status":"running"}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            throw URLError(.resourceUnavailable)
        }

        let client = APIClient(baseURL: testBaseURL)
        let task = try await client.startTask(command: "scan")

        XCTAssertEqual(task.id, "task-1")
        // 应该获取了两次 csrf token（第一次 + 403 后刷新）
        XCTAssertGreaterThanOrEqual(csrfFetchCount, 2, "403 后应重新获取 csrf")
        // 写操作应执行了两次（第一次失败 + 重试成功）
        XCTAssertEqual(writeAttemptCount, 2)
    }

    func testCSRFFetchedOnlyOnceForMultipleWrites() async throws {
        // 同一 client 的多个写操作应复用同一个 csrf token
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                let body = #"{"token":"shared-token"}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            let resp = #"{"id":"task-x","command":"x","status":"running"}"#
            let data = resp.data(using: .utf8)!
            return (makeResponse(url: request.url!), data)
        }

        let client = APIClient(baseURL: testBaseURL)
        _ = try await client.startTask(command: "scan")
        _ = try await client.startTask(command: "summarize-batch")

        // csrf 接口只应被调用一次（第二次写复用 token）
        let csrfCount = MockURLProtocol.receivedRequests.filter { req in
            (req.url?.path ?? "").hasSuffix("/api/v1/security/csrf")
        }.count
        XCTAssertEqual(csrfCount, 1, "csrf token 应被复用，只调用一次")
    }

    // MARK: - Origin 头

    func testOriginHeaderPresent() async throws {
        // 验证所有请求带正确的 Origin 头
        MockURLProtocol.handler = { request in
            XCTAssertEqual(request.value(forHTTPHeaderField: "Origin"), "http://127.0.0.1:3210")
            let body = sampleOverviewJSON.data(using: .utf8)!
            return (makeResponse(url: request.url!), body)
        }

        let client = APIClient(baseURL: testBaseURL)
        _ = try await client.fetchOverview()

        let request = MockURLProtocol.receivedRequests.first
        XCTAssertEqual(request?.value(forHTTPHeaderField: "Origin"), "http://127.0.0.1:3210")
    }

    func testOriginHeaderStripsPath() async throws {
        // 验证 Origin 头去掉 path，只保留 scheme://host:port
        let urlWithPath = URL(string: "http://127.0.0.1:3210/some/path")!
        MockURLProtocol.handler = { request in
            let body = sampleOverviewJSON.data(using: .utf8)!
            return (makeResponse(url: request.url!), body)
        }

        let client = APIClient(baseURL: urlWithPath)
        _ = try await client.fetchOverview()

        let request = MockURLProtocol.receivedRequests.first
        XCTAssertEqual(request?.value(forHTTPHeaderField: "Origin"), "http://127.0.0.1:3210")
    }

    // MARK: - SSE 解析（直接测试 parseSSEData/parseSSEFrame，不依赖 mock 流式）

    func testSSEParsing() throws {
        // 构造 SSE 流（含 heartbeat 和两个事件帧），直接解析
        var lastId = 0
        let events = APIClient.parseSSEData(sampleSSEStream.data(using: .utf8)!, lastEventId: &lastId)

        XCTAssertEqual(events.count, 2, "应解析出 2 个事件")
        XCTAssertEqual(events[0].id, 1)
        XCTAssertEqual(events[0].event, "task")
        // 验证 data 可解析为 TaskInfo
        let task0 = try JSONDecoder().decode(TaskInfo.self, from: events[0].data)
        XCTAssertEqual(task0.id, "task-sse-1")
        XCTAssertEqual(task0.command, "scan")

        XCTAssertEqual(events[1].id, 2)
        let task1 = try JSONDecoder().decode(TaskInfo.self, from: events[1].data)
        XCTAssertEqual(task1.id, "task-sse-2")
        XCTAssertEqual(task1.command, "summarize-batch")

        // lastEventId 应被更新为最大 id
        XCTAssertEqual(lastId, 2, "lastEventId 应更新为 2")
    }

    func testSSEMultilineData() throws {
        // 验证多行 data 以换行拼接
        var lastId = 0
        let events = APIClient.parseSSEData(sampleSSEMultilineData.data(using: .utf8)!, lastEventId: &lastId)

        XCTAssertEqual(events.count, 1, "应解析出 1 个事件")
        XCTAssertEqual(events[0].id, 3)
        // 多行 data 应以换行拼接成完整 JSON
        let json = String(data: events[0].data, encoding: .utf8) ?? ""
        XCTAssertTrue(json.contains("\n"), "多行 data 应以换行拼接")
        // 拼接后应是合法 JSON
        let parsed = try JSONSerialization.jsonObject(with: events[0].data) as? [String: Any]
        XCTAssertEqual(parsed?["id"] as? String, "task-sse-3")
    }

    func testSSEHeartbeatSkipped() throws {
        // 纯心跳流应返回空数组
        let heartbeatStream = ": heartbeat\n\n"
        var lastId = 0
        let events = APIClient.parseSSEData(heartbeatStream.data(using: .utf8)!, lastEventId: &lastId)
        XCTAssertTrue(events.isEmpty, "心跳流不应产生事件")
    }

    func testSSELastEventIDUpdated() throws {
        // 验证 lastEventId 正确更新（用于 SSE 重连时的 Last-Event-ID 头）
        let sseBody = """
        id: 7
        event: task
        data: {"id":"task-7","command":"scan","status":"running"}

        """
        var lastId = 0
        let events = APIClient.parseSSEData(sseBody.data(using: .utf8)!, lastEventId: &lastId)

        XCTAssertEqual(events.count, 1)
        XCTAssertEqual(events[0].id, 7)
        XCTAssertEqual(lastId, 7, "lastEventId 应更新为 7，重连时将携带 Last-Event-ID: 7")
    }

    func testSSEFrameWithoutData() {
        // 只有 id/event 没有 data 的帧应返回 nil
        var lastId = 0
        let result = APIClient.parseSSEFrame(["id: 99", "event: ping"], lastEventId: &lastId)
        XCTAssertNil(result, "无 data 字段的帧应返回 nil")
        // 无 data 时 lastEventId 不应更新
        XCTAssertEqual(lastId, 0)
    }

    func testSSEMultipleFramesLastId() throws {
        // 多帧流，lastEventId 应取最大 id
        let sseBody = """
        id: 3
        event: task
        data: {"id":"a"}

        id: 5
        event: task
        data: {"id":"b"}

        id: 1
        event: task
        data: {"id":"c"}

        """
        var lastId = 0
        let events = APIClient.parseSSEData(sseBody.data(using: .utf8)!, lastEventId: &lastId)
        XCTAssertEqual(events.count, 3)
        XCTAssertEqual(lastId, 5, "lastEventId 应为最大 id（5），而非最后一个帧的 id（1）")
    }

    func testSSEByteStreamDecoderFlushesImmediatelyOnEmptyLineWhileOpen() throws {
        var decoder = APIClient.SSEByteStreamDecoder()
        let firstFrame = "id: 11\nevent: task\ndata: {\"id\":\"t-11\"}\n\n".utf8
        var yielded: [ServerEvent] = []
        for byte in firstFrame {
            if let event = decoder.feed(byte) {
                yielded.append(event)
            }
        }
        XCTAssertEqual(yielded.count, 1, "开放流收到空行时应立即吐出完整帧，不等流关闭")
        XCTAssertEqual(yielded[0].id, 11)
        XCTAssertEqual(decoder.lastEventId, 11)

        // CRLF 帧结束后再跟半截未完成帧，不应提前触发；finish 后才收敛剩余缓冲
        let secondAndPartial = "id: 12\r\nevent: task\r\ndata: {\"id\":\"t-12\"}\r\n\r\nid: 13\ndata: {\"id\":\"t-13\"}".utf8
        for byte in secondAndPartial {
            if let event = decoder.feed(byte) {
                yielded.append(event)
            }
        }
        XCTAssertEqual(yielded.count, 2)
        XCTAssertEqual(yielded[1].id, 12)
        if let trailing = decoder.finish() {
            yielded.append(trailing)
        }
        XCTAssertEqual(yielded.count, 3)
        XCTAssertEqual(yielded[2].id, 13)
        XCTAssertEqual(decoder.lastEventId, 13)
    }

    // MARK: - 错误处理

    func testErrorStringResponse() async {
        // {detail: "error message"} → APIError 含 message
        MockURLProtocol.handler = { request in
            let body = sampleErrorStringJSON.data(using: .utf8)!
            return (makeResponse(url: request.url!, statusCode: 400), body)
        }

        let client = APIClient(baseURL: testBaseURL)
        do {
            _ = try await client.fetchOverview()
            XCTFail("应抛出 APIError")
        } catch let error as APIError {
            if case let .httpError(_, message, code, retryable, scope, _) = error {
                XCTAssertEqual(message, "请求参数错误")
                XCTAssertNil(code)
                XCTAssertNil(retryable)
                XCTAssertNil(scope)
            } else {
                XCTFail("期望 httpError，实际：\(error)")
            }
        } catch {
            XCTFail("期望 APIError，实际：\(error)")
        }
    }

    func testErrorObjectResponse() async {
        // {detail: {code: "pipeline_busy", scope: "system", retryable: true, message: "..."}} → APIError 含 code/scope/retryable
        MockURLProtocol.handler = { request in
            let body = sampleErrorObjectJSON.data(using: .utf8)!
            return (makeResponse(url: request.url!, statusCode: 409), body)
        }

        let client = APIClient(baseURL: testBaseURL)
        do {
            _ = try await client.fetchOverview()
            XCTFail("应抛出 APIError")
        } catch let error as APIError {
            if case let .httpError(_, message, code, retryable, scope, _) = error {
                XCTAssertEqual(message, "已有任务在运行")
                XCTAssertEqual(code, "pipeline_busy")
                XCTAssertEqual(retryable, true)
                XCTAssertEqual(scope, "system")
            } else {
                XCTFail("期望 httpError，实际：\(error)")
            }
        } catch {
            XCTFail("期望 APIError，实际：\(error)")
        }
    }

    func testStructuredBackendGuidanceTakesPrecedence() {
        let detail = OperationalError(
            code: "accessibility_permission_required",
            stage: "sync",
            scope: "system",
            recoverable: true,
            retryable: false,
            recommendedAction: "open_accessibility_settings",
            cause: "后端统一原因",
            nextStep: "后端统一下一步",
            message: "权限缺失"
        )
        let description = APIError.httpError(
            statusCode: 409,
            message: "权限缺失",
            code: detail.code,
            retryable: detail.retryable,
            scope: detail.scope,
            detail: detail
        ).errorDescription ?? ""

        XCTAssertTrue(description.contains("后端统一原因"))
        XCTAssertTrue(description.contains("后端统一下一步"))
    }

    func testErrorResponseDescription() {
        let error = APIError.httpError(
            statusCode: 409,
            message: "已有任务在运行",
            code: "pipeline_busy",
            retryable: true,
            scope: "system",
            detail: nil
        )
        let desc = error.errorDescription ?? ""
        XCTAssertTrue(desc.contains("已有长任务正在运行"))
        XCTAssertTrue(desc.contains("原因："))
        XCTAssertTrue(desc.contains("解决："))
        XCTAssertFalse(desc.contains("HTTP 409"))

        let error2 = APIError.invalidResponse
        XCTAssertTrue(error2.errorDescription?.contains("原因：") == true)
        XCTAssertTrue(error2.errorDescription?.contains("解决：") == true)
    }

    func testPermissionAndLegacyRosterErrorsHaveActionableGuidance() {
        let permission = APIError.httpError(
            statusCode: 409,
            message: "permission not granted for accessibility",
            code: "accessibility_permission_required",
            retryable: false,
            scope: "system",
            detail: nil
        ).errorDescription ?? ""
        XCTAssertTrue(permission.contains("缺少 macOS 辅助功能权限"))
        XCTAssertTrue(permission.contains("系统设置 → 隐私与安全性 → 辅助功能"))

        let roster = APIError.httpError(
            statusCode: 409,
            message: "Student Track roster API is not configured",
            code: nil,
            retryable: false,
            scope: "system",
            detail: nil
        ).errorDescription ?? ""
        XCTAssertTrue(roster.contains("Student Track 花名册接口尚未启用"))
        XCTAssertTrue(roster.contains("设置 → ST 只读花名册"))
    }

    func testUnknownHttpErrorPreservesSafeDetailAndRecovery() {
        let description = APIError.httpError(
            statusCode: 422,
            message: "虚构测试错误",
            code: "fixture_error",
            retryable: false,
            scope: "item",
            detail: nil
        ).errorDescription ?? ""
        XCTAssertTrue(description.contains("虚构测试错误"))
        XCTAssertTrue(description.contains("错误码：fixture_error"))
        XCTAssertTrue(description.contains("解决："))
    }

    // MARK: - HTTP 方法

    func testGETRequestNoBody() async throws {
        // GET 请求不带 body
        MockURLProtocol.handler = { request in
            XCTAssertEqual(request.httpMethod, "GET")
            XCTAssertNil(request.httpBody, "GET 请求不应带 body")
            let body = sampleOverviewJSON.data(using: .utf8)!
            return (makeResponse(url: request.url!), body)
        }

        let client = APIClient(baseURL: testBaseURL)
        _ = try await client.fetchOverview()

        let request = MockURLProtocol.receivedRequests.first
        XCTAssertEqual(request?.httpMethod, "GET")
        XCTAssertNil(request?.httpBody)
    }

    func testPOSTRequestWithJSONBody() async throws {
        // POST 请求带 JSON body 和 Content-Type
        var capturedRequest: URLRequest?
        MockURLProtocol.handler = { request in
            // 先获取 csrf
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                let body = #"{"token":"post-token"}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            capturedRequest = request
            XCTAssertEqual(request.httpMethod, "POST")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
            let body = #"{"id":"task-1","command":"scan","status":"running"}"#.data(using: .utf8)!
            return (makeResponse(url: request.url!), body)
        }

        let client = APIClient(baseURL: testBaseURL)
        _ = try await client.startTask(command: "scan")

        XCTAssertNotNil(capturedRequest)
        XCTAssertEqual(capturedRequest?.httpMethod, "POST")
        XCTAssertEqual(capturedRequest?.value(forHTTPHeaderField: "Content-Type"), "application/json")
        // httpBody 可能被 URL loading system 转为 httpBodyStream，用 extractBody 兼容
        let body = capturedRequest.flatMap { extractBody(from: $0) }
        XCTAssertNotNil(body, "POST 应带 body")
    }

    func testDraftFillRejectsUnknownSendStateAndNeverRequestsSend() async throws {
        var capturedRequest: URLRequest?
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                return (makeResponse(url: request.url!), #"{"token":"draft-token"}"#.data(using: .utf8)!)
            }
            capturedRequest = request
            let response = #"{"ok":true,"conversationId":"synthetic-chat","draftLength":15,"messageSent":true}"#
            return (makeResponse(url: request.url!), response.data(using: .utf8)!)
        }

        let client = APIClient(baseURL: testBaseURL)
        do {
            _ = try await client.fillDraft(
                conversationId: "synthetic-chat",
                text: "synthetic draft"
            )
            XCTFail("未知发送状态必须阻止后续操作")
        } catch APIError.draftSendStateViolation {
            // Expected safety stop.
        } catch {
            XCTFail("期望 draftSendStateViolation，实际：\(error)")
        }

        let body = try XCTUnwrap(capturedRequest.flatMap { extractBody(from: $0) })
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(json["text"] as? String, "synthetic draft")
        XCTAssertNil(json["send"])
        XCTAssertNil(json["messageSent"])
        XCTAssertEqual(json["confirmStudentMapping"] as? Bool, false)
    }

    func testDraftLiveMatchCanRequestExpandedScope() async throws {
        var capturedRequest: URLRequest?
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                return (makeResponse(url: request.url!), #"{"token":"match-token"}"#.data(using: .utf8)!)
            }
            capturedRequest = request
            let response = #"{"scope":"expanded","limit":250,"scannedCount":250,"totalRowCount":300,"matches":[{"conversationId":"synthetic-chat","status":"not_found"}]}"#
            return (makeResponse(url: request.url!), response.data(using: .utf8)!)
        }

        let response = try await APIClient(baseURL: testBaseURL).matchLiveDraftConversations(
            conversationIds: ["synthetic-chat"],
            scope: "expanded"
        )

        XCTAssertEqual(response.scope, "expanded")
        XCTAssertEqual(response.limit, 250)
        let body = try XCTUnwrap(capturedRequest.flatMap { extractBody(from: $0) })
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(json["scope"] as? String, "expanded")
        XCTAssertEqual(json["conversationIds"] as? [String], ["synthetic-chat"])
    }

    func testSaveDirectoryMappingPostsIdentifiersAndDecodesMapping() async throws {
        var capturedRequest: URLRequest?
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                return (makeResponse(url: request.url!), #"{"token":"mapping-token"}"#.data(using: .utf8)!)
            }
            capturedRequest = request
            let response = """
            {
              "sourceId":"source-test",
              "conversationId":"conversation-test",
              "conversationTitle":"虚构家长会话",
              "studentId":"student-test",
              "studentBusinessId":"SZS001",
              "studentName":"林同学",
              "snapshotVersion":"directory-test",
              "status":"valid"
            }
            """
            return (makeResponse(url: request.url!), response.data(using: .utf8)!)
        }

        let mapping = try await APIClient(baseURL: testBaseURL).saveDirectoryMapping(
            studentId: "student-test",
            conversationId: "conversation-test"
        )

        let request = try XCTUnwrap(capturedRequest)
        XCTAssertEqual(request.url?.path, "/api/v1/directory/mappings")
        XCTAssertEqual(request.httpMethod, "POST")
        let body = try XCTUnwrap(extractBody(from: request))
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(json["studentId"] as? String, "student-test")
        XCTAssertEqual(json["conversationId"] as? String, "conversation-test")
        XCTAssertEqual(mapping.studentId, "student-test")
        XCTAssertEqual(mapping.conversationId, "conversation-test")
        XCTAssertEqual(mapping.status, "valid")
    }

    func testUnreadRestoreAuthorizationIsSeparateAndNeverRequestsSend() async throws {
        var capturedRequest: URLRequest?
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                return (makeResponse(url: request.url!), #"{"token":"operations-token"}"#.data(using: .utf8)!)
            }
            capturedRequest = request
            let response = #"{"draftInsertionEnabled":false,"messageSendingEnabled":false,"restoreUnreadEnabled":true,"restoreUnreadAuthorizationVersion":"restore-unread-v1"}"#
            return (makeResponse(url: request.url!), response.data(using: .utf8)!)
        }

        let settings = try await APIClient(baseURL: testBaseURL).saveDraftOperations(
            enabled: false,
            restoreUnreadEnabled: true,
            acknowledgeRestoreUnreadBoundary: true
        )

        XCTAssertEqual(settings.restoreUnreadAuthorizationVersion, "restore-unread-v1")
        let body = try XCTUnwrap(capturedRequest.flatMap { extractBody(from: $0) })
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(json["restoreUnreadEnabled"] as? Bool, true)
        XCTAssertEqual(json["acknowledgeRestoreUnreadBoundary"] as? Bool, true)
        XCTAssertNil(json["send"])
        XCTAssertNil(json["messageSent"])
    }

    func testDELETERequestWithBody() async throws {
        // DELETE 请求带 body
        var capturedRequest: URLRequest?
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                let body = #"{"token":"delete-token"}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            capturedRequest = request
            XCTAssertEqual(request.httpMethod, "DELETE")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
            let body = #"{"configured":false}"#.data(using: .utf8)!
            return (makeResponse(url: request.url!), body)
        }

        let client = APIClient(baseURL: testBaseURL)
        _ = try await client.deleteModelKey()

        XCTAssertNotNil(capturedRequest)
        XCTAssertEqual(capturedRequest?.httpMethod, "DELETE")
        XCTAssertEqual(capturedRequest?.value(forHTTPHeaderField: "Content-Type"), "application/json")
        // DELETE 也应有 body（即使是空 JSON "{}"），用 extractBody 兼容 stream 形式
        let body = capturedRequest.flatMap { extractBody(from: $0) }
        XCTAssertNotNil(body, "DELETE 应带 body")
    }

    func testPOSTWithoutBodySendsEmptyJSON() async throws {
        // 验证无 body 的 POST 发送空 JSON "{}"
        var capturedRequest: URLRequest?
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                let body = #"{"token":"empty-token"}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            capturedRequest = request
            let body = #"{"id":"task-1","command":"scan","status":"running"}"#.data(using: .utf8)!
            return (makeResponse(url: request.url!), body)
        }

        let client = APIClient(baseURL: testBaseURL)
        // startTask 不传 body，但内部应发 "{}"
        _ = try await client.startTask(command: "scan")

        XCTAssertNotNil(capturedRequest)
        guard let req = capturedRequest else { return }
        let body = extractBody(from: req)
        XCTAssertNotNil(body, "POST 应带 body（即使无显式 body 参数）")
        let bodyString = String(data: body ?? Data(), encoding: .utf8) ?? ""
        XCTAssertEqual(bodyString, "{}", "无 body 的 POST 应发送空 JSON")
    }

    // MARK: - 查询参数

    func testFetchAllConversationsLoadsPastFirstPage() async throws {
        var requestedOffsets: [Int] = []
        MockURLProtocol.handler = { request in
            let components = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)
            let query = Dictionary(
                uniqueKeysWithValues: (components?.queryItems ?? []).map { ($0.name, $0.value ?? "") }
            )
            let offset = Int(query["offset"] ?? "") ?? -1
            requestedOffsets.append(offset)
            XCTAssertEqual(query["limit"], "250")

            let count = offset == 0 ? 250 : 2
            let page = (0..<count).map { index in
                let absoluteIndex = offset + index
                return [
                    "id": "conversation-\(absoluteIndex)",
                    "title": "虚构会话 \(absoluteIndex)",
                    "subtitle": "虚构副标题 \(absoluteIndex)",
                ]
            }
            let body = try JSONSerialization.data(withJSONObject: page)
            return (makeResponse(url: request.url!), body)
        }

        let conversations = try await APIClient(baseURL: testBaseURL)
            .fetchAllConversations(pageSize: 250)

        XCTAssertEqual(requestedOffsets, [0, 250])
        XCTAssertEqual(conversations.count, 252)
        XCTAssertEqual(conversations[249].id, "conversation-249")
        XCTAssertEqual(conversations[250].id, "conversation-250")
        XCTAssertEqual(conversations[251].id, "conversation-251")
    }

    func testQueryParameters() async throws {
        // 验证查询参数正确拼接到 URL
        MockURLProtocol.handler = { request in
            // 验证 URL 含 limit 和 offset 参数
            let url = request.url
            let comps = URLComponents(url: url!, resolvingAgainstBaseURL: false)
            let queryItems = comps?.queryItems ?? []
            XCTAssertTrue(queryItems.contains(where: { $0.name == "limit" && $0.value == "100" }))
            XCTAssertTrue(queryItems.contains(where: { $0.name == "offset" && $0.value == "0" }))
            let body = "[]".data(using: .utf8)!
            return (makeResponse(url: request.url!), body)
        }

        let client = APIClient(baseURL: testBaseURL)
        _ = try await client.fetchConversations(limit: 100, offset: 0)

        let request = MockURLProtocol.receivedRequests.first
        let url = request?.url?.absoluteString ?? ""
        XCTAssertTrue(url.contains("limit=100"), "URL 应含 limit 参数")
        XCTAssertTrue(url.contains("offset=0"), "URL 应含 offset 参数")
    }

    // MARK: - 路径编码

    func testPathEncoding() async throws {
        // 验证含特殊字符的路径段被百分号编码
        MockURLProtocol.handler = { request in
            let body = "[]".data(using: .utf8)!
            return (makeResponse(url: request.url!), body)
        }

        let client = APIClient(baseURL: testBaseURL)
        _ = try await client.fetchMessages(conversationId: "conv test/001")

        let request = MockURLProtocol.receivedRequests.first
        let encodedPath = request.flatMap { $0.url }
            .flatMap { URLComponents(url: $0, resolvingAgainstBaseURL: false)?.percentEncodedPath }
            ?? ""
        XCTAssertTrue(encodedPath.contains("conv%20test%2F001"),
                      "动态路径段应只编码一次，path=\(encodedPath)")
        XCTAssertFalse(encodedPath.contains("%2520"), "不应出现空格二次编码")
        XCTAssertFalse(encodedPath.contains("%252F"), "不应出现斜杠二次编码")
    }

    func testLongRunningMutationUsesExtendedTimeout() async throws {
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                let body = #"{"token":"timeout-token"}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            if path.hasSuffix("/api/v1/triage/run") {
                XCTAssertGreaterThanOrEqual(request.timeoutInterval, 899)
                let body = #"{"processed":0,"segments":[],"hasMore":false,"remainingPending":0}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            throw URLError(.resourceUnavailable)
        }

        let client = APIClient(baseURL: testBaseURL)
        let result = try await client.runTriage(limit: 1)
        XCTAssertEqual(result.processed, 0)
    }

    // MARK: - fetchCSRF 公开方法

    func testFetchCSRFPublicMethod() async throws {
        // 验证 fetchCSRF() 公开方法返回 token
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/api/v1/security/csrf") {
                let body = #"{"token":"public-method-token"}"#.data(using: .utf8)!
                return (makeResponse(url: request.url!), body)
            }
            throw URLError(.resourceUnavailable)
        }

        let client = APIClient(baseURL: testBaseURL)
        let token = try await client.fetchCSRF()
        XCTAssertEqual(token, "public-method-token")
    }
}
