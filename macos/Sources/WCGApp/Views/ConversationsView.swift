// ConversationsView.swift - 已归档会话浏览页
// 左右分栏：左侧搜索 + 会话列表，右侧消息流证据

import AppKit
import SwiftUI
import UniformTypeIdentifiers

enum EvidenceTab: String, CaseIterable, Identifiable {
    case chats = "chats"
    case files = "files"
    case library, reminders

    var id: String { rawValue }
    var title: String {
        switch self {
        case .chats: "聊天记录"
        case .files: "本地文件"
        case .library: "资料库"
        case .reminders: "提醒事项"
        }
    }
}

struct ConversationsView: View {
    @Environment(AppModel.self) private var appModel

    @State private var activeTab: EvidenceTab = .chats
    @State private var operations = DraftOperationSettings(
        draftInsertionEnabled: false,
        draftAuthorizationVersion: nil,
        draftAuthorizedAt: nil,
        messageSendingEnabled: false,
        restoreUnreadEnabled: false,
        restoreUnreadAuthorizationVersion: nil,
        restoreUnreadAuthorizedAt: nil
    )
    @State private var draft: String = ""
    @State private var draftBusy: Bool = false
    @State private var requiresCurrentSelection: Bool = false
    @State private var draftRetryCode: String?
    @State private var eventRefreshTask: Task<Void, Never>?
    @State private var pendingNavigationTask: Task<Void, Never>?
    @State private var directionPreview: DirectionRepairPreview?
    @State private var directionTask: TaskInfo?
    @State private var directionStarting = false
    @State private var operationsError: String?
    @State private var directionPreviewError: String?
    @State private var archiveStatus: EvidenceArchiveStatus?
    @State private var archiveStatusError: String?
    @State private var preparingPacket = false
    @State private var packetResult: String?
    @State private var packetError: String?

    private var workspace: EvidenceWorkspace { appModel.evidenceWorkspace }
    private var selected: Conversation? { workspace.selected }
    private var conversationsLoading: Bool { workspace.isSearching }
    private var conversationsError: String? { workspace.conversationsError }
    private var messagesError: String? { workspace.messagesError }

