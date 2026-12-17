import AppKit
import SwiftUI

@MainActor
struct WCGIslandBarView: View {
    let appModel: AppModel
    @ObservedObject var overlay: WCGIslandOverlay
    @ObservedObject private var privacy = RedactionPanelController.shared
    @State private var launching = false
    @AppStorage("wcg.agent.startHidden") private var startHidden = false

    private var activeTask: TaskInfo? {
        appModel.backgroundTasks.first(where: \.isActive)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let task = activeTask {
                Button {
                    overlay.toggleExpanded()
                } label: {
                    HStack(spacing: 0) {
                        HStack(spacing: 6) {
                            Circle()
                                .fill(task.controlsWeComWindow ? Color.orange : Color.accentColor)
                                .frame(width: 7, height: 7)
                            Text(WCGIslandPresentation.leftEarLabel(for: task))
                                .lineLimit(1)
                                .truncationMode(.tail)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.leading, 12)

                        if let notch = overlay.notchWidth {
                            Color.clear.frame(width: notch)
                        }

                        HStack(spacing: 5) {
                            Text(overlay.escapeReady && task.controlsWeComWindow ? "Esc 停止" : WCGIslandPresentation.rightEarLabel(for: task))
                                .monospacedDigit()
                            Image(systemName: overlay.expanded ? "chevron.up" : "chevron.down")
                                .font(.system(size: 9, weight: .semibold))
                        }
                        .frame(maxWidth: overlay.notchWidth == nil ? nil : .infinity, alignment: .trailing)
                        .padding(.trailing, 12)
                    }
                    .font(.system(size: 12, weight: .medium))
                    .frame(height: overlay.barHeight)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                if overlay.expanded {
                    expandedCard(for: task)
                }
            } else if appModel.draftWorkspace.batchBusy {
                HStack(spacing: 0) {
                    HStack(spacing: 6) {
                        Circle()
                            .fill(Color.orange)
                            .frame(width: 7, height: 7)
                        Text("填入草稿")
                            .lineLimit(1)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.leading, 12)

                    if let notch = overlay.notchWidth {
                        Color.clear.frame(width: notch)
                    }

                    Text(appModel.draftWorkspace.progressText ?? "勿动企微")
                        .lineLimit(1)
                        .monospacedDigit()
                        .frame(maxWidth: overlay.notchWidth == nil ? nil : .infinity, alignment: .trailing)
                        .padding(.trailing, 12)
                }
                .font(.system(size: 12, weight: .medium))
                .frame(height: overlay.barHeight)
            } else if let live = appModel.agentActivity, live.running {
                Button { overlay.toggleExpanded() } label: {
                    HStack(spacing: 0) {
                        Text(live.ding.running && live.ding.page != nil ? "钉钉 · 第 \(live.ding.page ?? 1) 页" : live.title).frame(maxWidth:.infinity,alignment:.leading)
                        if let width = overlay.notchWidth { Color.clear.frame(width:width) }
                        if overlay.escapeReady { Text("Esc 停止").foregroundStyle(.orange) }
                        Text(live.primary.label).monospacedDigit().frame(maxWidth:.infinity,alignment:.trailing)
                    }.padding(.horizontal,12).frame(height:overlay.barHeight).contentShape(Rectangle())
                }.buttonStyle(.plain)
                if overlay.expanded {
                    VStack(alignment:.leading,spacing:12) {
                        if live.ding.running {
                            Text("钉钉 \(live.ding.label) · 请勿切换会话")
                            if let page = live.ding.page, let budget = live.ding.pageBudget {
                                Text("当前会话第 \(page) 页 · 上限 \(budget) 页").monospacedDigit()
                                if let count = live.ding.historyBreaks, count > 0 {
                                    Text("分段读取中 · 继续翻页 · \(count) 处待核对").font(.caption)
                                }
                            }
                        }
                        if live.library.running { Text("资料索引 \(live.library.label)") }
                        if live.fetch.running { Text("企微补抓 \(live.fetch.label) · 请勿切换窗口") }
                        if live.ding.running || live.fetch.running {
                            Button(overlay.escapeReady ? "停止采集 (Esc)" : "停止采集") { Task { await ArchiveEscape.shared.stop() } }
                        }
                        if live.library.running {
                            Button("安全停止本地任务") { Task { await appModel.stopAgentWork() } }
                        }
                        Button("复制只读 MCP 配置") { appModel.copyMCP() }
                    }.padding()
                }
            } else if let banner = overlay.completionBanner {
                Button {
                    overlay.dismissCompletion()
                } label: {
                    HStack(spacing: 0) {
                        HStack(spacing: 6) {
                            Image(systemName: banner.isSuccess ? "checkmark.circle.fill" : "exclamationmark.circle.fill")
                                .foregroundStyle(banner.isSuccess ? .green : .orange)
                            Text(banner.title)
                                .lineLimit(1)
                                .truncationMode(.tail)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.leading, 12)

                        if let notch = overlay.notchWidth {
                            Color.clear.frame(width: notch)
                        }

                        Text(banner.detail)
                            .lineLimit(1)
                            .foregroundStyle(.white.opacity(0.85))
                            .frame(maxWidth: overlay.notchWidth == nil ? nil : .infinity, alignment: .trailing)
                            .padding(.trailing, 12)
                    }
                    .font(.system(size: 12, weight: .medium))
                    .frame(height: overlay.barHeight)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            } else {
                idleBar
                if overlay.expanded { shortcuts }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .foregroundStyle(.white)
        .tint(.orange)
        .background(
            .black,
            in: UnevenRoundedRectangle(
                bottomLeadingRadius: overlay.expanded ? 18 : 11,
                bottomTrailingRadius: overlay.expanded ? 18 : 11
            )
        )
        .environment(\.colorScheme, .dark)
        .environment(\.locale, Locale(identifier: "zh_CN"))
        .contentShape(Rectangle())
        .onHover { overlay.hover($0) }
    }

    private var idleBar: some View {
        let online = appModel.backendStatus.isOnline
        let pending = appModel.lastOverview?.pendingTriage ?? 0
        return Button { overlay.toggleExpanded() } label: {
            HStack(spacing: 0) {
                HStack(spacing: 5) {
                    Circle().fill(online ? Color.green : .red).frame(width: 6, height: 6)
                    Text("WCG").bold()
                }.frame(maxWidth: .infinity, alignment: .leading)
                if let notch = overlay.notchWidth { Color.clear.frame(width: notch) }
                Text(!online ? "连接" : pending > 0 ? "待审 \(pending)" : "就绪")
                    .lineLimit(1).frame(maxWidth: .infinity, alignment: .trailing)
            }.font(.system(size: 12, weight: .medium))
                .padding(.horizontal, 12).frame(height: overlay.barHeight).contentShape(Rectangle())
        }.buttonStyle(.plain)
    }

    private var shortcuts: some View {
        @Bindable var idle = appModel.idleSync
        return VStack(spacing: 10) {
            HStack {
                Text(appModel.backendStatus.label).font(.headline)
                Spacer()
                if !appModel.backendStatus.isOnline {
                    Button("重新连接") { Task { await appModel.probeBackend() } }
                }
                Button("打开主窗口") { overlay.toggleExpanded(); overlay.openMain?() }
            }
            Grid(horizontalSpacing: 8, verticalSpacing: 8) {
                GridRow {
                    action("企微快速同步", "bolt") { _ = await appModel.startSync(scanMode: "quick") }
                    action("企微完整同步", "arrow.triangle.2.circlepath") { _ = await appModel.startSync(scanMode: "full") }
                }
                GridRow {
                    action("钉钉快速同步", "bubble.left") {
                        try await syncDing("quick", pages: 10)
                    }.disabled(appModel.agentActivity?.ding.enabled != true)
                     .help("需先在下方授权，会切换钉钉会话")
                    action("钉钉完整同步", "arrow.triangle.2.circlepath") {
                        try await syncDing("full", pages: 500)
                    }.disabled(appModel.agentActivity?.ding.enabled != true)
                }
                GridRow {
                    action("钉钉续跑", "arrow.clockwise") {
                        try await syncDing("resume", pages: 500)
                    }.disabled(appModel.agentActivity?.ding.enabled != true || (appModel.agentActivity?.ding.pending ?? 0) == 0)
                    action("更新资料索引", "doc.text.magnifyingglass") {
                        try await start("library/action", ["action":"start"])
                    }
                }
            }.disabled(launching || !appModel.backendStatus.isOnline)
            HStack {
                Button("复制 Skill") { appModel.agentNote = AgentSkillClipboard.copyLatestSkill() ? "已复制 Skill" : "复制失败" }
                Button("复制 MCP") { appModel.copyMCP() }
                Button("真名转译") { Task { await privacy.revealClipboard() } }
            }
            HStack {
                Toggle("强制脱敏", isOn: Binding(get: { privacy.enabled }, set: { value in
                    Task { await privacy.setEnabled(value) }
                }))
                Spacer()
                Toggle("企微空闲同步", isOn: $idle.enabled)
            }.toggleStyle(.switch)
            Divider()
            VStack(alignment: .leading, spacing: 7) {
                Toggle("展开企微记录、按需下载附件", isOn: appModel.fetchGrant)
                    .disabled(appModel.agentActivity == nil)
                if let live = appModel.agentActivity {
                    Toggle("允许钉钉归档 · 当前账号", isOn: Binding(
                        get: { live.ding.enabled == true },
                        set: { value in Task { await appModel.setDingGrant("archive", value) } }))
                    if live.ding.enabled == true {
                        Toggle("钉钉空闲同步 · 当前账号", isOn: Binding(
                            get: { live.ding.idleEnabled == true },
                            set: { value in Task { await appModel.setDingGrant("idle", value) } }))
                            .help("仅在已登录、未锁屏且电脑空闲时快速同步，检测到操作后让权。")
                        Toggle("允许钉钉填入空白草稿 · 不发送", isOn: Binding(
                            get: { live.ding.draftEnabled == true },
                            set: { value in Task { await appModel.setDingGrant("draft", value) } }))
                        Text("钉钉 \(live.ding.done)/\(live.ding.total) · 未读 \(live.ding.unread ?? 0) · 待续 \(live.ding.pending ?? 0) · 失败 \(live.ding.failed ?? 0)")
                            .foregroundStyle(.secondary)
                    }
                }
                Toggle("启动时收起主窗口", isOn: $startHidden)
                Toggle("刘海空闲常驻", isOn: $overlay.persistent)
            }.font(.caption).toggleStyle(.switch).frame(maxWidth: .infinity, alignment: .leading)
            Divider()
            HStack {
                ForEach([Page.overview, .conversations, .sync, .pipeline, .handoff], id: \.self) { page in
                    Button(page.label) {
                        appModel.currentPage = page
                        overlay.toggleExpanded()
                        overlay.openMain?()
                    }.lineLimit(1)
                }
            }
            if let overview = appModel.lastOverview {
                Text("会话 \(overview.conversations) · 消息 \(overview.messages) · 待初筛 \(overview.pendingTriage) · 待中转 \(overview.pendingHandoff)")
                    .font(.caption).foregroundStyle(.secondary)
            }
            HStack {
                Button("退出") { NSApp.terminate(nil) }
                Text(appModel.agentNote.isEmpty ? idle.phase.label : appModel.agentNote)
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                Spacer()
                Button("一键急停") { Task { await idle.emergencyStop() } }.tint(.red)
            }
        }.buttonStyle(.bordered).controlSize(.small).padding(.horizontal, 16).padding(.vertical, 10)
    }

    private func action(_ title: String, _ icon: String, run: @escaping @MainActor () async throws -> Void) -> some View {
        Button {
            launching = true
            appModel.agentNote = ""
            Task { @MainActor in
                defer { launching = false }
                do { try await run() } catch { appModel.agentNote = "启动失败，请检查权限和任务状态" }
            }
        } label: { Label(title, systemImage: icon).frame(maxWidth: .infinity) }
    }

    private func syncDing(_ mode: String, pages: Int) async throws {
        try await start("dingtalk", ["action":"sync", "mode":mode, "pages":pages, "apply":true,
                                      "confirmation":"DING:sync:\(mode):\(pages)"])
    }

    private func start(_ path: String, _ fields: [String: Any]) async throws {
        struct Ack: Decodable { let state: String }
        let _: Ack = try await appModel.apiClient.postIslandAction(path, fields)
        appModel.agentActivity = try await appModel.apiClient.agentActivity()
    }

    @ViewBuilder
    private func expandedCard(for task: TaskInfo) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            if task.controlsWeComWindow {
                Label("正在接管企业微信窗口，请暂勿操作键鼠", systemImage: "exclamationmark.triangle.fill")
                    .font(.caption.weight(.medium))
                    .foregroundStyle(.orange)
            }
            if let phase = task.phase, !phase.isEmpty {
                Text(phase)
                    .font(.caption)
                    .foregroundStyle(.white.opacity(0.8))
                    .lineLimit(1)
            }
            if let progress = task.progress {
                ProgressView(value: Double(progress), total: 100)
                    .progressViewStyle(.linear)
            } else {
                ProgressView()
                    .progressViewStyle(.linear)
            }
            HStack(spacing: 12) {
                if let done = task.completedCount {
                    Text("已完成 \(done)")
                }
                if let left = task.remainingCount {
                    Text("剩余 \(left)")
                }
                if let failed = task.failedCount, failed > 0 {
                    Text("隔离 \(failed)")
                        .foregroundStyle(.orange)
                }
            }
            .font(.caption2.monospacedDigit())
            .foregroundStyle(.white.opacity(0.7))

            HStack(spacing: 8) {
                Button("查看进度") {
                    appModel.currentPage = .sync
                    overlay.openMain?()
                    overlay.toggleExpanded()
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.small)

                if task.canStop {
                    Button("安全停止") {
                        Task { await appModel.stopBackgroundTask(task) }
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                }
            }

            Picker("样式", selection: $overlay.usesIsland) {
                Text("固定在刘海下方").tag(true)
                Text("跟随主屏幕").tag(false)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .controlSize(.small)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
    }
}
