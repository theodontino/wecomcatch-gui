// OverviewView.swift - 概览页

import SwiftUI

struct OverviewView: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                // 页面标题
                headerSection

                // Harness 驾驶舱置顶控制条
                HarnessCockpitBar()

                // 指标卡片网格
                if let overview = appModel.lastOverview {
                    metricsGrid(overview)
                    contextSection(overview)
                } else if appModel.backendStatus == .unknown {
                    loadingView
                }

                // 工作流流水线（P1 扩展）
                pipelineSection

                Spacer(minLength: 32)
            }
            .padding(24)
        }
        .task {
            appModel.localFilesWorkspace.ensureLoaded()
        }
    }

    private var headerSection: some View {
        PageHeader(
            eyebrow: "WCG 驾驶舱",
            title: "企业微信本机出口与受控操作",
            description: "本机归档聊天记录与收发文件，供你与 AI 随时检索、双向溯源或受控填草稿；绝不自动发送消息。",
            action: AnyView(
                Button("立即同步") {
                    Task { await appModel.startRecommendedSync() }
                }
                .buttonStyle(.borderedProminent)
            )
        )
    }

    private func metricsGrid(_ overview: OverviewData) -> some View {
        LazyVGrid(columns: [
            GridItem(.flexible(), spacing: 12),
            GridItem(.flexible(), spacing: 12),
            GridItem(.flexible(), spacing: 12),
        ], spacing: 12) {
            MetricCard(
                label: "上次观察到的会话",
                value: overview.scanRecommendation?.lastTotalRows.map(String.init) ?? "—",
                systemImage: "message"
            )
            MetricCard(
                label: "上次侧栏覆盖",
                value: coverageValue(overview.scanRecommendation?.lastCoverageRatio),
                systemImage: "chart.pie"
            )
            MetricCard(label: "消息", value: "\(overview.messages)", systemImage: "text.bubble")
            MetricCard(
                label: "本机企微文件",
                value: appModel.localFilesWorkspace.hasLoaded
                    ? (appModel.localFilesWorkspace.accessible ? "\(appModel.localFilesWorkspace.totalFiles)" : "需权限")
                    : "—",
                systemImage: "doc.on.doc",
                accent: appModel.localFilesWorkspace.hasLoaded && !appModel.localFilesWorkspace.accessible ? .orange : nil
            )
            MetricCard(
                label: "已发布包",
                value: metricValue(overview.messagePackages, available: appModel.dashboardSupplementStatus.handoffLoaded),
                systemImage: "box"
            )
            MetricCard(
                label: "待 LLM",
                value: metricValue(overview.pendingTriage, available: appModel.dashboardSupplementStatus.triageLoaded),
                systemImage: "funnel",
                accent: appModel.dashboardSupplementStatus.triageLoaded && overview.pendingTriage > 0 ? .orange : nil
            )
            MetricCard(
                label: "待中转",
                value: metricValue(overview.pendingHandoff, available: appModel.dashboardSupplementStatus.handoffLoaded),
                systemImage: "paperplane",
                accent: appModel.dashboardSupplementStatus.handoffLoaded && overview.pendingHandoff > 0 ? .blue : nil
            )
            MetricCard(
                label: "异常",
                value: metricValue(overview.openExceptions, available: appModel.dashboardSupplementStatus.exceptionsLoaded),
                systemImage: "exclamationmark.triangle",
                accent: exceptionAccent
            )
        }
    }

    private func metricValue(_ value: Int, available: Bool) -> String {
        available ? "\(value)" : "—"
    }

    private var exceptionAccent: Color? {
        guard appModel.dashboardSupplementStatus.exceptionsLoaded else { return nil }
        switch appModel.dashboardExceptionSummary.level {
        case .blocking: return .red
        case .actionable: return .orange
        case .none: return nil
        }
    }

    private func coverageValue(_ ratio: Double?) -> String {
        guard let ratio else { return "—" }
        return "约 \(Int((max(0, min(1, ratio)) * 100).rounded()))%"
    }

    private func contextSection(_ overview: OverviewData) -> some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("当前运行边界")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .textCase(.uppercase)
                        Text("数据来源与交付")
                            .font(.headline)
                    }
                    Spacer()
                    Pill(text: "只监听 127.0.0.1", tone: .green)
                }

                Divider()

                LazyVGrid(columns: [
                    GridItem(.flexible(), alignment: .leading),
                    GridItem(.flexible(), alignment: .leading),
                ], spacing: 14) {
                    ContextItem(
                        label: "数据源",
                        value: appModel.dashboardContext.sourceID ?? "尚未载入",
                        systemImage: "tray.full"
                    )
                    ContextItem(
                        label: "输出契约",
                        value: "wcc.student-track-file.v1",
                        systemImage: "doc.badge.gearshape"
                    )
                    ContextItem(
                        label: "中转目录",
                        value: appModel.dashboardContext.handoffRoot ?? "尚未载入",
                        systemImage: "folder"
                    )
                    ContextItem(
                        label: "最近同步",
                        value: overview.lastSyncAt.map(shortDateTime) ?? "尚无记录",
                        systemImage: "clock.arrow.circlepath"
                    )
                }

                Text("WCG 只写中转包；Student Track 负责学生匹配、课次绑定和教师复核。草稿能力只填入空白输入框，不包含发送。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private func shortDateTime(_ value: String) -> String {
        String(value.prefix(16)).replacingOccurrences(of: "T", with: " ")
    }

    private var loadingView: some View {
        HStack(spacing: 8) {
            ProgressView().controlSize(.small)
            Text("正在加载概览…")
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity)
        .padding(40)
    }

    private var pipelineSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("工作流")
                .font(.headline)
            HStack(spacing: 0) {
                PipelineStep(
                    number: 1, title: "抓取", systemImage: "arrow.down",
                    state: stepState(conversationsDone: appModel.lastOverview != nil),
                    destination: .sync
                )
                PipelineArrow()
                PipelineStep(
                    number: 2, title: "确定性初筛", systemImage: "funnel",
                    state: stepState(active: appModel.lastOverview?.pendingTriage ?? 0 > 0,
                                     done: (appModel.lastOverview?.pendingHandoff ?? 0) > 0 || (appModel.lastOverview?.pendingTriage ?? 0) > 0),
                    destination: .pipeline
                )
                PipelineArrow()
                PipelineStep(
                    number: 3, title: "LLM 筛选", systemImage: "brain",
                    state: stepState(active: (appModel.lastOverview?.pendingTriage ?? 0) > 0,
                                     done: (appModel.lastOverview?.pendingHandoff ?? 0) > 0),
                    destination: .pipeline
                )
                PipelineArrow()
                PipelineStep(
                    number: 4, title: "异常中心", systemImage: "exclamationmark.triangle",
                    state: (appModel.lastOverview?.openExceptions ?? 0) > 0 ? .active : .idle,
                    destination: .exceptions
                )
                PipelineArrow()
                PipelineStep(
                    number: 5, title: "中转仓库", systemImage: "box.truck",
                    state: stepState(done: (appModel.lastOverview?.messagePackages ?? 0) > 0),
                    destination: .handoff
                )
            }
        }
    }

    /// 推导步骤状态：active 表示有待处理、done 表示已完成、idle 表示未开始
    private func stepState(active: Bool = false, done: Bool = false) -> PipelineStepState {
        if active { return .active }
        if done { return .done }
        return .idle
    }
    private func stepState(conversationsDone: Bool) -> PipelineStepState {
        conversationsDone ? .done : .idle
    }
    private func stepState(done: Bool) -> PipelineStepState {
        done ? .done : .idle
    }
}

