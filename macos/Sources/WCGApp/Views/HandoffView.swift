// HandoffView.swift - Student Track 中转仓库页
// 展示待发布候选、待确认修订、已发布证据包；支持单条与批量发布

import SwiftUI

struct HandoffView: View {
    @Environment(AppModel.self) private var appModel
    var notify: (String) -> Void

    @State private var data: HandoffResponse?
    @State private var loading: Bool = true
    @State private var publishing: Bool = false
    @State private var publishingId: String? = nil
    @State private var selectedRevisionIDs: Set<String> = []
    @State private var revisionBatchCompleted: Int = 0
    @State private var revisionBatchTotal: Int = 0
    @State private var detailReference: HandoffConversationReference?
    @State private var loadError: String?

    private var snapshotWritable: Bool {
        HandoffSnapshotPolicy.isWritable(
            hasConfirmedSnapshot: data != nil,
            isLoading: loading,
            errorMessage: loadError
        )
    }

    private var publishableReadyIDs: [String] {
        HandoffSnapshotPolicy.publishableReadyIDs(
            data?.readyItems.map(\.id) ?? [],
            hasConfirmedSnapshot: data != nil,
            isLoading: loading,
            errorMessage: loadError,
            limit: 200
        )
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                let readyCount = data?.readyItems.count ?? 0
                PageHeader(
                    eyebrow: "离线转交",
                    title: "Student Track 中转仓库",
                    description: "WCC 只写入经过筛选的证据包；Student Track 可在 WCC 关闭后继续读取并写回安全回执。",
                    action: AnyView(
                        Button {
                            Task { await publishAll() }
                        } label: {
                            if publishing {
                                ProgressView().controlSize(.small).tint(.white)
                                Text("正在发布…")
                            } else {
                                Text(readyCount > 0 ? "发布本批（最多 200，\(readyCount)）" : "暂无待转交")
                            }
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(
                            !snapshotWritable || publishing || publishingId != nil || readyCount == 0
                        )
                    )
                )

                if let loadError {
                    CoreLoadFailureCard(title: "中转包状态读取失败", message: loadError) {
                        Task { await refresh() }
                    }
                }

                if loading && data == nil {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small)
                        Text("正在加载中转仓库…").foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(40)
                } else if let data {
                    readyItemsSection(data)
                    if !data.revisionCandidates.isEmpty {
                        revisionSection(data)
                    }
                    if !data.packages.isEmpty {
                        publishedSection(data)
                    }
                }
            }
            .padding(24)
        }
        .task {
            await refresh()
        }
        .sheet(item: $detailReference) { reference in
            HandoffConversationDetailView(reference: reference)
                .environment(appModel)
        }
    }

    /// 待发布候选表
    @ViewBuilder
    private func readyItemsSection(_ data: HandoffResponse) -> some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("共享目录").font(.caption).foregroundStyle(.secondary).textCase(.uppercase)
                        Text("待发布候选").font(.headline)
                    }
                    Spacer()
                    Text("LLM 初筛后可直接发布到中转目录")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                HStack(spacing: 16) {
                    Label("\(data.readyItems.count)", systemImage: "tray").font(.caption)
                    Label("\(data.packages.count)", systemImage: "checkmark.circle").font(.caption)
                    Pill(text: "v1 文件协议", tone: .blue)
                    Spacer()
                }

                if data.readyItems.isEmpty && data.packages.isEmpty {
                    EmptyState(
                        title: "中转仓库为空",
                        body: "处理流水线完成初筛后，待发布候选会出现在这里。"
                    )
                } else if !data.readyItems.isEmpty {
                    ReadyItemsTable(
                        items: data.readyItems,
                        publishingId: publishingId,
                        publishing: publishing,
                        mutationsEnabled: snapshotWritable,
                        onPublish: { id in
                            Task { await publishOne(id: id) }
                        },
                        onViewConversation: { item in
                            showConversation(
                                id: item.conversationId,
                                title: item.conversationTitle,
                                context: "待发布候选 · \(item.messageCount ?? 0) 条消息"
                            )
                        }
                    )
                }
            }
        }
    }

    /// 待确认修订表
    @ViewBuilder
    private func revisionSection(_ data: HandoffResponse) -> some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("受控纠错").font(.caption).foregroundStyle(.secondary).textCase(.uppercase)
                        Text("待确认修订").font(.headline)
                    }
                    Spacer()
                    Pill(
                        text: (data.revisionCapabilityReady ?? false) ? "ST 能力已确认" : "等待新鲜 ST 目录能力",
                        tone: (data.revisionCapabilityReady ?? false) ? .green : .amber
                    )
                }

                HStack(spacing: 8) {
                    Toggle(isOn: Binding(
                        get: {
                            !data.revisionCandidates.isEmpty
                                && selectedRevisionIDs.count == data.revisionCandidates.count
                        },
                        set: { isSelected in
                            selectedRevisionIDs = isSelected
                                ? Set(data.revisionCandidates.map(\.packageId))
                                : []
                        }
                    )) {
                        Text("已选 \(selectedRevisionIDs.count) / \(data.revisionCandidates.count)")
                            .font(.caption)
                    }
                    .toggleStyle(.checkbox)
                    .disabled(!snapshotWritable)

                    Spacer()

                    if revisionBatchTotal > 0 && publishing {
                        Text("批量发布 \(revisionBatchCompleted) / \(revisionBatchTotal)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Button("批量确认发布（\(selectedRevisionIDs.count)）") {
                        Task { await publishSelectedRevisions() }
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(
                        !snapshotWritable
                            || !(data.revisionCapabilityReady ?? false)
                            || selectedRevisionIDs.isEmpty
                            || publishing
                            || publishingId != nil
                    )
                }

                Text("修订沿用 handoff v1，只使用 .r2、.r3 递增 ID。发布前会再次核对证据指纹；证据变化时必须重新确认。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)

                RevisionTable(
                    items: data.revisionCandidates,
                    capabilityReady: data.revisionCapabilityReady ?? false,
                    publishingId: publishingId,
                    publishing: publishing,
                    mutationsEnabled: snapshotWritable,
                    selectedIDs: selectedRevisionIDs,
                    onPublish: { candidate in
                        Task { await publishRevision(candidate) }
                    },
                    onToggleSelection: { id, isSelected in
                        if isSelected {
                            selectedRevisionIDs.insert(id)
                        } else {
                            selectedRevisionIDs.remove(id)
                        }
                    },
                    onViewConversation: { candidate in
                        showConversation(
                            id: candidate.conversationId,
                            title: candidate.conversationTitle,
                            context: "待确认修订 · \(candidate.packageId)"
                        )
                    }
                )
            }
        }
    }

    /// 已发布证据包表
    @ViewBuilder
    private func publishedSection(_ data: HandoffResponse) -> some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("共享目录").font(.caption).foregroundStyle(.secondary).textCase(.uppercase)
                        Text("已发布证据包").font(.headline)
                    }
                    Spacer()
                    Button {
                        Task { await refresh() }
                    } label: {
                        Text("刷新回执")
                    }
                    .buttonStyle(.bordered)
                }

                Text("目录由配置项 WECOMCATCH_ST_EXCHANGE_ROOT 指定。WCC 不移动、不覆盖、不删除已发布文件。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)

                PublishedTable(
                    packages: data.packages,
                    onViewConversation: { item in
                        showConversation(
                            id: item.conversationId,
                            title: item.conversationTitle,
                            context: "已发布证据包 · \(item.messageCount ?? 0) 条消息"
                        )
                    }
                )
            }
        }
    }

    /// 拉取中转仓库状态
    private func refresh() async {
        await MainActor.run { loading = true }
        do {
            let response = try await appModel.apiClient.fetchHandoff()
            await MainActor.run {
                data = response
                loadError = nil
                let available = Set(response.revisionCandidates.map(\.packageId))
                selectedRevisionIDs = selectedRevisionIDs.intersection(available)
                loading = false
            }
        } catch {
            await MainActor.run {
                loadError = error.localizedDescription
                loading = false
            }
            notify(error.localizedDescription)
        }
    }

    /// 批量发布全部就绪片段
    private func publishAll() async {
        let readyIDs = publishableReadyIDs
        guard snapshotWritable, !publishing, publishingId == nil, !readyIDs.isEmpty else { return }
        await MainActor.run { publishing = true }
        do {
            let result = try await appModel.apiClient.publishHandoff(
                segmentIds: readyIDs,
                limit: readyIDs.count
            )
            var message = "已发布 \(result.published) 项"
            if result.duplicates > 0 { message += "，跳过重复 \(result.duplicates) 项" }
            if result.failed > 0 { message += "，失败 \(result.failed) 项" }
            notify(message)
            await refresh()
        } catch {
            notify(error.localizedDescription)
        }
        await MainActor.run { publishing = false }
    }

    /// 发布单条片段
    private func publishOne(id: String) async {
        guard snapshotWritable, !publishing, publishingId == nil else { return }
        await MainActor.run { publishingId = id }
        do {
            let result = try await appModel.apiClient.publishHandoffSegment(segmentId: id)
            notify(result.status == "duplicate" ? "已发布（重复跳过）" : "发布成功")
            await refresh()
        } catch {
            notify(error.localizedDescription)
        }
        await MainActor.run { publishingId = nil }
    }

    /// 发布修订包
    private func publishRevision(_ candidate: HandoffRevisionCandidate) async {
        guard snapshotWritable, !publishing, publishingId == nil else { return }
        let packageId = candidate.packageId
        let fingerprint = candidate.evidenceFingerprint ?? ""
        await MainActor.run { publishingId = packageId }
        do {
            _ = try await appModel.apiClient.publishHandoffRevision(
                packageId: packageId,
                evidenceFingerprint: fingerprint
            )
            notify("修订 \(packageId) 已发布；原包和原回执保持不变")
            await refresh()
        } catch {
            notify(error.localizedDescription)
        }
        await MainActor.run { publishingId = nil }
    }

    /// 按用户明确勾选的修订逐条确认发布；单条失败会隔离，其余项继续。
    private func publishSelectedRevisions() async {
        guard snapshotWritable, !publishing, publishingId == nil, let data else { return }
        let candidates = data.revisionCandidates.filter { selectedRevisionIDs.contains($0.packageId) }
        guard !candidates.isEmpty, data.revisionCapabilityReady ?? false else { return }

        await MainActor.run {
            publishing = true
            revisionBatchCompleted = 0
            revisionBatchTotal = candidates.count
        }

        var published = 0
        var failed = 0
        var firstFailureHint: String?
        for candidate in candidates {
            await MainActor.run { publishingId = candidate.packageId }
            do {
                _ = try await appModel.apiClient.publishHandoffRevision(
                    packageId: candidate.packageId,
                    evidenceFingerprint: candidate.evidenceFingerprint ?? ""
                )
                published += 1
            } catch {
                failed += 1
                if firstFailureHint == nil {
                    firstFailureHint = deliveryFailureHint(
                        error.localizedDescription,
                        code: handoffErrorCode(error)
                    )
                }
            }
            await MainActor.run {
                revisionBatchCompleted += 1
            }
        }

        await MainActor.run {
            publishingId = nil
            publishing = false
            selectedRevisionIDs.removeAll()
        }
        var message = "批量修订完成：已发布 \(published) 项"
        if failed > 0 {
            message += "，\(failed) 项需重新查看"
            if let firstFailureHint { message += "；原因：\(firstFailureHint)" }
        }
        notify(message)
        await refresh()
    }

    private func showConversation(id: String?, title: String?, context: String) {
        guard let id, !id.isEmpty else {
            notify("这条中转记录没有关联的会话证据")
            return
        }
        detailReference = HandoffConversationReference(
            id: id,
            title: title ?? "未命名会话",
            context: context
        )
    }
}

