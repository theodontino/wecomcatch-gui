// SyncView.swift - 同步与日志页
// 启动企微增量同步或刷新归档导出，展示 SSE 上报的任务进度

import Foundation
import AppKit
import SwiftUI

struct SyncView: View {
    @Environment(AppModel.self) private var appModel
    var notify: (String) -> Void

    @State private var busy: Bool = false
    @State private var startingCommand: String? = nil
    @State private var refreshingStatus = false
    @State private var recommendation: ScanRecommendation?
    @State private var selectedScanMode: String?
    @State private var refreshingRecommendation = false
    @State private var restoreUnreadEnabled: Bool?
    @State private var taskLoadError: String?
    @State private var recommendationError: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                PageHeader(
                    eyebrow: "工作流",
                    title: "同步与日志",
                    description: "一次只允许一个实例控制企微；任务进度通过本机事件流更新。",
                    action: AnyView(
                        Button {
                            Task { await start(command: "sync-start", scanMode: selectedMode) }
                        } label: {
                            if busy {
                                ProgressView().controlSize(.small).tint(.white)
                                Text("任务运行中…")
                            } else {
                                Text("立即\(selectedMode == "quick" ? "快速" : "完整")同步")
                            }
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(busy)
                    )
                )

                AmberBanner(
                    text: "同步会移动和滚动企微窗口",
                    description: "请保持 Mac 解锁且不要同时手动调整企微窗口。系统不会发送任何消息。"
                )

                IdleSyncControlCard()

                scanModeCard

                if let taskLoadError {
                    CoreLoadFailureCard(title: "任务状态读取失败", message: taskLoadError) {
                        Task { await refreshStatus(showToast: false) }
                    }
                }

                WCGCard {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("实时状态").font(.caption).foregroundStyle(.secondary).textCase(.uppercase)
                                Text("任务与检查点").font(.headline)
                            }
                            Spacer()
                            HStack(spacing: 8) {
                                Button {
                                    Task { await refreshStatus(showToast: true) }
                                } label: {
                                    if refreshingStatus {
                                        ProgressView().controlSize(.small)
                                    }
                                    Text("刷新状态")
                                }
                                .buttonStyle(.bordered)
                                .disabled(refreshingStatus)

                                Button {
                                    Task { await start(command: "export") }
                                } label: {
                                    Text("导出归档")
                                }
                                .buttonStyle(.bordered)
                                .disabled(busy)
                            }
                        }

