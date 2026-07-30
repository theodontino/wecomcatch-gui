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
        .background(WindowAccessor { window in
            // 让窗口透明，Liquid Glass 才能透出桌面
            window.isOpaque = false
            window.backgroundColor = .clear
            window.hasShadow = true
            window.titlebarAppearsTransparent = true
            window.isMovableByWindowBackground = false
        })
    }
}

/// 抓取 NSWindow 以修改原生属性（透明背景等）
struct WindowAccessor: NSViewRepresentable {
    let onChange: (NSWindow) -> Void

    func makeNSView(context: Context) -> NSView {
        let view = NSView()
        DispatchQueue.main.async { [weak view] in
            if let window = view?.window {
                self.onChange(window)
            }
        }
        return view
    }

    func updateNSView(_ nsView: NSView, context: Context) {
        DispatchQueue.main.async {
            if let window = nsView.window {
                self.onChange(window)
            }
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
            .glassBackground(cornerRadius: 8)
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
