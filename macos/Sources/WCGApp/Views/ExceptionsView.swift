// ExceptionsView.swift - 异常中心页
// 四分类标签 + 范围筛选 + 搜索 + 批量动作 + 异常项卡片列表

import SwiftUI

struct ExceptionsView: View {
    @Environment(AppModel.self) private var appModel
    var notify: (String) -> Void

    @State private var data: ExceptionsResponse?
    @State private var loading: Bool = true
    @State private var loadError: String?
    @State private var activeCategory: String = "needs_human"
    @State private var activeScope: String = "active"
    @State private var query: String = ""
    @State private var selected: Set<String> = []
    @State private var busy: String = ""

    private let categoryKeys = ["needs_human", "retryable", "trash", "system_blocking"]
    private let scopeLabels: [String: String] = [
        "active": "处理中",
        "trashed": "已归档",
        "deferred": "已暂缓",
        "all": "全部",
    ]

    private var counts: [String: Int] { data?.counts ?? [:] }
    private var labels: [String: String] { data?.labels ?? [:] }
    private var items: [ExceptionListItem] { data?.items ?? [] }

    private var filtered: [ExceptionListItem] {
        let normalizedQuery = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return items.filter { item in
            if normalizedQuery.isEmpty { return true }
            let hay = "\(item.title ?? "") \(item.conversationId ?? "") \(item.students.map { $0.name ?? "" }.joined(separator: " "))".lowercased()
            return hay.contains(normalizedQuery)
        }
    }

    private var selectedItems: [ExceptionListItem] {
        items.filter { item in
            guard let id = item.id else { return false }
            return selected.contains(id)
        }
    }

    private func canApply(_ action: String) -> Bool {
        guard !selectedItems.isEmpty else { return false }
        return selectedItems.allSatisfy { item in
            switch action {
            case "defer": return item.deferrable == true
            case "trash": return item.trashable == true
            case "resume": return item.deferredAt != nil
            case "restore": return item.trashedAt != nil
            default: return false
            }
        }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                PageHeader(
                    eyebrow: "异常处理",
                    title: "异常中心",
                    description: "把确定性初筛、LLM 筛选和中转发布三类失败统一成四个分类。所有动作都可撤销；归档不会删除原始消息。"
                )

                if let loadError {
                    CoreLoadFailureCard(
                        title: data == nil ? "异常状态读取失败" : "异常状态刷新失败，继续显示上次确认内容",
                        message: loadError
                    ) {
                        Task { await refresh() }
                    }
                }

                if loading && data == nil {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small)
                        Text("正在读取异常状态…").foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(40)
                }