                        if refreshingStatus && appModel.backgroundTasks.isEmpty {
                            HStack(spacing: 8) {
                                ProgressView().controlSize(.small)
                                Text("正在读取后端任务…").foregroundStyle(.secondary)
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 20)
                        } else if appModel.backgroundTasks.isEmpty && taskLoadError == nil {
                            EmptyState(
                                title: "暂无任务",
                                body: "启动同步后会展示扫描、归档和完成状态。"
                            )
                        } else {
                            VStack(spacing: 8) {
                                ForEach(appModel.backgroundTasks, id: \.id) { task in
                                    TaskRow(
                                        task: task,
                                        recommendationText: taskRecommendationText(task),
                                        onRequestFullScan: task.fullScanRecommended == true
                                            && task.scanMode == "quick"
                                            && !task.isActive
                                            ? { Task { await start(command: "sync-start", scanMode: "full") } }
                                            : nil,
                                        onStop: task.canStop
                                            ? { Task { _ = await appModel.stopBackgroundTask(task) } }
                                            : nil
                                    )
                                }
                            }
                        }
                    }
                }
            }
            .padding(24)
        }
        .task {
            await refreshStatus(showToast: false)
            await refreshRecommendation()
            await refreshOperationSettings()
        }
        .onChange(of: appModel.backgroundTasks) { oldTasks, newTasks in
            busy = newTasks.contains(where: \.isActive)
            let wasActive = oldTasks.contains {
                $0.command == "sync-start" && $0.isActive
            }
            let hasTerminalSync = newTasks.contains {
                $0.command == "sync-start" && !$0.isActive
            }
            if wasActive && hasTerminalSync {
                Task { await refreshRecommendation() }
            }
        }
    }

    /// 页面出现时和用户主动点击时各拉一次权威快照；不做固定轮询。
    private func refreshStatus(showToast: Bool) async {
        guard !refreshingStatus else { return }
        refreshingStatus = true
        let succeeded = await appModel.refreshBackgroundTasks()
        busy = appModel.backgroundTasks.contains(where: \.isActive)
        taskLoadError = succeeded
            ? nil
            : (appModel.coreLoadError ?? "后端没有返回任务状态，请重试。")
        refreshingStatus = false
        if showToast {
            notify(succeeded ? "任务状态已刷新" : "无法刷新任务状态")
        }
    }

    /// 启动一个 CLI 任务（sync-start / export），并立刻刷新本地任务列表
    private var selectedMode: String {
        selectedScanMode ?? recommendation?.recommendedMode ?? "full"
    }

    private var scanModeCard: some View {
        WCGCard {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("扫描方式").font(.headline)
                        Text("快速扫描只观察企微列表前缀；完整扫描才会确认覆盖达到 90% 门槛。")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Spacer()
                    if refreshingRecommendation {
                        ProgressView().controlSize(.small)
                    }
                }
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 10) { scanModeButtons }
                    VStack(spacing: 10) { scanModeButtons }
                }
                if let recommendation {
                    let message = recommendation.fullRequired
                        ? "首次建库必须先完成完整概览扫描"
                        : recommendation.reasons.isEmpty
                            ? "当前建议使用快速增量扫描"
                            : "建议完整扫描：" + recommendation.reasons.map(ScanModePresentation.reasonLabel).joined(separator: "、")
                    VStack(alignment: .leading, spacing: 3) {
                        Text(message)
                            .font(.caption)
                            .foregroundStyle(recommendation.fullRequired || !recommendation.reasons.isEmpty ? .orange : .secondary)
                        if !recommendation.fullRequired && !recommendation.reasons.isEmpty {
                            Text("这是建议，不是强制；你仍可选择快速增量扫描。")
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                    }
                    .fixedSize(horizontal: false, vertical: true)
                } else {
                    Text("建议暂不可用；默认选择完整扫描，但仍可手动选择快速增量。首次建库时后端会安全拒绝快速扫描。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                if let recommendationError {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(recommendationError)
                            .font(.caption2)
                            .foregroundStyle(.orange)
                        Spacer()
                        Button("重试建议") { Task { await refreshRecommendation() } }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                    }
                }
                Divider()
                unreadRestoreStatus
            }
        }
    }

    @ViewBuilder
    private var scanModeButtons: some View {
        scanModeButton(
            mode: "quick",
            title: "快速增量",
            detail: "50 → 100 → 150 → 200",
            systemImage: "bolt"
        )
        scanModeButton(
            mode: "full",
            title: "完整概览",
            detail: "全表概览与覆盖校验",
            systemImage: "rectangle.expand.vertical"
        )
    }

    @ViewBuilder
    private var unreadRestoreStatus: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: restoreUnreadEnabled == true ? "envelope.badge.fill" : "envelope.open")
                .foregroundStyle(restoreUnreadEnabled == true ? Color.green : Color.orange)
            VStack(alignment: .leading, spacing: 2) {
                Text(restoreUnreadEnabled == true ? "扫描后未读恢复已启用" : "扫描后未读恢复未启用")
                    .font(.caption.bold())
                Text(unreadRestoreEnabledDescription)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
            Spacer()
            if restoreUnreadEnabled != true {
                Button("前往设置") {
                    appModel.currentPage = .settings
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
            }
        }
    }

    private var unreadRestoreEnabledDescription: String {
        switch restoreUnreadEnabled {
        case .some(true):
            return "本轮会尝试把扫描前未读的会话恢复为未读；不会发送消息。"
        case .some(false):
            return "本轮不会重新标记未读；启用时需要完成一次独立授权并保存。"
        case .none:
            return "当前授权状态暂不可读；新任务卡会记录本轮实际状态。"
        }
    }

    private func scanModeButton(mode: String, title: String, detail: String, systemImage: String) -> some View {
        let quickUnavailable = !ScanModePresentation.quickIsAvailable(recommendation)
        return Button {
            selectedScanMode = mode
        } label: {
            HStack(spacing: 8) {
                Image(systemName: systemImage)
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(.callout.bold())
                    Text(detail).font(.caption2).foregroundStyle(.secondary)
                }
                Spacer()
                if recommendation?.recommendedMode == mode {
                    Text("建议")
                        .font(.caption2.bold())
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Color.orange.opacity(0.14), in: Capsule())
                        .foregroundStyle(.orange)
                }
                if selectedMode == mode { Image(systemName: "checkmark.circle.fill") }
            }
            .padding(10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
            .background(
                selectedMode == mode ? Color.accentColor.opacity(0.15) : Color.clear,
                in: RoundedRectangle(cornerRadius: 8)
            )
            .overlay {
                RoundedRectangle(cornerRadius: 8)
                    .stroke(
                        selectedMode == mode ? Color.accentColor.opacity(0.55) : Color.secondary.opacity(0.18),
                        lineWidth: 1
                    )
            }
        }
        .buttonStyle(.plain)
        .disabled(mode == "quick" && quickUnavailable)
        .opacity(mode == "quick" && quickUnavailable ? 0.45 : 1)
    }

    private func taskRecommendationText(_ task: TaskInfo) -> String? {
        guard task.fullScanRecommended == true else { return nil }
        return ScanModePresentation.recommendationText(task)
    }

    private func refreshRecommendation() async {
        guard !refreshingRecommendation else { return }
        refreshingRecommendation = true
        do {
            recommendation = try await appModel.apiClient.fetchScanRecommendation()
            recommendationError = nil
        } catch {
            recommendationError = error.localizedDescription
        }
        refreshingRecommendation = false
    }

    private func refreshOperationSettings() async {
        do {
            let settings = try await appModel.apiClient.fetchSettings()
            restoreUnreadEnabled = settings.operations?.restoreUnreadEnabled ?? false
        } catch {
            restoreUnreadEnabled = nil
        }
    }

    private func start(command: String, scanMode: String? = nil) async {
        guard !busy else { return }
        startingCommand = command
        busy = true
        defer { startingCommand = nil }

        do {
            let task = try await appModel.apiClient.startTask(
                command: command,
                scanMode: command == "sync-start" ? (scanMode ?? "full") : nil
            )
            await MainActor.run {
                appModel.backgroundTasks = [task] + appModel.backgroundTasks.filter { $0.id != task.id }
            }
            notify(
                command == "sync-start"
                    ? "\(scanMode == "quick" ? "快速" : "完整")同步任务已启动"
                    : "导出任务已启动"
            )
        } catch {
            notify(error.localizedDescription)
            await MainActor.run {
                busy = appModel.backgroundTasks.contains(where: \.isActive)
            }
        }
    }
}