private struct ContextItem: View {
    let label: String
    let value: String
    let systemImage: String

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: systemImage)
                .foregroundStyle(.secondary)
                .frame(width: 18)
            VStack(alignment: .leading, spacing: 2) {
                Text(label)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Text(value)
                    .font(.callout)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .help(value)
            }
        }
        .accessibilityElement(children: .combine)
    }
}

/// 指标卡片
struct MetricCard: View {
    let label: String
    let value: String
    let systemImage: String
    var accent: Color?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Image(systemName: systemImage)
                    .foregroundStyle(accent ?? .accentColor)
                Spacer()
            }
            Text(value)
                .font(.system(size: 28, weight: .semibold, design: .rounded))
            Text(label)
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .padding(16)
        .glassBackground(cornerRadius: 12, tint: accent?.opacity(0.15))
    }
}

/// 流水线步骤状态
enum PipelineStepState {
    case idle   // 未开始（灰）
    case active // 有待处理（橙）
    case done   // 已完成（蓝）
}

/// 流水线步骤（可点击跳转到对应页面）
struct PipelineStep: View {
    @Environment(AppModel.self) private var appModel
    let number: Int
    let title: String
    let systemImage: String
    let state: PipelineStepState
    let destination: Page

    init(number: Int, title: String, systemImage: String, state: PipelineStepState, destination: Page) {
        self.number = number
        self.title = title
        self.systemImage = systemImage
        self.state = state
        self.destination = destination
    }

    private var circleColor: Color {
        switch state {
        case .done: .accentColor
        case .active: .orange
        case .idle: Color.secondary.opacity(0.2)
        }
    }
    private var iconColor: Color {
        state == .idle ? .secondary : .white
    }
    private var titleColor: Color {
        switch state {
        case .done, .active: .primary
        case .idle: .secondary
        }
    }

    var body: some View {
        Button {
            appModel.currentPage = destination
        } label: {
            VStack(spacing: 6) {
                ZStack {
                    Circle()
                        .fill(circleColor)
                        .frame(width: 32, height: 32)
                    Image(systemName: systemImage)
                        .font(.system(size: 14))
                        .foregroundStyle(iconColor)
                }
                Text(title)
                    .font(.caption2)
                    .foregroundStyle(titleColor)
            }
            .frame(maxWidth: .infinity)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

struct PipelineArrow: View {
    var body: some View {
        Image(systemName: "chevron.right")
            .font(.caption2)
            .foregroundStyle(.tertiary)
            .frame(width: 16)
    }
}