enum HandoffSnapshotPolicy {
    static func isWritable(
        hasConfirmedSnapshot: Bool,
        isLoading: Bool,
        errorMessage: String?
    ) -> Bool {
        hasConfirmedSnapshot
            && !isLoading
            && (errorMessage?.isEmpty ?? true)
    }

    static func publishableReadyIDs(
        _ ids: [String],
        hasConfirmedSnapshot: Bool,
        isLoading: Bool,
        errorMessage: String?,
        limit: Int
    ) -> [String] {
        guard isWritable(
            hasConfirmedSnapshot: hasConfirmedSnapshot,
            isLoading: isLoading,
            errorMessage: errorMessage
        ) else { return [] }
        return Array(ids.prefix(max(0, limit)))
    }
}

private struct HandoffConversationReference: Identifiable {
    let id: String
    let title: String
    let context: String
}

private func handoffErrorCode(_ error: Error) -> String {
    guard let apiError = error as? APIError else { return "" }
    if case let .httpError(_, _, code, _, _, _) = apiError { return code ?? "" }
    return ""
}

// MARK: - 待发布候选表

private struct ReadyItemsTable: View {
    let items: [HandoffReadyItem]
    let publishingId: String?
    let publishing: Bool
    let mutationsEnabled: Bool
    let onPublish: (String) -> Void
    let onViewConversation: (HandoffReadyItem) -> Void

