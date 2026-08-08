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
        XCTAssertEqual(identity.appVersion, "0.6.0-beta.1")
        XCTAssertEqual(identity.pid, 4242)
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
            if case let .httpError(_, message, code, retryable, scope) = error {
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
            if case let .httpError(_, message, code, retryable, scope) = error {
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

    func testErrorResponseDescription() {
        // 验证 errorDescription 拼接格式
        let error = APIError.httpError(statusCode: 409, message: "已有任务在运行", code: "pipeline_busy", retryable: true, scope: "system")
        let desc = error.errorDescription ?? ""
        XCTAssertTrue(desc.contains("409"), "描述应含状态码")
        XCTAssertTrue(desc.contains("pipeline_busy"), "描述应含 code")
        XCTAssertTrue(desc.contains("已有任务在运行"), "描述应含 message")
        XCTAssertTrue(desc.contains("可重试"), "可重试时应含「可重试」")

        let error2 = APIError.invalidResponse
        XCTAssertEqual(error2.errorDescription, "无效响应")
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
