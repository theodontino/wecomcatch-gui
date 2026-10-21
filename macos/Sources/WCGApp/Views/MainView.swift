// MainView.swift - 主窗口 NavigationSplitView

import SwiftUI

struct MainView: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        NavigationSplitView {
            SidebarView()
                .navigationSplitViewColumnWidth(min: 220, ideal: 240, max: 280)
                .listStyle(.sidebar)
        } detail: {
            DetailContainer()
        }
    }
}

/// 详情容器：根据当前页面切换内容
struct DetailContainer: View {
    @Environment(AppModel.self) private var appModel
    @AppStorage(ExperimentalToolsPreference.key) private var experimentalToolsEnabled = false

    var body: some View {
        Group {
            if appModel.backendStatus == .unknown || appModel.backendStatus == .recovering {
                BackendRecoveringView()
            } else if appModel.backendStatus == .stopped {
                BackendOfflineView()
            } else if appModel.backendStatus == .error {
                BackendErrorView()
            } else {
                VStack(spacing: 0) {
                    if Bundle.main.object(forInfoDictionaryKey: "WCGPreviewMode") as? Bool == true {
                        Text(Bundle.main.object(forInfoDictionaryKey: "WCGPreviewSyntheticWorkflow") as? Bool == true
                             ? "归档副本＋合成演练 · 写操作仅影响合成候选 · 采集、模型与真实中转停用"
                             : "归档副本试用 · 可检索、阅读与导出复核材料 · 采集、模型和中转写入已停用")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(10)
                            .background(Color.accentColor.opacity(0.08))
                    }
                    // 全局活动条：同步、摘要和流水线任务跨页均可见。
                    GlobalActivityBar(activity: appModel.globalActivity) {
                        appModel.currentPage = appModel.globalActivityDestination
                    }
                    if appModel.currentPage.sidebarRoot == .pipeline {
                        ProcessingNavigationBar()
                    } else if appModel.currentPage != appModel.currentPage.sidebarRoot {
                        RouteContextBar(page: appModel.currentPage) {
                            appModel.currentPage = appModel.currentPage.sidebarRoot
                        }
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
                    .padding(.horizontal, 16)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
            }
        }
        .animation(.easeInOut(duration: 0.2), value: appModel.toastMessage)
    }

    @ViewBuilder
    private var pageView: some View {
        switch appModel.currentPage {
        case .overview:
            WorkspaceHomeView()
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
            if experimentalToolsEnabled {
                SummaryCenterView(notify: { appModel.notify($0) })
            } else {
                ExperimentalToolsDisabledView()
            }
        case .search:
            if experimentalToolsEnabled {
                SummaryCenterView(initialSection: "search", notify: { appModel.notify($0) })
            } else {
                ExperimentalToolsDisabledView()
            }
        case .reports:
            if experimentalToolsEnabled {
                SummaryCenterView(initialSection: "reports", notify: { appModel.notify($0) })
            } else {
                ExperimentalToolsDisabledView()
            }
        case .packages:
            MessagePackagesView()
        case .settings:
            SettingsRootView()
        case .about:
            AboutView()
        }
    }
}

/// 启动与自动恢复期间的安静占位，不要求用户介入。
struct BackendRecoveringView: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        VStack(spacing: 16) {
            ProgressView()
                .controlSize(.large)
            Text(appModel.backendStatus == .recovering ? "正在恢复本机服务" : "正在连接本机服务")
                .font(.title2.bold())
            Text("WCG 会自动完成检查和恢复，无需手动处理后端。")
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// 后端未启动时的提示
struct BackendOfflineView: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        ScrollView {
            VStack(spacing: 16) {
                Image(systemName: "bolt.slash")
                    .font(.system(size: 48))
                    .foregroundStyle(.secondary)
                Text("本机服务未启动")
                    .font(.title2.bold())
                Text(detailMessage)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: 620)
                Button("重试启动") {
                    Task { await appModel.probeBackend() }
                }
                .buttonStyle(.borderedProminent)
            }
            .padding(24)
            .frame(maxWidth: .infinity, minHeight: 560)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var detailMessage: String {
        guard let issue = appModel.backendIssue else {
            return "WCG 无法连接内置的本机 API 服务。可重试一次；不会打开浏览器。"
        }
        return ErrorPresentation.message(code: issue.code.rawValue, rawMessage: issue.message)
    }
}

/// 后端连接异常
struct BackendErrorView: View {
    @Environment(AppModel.self) private var appModel
    @State private var confirmingTermination = false

    var body: some View {
        ScrollView {
        VStack(spacing: 16) {
            Image(systemName: "exclamationmark.triangle")
                .font(.system(size: 48))
                .foregroundStyle(.orange)
            Text(appModel.backendConflict == nil ? "本机服务恢复失败" : "本机端口被占用")
                .font(.title2.bold())
            Text(detailMessage)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: 520)
            HStack(spacing: 10) {
                Button("重试") {
                    Task { await appModel.probeBackend() }
                }
                .buttonStyle(.borderedProminent)

                if appModel.backendConflict != nil {
                    Button("结束冲突进程并重试", role: .destructive) {
                        confirmingTermination = true
                    }
                    .buttonStyle(.bordered)
                }
            }
            if let issue = appModel.backendIssue {
                DisclosureGroup("技术详情") {
                    Text(issue.code.rawValue)
                        .font(.caption.monospaced())
                        .foregroundStyle(.secondary)
                        .padding(.top, 4)
                }
                .frame(maxWidth: 360)
            }
        }
        .padding(24)
        .frame(maxWidth: .infinity, minHeight: 560)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .confirmationDialog(
            "结束这个进程？",
            isPresented: $confirmingTermination,
            titleVisibility: .visible
        ) {
            Button("结束并重新启动 WCG", role: .destructive) {
                Task { await appModel.resolveBackendConflict() }
            }
            Button("取消", role: .cancel) {}
        } message: {
            if let conflict = appModel.backendConflict {
                Text("将向 \(conflict.processName)（PID \(conflict.pid)）发送温和终止请求；WCG 不会强制结束它。")
            }
        }
    }

    private var detailMessage: String {
        if let conflict = appModel.backendConflict {
            return "\(conflict.processName)（PID \(conflict.pid)）正在使用 WCG 的本机端口。确认后可温和结束该进程并重试。"
        }
        guard let issue = appModel.backendIssue else {
            return "WCG 无法连接内置的本机服务。"
        }
        return ErrorPresentation.message(code: issue.code.rawValue, rawMessage: issue.message)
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
