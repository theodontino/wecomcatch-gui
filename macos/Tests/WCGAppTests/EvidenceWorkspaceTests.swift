import XCTest
@testable import WCGApp

@MainActor
private final class SyntheticEvidenceAPI: EvidenceAPIClient {
    var conversationCalls: [(EvidenceFilters, Int)] = []
    var messageCalls: [(String, Int)] = []
    var suspendedSearches: [String: CheckedContinuation<EvidenceConversationPage, Error>] = [:]
    var suspendedMessages: [String: CheckedContinuation<EvidenceMessagePage, Error>] = [:]
    var suspendSearchQueries: Set<String> = []
    var suspendMessageIDs: Set<String> = []
    var suspendMessageOffsets: Set<Int> = []
    var messageCount = 321
    var unknownCount = 2

    func fetchEvidenceConversations(filters: EvidenceFilters, limit: Int, offset: Int) async throws -> EvidenceConversationPage {
        conversationCalls.append((filters, offset))
        if suspendSearchQueries.contains(filters.query) {
            return try await withCheckedThrowingContinuation { suspendedSearches[filters.query] = $0 }
        }
        let count = filters.query == "chemistry" ? 70 : filters.query == "empty" ? 0 : 589
        let items = (offset..<min(offset + limit, count)).map { evidenceItem($0) }
        return EvidenceConversationPage(items: items, total: count, offset: offset, nextOffset: offset + limit < count ? offset + limit : nil)
    }

    func fetchEvidenceMessages(conversationID: String, filters: EvidenceFilters, limit: Int, offset: Int) async throws -> EvidenceMessagePage {
        messageCalls.append((conversationID, offset))
        if suspendMessageIDs.contains(conversationID) || suspendMessageOffsets.contains(offset) {
            return try await withCheckedThrowingContinuation { suspendedMessages[conversationID] = $0 }
        }
        return messagePage(conversationID, filters: filters, limit: limit, offset: offset)
    }

    func messagePage(_ id: String, filters: EvidenceFilters = EvidenceFilters(), limit: Int = 300, offset: Int = 0) -> EvidenceMessagePage {
        let items = (offset..<min(offset + limit, messageCount)).map { message("\(id)-m\($0)") }
        return EvidenceMessagePage(items: items, total: messageCount, offset: offset, nextOffset: offset + limit < messageCount ? offset + limit : nil, matchingMessageIds: filters.hasActiveFilters ? ["\(id)-m310"] : [], unknownDirectionCount: unknownCount, replyAssessment: "unknown_direction")
    }
}

private func conversation(_ index: Int) -> Conversation {
    Conversation(id: "c\(index)", title: "Synthetic \(index)", subtitle: nil, archiveStatus: "archived", messageCount: 321, lastArchivedAt: nil, lastSeenAt: nil)
}

private func evidenceItem(_ index: Int) -> EvidenceConversation {
    EvidenceConversation(conversation: conversation(index), matchCount: 1, firstMessageId: "c\(index)-m310", unknownDirectionCount: 2, replyAssessment: "unknown_direction")
}

private func message(_ id: String) -> Message {
    Message(id: id, sentAt: nil, timeContext: nil, sender: "Synthetic", direction: "unknown", messageType: "text", content: "Synthetic evidence", confidence: nil)
}

final class EvidenceWorkspaceTests: XCTestCase {
    @MainActor
    private func settle(_ condition: () -> Bool, file: StaticString = #filePath, line: UInt = #line) async {
        for _ in 0..<2000 {
            if condition() { return }
            await Task.yield()
        }
        XCTFail("Workspace did not settle", file: file, line: line)
    }

    @MainActor
    func testAllConversationsAndGlobalQueryBeyondDefaultLimit() async {
        let api = SyntheticEvidenceAPI()
        let workspace = EvidenceWorkspace(apiClient: api)
        workspace.ensureLoaded()
        await settle { !workspace.isSearching }
        XCTAssertEqual(workspace.results.count, 589)
        XCTAssertEqual(api.conversationCalls.map { $0.1 }, [0, 250, 500])
        workspace.query = "chemistry"
        workspace.startSearch()
        await settle { !workspace.isSearching }
        XCTAssertEqual(workspace.results.count, 70)
        XCTAssertEqual(workspace.totalConversations, 70)
        XCTAssertEqual(workspace.appliedFilters.query, "chemistry")
        workspace.ensureLoaded()
        XCTAssertEqual(api.conversationCalls.count, 4)
    }