                if ExceptionsLoadPolicy.showsContent(hasConfirmedResponse: data != nil) {
                // 工具条卡片
                WCGCard {
                    VStack(alignment: .leading, spacing: 12) {
                        // 四分类标签按钮
                        HStack(spacing: 8) {
                            ForEach(categoryKeys, id: \.self) { key in
                                CategoryButton(
                                    key: key,
                                    label: labels[key] ?? key,
                                    count: counts[key] ?? 0,
                                    active: activeCategory == key
                                ) {
                                    if activeCategory != key {
                                        activeCategory = key
                                        selected.removeAll()
                                        Task { await refresh() }
                                    }
                                }
                            }
                        }

                        Divider()

                        // 搜索 + 范围 + 批量动作
                        HStack(spacing: 8) {
                            HStack {
                                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                                TextField("搜索会话、学生或 conversation id", text: $query)
                                    .textFieldStyle(.plain)
                            }
                            .padding(6)
                            .background(Color(nsColor: .controlBackgroundColor).opacity(0.5), in: RoundedRectangle(cornerRadius: 6))

                            Picker("可见范围", selection: Binding(
                                get: { activeScope },
                                set: { newValue in
                                    activeScope = newValue
                                    selected.removeAll()
                                    Task { await refresh() }
                                }
                            )) {
                                ForEach(scopeLabels.sorted(by: { $0.key < $1.key }), id: \.key) { key, label in
                                    Text(label).tag(key)
                                }
                            }
                            .pickerStyle(.menu)
                            .frame(width: 120)

                            Spacer()

                            batchActions
                        }
                    }
                }

                // 批量条
                HStack {
                    Toggle(isOn: Binding(
                        get: { !filtered.isEmpty && selected.count == min(200, filtered.count) },
                        set: { isOn in
                            if isOn {
                                selected = Set(filtered.prefix(200).compactMap { $0.id })
                            } else {
                                selected.removeAll()
                            }
                        }
                    )) {
                        Text("已选 \(selected.count) / \(min(200, filtered.count))")
                            .font(.caption)
                    }
                    .toggleStyle(.checkbox)

                    Spacer()

                    Text("共 \(data?.total ?? 0) 项 · 数据范围 \(scopeLabels[activeScope] ?? activeScope)\(busy.isEmpty ? "" : " · 正在执行 \(busy.split(separator: ":").first ?? "") …")")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                // 异常项列表
                if ExceptionsLoadPolicy.showsEmptyState(
                    hasConfirmedResponse: data != nil,
                    itemCount: filtered.count
                ) {
                    EmptyState(
                        title: "当前没有需要处理的项目",
                        body: emptyBody
                    )
                } else {
                    LazyVStack(spacing: 8) {
                        ForEach(filtered, id: \.id) { item in
                            ExceptionItemCard(
                                item: item,
                                labels: labels,
                                isSelected: item.id != nil && selected.contains(item.id ?? ""),
                                busy: busy,
                                onToggle: { id in toggle(id) },
                                onAction: { action, id in
                                    Task { await runOne(id: id, action: action) }
                                }
                            )
                        }
                    }
                }
                }
            }
            .padding(24)
        }
        .task {
            await refresh()
        }
    }

    @ViewBuilder
    private var batchActions: some View {
        let disabled = selected.isEmpty || !busy.isEmpty
        Group {
            if activeCategory == "needs_human" || activeCategory == "retryable" {
                Button("暂缓所选") { Task { await runAction("defer") } }
                    .buttonStyle(.bordered).disabled(disabled || !canApply("defer"))
                Button("归档到垃圾桶") { Task { await runAction("trash") } }
                    .buttonStyle(.borderedProminent).tint(.orange).disabled(disabled || !canApply("trash"))
            } else if activeCategory == "trash" {
                Button("撤销归档") { Task { await runAction("restore") } }
                    .buttonStyle(.borderedProminent).disabled(disabled || !canApply("restore"))
            }
            if activeScope == "deferred" {
                Button("恢复所选") { Task { await runAction("resume") } }
                    .buttonStyle(.borderedProminent).disabled(disabled || !canApply("resume"))
            }
            if activeScope == "trashed" {
                Button("恢复所选") { Task { await runAction("restore") } }
                    .buttonStyle(.borderedProminent).disabled(disabled || !canApply("restore"))
            }
        }
    }

    private var emptyBody: String {
        switch activeCategory {
        case "needs_human": return "所有需要人工确认的内容都已处理完成。"
        case "retryable": return "没有暂时性失败；可稍后再看。"
        case "trash": return "垃圾桶是空的。"
        case "system_blocking": return "系统运行正常，没有阻塞性故障。"
        default: return "尝试切换分类或范围。"
        }
    }

    private func toggle(_ id: String?) {
        guard let id else { return }
        if selected.contains(id) {
            selected.remove(id)
        } else if selected.count < 200 {
            selected.insert(id)
        } else {
            notify("单批最多 200 项")
        }
    }

    private func refresh() async {
        await MainActor.run { loading = true }
        do {
            let response = try await appModel.apiClient.fetchExceptions(
                category: activeCategory,
                scope: activeScope,
                limit: 200
            )
            await MainActor.run {
                data = response
                loadError = nil
                loading = false
            }
        } catch {
            await MainActor.run {
                loadError = error.localizedDescription
                loading = false
                notify(error.localizedDescription)
            }
        }
    }

    /// 批量动作：单条或多条都走同一入口
    private func runAction(_ action: String) async {
        guard !selected.isEmpty else {
            notify("请先勾选要处理的项目")
            return
        }
        let ids = Array(selected)
        await MainActor.run { busy = action }
        do {
            let result: BatchActionResult
            switch action {
            case "defer":
                result = try await appModel.apiClient.deferExceptions(segmentIds: ids)
            case "resume":
                result = try await appModel.apiClient.resumeExceptions(segmentIds: ids)
            case "trash":
                result = try await appModel.apiClient.trashExceptions(segmentIds: ids)
            case "restore":
                result = try await appModel.apiClient.restoreExceptions(segmentIds: ids)
            default:
                return
            }
            notify("已对 \(result.updated) 项执行「\(action)」")
            await MainActor.run { selected.removeAll() }
            await refresh()
        } catch {
            notify(error.localizedDescription)
        }
        await MainActor.run { busy = "" }
    }

    /// 单条动作
    private func runOne(id: String, action: String) async {
        let key = "\(action):\(id)"
        await MainActor.run { busy = key }
        do {
            switch action {
            case "defer":
                _ = try await appModel.apiClient.deferException(segmentId: id)
            case "resume":
                _ = try await appModel.apiClient.resumeException(segmentId: id)
            case "trash":
                _ = try await appModel.apiClient.trashException(segmentId: id)
            case "restore":
                _ = try await appModel.apiClient.restoreException(segmentId: id)
            default:
                return
            }
            await refresh()
        } catch {
            notify(error.localizedDescription)
        }
        await MainActor.run { busy = "" }
    }
}

enum ExceptionsLoadPolicy {
    static func showsContent(hasConfirmedResponse: Bool) -> Bool {
        hasConfirmedResponse
    }

    static func showsEmptyState(hasConfirmedResponse: Bool, itemCount: Int) -> Bool {
        hasConfirmedResponse && itemCount == 0
    }
}

// MARK: - 分类按钮

private struct CategoryButton: View {
    let key: String
    let label: String
    let count: Int
    let active: Bool
    let action: () -> Void

