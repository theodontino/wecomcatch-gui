// SummariesView.swift - 批量增量摘要页
// 左侧目标列表 + 右侧调用计划；启动前置校验未选/模型/keychain/ack

import SwiftUI

struct SummariesView: View {
    @Environment(AppModel.self) private var appModel
    var notify: (String) -> Void

    @State private var targets: [SummaryTarget] = []
    @State private var validScopes: [String] = []
    @State private var settings: SettingsResponse?
    @State private var selected: Set<String> = []
    @State private var query: String = ""
    @State private var scope: String = "feedback_only"
    @State private var fromDate: String = ""
    @State private var toDate: String = ""
    @State private var focus: String = ""
    @State private var force: Bool = false
    @State private var ack: Bool = false
    @State private var plan: SummaryPlan?
    @State private var task: TaskInfo?
    @State private var loading: Bool = true
    @State private var planning: Bool = false
    @State private var starting: Bool = false

    private let scopeLabels: [String: String] = [
        "feedback_only": "仅反馈相关",
        "important": "全部重要内容",
        "all": "完整会话",
    ]

    private var filtered: [SummaryTarget] {
        let normalizedQuery = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return targets.filter { item in
            let hay = "\(item.conversationTitle ?? "") \(item.subtitle ?? "")".lowercased()
            let day = (item.lastMessageAt ?? "").prefix(10)
            return (normalizedQuery.isEmpty || hay.contains(normalizedQuery))
                && (scope == "all" || (item.newMessageCount ?? 0) > 0 || (item.inScope ?? false))
                && (fromDate.isEmpty || String(day) >= fromDate)
                && (toDate.isEmpty || String(day) <= toDate)
        }
    }

    private var visibleTargets: [SummaryTarget] {
        Array(filtered.prefix(100))
    }

    private var selectedMessages: Int {
        targets.filter { $0.conversationId != nil && selected.contains($0.conversationId!) }
            .reduce(0) { $0 + ($1.newMessageCount ?? 0) }
    }

    private var modelEnabled: Bool {
        if let assignment = settings?.modelAssignments?.summaryProfileId,
           let profile = settings?.modelProfiles?.first(where: { $0.id == assignment }) {
            return profile.enabled ?? false
        }
        return settings?.model?.cloudModelEnabled ?? false
    }

    private var keychainReady: Bool {
        if let assignment = settings?.modelAssignments?.summaryProfileId,
           let profile = settings?.modelProfiles?.first(where: { $0.id == assignment }) {
            return profile.keychainConfigured ?? false
        }
        return settings?.keychainConfigured ?? false
    }

    private var authRequired: Bool {
        if let assignment = settings?.modelAssignments?.summaryProfileId,
           let profile = settings?.modelProfiles?.first(where: { $0.id == assignment }) {
            return !(profile.baseUrl ?? "").hasPrefix("http://127.0.0.1")
        }
        return settings?.modelAuthenticationRequired ?? false
    }

