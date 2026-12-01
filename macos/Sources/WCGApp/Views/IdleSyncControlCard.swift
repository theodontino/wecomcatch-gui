import SwiftUI

struct IdleSyncControlCard: View {
    @Environment(AppModel.self) private var appModel

    private var coordinator: IdleSyncCoordinator { appModel.idleSync }
    private let thresholdOptions: [(String, TimeInterval)] = [
        ("60 秒", 60),
        ("90 秒", 90),
        ("3 分钟", 180),
        ("5 分钟", 300),
    ]

    var body: some View {
        @Bindable var coordinator = appModel.idleSync
        WCGCard {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .center, spacing: 10) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("空闲自动接管").font(.caption).foregroundStyle(.secondary)
                        Text("离开电脑时自动快速更新，一动键鼠立刻让权")
                            .font(.headline)
                    }
                    Spacer()
                    Toggle("自动接管", isOn: $coordinator.enabled)
                        .toggleStyle(.switch)
                        .labelsHidden()
                }

                HStack(spacing: 10) {
                    Pill(
                        text: coordinator.phase.label,
                        tone: pillTone(for: coordinator.phase)
                    )
                    Spacer()
                    Picker("空闲触发", selection: $coordinator.idleThresholdSeconds) {
                        ForEach(thresholdOptions, id: \.1) { item in
                            Text(item.0).tag(item.1)
                        }
                    }
                    .pickerStyle(.menu)
                    .frame(width: 140)
                    .disabled(coordinator.activeAutoTaskID != nil)

                    Button(role: .destructive) {
                        Task { await coordinator.emergencyStop() }
                    } label: {
                        Label("一键急停", systemImage: "stop.circle.fill")
                    }
                    .buttonStyle(.bordered)
                }

                if let error = coordinator.lastError {
                    Text("上次自动接管提示：\(error)")
                        .font(.caption)
                        .foregroundStyle(.orange)
                } else {
                    Text("只在屏幕未锁且企业微信运行时触发快速增量更新；不会发送任何消息。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
        }
    }

    private func pillTone(for phase: IdleSyncPhase) -> PillTone {
        switch phase {
        case .syncing: return .blue
        case .yielding, .yieldedToUser, .pausedByEmergencyStop: return .amber
        case .coolingDown: return .green
        case .disabled, .userActive, .screenLocked, .wecomNotRunning: return .neutral
        }
    }
}
