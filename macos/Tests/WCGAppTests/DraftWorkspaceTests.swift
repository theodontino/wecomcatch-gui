import XCTest
@testable import WCGApp

final class DraftWorkspaceTests: XCTestCase {
    private var fixtureDirectory: URL!

    override func setUpWithError() throws {
        try super.setUpWithError()
        MockURLProtocol.reset()
        MockURLProtocol.startIntercepting()
        fixtureDirectory = FileManager.default.temporaryDirectory
            .appendingPathComponent("wcg-draft-tests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(
            at: fixtureDirectory, withIntermediateDirectories: true
        )
    }

    override func tearDownWithError() throws {
        MockURLProtocol.reset()
        try FileManager.default.removeItem(at: fixtureDirectory)
        try super.tearDownWithError()
    }

    @MainActor
    func testNavigationPreservesImportedTextAndCompletedRow() async throws {
        try installAPI()
        let model = AppModel(baseURL: testBaseURL)
        model.currentPage = .conversations
        let workspace = model.draftWorkspace
        await workspace.importPackage(.success([try writePackage()]))
        let first = try XCTUnwrap(workspace.readyItems.first)
        await workspace.fillSingle(first)

        model.currentPage = .settings
        model.currentPage = .conversations

        XCTAssertTrue(model.draftWorkspace === workspace)
        XCTAssertEqual(model.draftWorkspace.text(for: "item-1"), "Synthetic draft 1")
        XCTAssertEqual(model.draftWorkspace.preview?.items.map(\.status), ["filled", "ready"])
        XCTAssertEqual(fillConversationIDs, ["synthetic-chat-1"])
    }

    @MainActor
    func testCancelledOrInvalidImportKeepsExistingPackageAndResults() async throws {
        try installAPI()
        let workspace = DraftWorkspace(apiClient: APIClient(baseURL: testBaseURL))
        await workspace.importPackage(.success([try writePackage()]))
        await workspace.fillSingle(try XCTUnwrap(workspace.readyItems.first))
        let originalData = try XCTUnwrap(workspace.packageData)
        var notices: [String] = []
        workspace.notify = { notices.append($0) }

        await workspace.importPackage(.failure(CocoaError(.userCancelled)))
        XCTAssertTrue(notices.isEmpty)
        let invalidFile = fixtureDirectory.appendingPathComponent("invalid.json")
        try Data("invalid fixture".utf8).write(to: invalidFile)
        await workspace.importPackage(.success([invalidFile]))

        XCTAssertEqual(workspace.packageData, originalData)
        XCTAssertEqual(workspace.text(for: "item-1"), "Synthetic draft 1")
        XCTAssertEqual(workspace.preview?.items.map(\.status), ["filled", "ready"])
        XCTAssertFalse(workspace.isBusy)
        XCTAssertEqual(notices.count, 1)
        XCTAssertEqual(requests(endingIn: "/draft-packages/preview").count, 1)
    }

    @MainActor
    func testStopCompletesCurrentDraftAndResumeOnlyFillsRemainingDraft() async throws {
        let firstFillStarted = expectation(description: "first draft is being filled")
        let finishFirstFill = DispatchSemaphore(value: 0)
        defer { finishFirstFill.signal() }
        try installAPI { request in
            if request.url?.path.contains("synthetic-chat-1/") == true {
                firstFillStarted.fulfill()
                XCTAssertEqual(finishFirstFill.wait(timeout: .now() + 5), .success)
            }
            return Self.filledResponse(for: request)
        }
        let workspace = DraftWorkspace(apiClient: APIClient(baseURL: testBaseURL))
        await workspace.importPackage(.success([try writePackage()]))

        let batch = Task { await workspace.fillReadyItems() }
        await fulfillment(of: [firstFillStarted], timeout: 3)
        workspace.requestStop()
        XCTAssertTrue(workspace.stopRequested)
        finishFirstFill.signal()
        await batch.value

        XCTAssertEqual(workspace.preview?.items.map(\.status), ["filled", "ready"])
        XCTAssertEqual(fillConversationIDs, ["synthetic-chat-1"])
        XCTAssertFalse(workspace.isBusy)
        XCTAssertTrue(workspace.progressText?.contains("已停止") == true)

        await workspace.fillReadyItems()

        XCTAssertEqual(workspace.preview?.items.map(\.status), ["filled", "filled"])
        XCTAssertEqual(fillConversationIDs, ["synthetic-chat-1", "synthetic-chat-2"])
        XCTAssertTrue(workspace.readyItems.isEmpty)
    }

