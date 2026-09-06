// ConversationsView.swift - 已归档会话浏览页
// 左右分栏：左侧搜索 + 会话列表，右侧消息流证据

import SwiftUI
import UniformTypeIdentifiers

struct ConversationsView: View {
    @Environment(AppModel.self) private var appModel

    @State private var conversations: [Conversation] = []
    @State private var selected: Conversation? = nil
    @State private var messages: [Message] = []
    @State private var query: String = ""
    @State private var loadingMessages: Bool = false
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
    @State private var directionPreview: DirectionRepairPreview?
    @State private var directionTask: TaskInfo?
    @State private var directionStarting = false
    @State private var conversationsLoading = true
    @State private var conversationsError: String?
    @State private var messagesError: String?
    @State private var operationsError: String?
    @State private var directionPreviewError: String?

    private var filtered: [Conversation] {
        let lowered = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !lowered.isEmpty else { return conversations }
        return conversations.filter { item in
            let title = (item.title ?? "").lowercased()
            let subtitle = (item.subtitle ?? "").lowercased()
            return title.contains(lowered) || subtitle.contains(lowered)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // 页面标题区
            VStack(alignment: .leading, spacing: 16) {
                PageHeader(
                    eyebrow: "证据库",
                    title: "已归档会话",
                    description: "浏览本机保存的会话与消息证据；每完成一个会话或任务进入新状态时自动更新。"
                )
            }
            .padding(24)

            if let conversationsError {
                CoreLoadFailureCard(title: "会话证据读取失败", message: conversationsError) {
                    Task { await loadConversations() }
                }
                .padding(.horizontal, 24)
                .padding(.bottom, 16)
            } else if conversationsLoading && conversations.isEmpty {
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

            DraftPackageSection(
                operations: operations
            )
            .padding(.horizontal, 24)
            .padding(.bottom, 16)

            directionRepairCard
                .padding(.horizontal, 24)
                .padding(.bottom, 16)

            // 主从分栏
            HSplitView {
                // 左侧：搜索 + 会话列表
                VStack(spacing: 0) {
                    HStack {
                        Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                        TextField("搜索会话标题", text: $query)
                            .textFieldStyle(.plain)
                        if !query.isEmpty {
                            Button {
                                query = ""
                            } label: {
                                Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                            }
                            .buttonStyle(.borderless)
                        }
                    }
                    .padding(8)
                    .glassBackground(cornerRadius: 8)
                    .padding(12)

                    List(selection: Binding(
                        get: { selected },
                        set: { newValue in
                            guard selected?.id != newValue?.id else { return }
                            selected = newValue
                            if let conversation = newValue {
                                Task { await openConversation(conversation) }
                            } else {
                                clearSelectionState()
                            }
                        }
                    )) {
                        ForEach(filtered, id: \.id) { conversation in
                            ConversationRow(conversation: conversation, isSelected: selected?.id == conversation.id)
                                .tag(conversation)
                        }
                    }
                    .listStyle(.plain)
                }
                .frame(minWidth: 280)

                // 右侧：消息流
                VStack(alignment: .leading, spacing: 0) {
                    if let selected {
                        if let messagesError {
                            CoreLoadFailureCard(title: "消息证据读取失败", message: messagesError) {
                                Task { await openConversation(selected) }
                            }
                            .padding(16)
                        }
                        MessagePane(
                            conversation: selected,
                            messages: messages,
                            loading: loadingMessages,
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
        .task {
            async let conversationsTask: Void = loadConversations()
            async let settingsTask: Void = loadOperations()
            async let directionTaskLoad: Void = loadDirectionPreview()
            _ = await (conversationsTask, settingsTask, directionTaskLoad)
        }
        .onChange(of: filtered.map(\.id)) { _, visibleIDs in
            guard ConversationSelectionPolicy.shouldClear(
                selectedID: selected?.id,
                visibleIDs: visibleIDs
            ) else { return }
            selected = nil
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
        .onDisappear { eventRefreshTask?.cancel() }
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
        await MainActor.run { conversationsLoading = true }
        do {
            let refreshed = try await appModel.apiClient.fetchConversations(limit: 250, offset: 0)
            guard !Task.isCancelled else { return }
            await MainActor.run {
                conversations = refreshed
                conversationsError = nil
                conversationsLoading = false
                if let selectedID = selected?.id {
                    selected = refreshed.first(where: { $0.id == selectedID })
                }
                if let pendingID = appModel.pendingConversationID,
                   let pending = refreshed.first(where: { $0.id == pendingID }) {
                    appModel.pendingConversationID = nil
                    selected = pending
                    Task { await openConversation(pending) }
                }
            }
        } catch {
            await MainActor.run {
                conversationsError = error.localizedDescription
                conversationsLoading = false
            }
        }
    }

    /// 选中会话后加载消息流
    private func openConversation(_ conversation: Conversation) async {
        await MainActor.run {
            loadingMessages = true
            messagesError = nil
            messages = []
            draft = ""
            requiresCurrentSelection = false
            draftRetryCode = nil
        }
        do {
            let result = try await appModel.apiClient.fetchMessages(conversationId: conversation.id, limit: 300)
            await MainActor.run {
                guard selected?.id == conversation.id else { return }
                messages = result
                loadingMessages = false
            }
        } catch {
            await MainActor.run {
                guard selected?.id == conversation.id else { return }
                loadingMessages = false
                messagesError = error.localizedDescription
            }
        }
    }

    private func clearSelectionState() {
        messages = []
        messagesError = nil
        draft = ""
        loadingMessages = false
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

private enum DraftSafetyViolation: LocalizedError {
    case unknownSendState

    var errorDescription: String? {
        "草稿接口返回了未知发送状态，已停止后续操作"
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

private struct DraftFillAttempt {
    let ok: Bool
    let systemFailure: Bool
    let needsManualSelection: Bool
    let retryable: Bool
    let errorCode: String?
    let message: String
}

/// Student Track 已批准草稿包的内存态工作台。
/// 包正文不会被保存到 SwiftUI 偏好、日志或命令行参数。
private struct DraftPackageSection: View {
    @Environment(AppModel.self) private var appModel

    let operations: DraftOperationSettings

    @State private var package: StudentTrackDraftPackage?
    @State private var packageData: Data?
    @State private var preview: DraftPackagePreview?
    @State private var showingImporter = false
    @State private var showingMapper = false
    @State private var busyItemID: String?
    @State private var batchBusy = false
    @State private var progressText: String?

    private var enabled: Bool { operations.draftInsertionEnabled == true }
    private var readyItems: [DraftPackagePreviewItem] {
        preview?.items.filter { $0.status == "ready" } ?? []
    }
    private var mapperItems: [DraftPackagePreviewItem] {
        preview?.items.filter(ConversationMappingPolicy.needsMapper) ?? []
    }

    var body: some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .top, spacing: 12) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Student Track · no-send")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .textCase(.uppercase)
                        Text("导入已批准反馈草稿").font(.headline)
                        Text("服务端校验版本与哈希；每条填入前重新定位企微会话，已有草稿绝不覆盖。")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("选择 JSON") { showingImporter = true }
                        .buttonStyle(.bordered)
                        .disabled(batchBusy)
                    if preview != nil {
                        if !mapperItems.isEmpty {
                            Button("会话映射器 \(mapperItems.count)") { showingMapper = true }
                                .buttonStyle(.bordered)
                                .disabled(batchBusy)
                        }
                        Button(batchBusy ? "批量填入中…" : "批量填入 \(readyItems.count) 条（不发送）") {
                            Task { await fillReadyItems() }
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(!enabled || batchBusy || readyItems.isEmpty)
                    }
                }

                if !enabled {
                    Text("草稿操作尚未授权；可先导入并校验，填入按钮保持禁用。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                if let progressText {
                    Text(progressText)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                if let preview {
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
            Task { await importPackage(result) }
        }
        .sheet(isPresented: $showingMapper) {
            ConversationMapperView(
                items: mapperItems,
                operationsEnabled: enabled,
                busyItemID: busyItemID,
                onSaveAndRetry: { itemID, conversationID in
                    await saveMappingAndRetry(itemID: itemID, conversationID: conversationID)
                },
                onRetry: { itemID, useCurrentSelection in
                    await retryMappedItem(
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

            if ["mapping_missing", "mapping_ambiguous"].contains(item.status) {
                HStack {
                    Text("请在专用映射器中搜索全部本地归档并人工确认。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Spacer()
                    Button("打开会话映射器") { showingMapper = true }
                        .buttonStyle(.bordered)
                        .disabled(batchBusy || busyItemID != nil)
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
                    Button(busyItemID == item.itemId ? "正在定位…" : "填入企微（不发送）") {
                        Task { await fillSingle(item) }
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(!enabled || batchBusy || busyItemID != nil)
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
            Task { await fillSingle(item, useCurrentSelection: true, mappingDecision: "once") }
        }
        .buttonStyle(.bordered)
        .disabled(!enabled || item.conversationId == nil || batchBusy || busyItemID != nil)

        Button("用当前会话重试，成功后记住") {
            Task { await fillSingle(item, useCurrentSelection: true, mappingDecision: "remember") }
        }
        .buttonStyle(.bordered)
        .tint(.orange)
        .disabled(!enabled || item.conversationId == nil || batchBusy || busyItemID != nil)
    }

    @ViewBuilder
    private func retryButtons(for item: DraftPackagePreviewItem) -> some View {
        HStack(spacing: 8) {
            if DraftRetryPolicy.offersAutomaticRetry(
                for: item.errorCode,
                retryable: item.retryable == true
            ) {
                Button(busyItemID == item.itemId ? "正在重新匹配…" : "自动重新匹配并填入") {
                    Task {
                        await fillSingle(item, useCurrentSelection: false, mappingDecision: "none")
                    }
                }
                .buttonStyle(.bordered)
                .tint(.orange)
                .disabled(!enabled || batchBusy || busyItemID != nil)
            }

            if item.conversationId != nil, item.errorCode != "existing_draft_present" {
                manualButtons(for: item)
            }
        }
    }

    private func importPackage(_ result: Result<[URL], Error>) async {
        do {
            let urls = try result.get()
            guard let url = urls.first else { return }
            let accessed = url.startAccessingSecurityScopedResource()
            defer { if accessed { url.stopAccessingSecurityScopedResource() } }
            let values = try url.resourceValues(forKeys: [.fileSizeKey])
            guard (values.fileSize ?? 0) <= 1_048_576 else {
                throw CocoaError(.fileReadTooLarge)
            }
            let data = try Data(contentsOf: url, options: [.mappedIfSafe])
            let decoded = try JSONDecoder().decode(StudentTrackDraftPackage.self, from: data)
            let validated = try await appModel.apiClient.previewDraftPackage(rawJSON: data)
            guard validated.messageSent == false else {
                throw DraftSafetyViolation.unknownSendState
            }
            await MainActor.run {
                package = decoded
                packageData = data
                preview = validated
                progressText = "已校验 \(validated.items.count) 条；草稿正文仅保留在当前窗口内存中。"
                appModel.notify("草稿包校验通过；没有发送任何消息")
            }
        } catch {
            await MainActor.run {
                package = nil
                packageData = nil
                preview = nil
                progressText = nil
                appModel.notify(error.localizedDescription)
            }
        }
    }

    /// 映射先独立保存，再用服务端重新预览当前内存包，最后进入既有 no-send 填入流程。
    private func saveMappingAndRetry(
        itemID: String,
        conversationID: String
    ) async -> ConversationMappingActionResult {
        guard let originalItem = currentItem(itemID), let packageData else {
            return ConversationMappingActionResult(
                filled: false,
                message: "当前草稿包已失效，请重新导入"
            )
        }
        await MainActor.run { busyItemID = itemID }

        do {
            _ = try await appModel.apiClient.saveDirectoryMapping(
                studentId: originalItem.studentId,
                conversationId: conversationID
            )
            await MainActor.run {
                guard var target = currentItem(itemID) else { return }
                target.conversationId = conversationID
                target.status = "ready"
                target.error = nil
                target.errorCode = nil
                target.retryable = true
                target.mappingSaved = true
                update(target)
            }

            var refreshWarning: String?
            do {
                let refreshed = try await appModel.apiClient.previewDraftPackage(rawJSON: packageData)
                guard refreshed.messageSent == false else {
                    throw DraftSafetyViolation.unknownSendState
                }
                await MainActor.run {
                    mergeRefreshedPreview(
                        refreshed,
                        targetItemID: itemID,
                        conversationID: conversationID
                    )
                }
            } catch let error as DraftSafetyViolation {
                throw error
            } catch {
                // 映射已经落库；保留当前窗口的目标行，仍可走后端的受控填入校验。
                refreshWarning = "草稿列表刷新失败，但映射已保存"
            }

            if !enabled {
                let message = refreshWarning.map {
                    "映射已保存；草稿填入尚未授权；\($0)"
                } ?? "映射已保存；草稿填入尚未授权"
                await MainActor.run {
                    if var target = currentItem(itemID) {
                        target.mappingSaved = nil
                        update(target)
                    }
                    busyItemID = nil
                    appModel.notify(message)
                }
                return ConversationMappingActionResult(filled: false, message: message)
            }

            guard let refreshedItem = currentItem(itemID) else {
                throw CocoaError(.coderInvalidValue)
            }
            let fillResult = await performFillWithOneAutomaticRetry(
                refreshedItem,
                forceRelocate: true
            )
            let message = fillResult.ok
                ? "映射已保存，草稿已填入；没有发送"
                : "映射已保存；\(fillResult.message)"
            let displayedMessage = refreshWarning.map { "\(message)；\($0)" } ?? message
            await MainActor.run {
                busyItemID = nil
                appModel.notify(displayedMessage)
            }
            return ConversationMappingActionResult(
                filled: fillResult.ok,
                message: displayedMessage
            )
        } catch {
            let message = error.localizedDescription
            await MainActor.run {
                busyItemID = nil
                appModel.notify(message)
            }
            return ConversationMappingActionResult(
                filled: false,
                message: message
            )
        }
    }

    private func retryMappedItem(
        itemID: String,
        useCurrentSelection: Bool
    ) async -> ConversationMappingActionResult {
        guard let item = currentItem(itemID), item.conversationId != nil else {
            return ConversationMappingActionResult(
                filled: false,
                message: "请先选择并保存会话映射"
            )
        }
        await MainActor.run { busyItemID = itemID }
        let result = await performFillWithOneAutomaticRetry(
            item,
            useCurrentSelection: useCurrentSelection,
            forceRelocate: !useCurrentSelection
        )
        let message = result.ok
            ? "草稿已填入；没有发送"
            : "映射已保留；\(result.message)"
        await MainActor.run {
            busyItemID = nil
            appModel.notify(message)
        }
        return ConversationMappingActionResult(
            filled: result.ok,
            message: message
        )
    }

    private func mergeRefreshedPreview(
        _ refreshed: DraftPackagePreview,
        targetItemID: String,
        conversationID: String
    ) {
        let previous = Dictionary(uniqueKeysWithValues: (preview?.items ?? []).map { ($0.itemId, $0) })
        var merged = refreshed
        merged.items = refreshed.items.map { fresh in
            if let old = previous[fresh.itemId], old.status == "filled" {
                return old
            }
            guard fresh.itemId == targetItemID else { return fresh }
            var target = fresh
            target.conversationId = conversationID
            target.mappingSaved = true
            return target
        }
        preview = merged
    }

    private func fillSingle(
        _ item: DraftPackagePreviewItem,
        useCurrentSelection: Bool = false,
        mappingDecision: String = "none"
    ) async {
        await MainActor.run { busyItemID = item.itemId }
        let result = await performFillWithOneAutomaticRetry(
            item,
            useCurrentSelection: useCurrentSelection,
            mappingDecision: mappingDecision,
            forceRelocate: !useCurrentSelection
        )
        await MainActor.run {
            busyItemID = nil
            appModel.notify(result.ok
                ? "\(item.displayName)的草稿已填入；没有发送\(result.message.isEmpty ? "" : "；\(result.message)")"
                : result.message)
        }
    }

    /// 批量操作严格串行；已知瞬态错误最多重试一次，最终系统错误停批，单条错误转人工。
    private func fillReadyItems() async {
        let targets = readyItems
        guard !targets.isEmpty else { return }
        await MainActor.run { batchBusy = true }
        var filled = 0
        var failed = 0
        var manual = 0
        var stopped = false

        for (index, item) in targets.enumerated() {
            await MainActor.run {
                busyItemID = item.itemId
                progressText = "正在处理 \(index + 1) / \(targets.count)：\(item.displayName)"
            }
            let result = await performFillWithOneAutomaticRetry(item)
            if result.ok { filled += 1 }
            else if result.needsManualSelection { manual += 1 }
            else { failed += 1 }
            if result.systemFailure {
                stopped = true
                break
            }
        }

        await MainActor.run {
            busyItemID = nil
            batchBusy = false
            progressText = "已填入 \(filled) · 失败 \(failed) · 转人工 \(manual)；没有发送"
            appModel.notify(stopped
                ? "批量因系统异常停止：已填入 \(filled)，失败 \(failed)，转人工 \(manual)；没有发送"
                : "批量完成：已填入 \(filled)，失败 \(failed)，转人工 \(manual)；没有发送")
        }
    }

    /// 自动定位失败时只再做一次完整定位；人工当前会话校验必须等待教师重新选择后再点重试。
    private func performFillWithOneAutomaticRetry(
        _ item: DraftPackagePreviewItem,
        useCurrentSelection: Bool = false,
        mappingDecision: String = "none",
        forceRelocate: Bool = false
    ) async -> DraftFillAttempt {
        await OneAutomaticRetry.run(
            firstAttempt: {
                await performFill(
                    item,
                    useCurrentSelection: useCurrentSelection,
                    mappingDecision: mappingDecision,
                    forceRelocate: forceRelocate
                )
            },
            shouldRetry: { result in
                DraftRetryPolicy.shouldRunAutomaticRetry(
                    for: result.errorCode,
                    retryable: result.retryable,
                    useCurrentSelection: useCurrentSelection
                )
            },
            retryAttempt: {
                await performFill(
                    item,
                    useCurrentSelection: false,
                    mappingDecision: mappingDecision,
                    forceRelocate: true
                )
            }
        )
    }

    private func performFill(
        _ original: DraftPackagePreviewItem,
        useCurrentSelection: Bool = false,
        mappingDecision: String = "none",
        forceRelocate: Bool = false
    ) async -> DraftFillAttempt {
        var item = currentItem(original.itemId) ?? original
        if forceRelocate && !useCurrentSelection {
            // 自动重试必须丢弃旧行号；企微侧栏可能在上一次失败后已经重排。
            item.liveRowIndex = nil
            item.liveExpectedSubtitle = ""
        }
        do {
            if !useCurrentSelection && item.liveRowIndex == nil {
                item = try await locate(item)
                update(item)
                if item.status != "ready" {
                    return DraftFillAttempt(
                        ok: false,
                        systemFailure: false,
                        needsManualSelection: true,
                        retryable: item.retryable == true,
                        errorCode: item.errorCode,
                        message: item.error ?? "请先在企微手动确认目标会话"
                    )
                }
            }
            guard let conversationId = item.conversationId,
                  let text = package?.items.first(where: { $0.itemId == item.itemId })?.text
            else {
                return DraftFillAttempt(
                    ok: false,
                    systemFailure: false,
                    needsManualSelection: true,
                    retryable: false,
                    errorCode: nil,
                    message: "请先选择企微会话"
                )
            }

            let response = try await appModel.apiClient.fillDraft(
                conversationId: conversationId,
                text: text,
                useCurrentSelection: useCurrentSelection,
                liveRowIndex: item.liveRowIndex,
                liveExpectedSubtitle: item.liveExpectedSubtitle ?? "",
                studentId: item.studentId,
                mappingDecision: mappingDecision
            )
            guard response.messageSent == false else {
                throw DraftSafetyViolation.unknownSendState
            }
            item.status = "filled"
            item.error = response.mappingWarning
            item.mappingSaved = response.mappingSaved ?? item.mappingSaved
            item.retryable = false
            update(item)
            return DraftFillAttempt(
                ok: true,
                systemFailure: false,
                needsManualSelection: false,
                retryable: false,
                errorCode: nil,
                message: response.mappingSaved == true ? "会话映射已记住" : (response.mappingWarning ?? "")
            )
        } catch let error as APIError {
            let needsSelection = DraftRetryPolicy.allowsManualSelection(for: error.code)
            item.status = needsSelection ? "needs_current_selection" : "failed"
            item.error = error.localizedDescription
            item.errorCode = error.code
            item.retryable = error.retryable && error.code != "existing_draft_present"
            item.mappingDecision = mappingDecision
            item.useCurrentSelection = useCurrentSelection
            if !useCurrentSelection {
                // 失败后的下一次操作必须重新读取会话列表，不能复用旧行号。
                item.liveRowIndex = nil
                item.liveExpectedSubtitle = ""
            }
            update(item)
            return DraftFillAttempt(
                ok: false,
                systemFailure: error.scope != "item",
                needsManualSelection: needsSelection,
                retryable: item.retryable == true,
                errorCode: error.code,
                message: error.localizedDescription
            )
        } catch {
            item.status = "failed"
            item.error = error.localizedDescription
            item.errorCode = "internal_error"
            item.retryable = false
            update(item)
            return DraftFillAttempt(
                ok: false,
                systemFailure: true,
                needsManualSelection: false,
                retryable: false,
                errorCode: "internal_error",
                message: error.localizedDescription
            )
        }
    }

    private func locate(_ original: DraftPackagePreviewItem) async throws -> DraftPackagePreviewItem {
        var item = original
        guard let conversationId = item.conversationId else {
            item.status = "mapping_missing"
            item.error = "请先选择企微会话"
            return item
        }

        var match = try await appModel.apiClient.matchLiveDraftConversations(
            conversationIds: [conversationId], scope: "recent"
        ).matches.first
        if match?.status == "not_found" {
            match = try await appModel.apiClient.matchLiveDraftConversations(
                conversationIds: [conversationId], scope: "extended"
            ).matches.first
        }
        if match?.status == "not_found" {
            match = try await appModel.apiClient.matchLiveDraftConversations(
                conversationIds: [conversationId], scope: "expanded"
            ).matches.first
        }

        if match?.status == "ready" {
            item.status = "ready"
            item.liveRowIndex = match?.rowIndex
            item.liveExpectedSubtitle = match?.expectedSubtitle ?? ""
            item.error = nil
            item.errorCode = nil
            item.retryable = true
        } else {
            item.status = "needs_current_selection"
            item.liveRowIndex = nil
            item.liveExpectedSubtitle = ""
            if match?.status == "ambiguous" {
                item.error = "会话匹配存在歧义，请人工确认"
                item.errorCode = "conversation_identity_ambiguous"
                item.retryable = false
            } else {
                item.error = "企微前 250 个会话均未找到，请人工确认"
                item.errorCode = "conversation_not_available"
                item.retryable = true
            }
        }
        return item
    }

    private func currentItem(_ itemID: String) -> DraftPackagePreviewItem? {
        preview?.items.first { $0.itemId == itemID }
    }

    private func update(_ item: DraftPackagePreviewItem) {
        guard var value = preview,
              let index = value.items.firstIndex(where: { $0.itemId == item.itemId })
        else { return }
        value.items[index] = item
        preview = value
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
    @Binding var draft: String
    let draftEnabled: Bool
    let draftBusy: Bool
    let requiresCurrentSelection: Bool
    let retryCode: String?
    let onFill: (Bool) -> Void
    let onAutomaticRetry: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // 头部：会话标题 + 消息计数
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(conversation.title ?? "未命名会话")
                        .font(.title3.bold())
                    Text("\(messages.count) 条可见证据")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Pill(text: "本机归档", tone: .green)
            }
            .padding(16)

            Divider()

            if loading {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("正在加载消息…").foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if messages.isEmpty {
                EmptyState(title: "无消息证据", body: "该会话尚未归档消息正文。")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 12) {
                            ForEach(messages, id: \.id) { message in
                                MessageRow(message: message)
                                    .id(message.id)
                            }
                        }
                        .padding(16)
                    }
                    .onAppear { scrollToPendingMessage(proxy) }
                    .onChange(of: messages.map(\.id)) { _, _ in
                        scrollToPendingMessage(proxy)
                    }
                }
            }

            Divider()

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
    let message: Message

    private var senderLabel: String {
        let direction = messageDirectionLabel(message.direction)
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
                Text(senderLabel).font(.caption.bold())
                Spacer()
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
    }
}
