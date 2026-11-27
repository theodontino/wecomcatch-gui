import Foundation
import Observation

struct EvidenceArchiveStatus: Codable {
    struct Freshness: Codable {
        let lastSeenAt: String?
        let lastArchivedAt: String?
        let lastMessageCreatedAt: String?
        let latestMessageSentAt: String?
    }
    let conversationCount: Int
    let messageCount: Int
    let unknownDirectionCount: Int
    let freshness: Freshness
}

struct EvidenceReviewPacket: Codable {
    let conversationId: String
    let title: String?
    let matchCount: Int
    let contextCount: Int
    let truncated: Bool
    let manualReview: Bool
    let markdown: String
}

struct EvidenceConversation: Codable, Identifiable {
    let conversation: Conversation
    let matchCount: Int
    let firstMessageId: String?
    let unknownDirectionCount: Int
    let replyAssessment: String
    var id: String { conversation.id }
}

struct EvidenceConversationPage: Codable {
    let items: [EvidenceConversation]
    let total: Int
    let offset: Int
    let nextOffset: Int?
}

struct EvidenceMessagePage: Codable {
    let items: [Message]
    let total: Int
    let offset: Int
    let nextOffset: Int?
    let matchingMessageIds: [String]
    let unknownDirectionCount: Int
    let replyAssessment: String
}

struct EvidenceFilters: Equatable {
    var query = ""
    var startDate = ""
    var endDate = ""
    var hasActiveFilters: Bool { !query.isEmpty || !startDate.isEmpty || !endDate.isEmpty }
}

@MainActor
protocol EvidenceAPIClient {
    func fetchEvidenceConversations(filters: EvidenceFilters, limit: Int, offset: Int) async throws -> EvidenceConversationPage
    func fetchEvidenceMessages(conversationID: String, filters: EvidenceFilters, limit: Int, offset: Int) async throws -> EvidenceMessagePage
}

/// Evidence stays in memory for the lifetime of the app, including across navigation.
@Observable
@MainActor
final class EvidenceWorkspace {
    var query = ""
    var startDate = ""
    var endDate = ""
    private(set) var results: [EvidenceConversation] = []
    private(set) var totalConversations = 0
    private(set) var selected: Conversation?
    private(set) var messages: [Message] = []
    private(set) var matchingMessageIds: Set<String> = []
    var readAnchorID: String?
    private(set) var isSearching = false
    private(set) var isLoadingMessages = false
    private(set) var conversationsError: String?
    private(set) var messagesError: String?
    private(set) var messageTotal = 0
    private(set) var unknownDirectionCount = 0
    private(set) var replyAssessment = ""
    private(set) var appliedFilters = EvidenceFilters()
    private(set) var hasLoaded = false
    var messagesLoadedCount: Int { messages.count }

    @ObservationIgnored private let apiClient: any EvidenceAPIClient
    @ObservationIgnored private var searchTask: Task<Void, Never>?
    @ObservationIgnored private var messageTask: Task<Void, Never>?
    @ObservationIgnored private var searchGeneration = 0
    @ObservationIgnored private var messageGeneration = 0
    @ObservationIgnored private var pendingFilters: EvidenceFilters?
    @ObservationIgnored private var loadedMessageFilters: EvidenceFilters?
    @ObservationIgnored private var messageRestore: (() -> Void)?

    init(apiClient: any EvidenceAPIClient) { self.apiClient = apiClient }

    func ensureLoaded() { if !hasLoaded && !isSearching { startSearch() } }
    func refresh() { startSearch() }

    func startSearch() {
        let filters = EvidenceFilters(
            query: query.trimmingCharacters(in: .whitespacesAndNewlines),
            startDate: startDate.trimmingCharacters(in: .whitespacesAndNewlines),
            endDate: endDate.trimmingCharacters(in: .whitespacesAndNewlines)
        )
        if isSearching && pendingFilters == filters { return }
        cancelSearch()
        guard Self.validDate(filters.startDate), Self.validDate(filters.endDate) else {
            conversationsError = "日期请使用 YYYY-MM-DD 格式"
            return
        }
        guard filters.startDate.isEmpty || filters.endDate.isEmpty || filters.startDate <= filters.endDate else {
            conversationsError = "开始日期不能晚于结束日期"
            return
        }
        conversationsError = nil
        isSearching = true
        pendingFilters = filters
        let generation = searchGeneration
        searchTask = Task { [weak self] in
            guard let self else { return }
            do {
                var collected: [EvidenceConversation] = []
                var offset = 0
                var total = 0
                repeat {
                    let page = try await apiClient.fetchEvidenceConversations(filters: filters, limit: 250, offset: offset)
                    try Task.checkCancellation()
                    guard generation == searchGeneration else { return }
                    collected.append(contentsOf: page.items)
                    total = page.total
                    guard let next = page.nextOffset else { break }
                    offset = next
                } while true
                results = collected
                totalConversations = total
                let filtersChanged = appliedFilters != filters
                appliedFilters = filters
                hasLoaded = true
                isSearching = false
                pendingFilters = nil
                searchTask = nil
                if let selected {
                    if let updated = collected.first(where: { $0.id == selected.id }) {
                        self.selected = updated.conversation
                        cancelMessageLoading()
                        if filtersChanged {
                            readAnchorID = updated.firstMessageId
                            matchingMessageIds = []
                        }
                        loadConversation(updated.conversation, preferredMessageID: filtersChanged ? updated.firstMessageId : nil, forceReload: true)
                    } else {
                        clearSelection()
                    }
                }
            } catch {
                guard generation == searchGeneration else { return }
                isSearching = false
                pendingFilters = nil
                searchTask = nil
                if !Task.isCancelled && !(error is CancellationError) {
                    conversationsError = error.localizedDescription
                }
            }
        }
    }

