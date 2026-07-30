// MainView.swift - 主窗口 NavigationSplitView

import SwiftUI

struct MainView: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        NavigationSplitView {
            SidebarView()
                .navigationSplitViewColumnWidth(240)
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
                pageView
            }
        }
        .toolbar {
            ToolbarItem(placement: .principal) {
                Text(appModel.currentPage.label)
                    .font(.headline)
            }
        }
    }

    @ViewBuilder
    private var pageView: some View {
        switch appModel.currentPage {
        case .overview:
            OverviewView()
        case .sync:
            PlaceholderPage(page: .sync)
        case .conversations:
            PlaceholderPage(page: .conversations)
        case .handoff:
            PlaceholderPage(page: .handoff)
        case .exceptions:
            PlaceholderPage(page: .exceptions)
        case .summaries:
            PlaceholderPage(page: .summaries)
        case .reports:
            PlaceholderPage(page: .reports)
        case .settings:
            PlaceholderPage(page: .settings)
        case .tools:
            PlaceholderPage(page: .tools)
        case .about:
            PlaceholderPage(page: .about)
        }
    }
}

/// 后端未启动时的提示
struct BackendOfflineView: View {
    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: "bolt.slash")
                .font(.system(size: 48))
                .foregroundStyle(.secondary)
            Text("后端未启动")
                .font(.title2.bold())
            Text("在终端运行以下命令启动 FastAPI 后端：")
                .foregroundStyle(.secondary)
            CodeBlock(text: "make gui")
                .padding(.top, 4)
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
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 8))
    }
}

/// 未实现页面的占位
struct PlaceholderPage: View {
    let page: Page

    var body: some View {
        VStack(spacing: 12) {
            Image(systemName: page.systemImage)
                .font(.system(size: 40))
                .foregroundStyle(.secondary)
            Text("\(page.label)（待实现）")
                .font(.title3.bold())
            Text("此页面将在 P1 阶段实现，参照 React 版翻译。")
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}