    var body: some View {
        @Bindable var evidence = workspace
        VStack(alignment: .leading, spacing: 0) {
            // 页面标题区
            VStack(alignment: .leading, spacing: 16) {
                PageHeader(
                    eyebrow: "证据库",
                    title: "聊天与本地文件",
                    description: "查找聊天与文件，在资料库检索图片文字、核对来源或保留副本。",
                    action: AnyView(
                        Picker("视图切换", selection: $activeTab) {
                            ForEach(EvidenceTab.allCases) { tab in
                                Text(tab.title).tag(tab)
                            }
                        }
                        .pickerStyle(.segmented)
                        .labelsHidden()
                        .frame(width: 348)
                    )
                )
            }
            .padding(24)

            if activeTab == .reminders {
                WorkRemindersView(source: nil)
            } else if activeTab == .library {
                LibraryView { conversationID, messageID in
                    appModel.pendingConversationID = conversationID
                    appModel.pendingMessageID = messageID
                    activeTab = .chats
                    openPendingConversation()
                }
            } else if activeTab == .files {
                LocalFilesView { conversationID, messageID in
                    appModel.pendingConversationID = conversationID
                    appModel.pendingMessageID = messageID
                    activeTab = .chats
                    openPendingConversation()
                }
            } else {
            if let conversationsError {
                CoreLoadFailureCard(title: "会话证据读取失败", message: conversationsError) {
                    Task { await loadConversations() }
                }
                .padding(.horizontal, 24)
                .padding(.bottom, 16)
            } else if conversationsLoading && workspace.results.isEmpty {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("正在读取会话证据…").foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity)
                .padding(.bottom, 16)
            }

            if let operationsError {
                CoreLoadFailureCard(title: "受控操作状态读取失败", message: operationsError) {
                    Task { await loadOperations() }
                }
                .padding(.horizontal, 24)
                .padding(.bottom, 16)
            }

            DisclosureGroup("草稿中转与消息方向修复") {
                DraftPackageSection(
                    operations: operations,
                    workspace: appModel.draftWorkspace
                )
                directionRepairCard
            }
                .padding(.horizontal, 24)
                .padding(.bottom, 12)

            evidenceSearchBar
                .padding(.horizontal, 24)
                .padding(.bottom, 12)

            // 主从分栏
            HSplitView {
                // 左侧：搜索 + 会话列表
                VStack(spacing: 0) {
                    HStack {
                        Text("匹配会话 · \(workspace.totalConversations)")
                            .font(.caption.bold())
                        Spacer()
                        if workspace.isSearching { ProgressView().controlSize(.small) }
                    }.padding(12)

                    List(selection: Binding(
                        get: { selected },
                        set: { newValue in
                            guard selected?.id != newValue?.id else { return }
                            if let conversation = newValue {
                                let hit = workspace.results.first { $0.id == conversation.id }
                                workspace.openConversation(conversation, preferredMessageID: hit?.firstMessageId)
                            } else {
                                if let selected, !workspace.results.contains(where: { $0.id == selected.id }) {
                                    return
                                }
                                workspace.clearSelection()
                                clearSelectionState()
                            }
                        }
                    )) {
                        ForEach(workspace.results) { result in
                            ConversationRow(
                                conversation: result.conversation,
                                isSelected: selected?.id == result.id,
                                matchCount: workspace.appliedFilters.hasActiveFilters ? result.matchCount : nil
                            )
                                .tag(result.conversation)
                        }
                    }
                    .listStyle(.plain)
                    if workspace.hasLoaded && workspace.results.isEmpty && !workspace.isSearching {
                        EmptyState(title: "无匹配会话", body: "试试其他正文关键词，或清除日期范围。")
                            .padding(12)
                    }
                }
                .frame(minWidth: 280)

                // 右侧：消息流
                VStack(alignment: .leading, spacing: 0) {
                    if let selected {
                        if !workspace.results.contains(where: { $0.id == selected.id }) {
                            Text("当前打开的是引用会话；原有筛选结果保持不变。")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .padding(.horizontal, 16)
                                .padding(.top, 8)
                        }
                        if let messagesError {
                            CoreLoadFailureCard(title: "上下文未完成加载", message: messagesError) {
                                Task { await openConversation(selected) }
                            }
                            .padding(16)
                        }
                        MessagePane(
                            conversation: selected,
                            messages: workspace.messages,
                            loading: workspace.isLoadingMessages,
                            workspace: evidence,
                            draft: $draft,
                            draftEnabled: operations.draftInsertionEnabled == true,
                            draftBusy: draftBusy,
                            requiresCurrentSelection: requiresCurrentSelection,
                            retryCode: draftRetryCode,
                            onFill: { useCurrentSelection in
                                Task { await fillDraft(useCurrentSelection: useCurrentSelection) }
                            },
                            onAutomaticRetry: {
                                Task { await fillDraft(useCurrentSelection: false) }
                            }
                        )
                    } else if !conversationsLoading {
                        EmptyState(
                            title: "选择一个会话",
                            body: "右侧会显示消息证据、时间和稳定消息 ID。"
                        )
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                    }
                }
                .frame(minWidth: 420)
            }
            }
        }
        .task {
            workspace.ensureLoaded()
            openPendingConversation()
            async let settingsTask: Void = loadOperations()
            async let directionTaskLoad: Void = loadDirectionPreview()
            async let statusTask: Void = loadArchiveStatus()
            _ = await (settingsTask, directionTaskLoad, statusTask)
        }
        .onChange(of: workspace.results.map(\.id)) { _, _ in
            openPendingConversation()
        }
        .onChange(of: selected?.id) { _, _ in
            clearSelectionState()
        }
        .onChange(of: appModel.backgroundTasks) { oldTasks, newTasks in
            if let latest = newTasks.first(where: { $0.command == "direction-repair" }) {
                directionTask = latest
                if latest.status != "running" { eventRefreshTask = Task { await loadDirectionPreview() } }
            }
            guard ConversationRefreshPolicy.shouldRefreshAfterSync(
                oldTasks: oldTasks,
                newTasks: newTasks
            ) else { return }
            // 由任务进度事件驱动：每完成一个会话或进入新状态时拉取一次列表。
            // 没有独立计时器，也不会按固定间隔轮询会话接口。
            eventRefreshTask?.cancel()
            eventRefreshTask = Task { await loadConversations() }
        }
        .onDisappear {
            eventRefreshTask?.cancel()
            pendingNavigationTask?.cancel()
        }
    }

    private var evidenceSearchBar: some View {
        @Bindable var evidence = workspace
        return VStack(alignment: .leading, spacing: 8) {
            if let archiveStatus {
                Text("本机归档 · \(archiveStatus.conversationCount) 个会话 · \(archiveStatus.messageCount) 条消息 · 最新正文 \(archiveStatus.freshness.latestMessageSentAt.map { String($0.prefix(16)).replacingOccurrences(of: "T", with: " ") } ?? "时间未知")")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else if let archiveStatusError {
                Text(archiveStatusError).font(.caption).foregroundStyle(.orange)
            }
            HStack(spacing: 8) {
                TextField("搜索会话或消息正文", text: $evidence.query)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { evidence.startSearch() }
                TextField("起始日期 YYYY-MM-DD", text: $evidence.startDate)
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 180)
                    .onSubmit { evidence.startSearch() }
                TextField("结束日期 YYYY-MM-DD", text: $evidence.endDate)
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 180)
                    .onSubmit { evidence.startSearch() }
                Button("搜索") { evidence.startSearch() }
                    .buttonStyle(.borderedProminent)
                    .disabled(evidence.isSearching)
                if evidence.isSearching {
                    Button("取消搜索") { evidence.cancelSearch() }
                        .buttonStyle(.bordered)
                } else {
                    Button("清除筛选") {
                        evidence.query = ""
                        evidence.startDate = ""
                        evidence.endDate = ""
                        evidence.startSearch()
                    }
                    .buttonStyle(.bordered)
                }
            }
            Text(evidence.isSearching
                 ? "正在搜索全部归档，完成后更新结果；可以取消并保留此前结果。"
                 : "日期包含起止当天，按消息记录的日期筛选；打开结果后仍显示完整上下文，命中消息会标出。")
                .font(.caption)
                .foregroundStyle(.secondary)
            if evidence.appliedFilters.hasActiveFilters {
                HStack {
                    Text("当前结果：\(evidence.appliedFilters.query.isEmpty ? "全部正文" : evidence.appliedFilters.query) · \(evidence.appliedFilters.startDate.isEmpty ? "不限起始" : evidence.appliedFilters.startDate) 至 \(evidence.appliedFilters.endDate.isEmpty ? "不限结束" : evidence.appliedFilters.endDate)")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Spacer()
                    Button(preparingPacket ? "正在整理证据…" : "导出复核材料…") {
                        Task { await exportReviewPacket() }
                    }
                    .buttonStyle(.bordered)
                    .disabled(selected == nil || evidence.isSearching || evidence.isLoadingMessages || preparingPacket)
                    .help("导出当前会话的命中消息及相邻上下文，保留来源引用；不生成待办结论。")
                }
            } else {
                Text("输入关键词或日期后，可导出所选会话的命中证据和相邻上下文。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if let packetError {
                Text(packetError).font(.caption).foregroundStyle(.orange)
            } else if let packetResult {
                Text(packetResult).font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func loadArchiveStatus() async {
        do {
            archiveStatus = try await appModel.apiClient.fetchEvidenceStatus()
            archiveStatusError = nil
        } catch {
            archiveStatusError = "归档时间读取失败，可重新进入页面重试。"
        }
    }

    @MainActor
    private func exportReviewPacket() async {
        guard let selected, workspace.appliedFilters.hasActiveFilters else { return }
        preparingPacket = true
        packetResult = nil
        packetError = nil
        defer { preparingPacket = false }
        do {
            let packet = try await appModel.apiClient.fetchEvidencePacket(conversationID: selected.id, filters: workspace.appliedFilters)
            let panel = NSSavePanel()
            panel.title = "保存本机复核材料"
            panel.nameFieldStringValue = "evidence-review.md"
            panel.allowedContentTypes = [.plainText]
            panel.canCreateDirectories = true
            let response: NSApplication.ModalResponse = await withCheckedContinuation { continuation in
                panel.begin { continuation.resume(returning: $0) }
            }
            guard response == .OK, let url = panel.url else { return }
            try packet.markdown.write(to: url, atomically: true, encoding: .utf8)
            packetResult = "已保存 \(packet.contextCount) 条复核证据\(packet.truncated ? "（达到导出上限，请缩小筛选）" : "")；待回复与行动项仍需人工确认。"
        } catch {
            packetError = "复核材料保存失败：\(error.localizedDescription)"
        }
    }

    private var directionRepairCard: some View {
        WCGCard {
            HStack(spacing: 12) {
                Image(systemName: "arrow.left.and.right")
                    .foregroundStyle(.secondary)
                VStack(alignment: .leading, spacing: 3) {
                    Text("消息方向覆盖").font(.headline)
                    if let directionPreview {
                        Text(directionPreview.unknownTextMessages == 0
                             ? "我方/对方方向已覆盖"
                             : "仍有 \(directionPreview.unknownTextMessages) 条文本方向未知 · \(directionPreview.conversationCount) 个会话")
                            .font(.caption)
                            .foregroundStyle(
                                directionPreview.unknownTextMessages == 0 ? Color.secondary : Color.orange
                            )
                    } else if let directionPreviewError {
                        HStack(spacing: 8) {
                            Text(directionPreviewError)
                                .font(.caption)
                                .foregroundStyle(.orange)
                                .lineLimit(2)
                            Button("重试") { Task { await loadDirectionPreview() } }
                                .buttonStyle(.bordered)
                                .controlSize(.small)
                        }
                    } else {
                        Text("正在读取覆盖状态…").font(.caption).foregroundStyle(.secondary)
                    }
                }
                Spacer()
                if let directionTask, directionTask.status == "running" {
                    Text("\(directionTask.progress ?? 0)%").font(.caption.monospacedDigit())
                } else {
                    Button("修复历史方向") { Task { await startDirectionRepair() } }
                        .buttonStyle(.bordered)
                        .disabled(directionStarting || directionPreview?.unknownTextMessages == 0)
                }
            }
        }
    }

    private func loadDirectionPreview() async {
        do {
            directionPreview = try await appModel.apiClient.fetchDirectionRepairPreview()
            directionPreviewError = nil
        } catch {
            directionPreviewError = error.localizedDescription
        }
    }

    private func startDirectionRepair() async {
        directionStarting = true
        do {
            directionTask = try await appModel.apiClient.startDirectionRepair()
            appModel.notify("已启动历史方向修复；未知方向会保留为未知")
        } catch { appModel.notify(error.localizedDescription) }
        directionStarting = false
    }

    /// 加载会话列表
    private func loadConversations() async {
        workspace.refresh()
    }

    private func openPendingConversation() {
        guard let pendingID = appModel.pendingConversationID else { return }
        if let pending = workspace.results.first(where: { $0.id == pendingID }) {
            appModel.pendingConversationID = nil
            workspace.openConversation(pending.conversation, preferredMessageID: appModel.pendingMessageID)
            return
        }
        // Evidence links must resolve independently of the retained search filters.
        pendingNavigationTask?.cancel()
        pendingNavigationTask = Task {
            do {
                let conversations = try await appModel.apiClient.fetchAllConversations()
                guard !Task.isCancelled, appModel.pendingConversationID == pendingID else { return }
                appModel.pendingConversationID = nil
                if let conversation = conversations.first(where: { $0.id == pendingID }) {
                    workspace.openConversation(conversation, preferredMessageID: appModel.pendingMessageID)
                } else {
                    appModel.pendingMessageID = nil
                    appModel.notify("该会话不在可用本机归档中")
                }
            } catch {
                if !Task.isCancelled { appModel.notify(error.localizedDescription) }
            }
        }
    }

    /// 选中会话后加载消息流
    private func openConversation(_ conversation: Conversation) async {
        workspace.openConversation(conversation)
    }

    private func clearSelectionState() {
        draft = ""
        requiresCurrentSelection = false
        draftRetryCode = nil
    }

    private func loadOperations() async {
        do {
            let settings = try await appModel.apiClient.fetchSettings()
            await MainActor.run {
                operations = settings.operations ?? operations
                operationsError = nil
            }
        } catch {
            await MainActor.run {
                operationsError = error.localizedDescription
            }
        }
    }

    /// 单条草稿同样走后端安全状态机；同名会话只允许教师在企微手动选中后重试。
    private func fillDraft(useCurrentSelection: Bool) async {
        guard let selected, !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        await MainActor.run { draftBusy = true }
        do {
            let result = try await appModel.apiClient.fillDraft(
                conversationId: selected.id,
                text: draft,
                useCurrentSelection: useCurrentSelection
            )
            guard result.messageSent == false else {
                throw DraftSafetyViolation.unknownSendState
            }
            await MainActor.run {
                draft = ""
                draftBusy = false
                requiresCurrentSelection = false
                draftRetryCode = nil
                appModel.notify("草稿已填入「\(selected.title ?? "目标会话")」，共 \(result.draftLength) 个字符；没有发送")
            }
        } catch let error as APIError {
            await MainActor.run {
                draftBusy = false
                draftRetryCode = error.code
                requiresCurrentSelection = DraftRetryPolicy.allowsManualSelection(for: error.code)
                appModel.notify(error.localizedDescription)
            }
        } catch {
            await MainActor.run {
                draftBusy = false
                draftRetryCode = nil
                appModel.notify(error.localizedDescription)
            }
        }
    }
}

enum ConversationSelectionPolicy {
    static func shouldClear(selectedID: String?, visibleIDs: [String]) -> Bool {
        guard let selectedID else { return false }
        return !visibleIDs.contains(selectedID)
    }
}

enum ConversationRefreshPolicy {
    static func shouldRefreshAfterSync(oldTasks: [TaskInfo], newTasks: [TaskInfo]) -> Bool {
        for newTask in newTasks where newTask.command == "sync-start" {
            guard let oldTask = oldTasks.first(where: { $0.id == newTask.id }) else {
                return true
            }
            if newTask.status != oldTask.status || newTask.phase != oldTask.phase {
                return true
            }
            if (newTask.completedCount ?? 0) != (oldTask.completedCount ?? 0) {
                return true
            }
            if (newTask.failedCount ?? 0) != (oldTask.failedCount ?? 0) {
                return true
            }
        }
        return false
    }
}

/// 草稿失败后的安全分流策略：自动重试只处理可重新观测的临时状态，身份歧义仍必须人工确认。
enum DraftRetryPolicy {
    static let manualSelectionCodes: Set<String> = [
        "conversation_identity_ambiguous",
        "conversation_not_available",
        "conversation_changed",
        "current_conversation_not_target",
        "conversation_mismatch",
        "student_mapping_missing",
        "student_mapping_ambiguous",
        "student_mapping_changed",
    ]

    static let automaticRetryCodes: Set<String> = [
        "conversation_not_available",
        "conversation_changed",
        "conversation_snapshot_failed",
        "composer_not_found",
        "current_conversation_not_target",
        "conversation_mismatch",
        "draft_helper_timeout",
        "wecom_control_busy",
        "wecom_window_resize_failed",
    ]

    static func allowsManualSelection(for code: String?) -> Bool {
        guard let code else { return false }
        return manualSelectionCodes.contains(code)
    }

    static func allowsAutomaticRetry(for code: String?) -> Bool {
        guard let code else { return false }
        return automaticRetryCodes.contains(code)
    }

    static func offersAutomaticRetry(for code: String?, retryable: Bool) -> Bool {
        retryable && allowsAutomaticRetry(for: code)
    }

    static func shouldRunAutomaticRetry(
        for code: String?,
        retryable: Bool,
        useCurrentSelection: Bool
    ) -> Bool {
        !useCurrentSelection && offersAutomaticRetry(for: code, retryable: retryable)
    }
}

enum OneAutomaticRetry {
    static func run<Output>(
        firstAttempt: () async -> Output,
        shouldRetry: (Output) -> Bool,
        retryAttempt: () async -> Output
    ) async -> Output {
        let first = await firstAttempt()
        guard shouldRetry(first) else { return first }
        return await retryAttempt()
    }
}

/// Student Track 已批准草稿包的内存态工作台。
/// 包正文不会被保存到 SwiftUI 偏好、日志或命令行参数。
private struct DraftPackageSection: View {
    @Environment(AppModel.self) private var appModel

    let operations: DraftOperationSettings

    @Bindable var workspace: DraftWorkspace
    @State private var showingImporter = false
    @State private var showingMapper = false
    @State private var mapperItemID: String?

    private var enabled: Bool { operations.draftInsertionEnabled == true }
    private var readyItems: [DraftPackagePreviewItem] {
        workspace.preview?.items.filter { $0.status == "ready" } ?? []
    }
    private var mapperItems: [DraftPackagePreviewItem] {
        workspace.preview?.items.filter(ConversationMappingPolicy.needsMapper) ?? []
    }

    var body: some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .top, spacing: 12) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Student Track")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .textCase(.uppercase)
                        Text("导入已批准反馈草稿").font(.headline)
                        Text("查看反馈内容，确认目标会话后填入企微。发送由你在企微完成。")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button(workspace.importing ? "正在导入…" : "导入草稿包") { showingImporter = true }
                        .buttonStyle(.bordered)
                        .disabled(workspace.isBusy)
                }

                HStack(spacing: 10) {
                    if workspace.preview != nil {
                        if !mapperItems.isEmpty {
                            Button("选择会话 · \(mapperItems.count) 条") {
                                mapperItemID = nil
                                showingMapper = true
                            }
                                .buttonStyle(.bordered)
                                .disabled(workspace.isBusy)
                        }
                        Spacer()
                        if workspace.batchBusy {
                            Button(workspace.stopRequested ? "正在停止…" : "停止批量") {
                                workspace.requestStop()
                            }
                            .buttonStyle(.bordered)
                            .disabled(workspace.stopRequested)
                            .help("完成当前一条后停止，保留剩余草稿和处理结果。")
                        } else {
                            Button("填入待处理草稿 · \(readyItems.count) 条") {
                                Task { await workspace.fillReadyItems() }
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(!enabled || workspace.isBusy || readyItems.isEmpty)
                        }
                    }
                }

                if !enabled {
                    HStack {
                        Text("首次填写前，请先在设置中启用草稿填入。")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Button("前往设置") { appModel.currentPage = .settings }
                            .buttonStyle(.link)
                    }
                }

                if let progressText = workspace.progressText {
                    Text(progressText)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                if let preview = workspace.preview {
                    Divider()
                    ScrollView {
                        LazyVStack(spacing: 8) {
                            ForEach(preview.items) { item in
                                draftPackageRow(item)
                            }
                        }
                    }
                    .frame(maxHeight: 280)
                }
            }
        }
        .fileImporter(
            isPresented: $showingImporter,
            allowedContentTypes: [.json],
            allowsMultipleSelection: false
        ) { result in
            Task { await workspace.importPackage(result) }
        }
        .sheet(isPresented: $showingMapper) {
            ConversationMapperView(
                items: mapperItemID == nil ? mapperItems : (workspace.preview?.items.filter { $0.status != "filled" } ?? []),
                initialItemID: mapperItemID,
                operationsEnabled: enabled,
                busyItemID: workspace.busyItemID,
                onSaveAndRetry: { itemID, conversationID in
                    await workspace.saveMappingAndRetry(itemID: itemID, conversationID: conversationID, enabled: enabled)
                },
                onRetry: { itemID, useCurrentSelection in
                    await workspace.retryMappedItem(
                        itemID: itemID,
                        useCurrentSelection: useCurrentSelection
                    )
                }
            )
            .environment(appModel)
        }
    }

    @ViewBuilder
    private func draftPackageRow(_ item: DraftPackagePreviewItem) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(item.displayName).font(.body.bold())
                    Text("\(item.businessId) · \(statusText(item))")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Pill(text: statusPill(item), tone: statusTone(item))
            }

            if let title = item.conversationCandidates.first(where: {
                $0.conversationId == item.conversationId
            })?.conversationTitle {
                Text("目标会话：\(title)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            if let text = workspace.text(for: item.itemId) {
                DisclosureGroup("查看草稿 · \(text.count) 字") {
                    VStack(alignment: .leading, spacing: 8) {
                        Text(text)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        Button("复制草稿") {
                            NSPasteboard.general.clearContents()
                            NSPasteboard.general.setString(text, forType: .string)
                            appModel.notify("草稿已复制，可在企微手动粘贴")
                        }
                        .buttonStyle(.bordered)
                    }
                    .padding(.vertical, 8)
                }
                .font(.callout)
            }

            if ["mapping_missing", "mapping_ambiguous"].contains(item.status) {
                HStack {
                    Text("请在专用映射器中搜索全部本地归档并人工确认。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Spacer()
                    Button("选择会话") {
                        mapperItemID = item.itemId
                        showingMapper = true
                    }
                        .buttonStyle(.bordered)
                        .disabled(workspace.isBusy)
                }
            } else if item.status == "needs_current_selection" {
                HStack {
                    Text("请先在企微手动打开正确的目标会话并保持选中，再使用当前会话重试。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Spacer()
                    retryButtons(for: item)
                }
            } else if item.status == "ready" {
                HStack {
                    Spacer()
                    Button(workspace.busyItemID == item.itemId ? "正在定位…" : "填入企微（不发送）") {
                        Task { await workspace.fillSingle(item) }
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(!enabled || workspace.isBusy)
                }
            } else if item.status == "failed", item.errorCode == "existing_draft_present" {
                VStack(alignment: .leading, spacing: 8) {
                    Text("请先处理企微输入框中的已有内容，再重试；也可以展开草稿后复制。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Button("已处理已有内容，重新填入") {
                        Task { await workspace.fillSingle(item) }
                    }
                    .buttonStyle(.bordered)
                    .disabled(!enabled || workspace.isBusy)
                }
            } else if item.status == "failed", item.retryable == true {
                HStack {
                    Text("可以重新匹配企微会话，或手动选中后校验。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Spacer()
                    retryButtons(for: item)
                }
            }
        }
        .padding(10)
        .background(
            Color(nsColor: .controlBackgroundColor).opacity(0.25),
            in: RoundedRectangle(cornerRadius: 8)
        )
    }

    @ViewBuilder
    private func manualButtons(for item: DraftPackagePreviewItem) -> some View {
        Button("用当前会话重试") {
            Task { await workspace.fillSingle(item, useCurrentSelection: true, mappingDecision: "once") }
        }

        Button("用当前会话重试，成功后记住") {
            Task { await workspace.fillSingle(item, useCurrentSelection: true, mappingDecision: "remember") }
        }
    }

    @ViewBuilder
    private func retryButtons(for item: DraftPackagePreviewItem) -> some View {
        HStack(spacing: 8) {
            if DraftRetryPolicy.offersAutomaticRetry(
                for: item.errorCode,
                retryable: item.retryable == true
            ) {
                Button(workspace.busyItemID == item.itemId ? "正在重新匹配…" : "重新定位并填入") {
                    Task {
                        await workspace.fillSingle(item, useCurrentSelection: false, mappingDecision: "none")
                    }
                }
                .buttonStyle(.borderedProminent)
            } else if item.conversationId != nil {
                Button("已在企微选好，填入当前会话") {
                    Task { await workspace.fillSingle(item, useCurrentSelection: true, mappingDecision: "once") }
                }
                .buttonStyle(.borderedProminent)
            }

            if item.conversationId != nil, item.errorCode != "existing_draft_present" {
                Menu("更多操作") {
                    manualButtons(for: item)
                }
                .fixedSize()
            }
        }
        .disabled(!enabled || workspace.isBusy)
    }

    private func statusText(_ item: DraftPackagePreviewItem) -> String {
        switch item.status {
        case "ready": "映射已确认，等待实时定位"
        case "mapping_missing": "没有已确认会话映射"
        case "mapping_ambiguous": "存在多个会话映射"
        case "needs_current_selection": item.error ?? "需要人工确认当前企微会话"
        case "filled": item.mappingSaved == true ? "草稿已填入，会话映射已记住" : "草稿已填入，尚未发送"
        case "failed": item.error ?? "填入失败"
        default: item.status
        }
    }

    private func statusPill(_ item: DraftPackagePreviewItem) -> String {
        switch item.status {
        case "ready": "待填入"
        case "filled": "未发送"
        case "failed": "失败"
        default: "需确认"
        }
    }

    private func statusTone(_ item: DraftPackagePreviewItem) -> PillTone {
        switch item.status {
        case "ready": .blue
        case "filled": .green
        case "failed": .amber
        default: .neutral
        }
    }
}

/// 会话列表项
private struct ConversationRow: View {
    let conversation: Conversation
    let isSelected: Bool
    var matchCount: Int? = nil

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            ZStack {
                Circle()
                    .fill(Color.accentColor.opacity(0.2))
                Text(initial)
                    .font(.caption.bold())
                    .foregroundColor(.accentColor)
            }
            .frame(width: 28, height: 28)

            VStack(alignment: .leading, spacing: 2) {
                Text(conversation.title ?? "未命名会话")
                    .font(.body)
                    .lineLimit(1)
                Text(subtitle)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                if let matchCount {
                    Text("\(matchCount) 条命中证据")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }
            Spacer()
            if let status = conversation.archiveStatus {
                Pill(
                    text: pipelineStatusLabels[status] ?? status,
                    tone: archiveStatusTone(status)
                )
            }
        }
        .padding(.vertical, 4)
    }

    private var initial: String {
        String((conversation.title ?? "?").prefix(1))
    }

    private var subtitle: String {
        if let count = conversation.messageCount {
            return "\(count) 条消息"
        }
        return conversation.subtitle ?? ""
    }
}

/// 右侧消息流面板
private struct MessagePane: View {
    @Environment(AppModel.self) private var appModel
    let conversation: Conversation
    let messages: [Message]
    let loading: Bool
    @Bindable var workspace: EvidenceWorkspace
    @Binding var draft: String
    let draftEnabled: Bool
    let draftBusy: Bool
    let requiresCurrentSelection: Bool
    let retryCode: String?
    let onFill: (Bool) -> Void
    let onAutomaticRetry: () -> Void
    @State private var draftExpanded = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // 头部：会话标题 + 消息计数
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(conversation.title ?? "未命名会话")
                        .font(.title3.bold())
                    Text("\(messages.count) / \(workspace.messageTotal) 条上下文证据")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Pill(text: "本机归档", tone: .green)
            }
            .padding(16)

            if workspace.unknownDirectionCount > 0 {
                Text("\(workspace.unknownDirectionCount) 条文本方向未知；请人工确认收发方，不能据此确认待回复。")
                    .font(.caption)
                    .foregroundStyle(.orange)
                    .padding(.horizontal, 16)
                    .padding(.bottom, 8)
            } else {
                Text("回复状态尚未自动判断，请结合完整上下文确认。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .padding(.horizontal, 16)
                    .padding(.bottom, 8)
            }

            Divider()

            if loading {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("正在加载完整上下文 · \(messages.count) / \(workspace.messageTotal)…")
                        .foregroundStyle(.secondary)
                    Button("取消加载") { workspace.cancelMessageLoading() }
                        .buttonStyle(.bordered)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if messages.isEmpty {
                EmptyState(
                    title: workspace.messagesError == nil ? "无消息证据" : "尚未读取完整上下文",
                    body: workspace.messagesError == nil ? "该会话尚未归档消息正文。" : "可点击上方重试，重新读取已有归档。"
                )
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 12) {
                            ForEach(messages, id: \.id) { message in
                                MessageRow(
                                    message: message,
                                    isMatch: workspace.appliedFilters.hasActiveFilters
                                        && workspace.matchingMessageIds.contains(message.id)
                                )
                                    .id(message.id)
                            }
                        }
                        .padding(16)
                        .scrollTargetLayout()
                    }
                    .scrollPosition(id: $workspace.readAnchorID, anchor: .top)
                    .onAppear { scrollToPendingMessage(proxy) }
                    .onChange(of: messages.map(\.id)) { _, _ in
                        scrollToPendingMessage(proxy)
                    }
                }
            }

            Divider()

            DisclosureGroup("企微草稿\(draftEnabled ? "" : " · 需授权")", isExpanded: $draftExpanded) {
              VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("企微草稿").font(.caption.bold())
                    Spacer()
                    Text("\(draft.count) / 5000 · 已有企微草稿不会被覆盖")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.trailing)
                        .fixedSize(horizontal: false, vertical: true)
                }
                TextEditor(text: $draft)
                    .frame(minHeight: 64, maxHeight: 96)
                    .padding(4)
                    .background(
                        Color(nsColor: .controlBackgroundColor).opacity(0.4),
                        in: RoundedRectangle(cornerRadius: 6)
                    )
                    .disabled(!draftEnabled || draftBusy)
                    .onChange(of: draft) { _, value in
                        if value.count > 5000 { draft = String(value.prefix(5000)) }
                    }

                if !draftEnabled {
                    Text("请先在“设置与隐私”完成一次 draft-fill-v1 授权。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                } else if requiresCurrentSelection {
                    AmberBanner(
                        text: "需要你确认同名会话",
                        description: "可以自动重新匹配；如果仍有歧义，请在企业微信手动打开正确会话并保持选中。",
                        slim: true
                    )
                }

                HStack(alignment: .center, spacing: 12) {
                    Text("只填入空白输入框，最终发送仍由你在企微完成。")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                    if DraftRetryPolicy.allowsAutomaticRetry(for: retryCode) {
                        Button {
                            onAutomaticRetry()
                        } label: {
                            Text(draftBusy ? "正在重新匹配…" : "自动重新匹配并填入")
                        }
                        .buttonStyle(.bordered)
                        .tint(.orange)
                        .disabled(!draftEnabled || draftBusy || draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                        .fixedSize()
                    }

                    if requiresCurrentSelection {
                        Button {
                            onFill(true)
                        } label: {
                            Text(draftBusy ? "正在校验…" : "手动选择当前会话并填入")
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(.orange)
                        .disabled(!draftEnabled || draftBusy || draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                        .fixedSize()
                    } else if retryCode == nil {
                        Button {
                            onFill(false)
                        } label: {
                            Text(draftBusy ? "正在校验…" : "填入企微（不发送）")
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(.accentColor)
                        .disabled(!draftEnabled || draftBusy || draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                        .fixedSize()
                    }
                }
              }
            }
            .padding(12)
        }
    }

    private func scrollToPendingMessage(_ proxy: ScrollViewProxy) {
        guard let messageId = appModel.pendingMessageID,
              messages.contains(where: { $0.id == messageId }) else { return }
        appModel.pendingMessageID = nil
        withAnimation { proxy.scrollTo(messageId, anchor: .center) }
    }
}

/// 单条消息卡片
private struct MessageRow: View {
    @State private var showingReminder = false
    let message: Message
    var isMatch = false

    private var senderLabel: String {
        let direction = MessageDirection(rawValue: message.direction ?? "") == .unknown
            ? "方向未知 · 需人工确认" : messageDirectionLabel(message.direction)
        if let sender = message.sender, !sender.isEmpty { return "\(direction) · \(sender)" }
        return direction
    }

    private var timeLabel: String {
        if let sentAt = message.sentAt, !sentAt.isEmpty {
            return String(sentAt.prefix(16)).replacingOccurrences(of: "T", with: " ")
        }
        if let timeContext = message.timeContext, !timeContext.isEmpty { return timeContext }
        return "时间未解析"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                if isMatch { Pill(text: "命中", tone: .blue) }
                Text(senderLabel).font(.caption.bold())
                Spacer()
                Button { showingReminder = true } label: {
                    Label("添加提醒", systemImage: "bell.badge")
                }
                .controlSize(.small)
                .sheet(isPresented: $showingReminder) {
                    VStack {
                        WorkRemindersView(source: "message:" + message.id)
                        Button("关闭") { showingReminder = false }.padding()
                    }.frame(width: 490, height: 370)
                }
                Text(timeLabel)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .minimumScaleFactor(0.8)
            }
            Text(message.content ?? "(无正文)")
                .font(.body)
                .fixedSize(horizontal: false, vertical: true)
            Text("证据 ID · \(message.id)")
                .font(.caption2.monospaced())
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .truncationMode(.middle)
                .help(message.id)
        }
        .padding(10)
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.3), in: RoundedRectangle(cornerRadius: 8))
        .overlay {
            if isMatch {
                RoundedRectangle(cornerRadius: 8).stroke(Color.accentColor.opacity(0.6), lineWidth: 1)
            }
        }
    }
}
