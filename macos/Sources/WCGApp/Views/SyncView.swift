// SyncView.swift - 同步与日志页
// 启动企微增量同步或刷新归档导出，展示 SSE 上报的任务进度

import SwiftUI

struct SyncView: View {
    @Environment(AppModel.self) private var appModel
    var notify: (String) -> Void

    @State private var busy: Bool = false
    @State private var startingCommand: String? = nil
    @State private var refreshingStatus = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                PageHeader(
                    eyebrow: "工作流",
                    title: "同步与日志",
                    description: "一次只允许一个实例控制企微；任务进度通过本机事件流更新。",
                    action: AnyView(
                        Button {
                            Task { await start(command: "sync-start") }
                        } label: {
                            if busy {
                                ProgressView().controlSize(.small).tint(.white)
                                Text("任务运行中…")
                            } else {
                                Text("立即同步")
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

                        if appModel.backgroundTasks.isEmpty {
                            EmptyState(
                                title: "暂无任务",
                                body: "启动同步后会展示扫描、归档和完成状态。"
                            )
                        } else {
                            VStack(spacing: 8) {
                                ForEach(appModel.backgroundTasks, id: \.id) { task in
                                    TaskRow(task: task)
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
        }
        .onChange(of: appModel.backgroundTasks) { _, newTasks in
            busy = newTasks.contains { $0.status == "running" }
        }
    }

    /// 页面出现时和用户主动点击时各拉一次权威快照；不做固定轮询。
    private func refreshStatus(showToast: Bool) async {
        guard !refreshingStatus else { return }
        refreshingStatus = true
        let succeeded = await appModel.refreshBackgroundTasks()
        busy = appModel.backgroundTasks.contains { $0.status == "running" }
        refreshingStatus = false
        if showToast {
            notify(succeeded ? "任务状态已刷新" : "无法刷新任务状态")
        }
    }

    /// 启动一个 CLI 任务（sync-start / export），并立刻刷新本地任务列表
    private func start(command: String) async {
        guard !busy else { return }
        startingCommand = command
        busy = true
        defer { startingCommand = nil }

        do {
            let task = try await appModel.apiClient.startTask(command: command)
            await MainActor.run {
                appModel.backgroundTasks = [task] + appModel.backgroundTasks.filter { $0.id != task.id }
            }
            notify(command == "sync-start" ? "同步任务已启动" : "导出任务已启动")
        } catch {
            notify(error.localizedDescription)
            await MainActor.run {
                busy = appModel.backgroundTasks.contains { $0.status == "running" }
            }
        }
    }
}

/// 单行任务卡片：状态圆点 + 名称 + phase + 进度条
private struct TaskRow: View {
    let task: TaskInfo

    private var statusTone: PillTone {
        switch task.status {
        case "failed": return .amber
        case "complete", "completed": return .green
        case "running": return .blue
        default: return .neutral
        }
    }

    private var statusColor: Color {
        switch task.status {
        case "failed": return .orange
        case "complete", "completed": return .green
        case "running": return .blue
        default: return .secondary
        }
    }

    private var displayName: String {
        switch task.command {
        case "sync-start": return "企微增量同步"
        case "export": return "归档文件导出"
        case "summarize-batch": return "增量摘要批次"
        default: return task.command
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
                    Pill(text: task.status, tone: statusTone)
                    if let progress = task.progress {
                        Text("\(progress)%")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(.secondary)
                    }
                }
                if let phase = task.phase, !phase.isEmpty {
                    Text(phase)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if task.status == "failed", let error = task.error, !error.isEmpty {
                    Text(error)
                        .font(.caption)
                        .foregroundStyle(.orange)
                        .lineLimit(3)
                        .fixedSize(horizontal: false, vertical: true)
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