    func cancelSearch() {
        searchGeneration += 1
        searchTask?.cancel()
        searchTask = nil
        pendingFilters = nil
        isSearching = false
    }

    func openConversation(_ conversation: Conversation, preferredMessageID: String? = nil) {
        loadConversation(conversation, preferredMessageID: preferredMessageID, forceReload: false)
    }

    private func loadConversation(_ conversation: Conversation, preferredMessageID: String?, forceReload: Bool) {
        let sameSelection = selected?.id == conversation.id
        if !forceReload && sameSelection && (isLoadingMessages || loadedMessageFilters == appliedFilters) {
            if let preferredMessageID { readAnchorID = preferredMessageID }
            return
        }
        cancelMessageLoading()
        if !sameSelection {
            messages = []
            matchingMessageIds = []
            messageTotal = 0
            unknownDirectionCount = 0
            replyAssessment = ""
            readAnchorID = nil
            loadedMessageFilters = nil
        }
        selected = conversation
        let previousMessages = messages
        let previousMatches = loadedMessageFilters == appliedFilters ? matchingMessageIds : []
        matchingMessageIds = previousMatches
        let previousTotal = messageTotal
        let previousUnknown = unknownDirectionCount
        let previousAssessment = replyAssessment
        let previousAnchor = readAnchorID
        messageRestore = { [weak self] in
            self?.messages = previousMessages
            self?.matchingMessageIds = previousMatches
            self?.messageTotal = previousTotal
            self?.unknownDirectionCount = previousUnknown
            self?.replyAssessment = previousAssessment
            self?.readAnchorID = previousAnchor
        }
        messagesError = nil
        isLoadingMessages = true
        let generation = messageGeneration
        let filters = appliedFilters
        messageTask = Task { [weak self] in
            guard let self else { return }
            do {
                var collected: [Message] = []
                var matches: Set<String> = []
                var offset = 0
                repeat {
                    let page = try await apiClient.fetchEvidenceMessages(conversationID: conversation.id, filters: filters, limit: 300, offset: offset)
                    try Task.checkCancellation()
                    guard generation == messageGeneration else { return }
                    collected.append(contentsOf: page.items)
                    matches.formUnion(page.matchingMessageIds)
                    messages = collected
                    matchingMessageIds = matches
                    messageTotal = page.total
                    unknownDirectionCount = page.unknownDirectionCount
                    replyAssessment = page.replyAssessment
                    if readAnchorID == nil {
                        readAnchorID = preferredMessageID ?? (filters.hasActiveFilters ? collected.first(where: { matches.contains($0.id) })?.id : nil)
                    }
                    guard let next = page.nextOffset else { break }
                    offset = next
                } while true
                if let anchor = readAnchorID, !collected.contains(where: { $0.id == anchor }) {
                    readAnchorID = filters.hasActiveFilters ? collected.first(where: { matches.contains($0.id) })?.id : nil
                }
                loadedMessageFilters = filters
                isLoadingMessages = false
                messageTask = nil
                messageRestore = nil
            } catch {
                guard generation == messageGeneration else { return }
                messageRestore?()
                messageRestore = nil
                isLoadingMessages = false
                messageTask = nil
                if !Task.isCancelled && !(error is CancellationError) { messagesError = error.localizedDescription }
            }
        }
    }

    func cancelMessageLoading() {
        let wasLoading = isLoadingMessages
        messageGeneration += 1
        messageTask?.cancel()
        messageTask = nil
        messageRestore?()
        messageRestore = nil
        isLoadingMessages = false
        if wasLoading { messagesError = "加载已取消，点击重试读取完整上下文" }
    }

    func clearSelection() {
        cancelMessageLoading()
        selected = nil
        messages = []
        matchingMessageIds = []
        readAnchorID = nil
        messageTotal = 0
        unknownDirectionCount = 0
        replyAssessment = ""
        loadedMessageFilters = nil
        messagesError = nil
    }

    private static func validDate(_ value: String) -> Bool {
        if value.isEmpty { return true }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = "yyyy-MM-dd"
        formatter.isLenient = false
        guard let date = formatter.date(from: value) else { return false }
        return formatter.string(from: date) == value
    }
}
