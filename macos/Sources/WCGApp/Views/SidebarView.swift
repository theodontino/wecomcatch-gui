// SidebarView.swift - 侧边栏导航

import SwiftUI

struct SidebarView: View {
    @Environment(AppModel.self) private var appModel
    @AppStorage("wcc-sidebar-st-expanded") private var stSectionExpanded: Bool = true

    private let corePages: [Page] = [.overview, .conversations]
    private let studentTrackPages: [Page] = [.pipeline, .handoff]
    private let systemPages: [Page] = [.settings]

    var body: some View {
        List(selection: Binding(
            get: { appModel.currentPage.sidebarRoot },
            set: { appModel.currentPage = $0 ?? .overview }
        )) {
            Section("核心 · 企微出口") {
                ForEach(corePages) { page in
                    sidebarRow(page)
                }
            }

            Section("Student Track 集成") {
                DisclosureGroup(
                    stSectionExpanded ? "教学反馈流转" : "教学反馈流转（已收起）",
                    isExpanded: $stSectionExpanded
                ) {
                    ForEach(studentTrackPages) { page in
                        sidebarRow(page)
                    }
                }
            }

            Section("系统") {
                ForEach(systemPages) { page in
                    sidebarRow(page)
                }
            }
        }
        .listStyle(.sidebar)
        .scrollContentBackground(.hidden)

        // 底部状态指示器
        VStack(spacing: 0) {
            Divider()
            HStack(spacing: 8) {
                Circle()
                    .fill(statusColor)
                    .frame(width: 8, height: 8)
                Text(appModel.backendStatus.label)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Spacer()
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 10)
        }
    }

    private func sidebarRow(_ page: Page) -> some View {
        Label(page.sidebarTitle, systemImage: page.sidebarSystemImage)
            .tag(page)
            .accessibilityLabel(page.sidebarTitle)
    }

    private var statusColor: Color {
        switch appModel.backendStatus {
        case .running: .green
        case .stopped: .red
        case .error: .orange
        case .unknown, .recovering: .gray
        }
    }
}