enum ScanModePresentation {
    static func quickIsAvailable(_ recommendation: ScanRecommendation?) -> Bool {
        recommendation?.fullRequired != true
    }

    static func coverageLabel(_ task: TaskInfo) -> String {
        let ratio: Double? = {
            if let value = task.coverageRatio { return value }
            guard let observed = task.observedRows, let total = task.totalRows, total > 0 else {
                return nil
            }
            return Double(observed) / Double(total)
        }()
        guard let ratio else {
            return task.coverageComplete == true ? "达到覆盖门槛" : "仅观察前缀"
        }
        let percent = percentText(ratio)
        return task.coverageComplete == true ? "覆盖约 \(percent)%（达到 90% 门槛）" : "覆盖约 \(percent)%"
    }

    private static func percentText(_ ratio: Double) -> String {
        let percent = max(0, min(1, ratio)) * 100
        if abs(percent.rounded() - percent) < 0.000_001 {
            return String(Int(percent.rounded()))
        }
        return String(format: "%.1f", percent)
    }

    static func recommendationText(_ task: TaskInfo) -> String {
        let reasons = (task.recommendationReasons ?? []).map(reasonLabel)
        if reasons.isEmpty { return "本次结果建议随后执行完整扫描" }
        return "建议完整扫描：" + reasons.joined(separator: "、")
    }

    static func unreadRestoreLabel(_ task: TaskInfo) -> String? {
        guard task.command == "sync-start" else { return nil }
        switch task.restoreUnreadEnabled {
        case .some(true):
            return "未读恢复：已启用"
        case .some(false):
            return "未读恢复：未启用（本轮不会重新标记未读）"
        case .none:
            return "未读恢复：状态未记录（旧任务）"
        }
    }

    static func reasonLabel(_ reason: String) -> String {
        switch reason {
        case "full_scan_expired": return "完整扫描已超过 24 小时"
        case "quick_scan_count_limit": return "快速扫描已累计 10 次"
        case "quick_scan_limit_reached": return "快速扫描触及 200 行上限"
        case "full_coverage_threshold": return "全表扫描达到 90% 覆盖门槛"
        case "sidebar_scan_reordered": return "会话列表在扫描期间发生变化"
        case "total_row_count_changed": return "企微会话总数发生变化"
        case "new_identity_detected": return "发现新会话身份"
        case "identity_ambiguous", "identity_drift": return "会话身份存在歧义"
        case "conversation_filter_changed": return "会话过滤条件变化"
        case "archive_incomplete", "previous_scan_incomplete": return "上次任务未完整收敛"
        case "queue_not_converging": return "待处理队列未收敛"
        case "archive_status_unavailable": return "归档状态暂不可确认"
        case "recommendation_unavailable": return "扫描建议暂不可确认"
        default: return reason
        }
    }
}

/// 单行任务卡片：状态圆点 + 名称 + phase + 进度条
private struct TaskRow: View {
    let task: TaskInfo
    let recommendationText: String?
    let onRequestFullScan: (() -> Void)?
    let onStop: (() -> Void)?

    private var statusTone: PillTone {
        switch task.status {
        case "failed", "partial", "interrupted", "stopped": return .amber
        case "complete", "completed": return .green
        case "queued", "pending", "running": return .blue
        default: return .neutral
        }
    }

