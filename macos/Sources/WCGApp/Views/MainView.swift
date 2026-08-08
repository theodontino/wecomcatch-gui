// MainView.swift - 主窗口 NavigationSplitView

import SwiftUI

struct MainView: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        NavigationSplitView {
            SidebarView()
                .navigationSplitViewColumnWidth(240)
                .listStyle(.sidebar)
        } detail: {
            DetailContainer()
        }
    }
}

/// 详情容器：根据当前页面切换内容
struct DetailContainer: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        Group {
            if appModel.backendStatus == .stopped {
                BackendOfflineView()
            } else if appModel.backendStatus == .error {
                BackendErrorView()
            } else {
                VStack(spacing: 0) {
                    // 全局活动条：点击跳转到处理流水线
                    GlobalActivityBar(activity: appModel.pipelineActivity) {
                        appModel.currentPage = .pipeline
                    }
                    pageView
                }
            }
        }
        .toolbar {
            ToolbarItem(placement: .principal) {
                Text(appModel.currentPage.label)
                    .font(.headline)
            }
        }
        .overlay(alignment: .bottom) {
            // Toast 通知浮层
            if let toast = appModel.toastMessage {
                ToastView(message: toast)
                    .padding(.bottom, 24)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
            }
        }
        .animation(.easeInOut(duration: 0.2), value: appModel.toastMessage)
    }

    @ViewBuilder
    private var pageView: some View {
        switch appModel.currentPage {
        case .overview:
            OverviewView()
        case .pipeline:
            PipelineView(
                notify: { appModel.notify($0) },
                onActivityChange: { appModel.pipelineActivity = $0 }
            )
        case .sync:
            SyncView(notify: { appModel.notify($0) })
        case .conversations:
            ConversationsView()
        case .handoff:
            HandoffView(notify: { appModel.notify($0) })
        case .exceptions:
            ExceptionsView(notify: { appModel.notify($0) })
        case .summaries:
            SummariesView(notify: { appModel.notify($0) })
        case .reports:
            ReportsView()
        case .packages:
            MessagePackagesView()
        case .settings:
            SettingsView()
        case .about:
            AboutView()
        }
    }
}

/// 后端未启动时的提示
struct BackendOfflineView: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: "bolt.slash")
                .font(.system(size: 48))
                .foregroundStyle(.secondary)
            Text("本机服务未启动")
                .font(.title2.bold())
            Text("WCG 无法连接内置的本机 API 服务。可重试一次；不会打开浏览器。")
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
            Button("重试启动") {
                Task { await appModel.probeBackend() }
            }
            .buttonStyle(.borderedProminent)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// 后端连接异常
struct BackendErrorView: View {
    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: "exclamationmark.triangle")
                .font(.system(size: 48))
                .foregroundStyle(.orange)
            Text("连接异常")
                .font(.title2.bold())
            Text("后端返回了非预期的响应，请检查 127.0.0.1:3210 是否正常。")
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// 代码块样式
struct CodeBlock: View {
    let text: String

    var body: some View {
        Text(text)
            .font(.system(.body, design: .monospaced))
            .padding(.horizontal, 16)
            .padding(.vertical, 10)
            .glassBackground(cornerRadius: 8)
    }
}

/// 后续新增页面的安全占位；当前导航不使用它。
struct PlaceholderPage: View {
    let page: Page

    var body: some View {
        VStack(spacing: 12) {
            Image(systemName: page.systemImage)
                .font(.system(size: 40))
                .foregroundStyle(.secondary)
            Text("\(page.label)（待实现）")
                .font(.title3.bold())
            Text("此页面尚未接入当前 SwiftUI 导航。")
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}
