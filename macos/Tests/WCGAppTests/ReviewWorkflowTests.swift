import XCTest
@testable import WCGApp

private let syntheticReviewJSON = ##"{"id":"synthetic-segment-a","sourceId":"synthetic-review","status":"ready_delivery","conversationId":"synthetic-conversation-a","conversationTitle":"Synthetic review","timeRange":{"start":"2026-09-06T08:15:00+08:00","end":"2026-09-06T08:16:00+08:00"},"unknownDirections":1,"fingerprint":"synthetic-fingerprint","approval":null,"evidence":{"messages":[{"id":"synthetic-message-a","content":"Synthetic evidence","direction":"unknown","sentAt":"2026-09-06T08:15:00+08:00","timeContext":null}]},"evidenceError":null,"receipt":null,"durableState":{"packageExists":false,"markerExists":false,"markerValid":false,"evidenceMatches":false,"code":null},"recoverable":false}"##

@MainActor
private final class SyntheticReviewAPI: ReviewWorkflowAPIClient {
    var requests: [(String, ReviewWorkflowAction, ReviewWorkflowRequest)] = []
    var candidate = try! JSONDecoder().decode(ReviewWorkflowCandidate.self, from: Data(syntheticReviewJSON.utf8))
    var rejectApply = false

    func fetchReviewCandidates() async throws -> ReviewCandidateList {
        ReviewCandidateList(sourceId: "synthetic-review", candidates: [candidate])
    }
    func fetchReviewCandidate(id: String) async throws -> ReviewWorkflowCandidate { candidate }
    func runReviewAction(id: String, action: ReviewWorkflowAction, request: ReviewWorkflowRequest) async throws -> ReviewWorkflowResult {
        requests.append((id, action, request))
        if !request.dryRun && rejectApply { throw URLError(.badServerResponse) }
        return ReviewWorkflowResult(action: action.rawValue, dryRun: request.dryRun, status: request.dryRun ? "dry_run" : "confirmed", candidate: candidate, publication: nil, reversibility: action == .confirm ? "local_record" : "immutable_publication")
    }
}

final class ReviewWorkflowTests: XCTestCase {
    @MainActor
    func testPlanningAndApplyKeepExactEvidenceTargetAndConfirmationSeparate() async {
        let api = SyntheticReviewAPI()
        let workspace = ReviewWorkflowWorkspace(api: api)
        await workspace.refresh()
        XCTAssertNil(workspace.detail)
        await workspace.applyPreparedAction()
        XCTAssertTrue(api.requests.isEmpty)
        await workspace.select("synthetic-segment-a")
        await workspace.prepare(.confirm)
        XCTAssertEqual(api.requests.count, 1)
        XCTAssertTrue(api.requests[0].2.dryRun)
        XCTAssertEqual(api.requests[0].2.confirmation, "")
        XCTAssertEqual(workspace.detail?.unknownDirections, 1)
        await workspace.applyPreparedAction()
        XCTAssertEqual(api.requests.count, 2)
        XCTAssertFalse(api.requests[1].2.dryRun)
        XCTAssertEqual(api.requests[1].2.expectedFingerprint, "synthetic-fingerprint")
        XCTAssertEqual(api.requests[1].2.sourceId, "synthetic-review")
        XCTAssertEqual(api.requests[1].2.confirmation, "CONFIRM_EVIDENCE:synthetic-segment-a")
        XCTAssertNil(workspace.plan)
        await workspace.applyPreparedAction()
        XCTAssertEqual(api.requests.count, 2)
    }

    @MainActor
    func testRefreshInvalidatesPlanAndRejectedApplyKeepsEvidenceVisible() async {
        let api = SyntheticReviewAPI()
        let workspace = ReviewWorkflowWorkspace(api: api)
        await workspace.select("synthetic-segment-a")
        await workspace.prepare(.publish)
        await workspace.refresh()
        XCTAssertNil(workspace.plan)
        await workspace.applyPreparedAction()
        XCTAssertEqual(api.requests.count, 1)
        await workspace.prepare(.publish)
        api.rejectApply = true
        await workspace.applyPreparedAction()
        XCTAssertNotNil(workspace.error)
        XCTAssertEqual(workspace.detail?.id, "synthetic-segment-a")
        XCTAssertEqual(workspace.detail?.unknownDirections, 1)
        XCTAssertNil(workspace.notice)
    }

    func testReceiptAcceptanceDoesNotImplyTeacherApprovedRecord() throws {
        let receipt = try JSONDecoder().decode(HandoffReceipt.self, from: Data(#"{"status":"accepted","outcome":"pending_review"}"#.utf8))
        XCTAssertEqual(ReceiptPresentation.label(receipt), "ST 已接收 · 待人工审核")
        XCTAssertEqual(ReceiptPresentation.label(nil), "等待 ST 回执")
        let failed = try JSONDecoder().decode(HandoffReceipt.self, from: Data(#"{"status":"retryable_failure","code":"service_unavailable"}"#.utf8))
        XCTAssertTrue(ReceiptPresentation.label(failed).contains("service_unavailable"))
    }

    func testReviewWorkflowAPIUsesCSRFAndExplicitDryRunBody() async throws {
        MockURLProtocol.reset()
        MockURLProtocol.startIntercepting()
        defer { MockURLProtocol.reset() }
        MockURLProtocol.handler = { request in
            if request.url?.path.hasSuffix("/security/csrf") == true {
                return (makeResponse(url: request.url!), Data(#"{"token":"synthetic-csrf"}"#.utf8))
            }
            XCTAssertEqual(request.url?.path, "/api/v1/review-workflow/candidates/synthetic-segment-a/confirm")
            XCTAssertEqual(request.httpMethod, "POST")
            XCTAssertEqual(request.value(forHTTPHeaderField: "X-CSRF-Token"), "synthetic-csrf")
            let data = try XCTUnwrap(extractBody(from: request))
            let body = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
            XCTAssertEqual(body["dryRun"] as? Bool, true)
            XCTAssertEqual(body["expectedFingerprint"] as? String, "synthetic-fingerprint")
            return (makeResponse(url: request.url!), Data(("{\"action\":\"confirm\",\"dryRun\":true,\"status\":\"dry_run\",\"candidate\":" + syntheticReviewJSON + ",\"publication\":null,\"reversibility\":\"local_record\"}").utf8))
        }
        let result = try await APIClient(baseURL: testBaseURL).runReviewAction(
            id: "synthetic-segment-a", action: .confirm,
            request: ReviewWorkflowRequest(sourceId: "synthetic-review", expectedFingerprint: "synthetic-fingerprint", confirmation: "", dryRun: true)
        )
        XCTAssertTrue(result.dryRun)
        XCTAssertEqual(result.candidate.unknownDirections, 1)
    }
}