    private var canStart: Bool {
        SummaryStartPolicy.canStart(
            selectedCount: selected.count,
            modelEnabled: modelEnabled,
            authenticationRequired: authRequired,
            keychainReady: keychainReady,
            acknowledged: ack,
            busy: starting || task?.status == "running"
        )
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                PageHeader(
                    eyebrow: "附加工具",
                    title: "批量增量摘要",
                    description: "可选地按会话水位摘要新增消息；它不参与候选消息包筛选，也不承担 StudentTrack 业务提取。",
                    action: AnyView(
                        HStack {
                            Button("影响预览") { Task { await preview() } }
                                .buttonStyle(.bordered)
                                .disabled(planning || selected.isEmpty)
                            Button(task?.status == "running" ? "摘要运行中…" : "启动所选摘要") {
                                Task { await start() }
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(.orange)
                            .disabled(!canStart)
                            .help(startButtonHelp)
                        }
                    )
                )

                AmberBanner(
                    text: "批量模型调用",
                    description: "正文只在你启动后发送到已配置服务。失败策略为继续处理其余会话；每批最多 50 个会话，可单独重试失败项。"
                )

                HSplitView {
                    // 左侧：目标列表 + 筛选
                    WCGCard {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack(alignment: .bottom, spacing: 10) {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text("搜索")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                    HStack {
                                        Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                                        TextField("搜索会话", text: $query)
                                            .textFieldStyle(.plain)
                                    }
                                    .padding(6)
                                    .background(Color(nsColor: .controlBackgroundColor).opacity(0.5), in: RoundedRectangle(cornerRadius: 6))
                                }
                                .frame(minWidth: 150)

                                VStack(alignment: .leading, spacing: 4) {
                                    Text("消息范围")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                    Picker("消息范围", selection: $scope) {
                                        ForEach((validScopes.isEmpty ? ["feedback_only", "important", "all"] : validScopes), id: \.self) { option in
                                            Text(scopeLabels[option] ?? option).tag(option)
                                        }
                                    }
                                    .labelsHidden()
                                    .pickerStyle(.menu)
                                    .frame(minWidth: 150)
                                    .onChange(of: scope) { _, _ in
                                        Task { await refresh() }
                                    }
                                }
                            }

                            HStack(spacing: 8) {
                                dateFilter(title: "起始日期", value: $fromDate)
                                dateFilter(title: "结束日期", value: $toDate)
                            }
                            TextField("本批临时关注点（可选）", text: $focus)
                                .textFieldStyle(.roundedBorder)

                            // 批量选择条
                            HStack {
                                Toggle(isOn: Binding(
                                    get: { !filtered.isEmpty && selected.count == min(50, filtered.count) },
                                    set: { isOn in
                                        if isOn {
                                            selected = Set(filtered.prefix(50).compactMap { $0.conversationId })
                                        } else {
                                            selected.removeAll()
                                        }
                                        plan = nil
                                        ack = false
                                    }
                                )) {
                                    Text("已选 \(selected.count) / 50")
                                        .font(.caption)
                                }
                                .toggleStyle(.checkbox)
                                Spacer()
                                Text("显示 \(visibleTargets.count) / \(filtered.count) · \(selectedMessages) 条待处理")
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                            }

                            if loading {
                                HStack(spacing: 8) {
                                    ProgressView().controlSize(.small)
                                    Text("正在加载目标…").foregroundStyle(.secondary)
                                }
                                .frame(maxWidth: .infinity, minHeight: 80)
                            } else if visibleTargets.isEmpty {
                                EmptyState(title: "没有符合条件的会话", body: "当前数据范围为「\(scopeLabels[scope] ?? scope)」，调整范围或日期筛选条件。")
                            } else {
                                ScrollView {
                                    LazyVStack(spacing: 6) {
                                        ForEach(visibleTargets, id: \.conversationId) { target in
                                            SummaryTargetRow(
                                                target: target,
                                                isSelected: target.conversationId.map { selected.contains($0) } ?? false,
                                                onToggle: { toggle(target.conversationId) },
                                                onOpenEvidence: { messageId in
                                                    guard let conversationId = target.conversationId else { return }
                                                    appModel.pendingConversationID = conversationId
                                                    appModel.pendingMessageID = messageId
                                                    appModel.currentPage = .conversations
                                                }
                                            )
                                        }
                                    }
                                }
                                .frame(maxHeight: 480)
                            }
                        }
                    }
                    .frame(minWidth: 380)

                    // 右侧：调用计划
                    WCGCard {
                        VStack(alignment: .leading, spacing: 12) {
                            HStack {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("调用影响").font(.caption).foregroundStyle(.secondary).textCase(.uppercase)
                                    Text("本批计划").font(.headline)
                                }
                                Spacer()
                                Pill(text: modelEnabled ? "模型已启用" : "模型关闭", tone: modelEnabled ? .amber : .neutral)
                            }

                            if let plan {
                                VStack(alignment: .leading, spacing: 8) {
                                    HStack(spacing: 12) {
                                        ImpactMetric(
                                            value: plan.conversationCount,
                                            label: "个会话",
                                            systemImage: "bubble.left.and.bubble.right"
                                        )
                                        ImpactMetric(
                                            value: plan.items.reduce(0) { $0 + ($1.pendingMessageCount ?? 0) },
                                            label: "条消息",
                                            systemImage: "text.alignleft"
                                        )
                                        if let calls = plan.estimatedModelCalls {
                                            ImpactMetric(value: calls, label: "次调用", systemImage: "cpu")
                                        }
                                        Spacer()
                                    }
                                    Divider()
                                    ForEach(plan.items, id: \.conversationId) { item in
                                        HStack {
                                            Text(item.conversationTitle ?? "未命名").font(.caption)
                                            Spacer()
                                            Text("\(item.pendingMessageCount ?? 0) 条 · \(item.estimatedModelCalls ?? 0) 次\(item.invalidationReason != nil ? " · 重建" : "")")
                                                .font(.caption2)
                                                .foregroundStyle(.secondary)
                                        }
                                    }
                                }
                            } else {
                                EmptyState(title: "尚未预览", body: "先选择会话，再检查消息数量、重建状态和预计模型调用量。")
                                    .frame(maxWidth: .infinity, minHeight: 120)
                            }

                            Divider()

                            Toggle(isOn: $force) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("强制从头重建").font(.caption.bold())
                                    Text("忽略当前水位并创建新摘要版本；高影响操作。")
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                }
                            }
                            .toggleStyle(.checkbox)
                            .onChange(of: force) { _, _ in plan = nil }

