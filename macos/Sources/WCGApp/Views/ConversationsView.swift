// ConversationsView.swift - 已归档会话浏览页
// 左右分栏：左侧搜索 + 会话列表，右侧消息流证据

import SwiftUI

struct ConversationsView: View {
    @Environment(AppModel.self) private var appModel

    @State private var conversations: [Conversation] = []
    @State private var selected: Conversation? = nil
    @State private var messages: [Message] = []
    @State private var query: String = ""
    @State private var loadingMessages: Bool = false

    private var filtered: [Conversation] {
        guard !query.isEmpty else { return conversations }
        let lowered = query.lowercased()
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
                    description: "浏览本机保存的会话与消息证据；正文不会进入运行日志。"
                )
            }
            .padding(24)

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
                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 8))
                    .padding(12)

                    List(selection: Binding(
                        get: { selected },
                        set: { newValue in
                            if let conversation = newValue {
                                Task { await openConversation(conversation) }
                            }
                            selected = newValue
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
                        MessagePane(conversation: selected, messages: messages, loading: loadingMessages)
                    } else {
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
            await loadConversations()
        }
    }

    /// 加载会话列表
    private func loadConversations() async {
        do {
            conversations = try await appModel.apiClient.fetchConversations(limit: 250, offset: 0)
        } catch {
            // 静默失败：列表为空已能提示
        }
    }

    /// 选中会话后加载消息流
    private func openConversation(_ conversation: Conversation) async {
        await MainActor.run {
            loadingMessages = true
            messages = []
        }
        do {
            let result = try await appModel.apiClient.fetchMessages(conversationId: conversation.id, limit: 300)
            await MainActor.run {
                messages = result
                loadingMessages = false
            }
        } catch {
            await MainActor.run {
                loadingMessages = false
            }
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
                Pill(text: status, tone: .neutral)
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
    let conversation: Conversation
    let messages: [Message]
    let loading: Bool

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
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 12) {
                        ForEach(messages, id: \.id) { message in
                            MessageRow(message: message)
                        }
                    }
                    .padding(16)
                }
            }
        }
    }
}

/// 单条消息卡片
private struct MessageRow: View {
    let message: Message

    private var senderLabel: String {
        if let sender = message.sender, !sender.isEmpty { return sender }
        if message.direction == "outbound" { return "我方" }
        return "对方"
    }

    private var timeLabel: String {
        if let sentAt = message.sentAt, !sentAt.isEmpty { return sentAt }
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
            }
            Text(message.content ?? "(无正文)")
                .font(.body)
                .fixedSize(horizontal: false, vertical: true)
            Text("证据 ID · \(message.id)")
                .font(.caption2.monospaced())
                .foregroundStyle(.tertiary)
        }
        .padding(10)
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.3), in: RoundedRectangle(cornerRadius: 8))
    }
}
