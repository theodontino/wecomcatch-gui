import SwiftUI

/// 会话映射器只排序和筛选本地证据；选择始终由教师明确完成。
enum ConversationMappingPolicy {
    static func studentChoice(for item: DraftPackagePreviewItem) -> SearchableChoice {
        SearchableChoice(
            id: item.itemId,
            title: item.displayName,
            searchText: "\(item.displayName) \(item.businessId)",
            subtitle: item.businessId
        )
    }

    static func conversationChoice(for conversation: Conversation) -> SearchableChoice {
        let rawTitle = (conversation.title ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let rawSubtitle = (conversation.subtitle ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let title = rawTitle.isEmpty ? "未命名会话" : rawTitle
        let subtitle = rawSubtitle.isEmpty ? nil : rawSubtitle
        return SearchableChoice(
            id: conversation.id,
            title: title,
            searchText: "\(title) \(subtitle ?? "")",
            subtitle: subtitle
        )
    }

    static func defaultConversationID(for item: DraftPackagePreviewItem) -> String? {
        if ["mapping_missing", "mapping_ambiguous"].contains(item.status) { return nil }
        return item.conversationId
    }

    static func needsMapper(_ item: DraftPackagePreviewItem) -> Bool {
        if ["mapping_missing", "mapping_ambiguous"].contains(item.status) { return true }
        guard item.mappingSaved == true else { return false }
        if item.status == "ready" { return true }
        if item.status == "needs_current_selection" { return true }
        return item.status == "failed" && item.retryable == true
    }

    static func filterStudents(
        _ items: [DraftPackagePreviewItem],
        query: String
    ) -> [DraftPackagePreviewItem] {
        let visibleIDs = Set(
            SearchableChoiceFiltering.filter(items.map(studentChoice), query: query).map(\.id)
        )
        return items.filter { visibleIDs.contains($0.itemId) }
    }

    static func filterConversations(
        _ conversations: [Conversation],
        query: String,
        student: DraftPackagePreviewItem
    ) -> [Conversation] {
        let choices = conversations.map(conversationChoice)
        let visibleIDs = Set(SearchableChoiceFiltering.filter(choices, query: query).map(\.id))
        let visible = conversations.filter { visibleIDs.contains($0.id) }
        return visible.enumerated().sorted { lhs, rhs in
            let leftScore = relevance(of: lhs.element, to: student)
            let rightScore = relevance(of: rhs.element, to: student)
            return leftScore == rightScore ? lhs.offset < rhs.offset : leftScore > rightScore
        }.map(\.element)
    }

    static func matchLabel(
        for conversation: Conversation,
        student: DraftPackagePreviewItem
    ) -> String? {
        if student.conversationCandidates.contains(where: { $0.conversationId == conversation.id }) {
            return "已有映射"
        }
        let haystack = normalized("\(conversation.title ?? "") \(conversation.subtitle ?? "")")
        let businessID = normalized(student.businessId)
        if !businessID.isEmpty, haystack.contains(businessID) { return "编号匹配" }
        let name = normalized(student.displayName)
        if !name.isEmpty, haystack.contains(name) { return "姓名匹配" }
        return nil
    }

    private static func relevance(
        of conversation: Conversation,
        to student: DraftPackagePreviewItem
    ) -> Int {
        switch matchLabel(for: conversation, student: student) {
        case "已有映射": 3
        case "编号匹配": 2
        case "姓名匹配": 1
        default: 0
        }
    }

    private static func normalized(_ value: String?) -> String {
        (value ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }
}

struct ConversationMappingActionResult {
    let filled: Bool
    let message: String
}

/// 面向当前导入草稿包的专用映射工作区。候选来自完整本地归档，绝不自动选中。
struct ConversationMapperView: View {
    @Environment(AppModel.self) private var appModel
    @Environment(\.dismiss) private var dismiss

    let items: [DraftPackagePreviewItem]
    var initialItemID: String? = nil
    let operationsEnabled: Bool
    let busyItemID: String?
    let onSaveAndRetry: (String, String) async -> ConversationMappingActionResult
    let onRetry: (String, Bool) async -> ConversationMappingActionResult

    @State private var allConversations: [Conversation] = []
    @State private var selectedItemID: String?
    @State private var selectedConversationID: String?
    @State private var studentQuery = ""
    @State private var conversationQuery = ""
    @State private var loadingConversations = true
    @State private var loadError: String?
    @State private var actionBusy = false
    @State private var actionMessage: String?

    private var visibleItems: [DraftPackagePreviewItem] {
        ConversationMappingPolicy.filterStudents(items, query: studentQuery)
    }

    private var selectedItem: DraftPackagePreviewItem? {
        guard let selectedItemID else { return nil }
        return items.first { $0.itemId == selectedItemID }
    }

    private var visibleConversations: [Conversation] {
        guard let selectedItem else { return [] }
        return ConversationMappingPolicy.filterConversations(
            allConversations,
            query: conversationQuery,
            student: selectedItem
        )
    }

    private var selectedConversation: Conversation? {
        guard let selectedConversationID else { return nil }
        return allConversations.first { $0.id == selectedConversationID }
    }

    private var isBusy: Bool {
        actionBusy || busyItemID != nil
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .top, spacing: 16) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("会话映射器")
                        .font(.title2.bold())
                    Text(mapperDescription)
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Text("待处理 \(items.count)")
                    .font(.callout.monospacedDigit())
                    .foregroundStyle(.secondary)
                Button("关闭") { dismiss() }
                    .disabled(isBusy)
            }
            .padding(20)

            Divider()

            HSplitView {
                studentPane
                    .frame(minWidth: 240, idealWidth: 270, maxWidth: 320)
                conversationPane
                    .frame(minWidth: 560)
            }

            Divider()
            actionBar
        }
        .frame(minWidth: 920, minHeight: 620)
        .task {
            selectedItemID = initialItemID
            chooseFirstItemIfNeeded()
            await loadAllConversations()
        }
        .onChange(of: items.map(\.itemId)) { _, _ in
            chooseFirstItemIfNeeded()
        }
        .onChange(of: studentQuery) { _, _ in
            chooseFirstItemIfNeeded()
        }
        .onChange(of: selectedItemID) { _, _ in
            selectedConversationID = selectedItem.flatMap(
                ConversationMappingPolicy.defaultConversationID
            )
            conversationQuery = ""
            actionMessage = nil
        }
        .onChange(of: conversationQuery) { _, _ in
            guard let selectedConversationID else { return }
            if !visibleConversations.contains(where: { $0.id == selectedConversationID }) {
                self.selectedConversationID = nil
            }
        }
    }