    @MainActor
    func testCompleteMessageContextFirstMatchAndRepeatedClick() async {
        let api = SyntheticEvidenceAPI()
        let workspace = EvidenceWorkspace(apiClient: api)
        workspace.query = "chemistry"
        workspace.startSearch()
        await settle { !workspace.isSearching }
        workspace.openConversation(conversation(1))
        workspace.openConversation(conversation(1))
        await settle { !workspace.isLoadingMessages }
        XCTAssertEqual(workspace.messages.count, 321)
        XCTAssertEqual(workspace.messageTotal, 321)
        XCTAssertEqual(api.messageCalls.map { $0.1 }, [0, 300])
        XCTAssertEqual(workspace.readAnchorID, "c1-m310")
        XCTAssertEqual(workspace.matchingMessageIds, ["c1-m310"])
        XCTAssertEqual(workspace.unknownDirectionCount, 2)
        workspace.readAnchorID = "c1-m200"
        workspace.openConversation(conversation(1))
        XCTAssertEqual(api.messageCalls.count, 2)
        workspace.refresh()
        await settle { !workspace.isSearching && !workspace.isLoadingMessages }
        XCTAssertEqual(workspace.readAnchorID, "c1-m200")
        XCTAssertEqual(api.messageCalls.count, 4)
    }

    @MainActor
    func testSameFilterRefreshReadsNewMessagesAndDirectionCounts() async {
        let api = SyntheticEvidenceAPI()
        let workspace = EvidenceWorkspace(apiClient: api)
        workspace.ensureLoaded()
        await settle { !workspace.isSearching }
        workspace.openConversation(conversation(1))
        await settle { !workspace.isLoadingMessages }
        workspace.readAnchorID = "c1-m200"
        api.messageCount = 322
        api.unknownCount = 3
        workspace.refresh()
        await settle { !workspace.isSearching && !workspace.isLoadingMessages }
        XCTAssertEqual(workspace.messages.count, 322)
        XCTAssertEqual(workspace.messageTotal, 322)
        XCTAssertEqual(workspace.unknownDirectionCount, 3)
        XCTAssertEqual(workspace.readAnchorID, "c1-m200")
    }

    @MainActor
    func testRefilterUsesFirstHitAndCancellationClearsOldHighlights() async {
        let api = SyntheticEvidenceAPI()
        let workspace = EvidenceWorkspace(apiClient: api)
        workspace.query = "chemistry"
        workspace.startSearch()
        await settle { !workspace.isSearching }
        workspace.openConversation(conversation(1))
        await settle { !workspace.isLoadingMessages }
        XCTAssertEqual(workspace.matchingMessageIds, ["c1-m310"])
        workspace.readAnchorID = "c1-m200"
        api.suspendMessageIDs = ["c1"]
        workspace.query = "biology"
        workspace.startSearch()
        await settle { api.suspendedMessages["c1"] != nil }
        XCTAssertEqual(workspace.appliedFilters.query, "biology")
        XCTAssertEqual(workspace.readAnchorID, "c1-m310")
        XCTAssertTrue(workspace.matchingMessageIds.isEmpty)
        workspace.cancelMessageLoading()
        XCTAssertEqual(workspace.messages.count, 321)
        XCTAssertTrue(workspace.matchingMessageIds.isEmpty)
        api.suspendedMessages.removeValue(forKey: "c1")?.resume(returning: api.messagePage("c1"))
        for _ in 0..<10 { await Task.yield() }
        XCTAssertTrue(workspace.matchingMessageIds.isEmpty)
    }

    @MainActor
    func testCancellationKeepsStableSearchAndOldResponseCannotReplaceNewResults() async {
        let api = SyntheticEvidenceAPI()
        let workspace = EvidenceWorkspace(apiClient: api)
        workspace.startSearch()
        await settle { !workspace.isSearching }
        api.suspendSearchQueries = ["old"]
        workspace.query = "old"
        workspace.startSearch()
        workspace.startSearch()
        await settle { api.suspendedSearches["old"] != nil }
        XCTAssertEqual(api.conversationCalls.filter { $0.0.query == "old" }.count, 1)
        workspace.cancelSearch()
        XCTAssertEqual(workspace.results.count, 589)
        workspace.query = "chemistry"
        workspace.startSearch()
        await settle { !workspace.isSearching }
        api.suspendedSearches.removeValue(forKey: "old")?.resume(returning: EvidenceConversationPage(items: [evidenceItem(999)], total: 1, offset: 0, nextOffset: nil))
        for _ in 0..<10 { await Task.yield() }
        XCTAssertEqual(workspace.results.count, 70)
        XCTAssertEqual(workspace.appliedFilters.query, "chemistry")
    }

    @MainActor
    func testStaleMessagesAfterNewSelectionAndClearSelection() async {
        let api = SyntheticEvidenceAPI()
        api.suspendMessageIDs = ["c1"]
        let workspace = EvidenceWorkspace(apiClient: api)
        workspace.openConversation(conversation(1))
        await settle { api.suspendedMessages["c1"] != nil }
        workspace.openConversation(conversation(2))
        await settle { !workspace.isLoadingMessages }
        api.suspendedMessages.removeValue(forKey: "c1")?.resume(returning: api.messagePage("c1"))
        for _ in 0..<10 { await Task.yield() }
        XCTAssertEqual(workspace.selected?.id, "c2")
        XCTAssertEqual(workspace.messages.first?.id, "c2-m0")
        workspace.readAnchorID = "c2-m200"
        workspace.clearSelection()
        XCTAssertNil(workspace.selected)
        XCTAssertNil(workspace.readAnchorID)
        XCTAssertTrue(workspace.messages.isEmpty)
    }

