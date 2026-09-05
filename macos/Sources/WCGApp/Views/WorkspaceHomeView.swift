import SwiftUI

struct WorkspaceHomeView: View {
    @Environment(AppModel.self) private var appModel
    @State private var isLoading = false
    @State private var loadError: String?

    private var effectiveLoadError: String? {
        loadError ?? appModel.coreLoadError
    }

    private var activeTask: TaskInfo? {
        appModel.backgroundTasks.first {
            $0.isActive && ["sync-start", "export", "roster-gate", "triage-publish"].contains($0.command)
        }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                PageHeader(
                    eyebrow: "本机教师工作台",
                    title: "工作台",
                    description: "这里只展示后端已经确认的归档与任务状态；实验结果不会进入这里。"
                )

                switch CoreLoadDisposition.resolve(
                    isLoading: isLoading,
                    hasContent: appModel.lastOverview != nil,
                    errorMessage: effectiveLoadError
                ) {
                case .loading:
                    WCGCard {
                        HStack(spacing: 10) {
                            ProgressView().controlSize(.small)
                            Text("正在读取核心状态…").foregroundStyle(.secondary)
                        }
                    }
                case .failure(let message):
                    CoreLoadFailureCard(title: "核心状态读取失败", message: message) {
                        Task { await loadCoreState() }
                    }
                case .empty:
                    CoreLoadFailureCard(
                        title: "核心状态尚未就绪",
                        message: "后端没有返回可确认的概览数据。"
                    ) {
                        Task { await loadCoreState() }
                    }
                case .content:
                    if let loadError = effectiveLoadError {
                        AmberBanner(
                            text: "本次刷新失败，继续显示上次确认状态",
                            description: loadError,
                            slim: true
                        )
                    }
                    nextActionCard
                    trustedStatusCard
                }

                WCGCard {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("固定边界").font(.headline)
                        Text("打开工作台只读取本机状态，不会扫描企业微信、调用模型、建立索引、生成报告或发布中转包。")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                        Text("安全模式：不发送消息")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.green)
                    }
                }
            }
            .padding(24)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .task {
            await loadCoreState()
        }
    }

    private var nextActionCard: some View {
        WCGCard {
            HStack(spacing: 16) {
                Image(systemName: activeTask == nil ? "arrow.triangle.2.circlepath" : "clock.arrow.circlepath")
                    .font(.system(size: 32))
                    .foregroundStyle(Color.accentColor)
                VStack(alignment: .leading, spacing: 4) {
                    Text("现在最该做")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(.secondary)
                    if let activeTask {
                        Text("查看正在运行的任务").font(.title3.weight(.semibold))
                        Text(activeTask.phase?.isEmpty == false ? activeTask.phase! : "后端任务正在运行")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                    } else {
                        Text("同步最近变化").font(.title3.weight(.semibold))
                        Text("先检查扫描建议，再由你明确启动同步。")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                    }
                }
                Spacer()
                Button(activeTask == nil ? "前往同步" : "查看任务") {
                    appModel.currentPage = destination(for: activeTask)
                }
                .buttonStyle(.borderedProminent)
            }
        }
    }

    private var trustedStatusCard: some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    Text("可信核心状态").font(.headline)
                    Spacer()
                    Button("刷新") { Task { await loadCoreState() } }
                        .buttonStyle(.bordered)
                        .disabled(isLoading)
                }
                if let overview = appModel.lastOverview {
                    HStack(spacing: 28) {
                        metric("已归档会话", value: String(overview.conversations))
                        metric("已归档消息", value: String(overview.messages))
                        metric("最近同步", value: formatDate(overview.lastSyncAt))
                        metric("安全模式", value: overview.safetyMode == "no_outbound_communication" ? "不发送" : "状态异常")
                        Spacer(minLength: 0)
                    }
                    if let activeTask {
                        Divider()
                        HStack(spacing: 8) {
                            ProgressView(value: activeTask.progress.map { Double($0) / 100.0 })
                                .frame(maxWidth: 180)
                            Text(activeTask.displayTitle)
                                .font(.caption.weight(.semibold))
                            Text(activeTask.phase ?? "运行中")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            Spacer()
                        }
                    }
                }
            }
        }
    }

    private func metric(_ title: String, value: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            Text(value).font(.headline).monospacedDigit()
        }
    }

    private func formatDate(_ value: String?) -> String {
        guard let value, !value.isEmpty else { return "尚无记录" }
        return String(value.prefix(16)).replacingOccurrences(of: "T", with: " ")
    }

    private func destination(for task: TaskInfo?) -> Page {
        guard let task else { return .sync }
        switch task.command {
        case "roster-gate", "triage-publish": return .pipeline
        default: return .sync
        }
    }

    private func loadCoreState() async {
        guard !isLoading else { return }
        isLoading = true
        defer { isLoading = false }
        do {
            try await appModel.refreshCoreOverview()
            loadError = nil
        } catch {
            loadError = error.localizedDescription
        }
    }
}

struct SettingsRootView: View {
    @Environment(AppModel.self) private var appModel
    @AppStorage(ExperimentalToolsPreference.key) private var experimentalToolsEnabled = false

    var body: some View {
        VStack(spacing: 0) {
            SettingsView()
            Divider()
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Toggle("实验工具", isOn: $experimentalToolsEnabled)
                        .toggleStyle(.switch)
                    Text("本机开关，不修改 WCG 配置或协议。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Spacer()
                    if experimentalToolsEnabled {
                        Button("摘要") { appModel.currentPage = .summaries }
                        Button("搜索") { appModel.currentPage = .search }
                        Button("报告") { appModel.currentPage = .reports }
                    }
                    Button("关于 WCG") { appModel.currentPage = .about }
                }
                if experimentalToolsEnabled {
                    Text("实验页面只在你明确操作后调用模型或更新索引；页面加载不会自动调用模型。")
                        .font(.caption2)
                        .foregroundStyle(.orange)
                }
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 10)
            .background(.bar)
        }
    }
}

struct ExperimentalToolsDisabledView: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        VStack(spacing: 12) {
            Image(systemName: "flask")
                .font(.system(size: 40))
                .foregroundStyle(.secondary)
            Text("实验工具默认关闭")
                .font(.title3.bold())
            Text("请在设置底部启用本机实验工具开关。启用本身不会调用模型。")
                .foregroundStyle(.secondary)
            Button("前往设置") { appModel.currentPage = .settings }
                .buttonStyle(.borderedProminent)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}