    @MainActor
    func testStopSuppressesAutomaticRetryAfterCurrentAttemptFails() async throws {
        let firstFillStarted = expectation(description: "first draft attempt is in flight")
        let finishFirstFill = DispatchSemaphore(value: 0)
        defer { finishFirstFill.signal() }
        try installAPI { request in
            firstFillStarted.fulfill()
            XCTAssertEqual(finishFirstFill.wait(timeout: .now() + 5), .success)
            return try Self.errorResponse(
                for: request, code: "composer_not_found", scope: "item", retryable: true
            )
        }
        let workspace = DraftWorkspace(apiClient: APIClient(baseURL: testBaseURL))
        await workspace.importPackage(.success([try writePackage()]))

        let batch = Task { await workspace.fillReadyItems() }
        await fulfillment(of: [firstFillStarted], timeout: 3)
        workspace.requestStop()
        finishFirstFill.signal()
        await batch.value

        XCTAssertEqual(fillConversationIDs, ["synthetic-chat-1"])
        XCTAssertEqual(requests(endingIn: "/draft-packages/live-match").count, 1)
        XCTAssertEqual(workspace.preview?.items.map(\.status), ["failed", "ready"])
        XCTAssertEqual(workspace.preview?.items.first?.errorCode, "composer_not_found")
        XCTAssertEqual(workspace.preview?.items.first?.retryable, true)
        XCTAssertFalse(workspace.isBusy)
    }

    @MainActor
    func testSystemFailureStopsBatchWhileItemFailureAllowsRemainingDraft() async throws {
        for scope in ["system", "item"] {
            MockURLProtocol.reset()
            try installAPI { request in
                if request.url?.path.contains("synthetic-chat-1/") == true {
                    return try Self.errorResponse(
                        for: request,
                        code: scope == "system" ? "draft_authorization_required" : "existing_draft_present",
                        scope: scope,
                        retryable: false
                    )
                }
                return Self.filledResponse(for: request)
            }
            let workspace = DraftWorkspace(apiClient: APIClient(baseURL: testBaseURL))
            await workspace.importPackage(.success([try writePackage()]))

            await workspace.fillReadyItems()

            XCTAssertEqual(
                workspace.preview?.items.map(\.status),
                ["failed", scope == "system" ? "ready" : "filled"],
                "scope=\(scope)"
            )
            XCTAssertEqual(
                fillConversationIDs,
                scope == "system" ? ["synthetic-chat-1"] : ["synthetic-chat-1", "synthetic-chat-2"]
            )
            XCTAssertFalse(workspace.isBusy)
            XCTAssertEqual(workspace.text(for: "item-1"), "Synthetic draft 1")
        }
    }

    @MainActor
    func testCurrentSelectionRetryClearsExistingDraftErrorAfterSuccess() async throws {
        try installAPI { request in
            try Self.errorResponse(
                for: request, code: "existing_draft_present", scope: "item", retryable: false
            )
        }
        let workspace = DraftWorkspace(apiClient: APIClient(baseURL: testBaseURL))
        await workspace.importPackage(.success([try writePackage()]))
        await workspace.fillSingle(try XCTUnwrap(workspace.readyItems.first))
        let failedItem = try XCTUnwrap(workspace.preview?.items.first)
        XCTAssertEqual(failedItem.status, "failed")
        XCTAssertEqual(failedItem.errorCode, "existing_draft_present")

        // The teacher has handled the existing content and selected the target conversation.
        try installAPI { request in
            let data = try XCTUnwrap(extractBody(from: request))
            let body = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
            XCTAssertEqual(body["useCurrentSelection"] as? Bool, true)
            XCTAssertEqual(body["mappingDecision"] as? String, "once")
            return Self.filledResponse(for: request)
        }
        await workspace.fillSingle(failedItem, useCurrentSelection: true, mappingDecision: "once")

        let filledItem = try XCTUnwrap(workspace.preview?.items.first)
        XCTAssertEqual(filledItem.status, "filled")
        XCTAssertNil(filledItem.errorCode)
        XCTAssertEqual(filledItem.retryable, false)
        XCTAssertEqual(fillConversationIDs, ["synthetic-chat-1", "synthetic-chat-1"])
        XCTAssertEqual(requests(endingIn: "/draft-packages/live-match").count, 1)
    }