    private var tone: PillTone {
        switch key {
        case "needs_human": return .amber
        case "retryable": return .blue
        case "trash": return .neutral
        case "system_blocking": return .red
        default: return .neutral
        }
    }

    var body: some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 2) {
                Text("\(count)")
                    .font(.title3.bold().monospacedDigit())
                Text(label).font(.caption)
                Text(active ? "当前分类" : "切换查看")
                    .font(.caption2)
                    .foregroundColor(active ? .accentColor : .secondary)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(10)
            .background(
                active ? Color.accentColor.opacity(0.12) : Color(nsColor: .controlBackgroundColor).opacity(0.4),
                in: RoundedRectangle(cornerRadius: 8)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 8)
                    .strokeBorder(active ? Color.accentColor.opacity(0.4) : .clear, lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
    }
}

// MARK: - 异常项卡片

private struct ExceptionItemCard: View {
    let item: ExceptionListItem
    let labels: [String: String]
    let isSelected: Bool
    let busy: String
    let onToggle: (String?) -> Void
    let onAction: (String, String) -> Void

    private var tone: PillTone {
        switch item.category ?? "" {
        case "needs_human": return .amber
        case "retryable": return .blue
        case "trash": return .neutral
        case "system_blocking": return .amber
        default: return .neutral
        }
    }

    private var isDeferred: Bool { item.deferredAt != nil }
    private var isTrashed: Bool { item.trashedAt != nil }

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            // 复选框
            if let id = item.id {
                Toggle(isOn: Binding(
                    get: { isSelected },
                    set: { _ in onToggle(id) }
                )) {
                    Text("")
                }
                .toggleStyle(.checkbox)
                .labelsHidden()
            }

            // 主内容
            VStack(alignment: .leading, spacing: 6) {
                // 头部
                HStack(spacing: 8) {
                    Pill(text: labels[item.category ?? ""] ?? item.category ?? "", tone: tone)
                    Text(item.title ?? "未命名会话").font(.body.bold())
                    Text("·").foregroundStyle(.tertiary)
                    Text(item.stage ?? "人工处理例外")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    if isTrashed {
                        Pill(text: "已归档 \(formatTime(item.trashedAt))", tone: .neutral)
                    }
                    if isDeferred {
                        Pill(text: "已暂缓 \(formatTime(item.deferredAt))", tone: .amber)
                    }
                    if let errorCode = item.errorCode, !errorCode.isEmpty {
                        Text(errorCode)
                            .font(.caption2.monospaced())
                            .foregroundStyle(.orange)
                    }
                }

                // 推荐动作
                if let recommended = item.recommendedAction, !recommended.isEmpty {
                    Text(recommended)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }

                // 元信息
                HStack(spacing: 8) {
                    Text(studentsLabel)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    ForEach(item.unmatchedStudentNames, id: \.self) { name in
                        Pill(text: "未入库：\(name)", tone: .amber)
                    }
                    Text("\(item.messageCount ?? 0) 条消息")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    if let updated = item.updatedAt {
                        Text("更新 \(formatTime(updated))")
                            .font(.caption2)
                            .foregroundStyle(.tertiary)
                    }
                }

                // 理由码
                if !item.reasonCodes.isEmpty {
                    HStack(spacing: 4) {
                        ForEach(Array(item.reasonCodes.prefix(4)), id: \.self) { code in
                            Pill(text: code, tone: .neutral)
                        }
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            // 单条操作按钮
            VStack(alignment: .trailing, spacing: 6) {
                if !isTrashed {
                    if isDeferred {
                        Button("恢复") {
                            if let id = item.id { onAction("resume", id) }
                        }
                        .buttonStyle(.bordered)
                        .disabled(!busy.isEmpty)
                    } else if item.deferrable == true {
                        Button("暂缓") {
                            if let id = item.id { onAction("defer", id) }
                        }
                        .buttonStyle(.bordered)
                        .disabled(!busy.isEmpty)
                    }
                    if item.trashable == true {
                        Button("归档到垃圾桶") {
                            if let id = item.id { onAction("trash", id) }
                        }
                        .buttonStyle(.bordered)
                        .tint(.orange)
                        .disabled(!busy.isEmpty)
                    }
                } else {
                    Button("撤销归档") {
                        if let id = item.id { onAction("restore", id) }
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(!busy.isEmpty || item.trashedAt == nil)
                }
            }
            .frame(width: 130)
        }
        .padding(12)
        .background(
            isSelected ? Color.accentColor.opacity(0.08) : Color(nsColor: .controlBackgroundColor).opacity(0.25),
            in: RoundedRectangle(cornerRadius: 8)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .strokeBorder(isSelected ? Color.accentColor.opacity(0.3) : .clear, lineWidth: 0.5)
        )
    }

    private var studentsLabel: String {
        if item.students.isEmpty { return "无关联学生" }
        return item.students.compactMap { $0.name }.joined(separator: "、")
    }

    private func formatTime(_ iso: String?) -> String {
        guard let iso, !iso.isEmpty else { return "" }
        return String(iso.prefix(10))
    }
}