    var body: some View {
        VStack(spacing: 0) {
            // 表头
            header
            Divider()
            ForEach(items, id: \.id) { item in
                row(item)
                Divider()
            }
        }
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.2), in: RoundedRectangle(cornerRadius: 6))
    }

    private var header: some View {
        HStack(spacing: 8) {
            Text("会话").frame(minWidth: 160, alignment: .leading).font(.caption.bold())
            Text("消息").frame(width: 50, alignment: .leading).font(.caption.bold())
            Text("关联学生").frame(minWidth: 120, alignment: .leading).font(.caption.bold())
            Text("判定理由").frame(maxWidth: .infinity, alignment: .leading).font(.caption.bold())
            Text("操作").frame(width: 160, alignment: .trailing).font(.caption.bold())
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
    }

    private func row(_ item: HandoffReadyItem) -> some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                Text(item.conversationTitle ?? "未命名会话").font(.caption.bold()).lineLimit(1)
                Text(item.id).font(.caption2.monospaced()).foregroundStyle(.tertiary).lineLimit(1)
            }
            .frame(minWidth: 160, alignment: .leading)

            Text("\(item.messageCount ?? 0)")
                .font(.caption.monospacedDigit())
                .frame(width: 50, alignment: .leading)

            Text(studentsLabel(item.students))
                .font(.caption)
                .frame(minWidth: 120, alignment: .leading)
                .lineLimit(1)

            HStack(spacing: 4) {
                ForEach((item.reasonCodes ?? []).prefix(2), id: \.self) { code in
                    Pill(text: reasonLabels[code] ?? code, tone: .neutral)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            HStack(spacing: 6) {
                Button("详情") { onViewConversation(item) }
                    .font(.caption)
                    .buttonStyle(.bordered)
                Button {
                    onPublish(item.id)
                } label: {
                    Text(publishingId == item.id ? "发布中…" : "发布")
                        .font(.caption)
                }
                .buttonStyle(.bordered)
                .disabled(!mutationsEnabled || publishing || publishingId != nil)
            }
            .frame(width: 160, alignment: .trailing)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
    }

    private func studentsLabel(_ students: [TriageStudent]?) -> String {
        guard let students, !students.isEmpty else { return "—" }
        return students.compactMap { $0.name }.joined(separator: "、")
    }
}