    private var mapperDescription: String {
        operationsEnabled
            ? "人工选择本机归档会话；确认后重试填入草稿，不会发送消息。"
            : "人工选择并保存本机会话映射；草稿填入尚未授权，不会尝试操作企微。"
    }

    private var studentPane: some View {
        VStack(spacing: 0) {
            HStack(spacing: 7) {
                Image(systemName: "magnifyingglass")
                    .foregroundStyle(.secondary)
                TextField("搜索学生姓名或编号", text: $studentQuery)
                    .textFieldStyle(.plain)
                if !studentQuery.isEmpty {
                    Button {
                        studentQuery = ""
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .foregroundStyle(.secondary)
                    }
                    .buttonStyle(.borderless)
                }
            }
            .padding(9)
            .glassBackground(cornerRadius: 8)
            .padding(12)

            if visibleItems.isEmpty {
                EmptyState(
                    title: items.isEmpty ? "映射已处理完" : "没有匹配学生",
                    body: items.isEmpty ? "可以关闭映射器，继续处理草稿。" : "换一个姓名或编号试试。"
                )
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                List(visibleItems, selection: $selectedItemID) { item in
                    VStack(alignment: .leading, spacing: 3) {
                        Text(item.displayName)
                            .font(.body.weight(.medium))
                            .lineLimit(1)
                        Text(item.businessId)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                        Text(item.mappingSaved == true ? "映射已保存 · 待重试" : mappingStatus(item))
                            .font(.caption2)
                            .foregroundStyle(item.mappingSaved == true ? Color.orange : Color.secondary)
                    }
                    .padding(.vertical, 4)
                    .tag(item.itemId)
                }
                .listStyle(.sidebar)
            }
        }
    }

