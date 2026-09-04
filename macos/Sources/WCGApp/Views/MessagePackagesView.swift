// MessagePackagesView.swift - 待初筛消息包页
// 展示 WCC 切段输出的候选包，每包可折叠查看消息原文

import SwiftUI

struct MessagePackagesView: View {
    @Environment(AppModel.self) private var appModel

    @State private var data: MessagePackageResponse?
    @State private var loading: Bool = true
    @State private var error: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                PageHeader(
                    eyebrow: "WCC 切段输出",
                    title: "待初筛消息包",
                    description: "按会话和上海时区切段，只做确定性清洗；进入处理流水线后先执行 ST 花名册白名单。"
                )

                AmberBanner(
                    text: "先花名册门控，再轻量模型分流",
                    description: "没有当前在册姓名或确认映射的片段直接归档；命中花名册后，模型只判断是否值得交给 ST，不提取业务字段。",
                    slim: true
                )

                if let error {
                    CoreLoadFailureCard(title: "候选包读取失败", message: error) {
                        Task { await load() }
                    }
                }

                if loading && data == nil {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small)
                        Text("正在加载消息包…").foregroundStyle(.secondary)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(40)
                } else if let data {
                    // 批次信息条：契约版本 + 水位 + 包数
                    HStack(spacing: 16) {
                        Text("等待花名册白名单初筛").font(.caption.bold())
                        Spacer()
                        Pill(text: "契约 \(data.contractVersion)", tone: .blue)
                        Pill(text: "水位 \(data.nextWatermark)", tone: .neutral)
                        Pill(text: "返回 \(data.packages.count) 包", tone: .green)
                    }
                    .padding(10)
                    .background(Color.accentColor.opacity(0.06), in: RoundedRectangle(cornerRadius: 8))

                    if data.packages.isEmpty {
                        EmptyState(
                            title: "当前没有待初筛消息包",
                            body: "完成同步后，新增消息段会显示在这里。"
                        )
                    } else {
                        LazyVStack(spacing: 12) {
                            ForEach(data.packages, id: \.id) { package in
                                PackageCard(package: package)
                            }
                        }
                    }
                }
            }
            .padding(24)
        }
        .task {
            await load()
        }
    }

    private func load() async {
        await MainActor.run { loading = true }
        do {
            let response = try await appModel.apiClient.fetchMessagePackages(
                afterWatermark: 0,
                limit: 100,
                includeLowValue: true
            )
            await MainActor.run {
                data = response
                error = nil
                loading = false
            }
        } catch {
            await MainActor.run {
                self.error = error.localizedDescription
                loading = false
            }
        }
    }
}

/// 单个消息包卡片，可折叠查看原文
private struct PackageCard: View {
    let package: MessagePackage
    @State private var expanded: Bool = false

    private var timeLabel: String {
        guard let start = package.timeRange?.start, !start.isEmpty else { return "时间未知" }
        let truncated = String(start.prefix(16)).replacingOccurrences(of: "T", with: " ")
        return truncated
    }

    private var messageCount: Int {
        package.messages.count
    }

    var body: some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 10) {
                // 头部：会话标题 + 消息数 + 时间
                HStack(alignment: .firstTextBaseline) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(package.conversation.title ?? "未命名会话")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .textCase(.uppercase)
                        Text("\(messageCount) 条消息 · \(timeLabel)")
                            .font(.headline)
                    }
                    Spacer()
                    Pill(text: "待初筛", tone: .neutral)
                }

                // 元信息：包 ID + 分类器 + 归档状态
                HStack(spacing: 8) {
                    Text(package.id)
                        .font(.caption2.monospaced())
                        .foregroundStyle(.secondary)
                    if let classifier = package.classification?.classifier {
                        Pill(text: classifier, tone: .blue)
                    }
                    if let status = package.completeness?.archiveStatus {
                        Pill(text: status, tone: .neutral)
                    }
                }

                // 折叠区：消息原文与 ID
                DisclosureGroup(isExpanded: $expanded) {
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(Array(package.messages.enumerated()), id: \.offset) { _, message in
                            PackageMessageRow(message: message)
                        }
                    }
                    .padding(.top, 4)
                } label: {
                    Text("查看原文与消息 ID")
                        .font(.caption)
                        .foregroundColor(.accentColor)
                }
            }
        }
    }
}

/// 包内单条消息展示
private struct PackageMessageRow: View {
    let message: PackageMessage

    private var senderLabel: String {
        let direction = messageDirectionLabel(message.direction)
        if let sender = message.sender, !sender.isEmpty { return "\(direction) · \(sender)" }
        return direction
    }

    private var timeLabel: String {
        if let sentAt = message.sentAt, !sentAt.isEmpty { return sentAt }
        if let timeContext = message.timeContext, !timeContext.isEmpty { return timeContext }
        return "时间未知"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("\(senderLabel) · \(timeLabel)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Spacer()
                Text(message.id ?? "(无 ID)")
                    .font(.caption2.monospaced())
                    .foregroundStyle(.tertiary)
            }
            Text(message.content ?? "(无正文)")
                .font(.body)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(8)
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.25), in: RoundedRectangle(cornerRadius: 6))
    }
}