    // All files and API responses below are synthetic; URLProtocol intercepts every request.
    private func writePackage() throws -> URL {
        let package = StudentTrackDraftPackage(
            contractVersion: "student-track.wecom-draft-package.v1",
            packageId: "synthetic-package",
            createdAt: "2026-01-01T00:00:00Z",
            manifestSha256: String(repeating: "a", count: 64),
            plan: DraftPackagePlan(id: "synthetic-plan", revision: 1, type: "event_micro"),
            items: (1...2).map { index in
                DraftPackageItem(
                    itemId: "item-\(index)",
                    studentRef: DraftStudentReference(
                        id: "synthetic-student-\(index)",
                        businessId: "synthetic-business-\(index)",
                        displayName: "Synthetic student \(index)"
                    ),
                    text: "Synthetic draft \(index)",
                    textSha256: String(repeating: "b", count: 64),
                    approvedAt: "2026-01-01T00:00:00Z"
                )
            }
        )
        let url = fixtureDirectory.appendingPathComponent("package.json")
        try JSONEncoder().encode(package).write(to: url)
        return url
    }

    private func installAPI(
        fill: ((URLRequest) throws -> (HTTPURLResponse, Data))? = nil
    ) throws {
        let preview = DraftPackagePreview(
            contractVersion: "student-track.wecom-draft-package.v1",
            packageId: "synthetic-package",
            messageSent: false,
            items: (1...2).map { index in
                DraftPackagePreviewItem(
                    itemId: "item-\(index)",
                    studentId: "synthetic-student-\(index)",
                    businessId: "synthetic-business-\(index)",
                    displayName: "Synthetic student \(index)",
                    textSha256: String(repeating: "b", count: 64),
                    conversationId: "synthetic-chat-\(index)",
                    conversationCandidates: [],
                    status: "ready"
                )
            },
            counts: ["ready": 2]
        )
        let previewData = try JSONEncoder().encode(preview)
        MockURLProtocol.handler = { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/security/csrf") {
                return (makeResponse(url: request.url!), Data(#"{"token":"synthetic-token"}"#.utf8))
            }
            if path.hasSuffix("/draft-packages/preview") {
                return (makeResponse(url: request.url!), previewData)
            }
            if path.hasSuffix("/draft-packages/live-match") {
                let data = try XCTUnwrap(extractBody(from: request))
                let body = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
                let ids = try XCTUnwrap(body["conversationIds"] as? [String])
                let response = DraftLiveMatchResponse(
                    scope: "recent", limit: 50, scannedCount: 2, totalRowCount: 2,
                    matches: ids.map {
                        DraftLiveMatch(
                            conversationId: $0, status: "ready", rowIndex: 1,
                            expectedSubtitle: "Synthetic subtitle"
                        )
                    }
                )
                return (makeResponse(url: request.url!), try JSONEncoder().encode(response))
            }
            if path.hasSuffix("/draft") {
                if let fill { return try fill(request) }
                return Self.filledResponse(for: request)
            }
            XCTFail("Unexpected fixture request: \(path)")
            throw URLError(.unsupportedURL)
        }
    }

    private static func filledResponse(for request: URLRequest) -> (HTTPURLResponse, Data) {
        (makeResponse(url: request.url!), Data(#"{"ok":true,"draftLength":17,"messageSent":false}"#.utf8))
    }

    private static func errorResponse(
        for request: URLRequest, code: String, scope: String, retryable: Bool
    ) throws -> (HTTPURLResponse, Data) {
        let data = try JSONSerialization.data(withJSONObject: [
            "detail": [
                "code": code, "scope": scope, "retryable": retryable,
                "message": "Synthetic draft error",
            ],
        ])
        return (makeResponse(url: request.url!, statusCode: 409), data)
    }

    private func requests(endingIn suffix: String) -> [URLRequest] {
        MockURLProtocol.receivedRequests.filter { $0.url?.path.hasSuffix(suffix) == true }
    }

    private var fillConversationIDs: [String] {
        requests(endingIn: "/draft").compactMap { $0.url?.deletingLastPathComponent().lastPathComponent }
    }
}
