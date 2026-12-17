// LocalFilesView.swift - 本机企微收发文件双向浏览页

import AppKit
import SwiftUI

struct LocalFilesView: View {
    @Environment(AppModel.self) private var appModel
    let onOpenChatMessage: (String, String) -> Void

    private var workspace: LocalFilesWorkspace { appModel.localFilesWorkspace }

    var body: some View {
        @Bindable var files = workspace
        VStack(alignment: .leading, spacing: 12) {
            filterBar(files)
                .padding(.horizontal, 24)

            if let errorMessage = workspace.errorMessage {
                CoreLoadFailureCard(title: "本地文件索引读取失败", message: errorMessage) {
                    workspace.refresh()
                }
                .padding(.horizontal, 24)
            } else if workspace.hasLoaded && !workspace.accessible {
                permissionGuidanceCard
                    .padding(.horizontal, 24)
            }

            HSplitView {
                fileListPane
                    .frame(minWidth: 300)
                fileDetailPane
                    .frame(minWidth: 420)
            }
        }
        .task {
            workspace.ensureLoaded()
        }
    }

    private func filterBar(_ files: LocalFilesWorkspace) -> some View {
        @Bindable var bindable = files
        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                TextField("搜索文件名或关联聊天关键词", text: $bindable.query)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { workspace.refresh() }

                Picker("分类", selection: $bindable.category) {
                    ForEach(LocalFileCategory.allCases) { category in
                        Text(category.label).tag(category)
                    }
                }
                .labelsHidden()
                .frame(width: 110)
                .onChange(of: workspace.category) { _, _ in
                    workspace.refresh()
                }

                Button("搜索") { workspace.refresh() }
                    .buttonStyle(.borderedProminent)
                    .disabled(workspace.isLoading)

                Button("重置") {
                    workspace.query = ""
                    workspace.category = .all
                    workspace.refresh()
                }
                .buttonStyle(.bordered)
                .disabled(workspace.isLoading)
            }

            Text("已发现 \(workspace.totalFiles) 个本机企微文件（仅只读索引，不自动下载或改动文件）")
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }

    private var permissionGuidanceCard: some View {
        WCGCard {
            HStack(spacing: 12) {
                Image(systemName: "lock.shield")
                    .font(.title2)
                    .foregroundStyle(.orange)
                VStack(alignment: .leading, spacing: 4) {
                    Text("尚未获得企微本地文件目录访问权限")
                        .font(.headline)
                    Text("在 macOS「系统设置 → 隐私与安全性 → 完全磁盘访问权限」中勾选 WCG 后，即可双向关联本地收发文件。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Button("打开系统设置") {
                    if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles") {
                        NSWorkspace.shared.open(url)
                    }
                }
                .buttonStyle(.borderedProminent)
            }
        }
    }

    private var fileListPane: some View {
        VStack(spacing: 0) {
            HStack {
                Text("文件列表 · \(workspace.items.count) / \(workspace.totalFiles)")
                    .font(.caption.bold())
                Spacer()
                if workspace.isLoading {
                    ProgressView().controlSize(.small)
                }
            }
            .padding(12)

            List(selection: Binding(
                get: { workspace.selectedID },
                set: { newID in
                    let entry = workspace.items.first { $0.id == newID }
                    workspace.selectFile(entry)
                }
            )) {
                ForEach(workspace.items) { entry in
                    LocalFileRow(entry: entry)
                        .tag(entry.id)
                }
            }
            .listStyle(.plain)

            if workspace.hasLoaded && workspace.items.isEmpty && !workspace.isLoading {
                EmptyState(title: "没有匹配的本地文件", body: "试试换一个文件名关键词或切回「全部」分类。")
                    .padding(12)
            }
        }
    }

    @ViewBuilder
    private var fileDetailPane: some View {
        if let entry = workspace.selectedEntry {
            let detail = workspace.selectedDetail
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    fileHeaderCard(entry.file)
                    chatMatchesSection(
                        status: detail?.matchStatus ?? entry.matchStatus,
                        matches: detail?.chatMatches ?? entry.chatMatches,
                        loading: workspace.isLoadingDetail,
                        error: workspace.detailError
                    )
                }
                .padding(20)
            }
        } else {
            EmptyState(
                title: "选择一个本地文件",
                body: "右侧会显示文件位置、快捷打开按钮，以及它在企业微信聊天中出现的位置与前后文。"
            )
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private func fileHeaderCard(_ file: LocalFileRecord) -> some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .top) {
                    Image(systemName: iconName(for: file.category))
                        .font(.title2)
                        .foregroundStyle(Color.accentColor)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(file.title)
                            .font(.headline)
                            .textSelection(.enabled)
                        Text("\(formatBytes(file.sizeBytes)) · 修改于 \(shortTime(file.modifiedAt))")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                }
                HStack(spacing: 8) {
                    Button {
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: file.path)])
                    } label: {
                        Label("在访达中显示", systemImage: "folder")
                    }
                    .buttonStyle(.borderedProminent)

                    Button {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(file.path, forType: .string)
                        appModel.notify("已复制文件路径")
                    } label: {
                        Label("复制路径", systemImage: "doc.on.doc")
                    }
                    .buttonStyle(.bordered)
                }
            }
        }
    }

    private func chatMatchesSection(
        status: String,
        matches: [LocalFileChatMatch],
        loading: Bool,
        error: String?
    ) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("关联的企微聊天位置")
                    .font(.headline)
                Spacer()
                Pill(text: matchStatusLabel(status), tone: matchStatusTone(status))
            }

            if loading && matches.isEmpty {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("正在检索关联聊天上下文…").font(.caption).foregroundStyle(.secondary)
                }
            } else if let error {
                Text(error).font(.caption).foregroundStyle(.orange)
            } else if matches.isEmpty {
                WCGCard {
                    Text("暂未在已归档聊天中匹配到该文件。若该文件是最近收发的，先执行一次同步即可自动建立双向关联。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            } else {
                ForEach(matches) { match in
                    WCGCard {
                        VStack(alignment: .leading, spacing: 8) {
                            HStack {
                                Text(match.conversationTitle ?? "未命名会话")
                                    .font(.callout.bold())
                                Spacer()
                                Text(shortTime(match.sentAt ?? match.timeContext ?? ""))
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                Button("定位聊天") {
                                    onOpenChatMessage(match.conversationId, match.messageId)
                                }
                                .buttonStyle(.bordered)
                                .controlSize(.small)
                            }
                            if let content = match.content, !content.isEmpty {
                                Text(content)
                                    .font(.callout)
                                    .lineLimit(3)
                                    .textSelection(.enabled)
                            }
                            if let before = match.contextBefore, !before.isEmpty {
                                contextPreview(title: "上文", messages: before)
                            }
                            if let after = match.contextAfter, !after.isEmpty {
                                contextPreview(title: "下文", messages: after)
                            }
                        }
                    }
                }
            }
        }
    }

    private func contextPreview(title: String, messages: [LocalFileChatContextMessage]) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.caption2.bold()).foregroundStyle(.secondary)
            ForEach(messages) { msg in
                if let content = msg.content, !content.isEmpty {
                    Text("\(msg.sender ?? "消息")：\(content)")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                }
            }
        }
        .padding(.top, 2)
    }
}

