import AppKit
import CoreGraphics
import Foundation
import Observation

protocol SystemActivityProbing: Sendable {
    func idleSeconds() -> TimeInterval
    func isScreenLocked() -> Bool
    func isWeComRunning() -> Bool
}

struct MacSystemActivityProbe: SystemActivityProbing {
    func idleSeconds() -> TimeInterval {
        let anyInput = CGEventType(rawValue: ~0)!
        return CGEventSource.secondsSinceLastEventType(
            .hidSystemState,
            eventType: anyInput
        )
    }

    func isScreenLocked() -> Bool {
        guard let session = CGSessionCopyCurrentDictionary() as? [String: Any] else {
            return false
        }
        if let locked = session["CGSSessionScreenIsLocked"] as? Bool {
            return locked
        }
        if let locked = session["CGSSessionScreenLocked"] as? Int {
            return locked == 1
        }
        return false
    }

    func isWeComRunning() -> Bool {
        NSWorkspace.shared.runningApplications.contains { app in
            let bundle = app.bundleIdentifier ?? ""
            return bundle == "com.tencent.WeWorkMac" || bundle.contains("WeWork")
        }
    }
}

@MainActor
protocol IdleSyncTaskDriver {
    func startQuickSync() async throws -> TaskInfo
    func stopTask(taskId: String) async throws -> TaskInfo
    func hasActiveBlockingTask() -> Bool
    func activeTaskID() -> String?
}

enum IdleSyncPhase: String, Equatable {
    case disabled
    case userActive
    case screenLocked
    case wecomNotRunning
    case coolingDown
    case syncing
    case yieldedToUser
    case pausedByEmergencyStop

    var label: String {
        switch self {
        case .disabled: return "未开启"
        case .userActive: return "你正在使用电脑，待命中"
        case .screenLocked: return "屏幕已锁定，暂停接管"
        case .wecomNotRunning: return "未检测到企业微信运行"
        case .coolingDown: return "刚完成同步，冷却待命中"
        case .syncing: return "电脑空闲，正在快速更新消息…"
        case .yieldedToUser: return "检测到你回到电脑，已立刻让出控制权"
        case .pausedByEmergencyStop: return "已急停并关闭自动接管"
        }
    }
}

/// 监测本机空闲与锁屏状态：空闲达阈值时发起快速增量同步，用户一动键鼠立刻让权停止。
@Observable
@MainActor
final class IdleSyncCoordinator {
    static let enabledKey = "wcg.idleAutoSync.enabled"
    static let thresholdKey = "wcg.idleAutoSync.thresholdSeconds"

    var enabled: Bool {
        didSet {
            defaults.set(enabled, forKey: Self.enabledKey)
            if enabled {
                if phase == .disabled || phase == .pausedByEmergencyStop {
                    phase = .userActive
                }
                startMonitoring()
            } else {
                stopMonitoring()
                if phase != .pausedByEmergencyStop {
                    phase = .disabled
                }
            }
        }
    }

    var idleThresholdSeconds: TimeInterval {
        didSet {
            let clamped = max(30, min(idleThresholdSeconds, 1800))
            if clamped != idleThresholdSeconds {
                idleThresholdSeconds = clamped
                return
            }
            defaults.set(clamped, forKey: Self.thresholdKey)
        }
    }

    var cooldownSeconds: TimeInterval
    private(set) var phase: IdleSyncPhase = .disabled
    private(set) var lastIdleSeconds: TimeInterval = 0
    private(set) var activeAutoTaskID: String?
    private(set) var lastTriggeredAt: Date?
    private(set) var lastYieldedAt: Date?
    private(set) var lastError: String?

    @ObservationIgnored private let probe: any SystemActivityProbing
    @ObservationIgnored private let driver: any IdleSyncTaskDriver
    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let isPreviewMode: Bool
    @ObservationIgnored nonisolated(unsafe) private var monitorTask: Task<Void, Never>?
    @ObservationIgnored private let yieldIdleCutoff: TimeInterval = 1.5

    deinit {
        monitorTask?.cancel()
    }

    init(
        probe: any SystemActivityProbing = MacSystemActivityProbe(),
        driver: any IdleSyncTaskDriver,
        defaults: UserDefaults = .standard,
        isPreviewMode: Bool = false,
        cooldownSeconds: TimeInterval = 600
    ) {
        self.probe = probe
        self.driver = driver
        self.defaults = defaults
        self.isPreviewMode = isPreviewMode
        self.cooldownSeconds = cooldownSeconds
        let savedThreshold = defaults.double(forKey: Self.thresholdKey)
        self.idleThresholdSeconds = savedThreshold >= 30 ? savedThreshold : 90
        self.enabled = isPreviewMode ? false : defaults.bool(forKey: Self.enabledKey)
        self.phase = self.enabled ? .userActive : .disabled
        if self.enabled {
            startMonitoring()
        }
    }

