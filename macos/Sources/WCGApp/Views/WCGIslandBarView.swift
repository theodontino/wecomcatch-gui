import AppKit
import SwiftUI

@MainActor
struct WCGIslandBarView: View {
    let appModel: AppModel
    @ObservedObject var overlay: WCGIslandOverlay

    private var activeTask: TaskInfo? {
        appModel.backgroundTasks.first(where: \.isActive)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let task = activeTask {
                Button {
                    overlay.toggleExpanded()
                } label: {
                    HStack(spacing: 0) {
                        HStack(spacing: 6) {
                            Circle()
                                .fill(task.controlsWeComWindow ? Color.orange : Color.accentColor)
                                .frame(width: 7, height: 7)
                            Text(WCGIslandPresentation.leftEarLabel(for: task))
                                .lineLimit(1)
                                .truncationMode(.tail)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.leading, 12)

                        if let notch = overlay.notchWidth {
                            Color.clear.frame(width: notch)
                        }

                        HStack(spacing: 5) {
                            Text(WCGIslandPresentation.rightEarLabel(for: task))
                                .monospacedDigit()
                            Image(systemName: overlay.expanded ? "chevron.up" : "chevron.down")
                                .font(.system(size: 9, weight: .semibold))
                        }
                        .frame(maxWidth: overlay.notchWidth == nil ? nil : .infinity, alignment: .trailing)
                        .padding(.trailing, 12)
                    }
                    .font(.system(size: 12, weight: .medium))
                    .frame(height: overlay.barHeight)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                if overlay.expanded {
                    expandedCard(for: task)
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .foregroundStyle(.white)
        .tint(.orange)
        .background(
            .black,
            in: UnevenRoundedRectangle(
                bottomLeadingRadius: overlay.expanded ? 18 : 11,
                bottomTrailingRadius: overlay.expanded ? 18 : 11
            )
        )
        .environment(\.colorScheme, .dark)
        .environment(\.locale, Locale(identifier: "zh_CN"))
    }

    @ViewBuilder
    private func expandedCard(for task: TaskInfo) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            if task.controlsWeComWindow {
                Label("正在接管企业微信窗口，请暂勿操作键鼠", systemImage: "exclamationmark.triangle.fill")
                    .font(.caption.weight(.medium))
                    .foregroundStyle(.orange)
            }
            if let phase = task.phase, !phase.isEmpty {
                Text(phase)
                    .font(.caption)
                    .foregroundStyle(.white.opacity(0.8))
                    .lineLimit(1)
            }
            if let progress = task.progress {
                ProgressView(value: Double(progress), total: 100)
                    .progressViewStyle(.linear)
            } else {
                ProgressView()
                    .progressViewStyle(.linear)
            }
            HStack(spacing: 12) {
                if let done = task.completedCount {
                    Text("已完成 \(done)")
                }
                if let left = task.remainingCount {
                    Text("剩余 \(left)")
                }
                if let failed = task.failedCount, failed > 0 {
                    Text("隔离 \(failed)")
                        .foregroundStyle(.orange)
                }
            }
            .font(.caption2.monospacedDigit())
            .foregroundStyle(.white.opacity(0.7))

            HStack(spacing: 8) {
                Button("查看进度") {
                    appModel.currentPage = .sync
                    NSApp.activate(ignoringOtherApps: true)
                    overlay.expanded = false
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.small)

                if task.canStop {
                    Button("安全停止") {
                        Task { await appModel.stopBackgroundTask(task) }
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                }
            }

            Picker("样式", selection: $overlay.usesIsland) {
                Text("贴在刘海两侧").tag(true)
                Text("挂在菜单栏下面").tag(false)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .controlSize(.small)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
    }
}