                            Toggle(isOn: $ack) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("确认外部数据边界").font(.caption.bold())
                                    Text("本批所选消息正文可能发送到已配置的模型服务。")
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                }
                            }
                            .toggleStyle(.checkbox)

                            if let task {
                                Divider()
                                TaskProgressCard(task: task)
                            }
                        }
                    }
                    .frame(minWidth: 320)
                }
            }
            .padding(24)
        }
        .task {
            await refresh()
        }
        .onChange(of: appModel.backgroundTasks) { _, tasks in
            syncTask(tasks)
            if let latest = tasks.first(where: { $0.command == "summarize-batch" }),
               !["queued", "pending", "running"].contains(latest.status) {
                Task { await refresh() }
            }
        }
    }

    /// 拉取目标和设置
    private func refresh() async {
        await MainActor.run { loading = true }
        do {
            async let targetsResponse = appModel.apiClient.fetchSummaryTargets(limit: 500, scope: scope)
            async let settingsResponse = appModel.apiClient.fetchSettings()
            let (t, s) = try await (targetsResponse, settingsResponse)
            await MainActor.run {
                targets = t.items
                validScopes = t.validScopes
                settings = s
                loading = false
                // 同步当前正在运行的 summarize-batch 任务
                syncTask(appModel.backgroundTasks)
            }
        } catch {
            await MainActor.run {
                notify(error.localizedDescription)
                loading = false
            }
        }
    }

    private func syncTask(_ tasks: [TaskInfo]) {
        if let latest = tasks.first(where: { $0.command == "summarize-batch" }) {
            task = latest
        }
    }

    private func toggle(_ id: String?) {
        guard let id else { return }
        if selected.contains(id) {
            selected.remove(id)
        } else if selected.count < 50 {
            selected.insert(id)
        } else {
            notify("每批最多 50 个会话")
        }
        plan = nil
        ack = false
    }

    /// 影响预览
    private func preview() async {
        guard !selected.isEmpty else { notify("请先选择会话"); return }
        await MainActor.run { planning = true }
        do {
            let result = try await appModel.apiClient.planSummaryBatch(
                conversationIds: Array(selected),
                force: force,
                startDate: fromDate,
                endDate: toDate,
                scope: scope,
                focus: focus
            )
            await MainActor.run { plan = result }
        } catch {
            notify(error.localizedDescription)
        }
        await MainActor.run { planning = false }
    }

    /// 启动批量摘要
    private func start() async {
        guard !selected.isEmpty else { notify("请先选择会话"); return }
        guard modelEnabled else { notify("请先在设置中启用模型"); return }
        if authRequired && !keychainReady {
            notify("远端模型需要先配置 Keychain 密钥")
            return
        }
        guard ack else { notify("请确认本批消息正文的数据边界"); return }

        await MainActor.run { starting = true }
        do {
            let result = try await appModel.apiClient.startSummaryBatch(
                conversationIds: Array(selected),
                acknowledgeExternalData: ack,
                force: force,
                startDate: fromDate,
                endDate: toDate,
                scope: scope,
                focus: focus
            )
            await MainActor.run { task = result }
            notify("已启动 \(selected.count) 个会话的增量摘要")
        } catch {
            notify(error.localizedDescription)
        }
        await MainActor.run { starting = false }
    }

    /// 字符串转日期
    private func dateFromString(_ s: String) -> Date {
        guard !s.isEmpty else { return Date() }
        let formatter = DateFormatter()
        formatter.dateFormat = "yyyy-MM-dd"
        formatter.locale = Locale(identifier: "en_US_POSIX")
        return formatter.date(from: s) ?? Date()
    }

    /// 日期转字符串
    private func stringFromDate(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.dateFormat = "yyyy-MM-dd"
        formatter.locale = Locale(identifier: "en_US_POSIX")
        return formatter.string(from: date)
    }

    private var startButtonHelp: String {
        if selected.isEmpty { return "请先选择至少一个会话" }
        if !modelEnabled { return "请先在设置中启用模型" }
        if authRequired && !keychainReady { return "请先配置模型密钥" }
        if !ack { return "请先确认外部数据边界" }
        return "启动所选会话的增量摘要"
    }

    @ViewBuilder
    private func dateFilter(title: String, value: Binding<String>) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.caption)
                .foregroundStyle(.secondary)
            DatePicker(title, selection: Binding(
                get: { dateFromString(value.wrappedValue) },
                set: { value.wrappedValue = stringFromDate($0) }
            ), displayedComponents: .date)
            .labelsHidden()
            .onChange(of: value.wrappedValue) { _, _ in plan = nil }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

