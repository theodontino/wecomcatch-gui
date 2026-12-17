import AppKit
import ImageIO
import SwiftUI

private struct LibraryEntry: Decodable, Identifiable {
    let id, title, source, category, digest, extraction, snippet: String
    let size, active, copies, versions, saved, visual: Int
}

private struct LibraryPage: Decodable {
    let items: [LibraryEntry]
    let state: String
    let totalMatches, done, total, errors, groupsCount, duplicateBytes: Int
}

private struct LibraryResponse: Decodable {
    let path: String?
    let matches: [LocalFileChatMatch]?
}

struct LibraryView: View {
    @Environment(AppModel.self) private var appModel
    @State private var page: LibraryPage?
    @State private var query = ""
    @State private var mode = "all"
    @State private var reference = ""
    @State private var offset = 0
    @State private var selection: String?
    @State private var sources = [LocalFileChatMatch]()
    @State private var note = ""
    @State private var busy = false
    @State private var requestID = UUID()
    @State private var reminder = false
    @State private var preview: CGImage?
    let onOpen: (String, String) -> Void

    private var selected: LibraryEntry? { page?.items.first { $0.id == selection } }
    private var running: Bool { page?.state == "running" }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                TextField("搜索文件名、文档正文或图片文字", text: $query)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { resetSearch() }
                Button("搜索") { resetSearch() }
                Button(running ? "停止索引" : "更新索引") {
                    act(running ? "stop" : "start")
                }.disabled(busy)
            }
            HStack {
                Picker("筛选", selection: $mode) {
                    Text("全部").tag("all")
                    Text("图片").tag("images")
                    Text("重复").tag("duplicates")
                    Text("版本").tag("versions")
                    Text("已归档").tag("archive")
                }.pickerStyle(.segmented).labelsHidden()
                    .onChange(of: mode) { _, _ in resetSearch() }
                if !reference.isEmpty {
                    Button("退出相似图") { resetSearch() }
                }
            }
            if let page {
                let bytes = ByteCountFormatter.string(fromByteCount: Int64(page.duplicateBytes), countStyle: .file)
                Text("\(stateLabel(page.state)) \(page.done)/\(page.total) · 异常 \(page.errors) · \(page.groupsCount) 组重复，逻辑重复量 \(bytes)（不等于可释放空间）")
                    .font(.caption).foregroundStyle(.secondary)
                if running { ProgressView(value: Double(page.done), total: Double(max(page.total, 1))) }
            }
            if !note.isEmpty { Text(note).font(.callout).foregroundStyle(.secondary) }
            HSplitView {
                VStack {
                    List(page?.items ?? [], selection: $selection) { entry in
                        VStack(alignment: .leading, spacing: 5) {
                            Text(entry.title).lineLimit(1)
                            Text("\(entry.source.hasPrefix("wecom") ? "企微" : "钉钉导出") · \(entry.saved == 1 ? "已归档" : "仅索引") · \(entry.copies) 处 · \(entry.versions) 版")
                                .font(.caption).foregroundStyle(.secondary)
                            if !entry.snippet.isEmpty {
                                Text(entry.snippet).font(.caption).lineLimit(2)
                            }
                        }.tag(entry.id)
                    }
                    .overlay {
                        if page?.items.isEmpty == true {
                            Text(page?.state == "idle" ? "点「更新索引」建立资料库" : "未找到资料")
                                .foregroundStyle(.secondary)
                        }
                    }
                    HStack {
                        Button("上一页") { offset -= 50; reload() }.disabled(offset == 0)
                        Text("\(offset / 50 + 1) 页 · 共 \(page?.totalMatches ?? 0) 项")
                        Button("下一页") { offset += 50; reload() }.disabled(offset + 50 >= (page?.totalMatches ?? 0))
                    }
                }.frame(minWidth: 300)
                ScrollView {
                    if let entry = selected { details(entry) }
                    else { Text("选择资料查看来源。索引只读原件，归档会单独保存副本。").padding() }
                }.frame(minWidth: 360)
            }
        }.padding(.horizontal, 24).padding(.bottom)
        .task {
            await fetch()
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(2))
                if running && !Task.isCancelled { await fetch() }
            }
        }
        .onChange(of: selection) { _, id in
            sources = []
            if let id { act("sources", id: id) }
        }
        .task(id: selection) {
            preview = nil
            guard let item = selected, item.category == "image",
                  let response: LibraryResponse = try? await appModel.apiClient.post(
                    "api/v1/library/action", body: ["action":"locate", "id":item.id]),
                  let path = response.path, !Task.isCancelled else { return }
            let image = await Task.detached(priority: .utility) { () -> CGImage? in
                guard let source = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil)
                else { return nil }
                let options: [CFString: Any] = [
                    kCGImageSourceCreateThumbnailFromImageAlways: true,
                    kCGImageSourceCreateThumbnailWithTransform: true,
                    kCGImageSourceThumbnailMaxPixelSize: 800
                ]
                return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
            }.value
            if !Task.isCancelled && selection == item.id { preview = image }
        }
    }

    private func stateLabel(_ state: String) -> String {
        ["running":"索引中", "partial":"部分完成", "failed":"索引失败", "complete":"已完成",
         "interrupted":"上次中断", "stopped":"已停止", "idle":"未开始"][state] ?? state
    }

    private func details(_ entry: LibraryEntry) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(entry.title).font(.headline).textSelection(.enabled)
            if let preview, entry.category == "image" {
                Image(decorative: preview, scale: 1).resizable().scaledToFit().frame(maxHeight: 230)
            }
            Text("\(ByteCountFormatter.string(fromByteCount: Int64(entry.size), countStyle: .file)) · SHA-256 \(entry.digest.prefix(12)) · \(entry.active == 1 ? "最近扫描可用" : "原件已离线或更新")")
                .font(.caption)
            if entry.extraction != "text" {
                Text(["partial":"仅提取部分内容", "failed":"内容提取失败，可更新索引重试"][entry.extraction] ?? "仅文件信息")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Text(entry.snippet).textSelection(.enabled)
            HStack {
                Button(entry.saved == 1 ? "显示归档" : "显示原件") { act("locate", id: entry.id) }
                if entry.saved == 0 {
                    Button("归档此版本") { act("archive", id: entry.id) }.disabled(entry.active == 0)
                }
                Button("添加提醒") { reminder = true }
                    .sheet(isPresented: $reminder) {
                        VStack {
                            WorkRemindersView(source: "file:" + entry.digest)
                            Button("关闭") { reminder = false }.padding()
                        }.frame(width: 490, height: 370)
                    }
            }.disabled(busy)
            if entry.visual == 1 {
                Button("按视觉相似度排列其他图片") {
                    reference = entry.id
                    query = ""
                    offset = 0
                    reload()
                }
            }
            Divider()
            Text("来源核对").font(.headline)
            if sources.isEmpty { Text("暂无匹配消息").foregroundStyle(.secondary) }
            ForEach(sources) { m in
                VStack(alignment: .leading, spacing: 6) {
                    Text(m.conversationTitle ?? "未命名会话").bold()
                    Text(m.matchConfidence == "collected" ? "补抓记录" : m.matchConfidence == "time_window_inferred" ? "图片时间接近 · 不足以确认身份" : "文件名提及")
                        .font(.caption).foregroundStyle(.secondary)
                    Text(m.sentAt ?? m.timeContext ?? "")
                    Text(m.content ?? "").lineLimit(3)
                    HStack {
                        if !m.messageId.hasPrefix("live-") {
                            Button("定位") { onOpen(m.conversationId, m.messageId) }
                        }
                        if m.decision == "confirm" || m.decision == "exclude" {
                            Text(m.decision == "confirm" ? "已确认" : "已排除")
                            Button("撤回") { act("reset", id: entry.id, match: m) }
                        } else {
                            Button("确认") { act("confirm", id: entry.id, match: m) }
                            Button("排除") { act("exclude", id: entry.id, match: m) }
                        }
                    }.disabled(busy)
                }.font(.callout)
            }
        }.padding().frame(maxWidth: .infinity, alignment: .leading)
    }

    private func resetSearch() {
        offset = 0
        reference = ""
        reload()
    }

    private func reload() { Task { await fetch() } }

    private func fetch() async {
        struct Query: Encodable { let query, view, similar: String; let offset: Int }
        let tag = UUID()
        requestID = tag
        do {
            let result: LibraryPage = try await appModel.apiClient.post("api/v1/library/search",
                body: Query(query: query, view: mode, similar: reference, offset: offset))
            guard tag == requestID else { return }
            page = result
            if selected == nil { selection = nil }
        } catch {
            if !Task.isCancelled { note = "资料库读取失败，请检查服务或刷新索引。" }
        }
    }

    private func act(_ action: String, id: String = "", match: LocalFileChatMatch? = nil) {
        Task {
            if action != "sources" { busy = true }
            defer { if action != "sources" { busy = false } }
            do {
                let result: LibraryResponse = try await appModel.apiClient.post("api/v1/library/action",
                    body: ["action":action, "id":id, "conversation":match?.conversationId ?? "", "message":match?.messageId ?? ""])
                if let matches = result.matches {
                    if selection == id { sources = matches }
                } else if action == "locate", let path = result.path {
                    NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
                } else {
                    note = action == "archive" ? "此版本已独立归档。" : ""
                    await fetch()
                }
            } catch {
                if !Task.isCancelled { note = "操作未完成，请检查原件和索引状态。" }
            }
        }
    }
}