// MARK: - 修订表

private struct RevisionTable: View {
    let items: [HandoffRevisionCandidate]
    let capabilityReady: Bool
    let publishingId: String?
    let publishing: Bool
    let mutationsEnabled: Bool
    let selectedIDs: Set<String>
    let onPublish: (HandoffRevisionCandidate) -> Void
    let onToggleSelection: (String, Bool) -> Void
    let onViewConversation: (HandoffRevisionCandidate) -> Void

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("勾选修订后可批量确认发布；查看对话只读加载本地归档证据")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Spacer()
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            Divider()
            ForEach(items, id: \.packageId) { item in
                row(item)
                Divider()
            }
        }
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.2), in: RoundedRectangle(cornerRadius: 6))
    }

    private func row(_ item: HandoffRevisionCandidate) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Toggle(isOn: Binding(
                get: { selectedIDs.contains(item.packageId) },
                set: { onToggleSelection(item.packageId, $0) }
            )) {
                EmptyView()
            }
            .toggleStyle(.checkbox)
            .labelsHidden()
            .frame(width: 22)
            .disabled(!mutationsEnabled)

            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 8) {
                    Text(item.packageId).font(.caption.bold()).lineLimit(1)
                    if let revision = item.revisionNumber {
                        Pill(text: "r\(revision)", tone: .blue)
                    }
                    Spacer(minLength: 4)
                    Text(formatTime(item.updatedAt))
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
                Text("对话：\(item.conversationTitle ?? "未命名会话")")
                    .font(.caption)
                    .lineLimit(1)
                Text("来源：\(item.parentPackageId ?? "—") · \(diffSummary(item))")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
            }

            Spacer(minLength: 8)

            VStack(alignment: .trailing, spacing: 5) {
                Button("查看对话") { onViewConversation(item) }
                    .font(.caption)
                    .buttonStyle(.bordered)
                Button {
                    onPublish(item)
                } label: {
                    Text(publishingId == item.packageId ? "发布中…" : "确认并发布")
                        .font(.caption)
                }
                .buttonStyle(.bordered)
                .disabled(
                    !mutationsEnabled || !capabilityReady || publishing || publishingId != nil
                )
            }
            .frame(width: 115, alignment: .trailing)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
    }

    private func diffSummary(_ item: HandoffRevisionCandidate) -> String {
        let previous = item.diffSummary?.previousMessageCount.map(String.init) ?? "—"
        let current = item.diffSummary?.currentMessageCount.map(String.init) ?? "—"
        var parts = ["消息 \(previous) → \(current)"]
        if item.diffSummary?.classificationChanged == true {
            parts.append("分类有变化")
        }
        if item.diffSummary?.timeRangeChanged == true {
            parts.append("时间范围有变化")
        }
        return parts.joined(separator: "；")
    }

    private func formatTime(_ iso: String?) -> String {
        guard let iso, !iso.isEmpty else { return "—" }
        return String(iso.prefix(16)).replacingOccurrences(of: "T", with: " ")
    }
}

