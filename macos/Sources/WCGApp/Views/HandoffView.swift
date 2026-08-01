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
                        .disabled(publishing || publishingId != nil || readyCount == 0)
                    )
                )

                if loading {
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
                        onPublish: { id in
                            Task { await publishOne(id: id) }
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

                Text("修订沿用 handoff v1，只使用 .r2、.r3 递增 ID。发布前会再次核对证据指纹；证据变化时必须重新确认。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)

                RevisionTable(
                    items: data.revisionCandidates,
                    capabilityReady: data.revisionCapabilityReady ?? false,
                    publishingId: publishingId,
                    publishing: publishing,
                    onPublish: { candidate in
                        Task { await publishRevision(candidate) }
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

                PublishedTable(packages: data.packages)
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
                loading = false
            }
        } catch {
            await MainActor.run {
                notify(error.localizedDescription)
                loading = false
            }
        }
    }

    /// 批量发布全部就绪片段
    private func publishAll() async {
        guard !publishing, publishingId == nil else { return }
        await MainActor.run { publishing = true }
        do {
            let result = try await appModel.apiClient.publishHandoff(segmentIds: [], limit: 200)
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
        guard !publishing, publishingId == nil else { return }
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
        guard !publishing, publishingId == nil else { return }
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
}

// MARK: - 待发布候选表

private struct ReadyItemsTable: View {
    let items: [HandoffReadyItem]
    let publishingId: String?
    let publishing: Bool
    let onPublish: (String) -> Void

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
            Text("操作").frame(width: 80, alignment: .trailing).font(.caption.bold())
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

            Button {
                onPublish(item.id)
            } label: {
                Text(publishingId == item.id ? "发布中…" : "发布")
                    .font(.caption)
            }
            .buttonStyle(.bordered)
            .disabled(publishing || publishingId != nil)
            .frame(width: 80, alignment: .trailing)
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
    let onPublish: (HandoffRevisionCandidate) -> Void

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            ForEach(items, id: \.packageId) { item in
                row(item)
                Divider()
            }
        }
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.2), in: RoundedRectangle(cornerRadius: 6))
    }

    private var header: some View {
        HStack(spacing: 8) {
            Text("修订").frame(minWidth: 160, alignment: .leading).font(.caption.bold())
            Text("来源").frame(width: 120, alignment: .leading).font(.caption.bold())
            Text("差异摘要").frame(maxWidth: .infinity, alignment: .leading).font(.caption.bold())
            Text("更新时间").frame(width: 140, alignment: .leading).font(.caption.bold())
            Text("操作").frame(width: 100, alignment: .trailing).font(.caption.bold())
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
    }

    private func row(_ item: HandoffRevisionCandidate) -> some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                Text(item.packageId).font(.caption.bold()).lineLimit(1)
                Text("handoff-evidence-v1").font(.caption2.monospaced()).foregroundStyle(.tertiary)
            }
            .frame(minWidth: 160, alignment: .leading)

            Text(item.parentPackageId ?? "—")
                .font(.caption2.monospaced())
                .frame(width: 120, alignment: .leading)
                .lineLimit(1)

            Text(diffSummary(item))
                .font(.caption)
                .frame(maxWidth: .infinity, alignment: .leading)
                .lineLimit(2)

            Text(formatTime(item.updatedAt))
                .font(.caption2)
                .foregroundStyle(.secondary)
                .frame(width: 140, alignment: .leading)

            Button {
                onPublish(item)
            } label: {
                Text(publishingId == item.packageId ? "发布中…" : "确认并发布")
                    .font(.caption)
            }
            .buttonStyle(.bordered)
            .disabled(!capabilityReady || publishing || publishingId != nil)
            .frame(width: 100, alignment: .trailing)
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

// MARK: - 已发布证据包表

private struct PublishedTable: View {
    let packages: [HandoffPackage]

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
            Text("ST 回执").frame(width: 120, alignment: .leading).font(.caption.bold())
            Text("发布时间").frame(maxWidth: .infinity, alignment: .leading).font(.caption.bold())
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
                .frame(width: 120, alignment: .leading)

            Text(formatTime(item.producedAt))
                .font(.caption2)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
    }

    @ViewBuilder
    private func receiptPill(_ receipt: HandoffReceipt?) -> some View {
        if let receipt, let status = receipt.status {
            switch status {
            case "accepted":
                Pill(text: "已接收", tone: .green)
            case "duplicate":
                Pill(text: "重复已跳过", tone: .green)
            case "rejected":
                Pill(text: "需人工处理", tone: .amber)
            case "retryable_failure":
                Pill(text: "稍后重试", tone: .amber)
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