    func startMonitoring() {
        guard !isPreviewMode, enabled, monitorTask == nil else { return }
        monitorTask = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                await self.evaluateOnce(now: Date())
                let delayNs: UInt64 = self.activeAutoTaskID != nil ? 500_000_000 : 2_000_000_000
                try? await Task.sleep(nanoseconds: delayNs)
            }
        }
    }

    func stopMonitoring() {
        monitorTask?.cancel()
        monitorTask = nil
    }

    func notifyTaskFinished(taskId: String, isSyncTask: Bool = false, now: Date = Date()) {
        if activeAutoTaskID == taskId {
            activeAutoTaskID = nil
            lastTriggeredAt = now
            if enabled {
                phase = .coolingDown
            }
            return
        }
        if isSyncTask {
            lastTriggeredAt = now
            if enabled && phase == .userActive {
                phase = .coolingDown
            }
        }
    }

    /// 一键急停：立即请求停止当前活跃任务并关闭空闲自动接管。
    func emergencyStop() async {
        enabled = false
        phase = .pausedByEmergencyStop
        lastError = nil
        let targetID = activeAutoTaskID ?? driver.activeTaskID()
        activeAutoTaskID = nil
        if let targetID {
            do {
                _ = try await driver.stopTask(taskId: targetID)
            } catch {
                lastError = error.localizedDescription
            }
        }
    }

    func evaluateOnce(now: Date = Date()) async {
        guard !isPreviewMode else {
            phase = .disabled
            return
        }
        guard enabled else {
            if phase != .pausedByEmergencyStop { phase = .disabled }
            return
        }

        let idle = probe.idleSeconds()
        let locked = probe.isScreenLocked()
        lastIdleSeconds = idle

        // 正在自动同步时：用户一动键鼠或锁屏，立刻停止并让权。
        if let autoTaskID = activeAutoTaskID {
            if locked || idle < yieldIdleCutoff {
                activeAutoTaskID = nil
                lastTriggeredAt = now
                lastYieldedAt = now
                phase = locked ? .screenLocked : .yieldedToUser
                do {
                    _ = try await driver.stopTask(taskId: autoTaskID)
                } catch {
                    lastError = error.localizedDescription
                }
            } else {
                phase = .syncing
            }
            return
        }

        if locked {
            phase = .screenLocked
            return
        }
        if !probe.isWeComRunning() {
            phase = .wecomNotRunning
            return
        }
        if driver.hasActiveBlockingTask() {
            lastTriggeredAt = now
            phase = .userActive
            return
        }
        if let lastTriggeredAt, now.timeIntervalSince(lastTriggeredAt) < cooldownSeconds {
            phase = .coolingDown
            return
        }
        if idle < idleThresholdSeconds {
            if phase != .yieldedToUser || idle >= 10 {
                phase = .userActive
            }
            return
        }

        lastError = nil
        do {
            let task = try await driver.startQuickSync()
            activeAutoTaskID = task.id
            lastTriggeredAt = now
            phase = .syncing
        } catch {
            lastError = error.localizedDescription
            lastTriggeredAt = now
            phase = .coolingDown
        }
    }
}


@MainActor
final class AppIdleSyncDriver: IdleSyncTaskDriver {
    private weak var appModel: AppModel?

    init(appModel: AppModel) {
        self.appModel = appModel
    }

    func startQuickSync() async throws -> TaskInfo {
        guard let appModel else { throw URLError(.cancelled) }
        let task = try await appModel.apiClient.startTask(command: "sync-start", scanMode: "quick")
        appModel.trackBackgroundTask(task)
        return task
    }

    func stopTask(taskId: String) async throws -> TaskInfo {
        guard let appModel else { throw URLError(.cancelled) }
        let task = try await appModel.apiClient.stopTask(taskId: taskId)
        appModel.trackBackgroundTask(task)
        return task
    }

    func hasActiveBlockingTask() -> Bool {
        guard let appModel else { return true }
        return appModel.backgroundTasks.contains(where: \.isActive) || appModel.draftWorkspace.batchBusy
    }

    func activeTaskID() -> String? {
        appModel?.backgroundTasks.first(where: \.isActive)?.id
    }
}
