// SidebarView.swift - 侧边栏导航

import SwiftUI

struct SidebarView: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        List(selection: Binding(
            get: { appModel.currentPage },
            set: { appModel.currentPage = $0 ?? .overview }
        )) {
            Section("工作流") {
                navItem(.overview)
                navItem(.sync)
            }
            Section("证据库") {
                navItem(.conversations)
                navItem(.handoff)
            }
            Section("处理") {
                navItem(.exceptions)
                navItem(.summaries)
                navItem(.reports)
            }
            Section("系统") {
                navItem(.tools)
                navItem(.settings)
                navItem(.about)
            }
        }
        .listStyle(.sidebar)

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

    @ViewBuilder
    private func navItem(_ page: Page) -> some View {
        Label(page.label, systemImage: page.systemImage)
            .tag(page)
    }

    private var statusColor: Color {
        switch appModel.backendStatus {
        case .running: .green
        case .stopped: .red
        case .error: .orange
        case .unknown: .gray
        }
    }
}

/// 菜单栏常驻视图（P2 扩展）
struct MenuBarView: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Circle()
                    .fill(appModel.backendStatus == .running ? .green : .gray)
                    .frame(width: 8, height: 8)
                Text(appModel.backendStatus.label)
            }
            Divider()
            Button("概览") { appModel.currentPage = .overview }
            Button("同步") { appModel.currentPage = .sync }
            Divider()
            Button("退出 WCG") { NSApp.terminate(nil) }
                .keyboardShortcut("q")
        }
        .padding(8)
        .frame(minWidth: 200)
    }
}