private struct LocalFileRow: View {
    let entry: LocalFileEntry

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: iconName(for: entry.file.category))
                .foregroundStyle(.secondary)
                .frame(width: 20)
            VStack(alignment: .leading, spacing: 3) {
                Text(entry.file.title)
                    .font(.callout.weight(.medium))
                    .lineLimit(1)
                HStack(spacing: 6) {
                    Text(formatBytes(entry.file.sizeBytes))
                    Text("·")
                    Text(shortTime(entry.file.modifiedAt))
                }
                .font(.caption2)
                .foregroundStyle(.secondary)
            }
            Spacer()
            if entry.matchStatus == "matched" || entry.matchStatus == "ambiguous" {
                Image(systemName: "link.circle.fill")
                    .foregroundStyle(.green)
                    .help("已关联到企微聊天")
            }
        }
        .padding(.vertical, 3)
    }
}

private func iconName(for category: String) -> String {
    switch category {
    case "document": "doc.text"
    case "spreadsheet": "tablecells"
    case "presentation": "rectangle.on.rectangle"
    case "image": "photo"
    case "archive": "archivebox"
    case "video": "film"
    case "audio": "waveform"
    default: "doc"
    }
}

private func formatBytes(_ bytes: Int) -> String {
    ByteCountFormatter.string(fromByteCount: Int64(bytes), countStyle: .file)
}

private func shortTime(_ raw: String) -> String {
    guard raw.count >= 16 else { return raw.isEmpty ? "时间未知" : raw }
    return String(raw.prefix(16)).replacingOccurrences(of: "T", with: " ")
}

private func matchStatusLabel(_ status: String) -> String {
    switch status {
    case "matched": "文件名匹配"
    case "ambiguous": "候选来源 · 待核对"
    case "unmatched_local_only": "仅本地缓存"
    case "archive_unavailable": "尚未归档"
    default: status
    }
}

private func matchStatusTone(_ status: String) -> PillTone {
    switch status {
    case "matched": .green
    case "ambiguous": .blue
    default: .neutral
    }
}