    private var conversationPane: some View {
        VStack(spacing: 0) {
            if let selectedItem {
                VStack(alignment: .leading, spacing: 10) {
                    HStack(alignment: .firstTextBaseline) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("为 \(selectedItem.displayName) 选择企微会话")
                                .font(.headline)
                            Text(selectedItem.businessId)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        Text("共 \(allConversations.count) 条本地归档")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(.secondary)
                    }

                    HStack(spacing: 7) {
                        Image(systemName: "magnifyingglass")
                            .foregroundStyle(.secondary)
                        TextField("搜索会话标题或副标题", text: $conversationQuery)
                            .textFieldStyle(.plain)
                        if !conversationQuery.isEmpty {
                            Button {
                                conversationQuery = ""
                            } label: {
                                Image(systemName: "xmark.circle.fill")
                                    .foregroundStyle(.secondary)
                            }
                            .buttonStyle(.borderless)
                        }
                    }
                    .padding(9)
                    .glassBackground(cornerRadius: 8)

                    Text("姓名或编号命中的候选会排在前面，但不会自动选择。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                .padding(16)

                Divider()
                conversationList(for: selectedItem)
            } else {
                EmptyState(title: "选择一名学生", body: "右侧会显示全部本地归档会话。")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
    }

    @ViewBuilder
    private func conversationList(for item: DraftPackagePreviewItem) -> some View {
        if loadingConversations && allConversations.isEmpty {
            HStack(spacing: 8) {
                ProgressView().controlSize(.small)
                Text("正在读取全部本地归档会话…")
                    .foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if let loadError, allConversations.isEmpty {
            CoreLoadFailureCard(title: "归档会话读取失败", message: loadError) {
                Task { await loadAllConversations() }
            }
            .padding(20)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if visibleConversations.isEmpty {
            EmptyState(title: "没有匹配会话", body: "换一个标题或副标题关键词试试。")
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            List(selection: $selectedConversationID) {
                ForEach(visibleConversations, id: \.id) { conversation in
                    HStack(alignment: .top, spacing: 12) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(conversation.title ?? "未命名会话")
                                .font(.body.weight(.medium))
                                .lineLimit(1)
                            if let subtitle = conversation.subtitle, !subtitle.isEmpty {
                                Text(subtitle)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .lineLimit(1)
                            }
                            Text(conversationMetadata(conversation))
                                .font(.caption2)
                                .foregroundStyle(.tertiary)
                        }
                        Spacer()
                        if let label = ConversationMappingPolicy.matchLabel(
                            for: conversation,
                            student: item
                        ) {
                            Text(label)
                                .font(.caption2.weight(.medium))
                                .foregroundStyle(Color.accentColor)
                                .padding(.horizontal, 7)
                                .padding(.vertical, 3)
                                .background(Color.accentColor.opacity(0.1), in: Capsule())
                        }
                    }
                    .padding(.vertical, 5)
                    .tag(conversation.id)
                }
            }
            .listStyle(.plain)
        }
    }

    private var actionBar: some View {
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                if let selectedConversation {
                    Text("已选择：\(selectedConversation.title ?? "未命名会话")")
                        .font(.callout.weight(.medium))
                        .lineLimit(1)
                    Text(actionMessage ?? actionExplanation)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                } else {
                    Text(actionMessage ?? "请先人工选择一个会话。")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
            }
            Spacer()

            if let item = selectedItem,
               item.mappingSaved == true,
               selectedConversationID == item.conversationId {
                Button("自动重新定位并填入") {
                    Task { await retry(item: item, useCurrentSelection: false) }
                }
                .buttonStyle(.bordered)
                .disabled(!operationsEnabled || isBusy)

                Button("用企微当前会话重试") {
                    Task { await retry(item: item, useCurrentSelection: true) }
                }
                .buttonStyle(.borderedProminent)
                .disabled(!operationsEnabled || isBusy)
            } else {
                Button(primaryActionTitle) {
                    Task { await saveAndRetry() }
                }
                .buttonStyle(.borderedProminent)
                .disabled(isBusy || selectedItem == nil || selectedConversationID == nil)
            }
        }
        .padding(16)
    }

    private var actionExplanation: String {
        operationsEnabled
            ? "保存映射后才会尝试填入，绝不发送。"
            : "只保存本地映射；不会尝试操作企微。"
    }

    private var primaryActionTitle: String {
        if isBusy { return "正在确认…" }
        return operationsEnabled ? "确认映射并重试填入（不发送）" : "确认映射"
    }

    private func loadAllConversations() async {
        await MainActor.run {
            loadingConversations = true
            loadError = nil
        }
        do {
            let loaded = try await appModel.apiClient.fetchAllConversations()
            await MainActor.run {
                allConversations = loaded
                loadingConversations = false
            }
        } catch {
            await MainActor.run {
                loadError = error.localizedDescription
                loadingConversations = false
            }
        }
    }

    private func chooseFirstItemIfNeeded() {
        guard selectedItemID == nil
            || !visibleItems.contains(where: { $0.itemId == selectedItemID })
        else {
            return
        }
        selectedItemID = visibleItems.first?.itemId
        selectedConversationID = visibleItems.first.flatMap(
            ConversationMappingPolicy.defaultConversationID
        )
    }

    private func saveAndRetry() async {
        guard let itemID = selectedItemID, let conversationID = selectedConversationID else { return }
        await MainActor.run {
            actionBusy = true
            actionMessage = nil
        }
        let result = await onSaveAndRetry(itemID, conversationID)
        await MainActor.run {
            actionBusy = false
            actionMessage = result.message
            if result.filled {
                selectNext(after: itemID)
            } else if items.contains(where: { $0.itemId == itemID }) {
                selectedItemID = itemID
                selectedConversationID = items.first(where: { $0.itemId == itemID })?.conversationId
            }
        }
    }

    private func retry(item: DraftPackagePreviewItem, useCurrentSelection: Bool) async {
        await MainActor.run {
            actionBusy = true
            actionMessage = nil
        }
        let result = await onRetry(item.itemId, useCurrentSelection)
        await MainActor.run {
            actionBusy = false
            actionMessage = result.message
            if result.filled { selectNext(after: item.itemId) }
        }
    }

    private func selectNext(after itemID: String) {
        let remaining = items.filter { $0.itemId != itemID }
        selectedItemID = remaining.first?.itemId
        selectedConversationID = remaining.first.flatMap(ConversationMappingPolicy.defaultConversationID)
    }

    private func mappingStatus(_ item: DraftPackagePreviewItem) -> String {
        switch item.status {
        case "mapping_ambiguous": "存在多个旧映射"
        case "mapping_missing": "待映射"
        default: "待处理"
        }
    }

    private func conversationMetadata(_ conversation: Conversation) -> String {
        var parts = ["会话 ID \(String(conversation.id.suffix(8)))"]
        if let messageCount = conversation.messageCount {
            parts.append("\(messageCount) 条消息")
        }
        if let lastSeenAt = conversation.lastSeenAt, !lastSeenAt.isEmpty {
            parts.append("最后出现 \(String(lastSeenAt.prefix(10)))")
        }
        return parts.joined(separator: " · ")
    }
}