/// 菜单栏常驻视图：后端状态、空闲接管开关、任务进度与一键急停
struct MenuBarView: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        @Bindable var idleSync = appModel.idleSync
        VStack(alignment: .leading, spacing: 10) {
            // 状态头
            HStack(spacing: 8) {
                Circle()
                    .fill(appModel.backendStatus == .running ? .green : .gray)
                    .frame(width: 8, height: 8)
                Text(appModel.backendStatus.label)
                    .font(.headline)
                Spacer()
            }

            // 置顶活动任务进度与操作提示
            if let task = appModel.backgroundTasks.first(where: \.isActive) {
                Divider()
                menuActiveTaskSection(task: task)
            } else if appModel.draftWorkspace.batchBusy {
                Divider()
                menuDraftBusySection
            }

            Divider()
            VStack(alignment: .leading, spacing: 6) {
                Toggle("空闲自动接管更新", isOn: $idleSync.enabled)
                    .toggleStyle(.switch)
                    .font(.caption)
                Text(idleSync.phase.label)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                HStack(spacing: 6) {
                    let syncBusy = appModel.backendStatus != .running
                        || appModel.backgroundTasks.contains(where: {
                            $0.isActive && $0.command == "sync-start"
                        })
                    Button {
                        Task { await appModel.startSync(scanMode: "quick") }
                    } label: {
                        Label("快速同步", systemImage: "bolt.fill")
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                    .disabled(syncBusy)

                    Button {
                        Task { await appModel.startSync(scanMode: "full") }
                    } label: {
                        Label("完整同步", systemImage: "arrow.triangle.2.circlepath")
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .disabled(syncBusy)
                }
                HStack(spacing: 6) {
                    Button(role: .destructive) {
                        Task { await idleSync.emergencyStop() }
                    } label: {
                        Label("一键急停", systemImage: "stop.circle.fill")
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)

                    Button {
                        if AgentSkillClipboard.copyLatestSkill() {
                            appModel.notify("已复制最新 Agent 技能到剪贴板，去聊天框 ⌘V 粘贴即可")
                        }
                    } label: {
                        Label("复制技能", systemImage: "doc.on.clipboard")
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                }

                HStack(spacing: 8) {
                    Toggle(
                        "强制脱敏",
                        isOn: Binding(
                            get: { RedactionPanelController.shared.enabled },
                            set: { value in
                                Task { await RedactionPanelController.shared.setEnabled(value) }
                            }
                        )
                    )
                    .toggleStyle(.switch)
                    .controlSize(.mini)
                    .font(.caption)

                    Spacer()

                    Button {
                        Task { await RedactionPanelController.shared.revealClipboard() }
                    } label: {
                        Label("真名转译", systemImage: "lock.open.display")
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                }
            }

            // 概览摘要（后端在线时显示）
            if appModel.backendStatus == .running, let ov = appModel.lastOverview {
                Divider()
                VStack(alignment: .leading, spacing: 4) {
                    menuRow("会话", "\(ov.conversations)")
                    menuRow("消息", "\(ov.messages)")
                    menuRow("待初筛", "\(ov.pendingTriage)")
                    menuRow("待中转", "\(ov.pendingHandoff)")
                }
                .font(.caption)
            }

            Divider()
            Button("打开主窗口") { focusMainWindow() }
            Button("驾驶舱") { appModel.currentPage = .overview; focusMainWindow() }
            Button("聊天与文件") { appModel.currentPage = .conversations; focusMainWindow() }
            Button("同步与日志") { appModel.currentPage = .sync; focusMainWindow() }
            Button("处理流水线") { appModel.currentPage = .pipeline; focusMainWindow() }
            Button("中转包") { appModel.currentPage = .handoff; focusMainWindow() }
            Divider()
            Button("退出 WCG") { NSApp.terminate(nil) }
                .keyboardShortcut("q")
        }
        .padding(10)
        .frame(minWidth: 260)
    }

    @ViewBuilder
    private func menuActiveTaskSection(task: TaskInfo) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(task.displayTitle)
                    .font(.caption.bold())
                Spacer()
                if let progress = task.progress {
                    Text("\(progress)%")
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(.secondary)
                }
            }
            if task.controlsWeComWindow {
                Text("正在控制企微窗口，请暂勿点击或滚动企微")
                    .font(.caption2.weight(.medium))
                    .foregroundStyle(.orange)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 6))
            }
            if let target = task.currentTargetTitle, !target.isEmpty {
                Text("正在抓取：「\(target)」")
                    .font(.caption)
                    .lineLimit(1)
            }
            if let phase = task.phase, !phase.isEmpty {
                Text(phase)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            if let progress = task.progress {
                ProgressView(value: Double(progress) / 100.0)
                    .progressViewStyle(.linear)
            }
            if let summary = taskCountSummary(task) {
                Text(summary)
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(.secondary)
            }
            HStack(spacing: 6) {
                Button("查看抓取进度") {
                    appModel.currentPage = appModel.globalActivityDestination
                    focusMainWindow()
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
                if task.canStop {
                    Button("安全停止") {
                        Task { _ = await appModel.stopBackgroundTask(task) }
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .tint(.orange)
                }
            }
        }
    }

    private var menuDraftBusySection: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("正在填写反馈草稿")
                .font(.caption.bold())
            Text("正在操作企微输入框，请暂勿点击或切换窗口")
                .font(.caption2)
                .foregroundStyle(.orange)
            if let progress = appModel.draftWorkspace.progressText {
                Text(progress)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
            Button("查看填写进度") {
                appModel.currentPage = .conversations
                focusMainWindow()
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.small)
        }
    }

    private func taskCountSummary(_ task: TaskInfo) -> String? {
        let completed = task.completedCount ?? 0
        let failed = task.failedCount ?? 0
        let total = task.targetCount ?? 0
        guard total > 0 || completed > 0 || failed > 0 else { return nil }
        let base = failed > 0 ? "已完成 \(completed) · 失败隔离 \(failed)" : "已完成 \(completed)"
        return total > 0 ? "\(base) / 共 \(total)" : base
    }

    private func menuRow(_ label: String, _ value: String) -> some View {
        HStack {
            Text(label)
                .foregroundStyle(.secondary)
            Spacer()
            Text(value).monospacedDigit()
        }
    }

    private func focusMainWindow() {
        NSApp.activate(ignoringOtherApps: true)
        if let window = NSApp.windows.first(where: { $0.title.contains("WeComCatch") || $0.title.isEmpty }) {
            window.makeKeyAndOrderFront(nil)
        } else {
            NSApp.windows.first?.makeKeyAndOrderFront(nil)
        }
    }
}