enum SummaryStartPolicy {
    static func canStart(
        selectedCount: Int,
        modelEnabled: Bool,
        authenticationRequired: Bool,
        keychainReady: Bool,
        acknowledged: Bool,
        busy: Bool
    ) -> Bool {
        selectedCount > 0
            && modelEnabled
            && (!authenticationRequired || keychainReady)
            && acknowledged
            && !busy
    }
}

private struct ImpactMetric: View {
    let value: Int
    let label: String
    let systemImage: String

    var body: some View {
        Label {
            Text("\(value) \(label)")
                .font(.caption.bold())
        } icon: {
            Image(systemName: systemImage)
        }
        .accessibilityLabel("\(value) \(label)")
    }
}

// MARK: - 摘要目标行

private struct SummaryTargetRow: View {
    let target: SummaryTarget
    let isSelected: Bool
    let onToggle: () -> Void
    let onOpenEvidence: (String) -> Void
    @State private var expanded = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Button(action: onToggle) {
                HStack(alignment: .top, spacing: 8) {
                    Image(systemName: isSelected ? "checkmark.circle.fill" : "circle")
                        .foregroundColor(isSelected ? .accentColor : .secondary)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(target.conversationTitle ?? "未命名会话")
                            .font(.caption.bold())
                            .lineLimit(1)
                        Text(target.summary?.summary ?? target.subtitle ?? "尚无摘要")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                        if let summary = target.summary {
                            if summary.scope == "legacy_all" {
                                Text("旧版完整会话逻辑（仅供回看）")
                                    .font(.caption2)
                                    .foregroundStyle(.orange)
                            }
                            if !summary.candidateActions.isEmpty || !summary.valuableFragments.isEmpty {
                                Text("候选待办 \(summary.candidateActions.count) · 价值片段 \(summary.valuableFragments.count)")
                                    .font(.caption2)
                                    .foregroundStyle(.orange)
                            }
                        }
                        Text("\(target.messageCount ?? 0) 条归档 · 水位 \(target.watermarkSequence ?? 0) · \(target.lastMessageAt ?? "时间未知")\(target.decision.map { " · \($0)" } ?? "")")
                            .font(.caption2)
                            .foregroundStyle(.tertiary)
                            .lineLimit(1)
                    }
                    Spacer()
                    Pill(
                        text: (target.newMessageCount ?? 0) > 0 ? "\(target.newMessageCount ?? 0) 条新增" : "已追平",
                        tone: (target.newMessageCount ?? 0) > 0 ? .amber : .green
                    )
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if let summary = target.summary,
               !summary.evidence.isEmpty || !summary.valuableFragments.isEmpty || !summary.candidateActions.isEmpty {
                DisclosureGroup("查看价值片段、候选待办和证据", isExpanded: $expanded) {
                    VStack(alignment: .leading, spacing: 8) {
                        if !summary.valuableFragments.isEmpty {
                            Text("有价值片段").font(.caption.bold())
                            ForEach(summary.valuableFragments, id: \.self) { fragment in
                                evidenceLine(label: fragment.reason, quote: fragment.quote, messageId: fragment.messageId)
                            }
                        }
                        if !summary.candidateActions.isEmpty {
                            Text("候选待办").font(.caption.bold())
                            ForEach(summary.candidateActions, id: \.self) { action in
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(action.action).font(.caption)
                                    Text("责任：\(action.responsibleParty)\(action.dueAt.map { " · 期限：\($0)" } ?? "")")
                                        .font(.caption2).foregroundStyle(.secondary)
                                    ForEach(action.evidence, id: \.self) { evidence in
                                        evidenceLine(label: "证据", quote: evidence.quote, messageId: evidence.messageId)
                                    }
                                }
                            }
                        }
                        if !summary.evidence.isEmpty {
                            Text("摘要证据").font(.caption.bold())
                            ForEach(summary.evidence, id: \.self) { evidence in
                                evidenceLine(label: "事实", quote: evidence.quote, messageId: evidence.messageId)
                            }
                        }
                    }
                    .padding(.top, 4)
                }
                .font(.caption2)
            }
        }
        .padding(8)
        .background(
            isSelected ? Color.accentColor.opacity(0.08) : Color.clear,
            in: RoundedRectangle(cornerRadius: 6)
        )
    }

    @ViewBuilder
    private func evidenceLine(label: String, quote: String, messageId: String) -> some View {
        HStack(alignment: .top, spacing: 6) {
            VStack(alignment: .leading, spacing: 2) {
                Text(label).font(.caption2.bold())
                Text("“\(quote)”").font(.caption2).foregroundStyle(.secondary)
                Text(messageId).font(.caption2.monospaced()).foregroundStyle(.tertiary)
            }
            Spacer()
            Button("查看原消息") { onOpenEvidence(messageId) }
                .buttonStyle(.borderless)
                .font(.caption2)
        }
    }
}

// MARK: - 任务进度卡片

private struct TaskProgressCard: View {
    let task: TaskInfo

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(task.phase ?? "运行中").font(.caption.bold())
                Spacer()
                Text("\(task.progress ?? 0)%")
                    .font(.caption.monospacedDigit())
                    .foregroundStyle(.secondary)
            }
            ProgressView(value: Double(task.progress ?? 0) / 100.0)
            Text("完成 \(task.completedCount ?? 0) · 失败 \(task.failedCount ?? 0) · 其余继续")
                .font(.caption2)
                .foregroundStyle(.secondary)
        }
    }
}