// MARK: - 只读会话详情

private struct HandoffConversationDetailView: View {
    @Environment(AppModel.self) private var appModel
    let reference: HandoffConversationReference

    @State private var messages: [Message] = []
    @State private var loading = true
    @State private var errorMessage: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .top, spacing: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("只读对话详情").font(.caption).foregroundStyle(.secondary)
                    Text(reference.title).font(.title3.bold()).lineLimit(2)
                    Text(reference.context).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Pill(text: "不会发送", tone: .green)
            }

            Divider()

            if loading {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("正在加载本地归档证据…").foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, minHeight: 180)
            } else if let errorMessage {
                EmptyState(title: "无法加载会话证据", body: errorMessage)
            } else if messages.isEmpty {
                EmptyState(title: "没有可显示的消息", body: "该会话当前没有已归档的消息证据。")
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 8) {
                        ForEach(messages, id: \.id) { message in
                            HandoffMessageRow(message: message)
                        }
                    }
                }
            }
        }
        .padding(20)
        .frame(minWidth: 620, minHeight: 460)
        .task(id: reference.id) {
            await loadMessages()
        }
    }

    private func loadMessages() async {
        await MainActor.run {
            loading = true
            errorMessage = nil
            messages = []
        }
        do {
            let result = try await appModel.apiClient.fetchMessages(
                conversationId: reference.id,
                limit: 300
            )
            await MainActor.run {
                messages = result
                loading = false
            }
        } catch {
            await MainActor.run {
                errorMessage = error.localizedDescription
                loading = false
            }
        }
    }
}

