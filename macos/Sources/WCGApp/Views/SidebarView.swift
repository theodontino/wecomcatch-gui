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

            Divider()
            VStack(alignment: .leading, spacing: 6) {
                Toggle("空闲自动接管更新", isOn: $idleSync.enabled)
                    .toggleStyle(.switch)
                    .font(.caption)
                Text(idleSync.phase.label)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                Button(role: .destructive) {
                    Task { await idleSync.emergencyStop() }
                } label: {
                    Label("一键急停", systemImage: "stop.circle.fill")
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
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

            // 运行中任务
            if let task = appModel.backgroundTasks.first(where: { $0.status == "running" }) {
                Divider()
                VStack(alignment: .leading, spacing: 4) {
                    Text("正在运行")
                        .font(.caption.bold())
                    Text(task.command)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    if let progress = task.progress {
                        ProgressView(value: Double(progress) / 100.0)
                            .progressViewStyle(.linear)
                    }
                }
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
        .frame(minWidth: 220)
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