    @MainActor
    func testPartialProgressCancellationAndRetry() async {
        let api = SyntheticEvidenceAPI()
        api.suspendMessageOffsets = [300]
        let workspace = EvidenceWorkspace(apiClient: api)
        workspace.openConversation(conversation(1))
        await settle { api.suspendedMessages["c1"] != nil }
        XCTAssertEqual(workspace.messagesLoadedCount, 300)
        XCTAssertEqual(workspace.messageTotal, 321)
        workspace.cancelMessageLoading()
        XCTAssertTrue(workspace.messages.isEmpty)
        XCTAssertEqual(workspace.messagesError, "加载已取消，点击重试读取完整上下文")
        api.suspendMessageOffsets = []
        workspace.openConversation(conversation(1))
        await settle { !workspace.isLoadingMessages }
        api.suspendedMessages.removeValue(forKey: "c1")?.resume(returning: api.messagePage("c1", offset: 300))
        for _ in 0..<10 { await Task.yield() }
        XCTAssertEqual(workspace.messages.count, 321)
    }

    @MainActor
    func testEmptyQueryDateValidationAndSelectionReconciliation() async {
        let api = SyntheticEvidenceAPI()
        let workspace = EvidenceWorkspace(apiClient: api)
        workspace.startDate = "2026-02-30"
        workspace.startSearch()
        XCTAssertNotNil(workspace.conversationsError)
        XCTAssertTrue(api.conversationCalls.isEmpty)
        workspace.startDate = "2026-10-14"
        workspace.endDate = "2026-10-13"
        workspace.startSearch()
        XCTAssertNotNil(workspace.conversationsError)
        workspace.endDate = "2026-10-14"
        workspace.startSearch()
        await settle { !workspace.isSearching }
        XCTAssertNil(workspace.conversationsError)
        XCTAssertEqual(api.conversationCalls.first?.0.startDate, "2026-10-14")
        workspace.openConversation(conversation(1))
        await settle { !workspace.isLoadingMessages }
        workspace.query = "empty"
        workspace.startSearch()
        await settle { !workspace.isSearching }
        XCTAssertEqual(workspace.totalConversations, 0)
        XCTAssertNil(workspace.selected)
        XCTAssertTrue(workspace.messages.isEmpty)
        workspace.query = " "
        workspace.startDate = ""
        workspace.endDate = ""
        workspace.startSearch()
        await settle { !workspace.isSearching }
        XCTAssertEqual(workspace.results.count, 589)
        XCTAssertFalse(workspace.appliedFilters.hasActiveFilters)
    }

    @MainActor
    func testAPIContractAndFilterQueryEncoding() async throws {
        MockURLProtocol.reset()
        MockURLProtocol.startIntercepting()
        defer { MockURLProtocol.reset() }
        MockURLProtocol.handler = { request in
            let components = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)!
            let values = Dictionary(uniqueKeysWithValues: (components.queryItems ?? []).map { ($0.name, $0.value ?? "") })
            XCTAssertEqual(request.httpMethod, "GET")
            XCTAssertEqual(values["query"], "chemistry & biology")
            XCTAssertEqual(values["startDate"], "2026-10-01")
            XCTAssertEqual(values["endDate"], "2026-10-14")
            if components.path.hasSuffix("/messages") {
                XCTAssertEqual(values["limit"], "300")
                return (makeResponse(url: request.url!), try JSONEncoder().encode(EvidenceMessagePage(items: [message("synthetic")], total: 321, offset: 300, nextOffset: nil, matchingMessageIds: ["synthetic"], unknownDirectionCount: 1, replyAssessment: "unknown_direction")))
            }
            XCTAssertEqual(values["limit"], "250")
            return (makeResponse(url: request.url!), try JSONEncoder().encode(EvidenceConversationPage(items: [evidenceItem(1)], total: 589, offset: 250, nextOffset: 500)))
        }
        let client = APIClient(baseURL: testBaseURL)
        let filters = EvidenceFilters(query: "chemistry & biology", startDate: "2026-10-01", endDate: "2026-10-14")
        let conversations = try await client.fetchEvidenceConversations(filters: filters, offset: 250)
        XCTAssertEqual(conversations.nextOffset, 500)
        let messages = try await client.fetchEvidenceMessages(conversationID: "c1", filters: filters, offset: 300)
        XCTAssertEqual(messages.matchingMessageIds, ["synthetic"])
    }
}