private struct HandoffMessageRow: View {
    let message: Message

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8) {
                Text(message.sender ?? "未知发送者").font(.caption.bold())
                let direction = MessageDirection(rawValue: message.direction ?? "")
                Pill(
                    text: direction == .incoming ? "对方" : direction == .outgoing ? "我方" : "未知",
                    tone: direction == .incoming ? .blue : direction == .outgoing ? .neutral : .amber
                )
                Spacer()
                Text(message.sentAt ?? message.timeContext ?? "—")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
            Text(message.content ?? "（无正文）")
                .font(.body)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
            Text(message.id)
                .font(.caption2.monospaced())
                .foregroundStyle(.tertiary)
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.35), in: RoundedRectangle(cornerRadius: 8))
    }
}

// MARK: - 已发布证据包表

private struct PublishedTable: View {
    let packages: [HandoffPackage]
    let onViewConversation: (HandoffPackage) -> Void

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            ForEach(packages, id: \.packageId) { item in
                row(item)
                Divider()
            }
        }
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.2), in: RoundedRectangle(cornerRadius: 6))
    }

    private var header: some View {
        HStack(spacing: 8) {
            Text("会话").frame(minWidth: 180, alignment: .leading).font(.caption.bold())
            Text("消息").frame(width: 50, alignment: .leading).font(.caption.bold())
            Text("ST 回执").frame(width: 200, alignment: .leading).font(.caption.bold())
            Text("发布时间").frame(maxWidth: .infinity, alignment: .leading).font(.caption.bold())
            Text("操作").frame(width: 70, alignment: .trailing).font(.caption.bold())
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
    }

    private func row(_ item: HandoffPackage) -> some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                Text(item.conversationTitle ?? "未命名会话").font(.caption.bold()).lineLimit(1)
                Text(item.packageId).font(.caption2.monospaced()).foregroundStyle(.tertiary).lineLimit(1)
            }
            .frame(minWidth: 180, alignment: .leading)

            Text("\(item.messageCount ?? 0)")
                .font(.caption.monospacedDigit())
                .frame(width: 50, alignment: .leading)

            receiptPill(item.receipt)
                .frame(width: 200, alignment: .leading)

            Text(formatTime(item.producedAt))
                .font(.caption2)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)

            Button("详情") { onViewConversation(item) }
                .font(.caption)
                .buttonStyle(.bordered)
                .frame(width: 70, alignment: .trailing)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
    }

    @ViewBuilder
    private func receiptPill(_ receipt: HandoffReceipt?) -> some View {
        if let receipt, let status = receipt.status {
            switch status {
            case "accepted":
                Pill(text: ReceiptPresentation.label(receipt), tone: .green)
            case "duplicate":
                Pill(text: ReceiptPresentation.label(receipt), tone: .green)
            case "rejected":
                Pill(text: ReceiptPresentation.label(receipt), tone: .amber)
            case "retryable_failure":
                Pill(text: ReceiptPresentation.label(receipt), tone: .amber)
            default:
                Pill(text: status, tone: .neutral)
            }
        } else {
            Pill(text: "等待 ST", tone: .blue)
        }
    }

    private func formatTime(_ iso: String?) -> String {
        guard let iso, !iso.isEmpty else { return "—" }
        return String(iso.prefix(16)).replacingOccurrences(of: "T", with: " ")
    }
}