    private var statusColor: Color {
        switch task.status {
        case "failed", "partial", "interrupted", "stopped": return .orange
        case "complete", "completed": return .green
        case "queued", "pending", "running": return .blue
        default: return .secondary
        }
    }

    private var displayName: String { task.displayTitle }

    private var statusLabel: String {
        switch task.status {
        case "queued", "pending": return "等待中"
        case "running": return "运行中"
        case "complete", "completed": return "已完成"
        case "partial": return "已完成，含失败"
        case "failed": return "已停止"
        case "interrupted": return "已中断"
        case "stopped": return "已停止"
        default: return task.status
        }
    }

    private var progressValue: Double? {
        guard let p = task.progress else { return nil }
        return Double(p) / 100.0
    }

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Circle()
                .fill(statusColor)
                .frame(width: 10, height: 10)
                .shadow(color: statusColor.opacity(0.5), radius: 3)
                .padding(.top, 4)

            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .firstTextBaseline) {
                    Text(displayName).font(.body.bold())
                    Spacer()
                    Pill(text: statusLabel, tone: statusTone)
                    if let onStop {
                        Button("安全停止", action: onStop)
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                            .tint(.orange)
                    } else if task.isActive && task.stopRequested == true {
                        Text("正在安全停止…")
                            .font(.caption2)
                            .foregroundStyle(.orange)
                    }
                    if let progress = task.progress {
                        Text("\(progress)%")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(.secondary)
                    }
                }
                if task.isActive, let target = task.currentTargetTitle, !target.isEmpty {
                    Text("正在抓取：「\(target)」")
                        .font(.caption.weight(.medium))
                }
                if task.controlsWeComWindow {
                    Text("同步期间请暂勿手动点击或滚动企业微信窗口")
                        .font(.caption2)
                        .foregroundStyle(.orange)
                }
                if let phase = task.phase, !phase.isEmpty {
                    Text(phase)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if task.command == "sync-start", let scanMode = task.scanMode {
                    let modeLabel = scanMode == "quick" ? "快速增量" : "完整概览"
                    if let observed = task.observedRows, let total = task.totalRows {
                        let coverage = ScanModePresentation.coverageLabel(task)
                        Text("扫描方式：\(modeLabel) · 本次 \(observed) / 总计 \(total) 行 · \(coverage)")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    } else {
                        Text("扫描方式：\(modeLabel)")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                    if let recommendationText {
                        Text(recommendationText)
                            .font(.caption2)
                            .foregroundStyle(.orange)
                        if let onRequestFullScan {
                            Button("一键完整扫描", action: onRequestFullScan)
                                .buttonStyle(.bordered)
                                .controlSize(.small)
                        }
                    }
                }
                if let unreadRestoreLabel = ScanModePresentation.unreadRestoreLabel(task) {
                    Text(unreadRestoreLabel)
                        .font(.caption2)
                        .foregroundStyle(task.restoreUnreadEnabled == false ? .orange : .secondary)
                }
                if ["failed", "partial"].contains(task.status),
                   let error = task.error, !error.isEmpty {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(ErrorPresentation.message(code: task.errorCode, rawMessage: error))
                            .font(.caption)
                            .foregroundStyle(.orange)
                            .fixedSize(horizontal: false, vertical: true)
                        if task.errorCode == "accessibility_permission_required" {
                            Button("打开辅助功能设置") {
                                if let url = URL(
                                    string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
                                ) {
                                    NSWorkspace.shared.open(url)
                                }
                            }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                        }
                    }
                }
                if task.status == "interrupted", task.restartable == true {
                    Text("上次任务已中断，可重新开始；已完成检查点不会自动重放。")
                        .font(.caption)
                        .foregroundStyle(.orange)
                }
                if let completed = task.completedCount,
                   let failed = task.failedCount,
                   completed + failed > 0 {
                    Text("成功 \(completed) · 失败隔离 \(failed) · 已完成项不会重跑")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
                if let startedAt = task.startedAt {
                    Text(formatTime(startedAt))
                        .font(.caption2)
                        .foregroundStyle(.tertiary)
                }
                ProgressBar(value: progressValue, phase: nil)
            }
        }
        .padding(12)
        .background(Color(nsColor: .controlBackgroundColor).opacity(0.3), in: RoundedRectangle(cornerRadius: 8))
    }

    /// ISO 时间字符串截取为可读形式
    private func formatTime(_ iso: String) -> String {
        // 简化处理：取 T 之后的部分，截断到分钟
        if let tIndex = iso.firstIndex(of: "T") {
            let afterT = iso[iso.index(after: tIndex)...]
            return String(afterT.prefix(16)).replacingOccurrences(of: "T", with: " ")
        }
        return iso
    }
}
