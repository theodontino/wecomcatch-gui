// HarnessCockpitBar.swift - 首页置顶 Harness 状态、空闲接管开关与一键急停控制条

import SwiftUI

struct HarnessCockpitBar: View {
    @Environment(AppModel.self) private var appModel
    @ObservedObject private var redaction = RedactionPanelController.shared

    var body: some View {
        @Bindable var idleSync = appModel.idleSync
        WCGCard {
            HStack(spacing: 16) {
                HStack(spacing: 8) {
                    Circle()
                        .fill(statusColor)
                        .frame(width: 9, height: 9)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("本机 Harness 控制面")
                            .font(.callout.bold())
                        Text("\(appModel.backendStatus.label) · 仅监听 127.0.0.1 · 不发送消息")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }

                Spacer()

                HStack(spacing: 10) {
                    Pill(text: idleSync.phase.label, tone: phaseTone(idleSync.phase))
                    Toggle("空闲自动接管", isOn: $idleSync.enabled)
                        .toggleStyle(.switch)
                        .controlSize(.small)
                        .font(.callout)
                    Toggle(
                        "强制脱敏",
                        isOn: Binding(
                            get: { redaction.enabled },
                            set: { value in Task { await redaction.setEnabled(value) } }
                        )
                    )
                    .toggleStyle(.switch)
                    .controlSize(.small)
                    .font(.callout)
                    .help("开启后外部 Agent 只能看到学生/家长代号，无法通过参数关闭")
                }

                Divider()
                    .frame(height: 22)

                HStack(spacing: 8) {
                    Button {
                        if redaction.clipboardTokenCount > 0 {
                            Task { await redaction.revealClipboard() }
                        } else {
                            redaction.openManualPanel()
                        }
                    } label: {
                        Label(
                            redaction.clipboardTokenCount > 0
                                ? "还原(\(redaction.clipboardTokenCount))"
                                : "真名转译",
                            systemImage: "lock.open.display"
                        )
                    }
                    .buttonStyle(.bordered)
                    .tint(redaction.clipboardTokenCount > 0 ? .green : nil)
                    .controlSize(.small)
                    .help("打开本地真名转译浮窗或一键还原刚复制的代号（快捷键 ⌘⇧U）")

                    Button {
                        if AgentSkillClipboard.copyLatestSkill() {
                            appModel.notify("已复制最新 Agent 技能到剪贴板，去聊天框 ⌘V 粘贴即可")
                        } else {
                            appModel.notify("未能读取内置 Agent 技能说明书")
                        }
                    } label: {
                        Label("复制技能", systemImage: "doc.on.clipboard")
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .help("把最新版 WCG Agent 技能提示词复制到剪贴板，直接贴给 WorkBuddy 等助手")

                    Button {
                        appModel.currentPage = .sync
                    } label: {
                        Label("同步日志", systemImage: "arrow.triangle.2.circlepath")
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)

                    Button(role: .destructive) {
                        Task { await idleSync.emergencyStop() }
                    } label: {
                        Label("一键急停", systemImage: "stop.circle.fill")
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(.red)
                    .controlSize(.small)
                    .help("立即停止当前同步并关闭空闲自动接管（快捷键 ⌘⇧.）")
                }
            }
        }
    }

    private var statusColor: Color {
        switch appModel.backendStatus {
        case .running: .green
        case .stopped: .red
        case .error: .orange
        case .unknown, .recovering: .gray
        }
    }

    private func phaseTone(_ phase: IdleSyncPhase) -> PillTone {
        switch phase {
        case .syncing: .blue
        case .userActive, .coolingDown: .green
        case .yielding, .yieldedToUser, .screenLocked, .wecomNotRunning: .amber
        case .pausedByEmergencyStop: .red
        case .disabled: .neutral
        }
    }
}
