import AppKit
import CoreGraphics
import Foundation
import Observation

protocol SystemActivityProbing: Sendable {
    func idleSeconds() -> TimeInterval
    func isScreenLocked() -> Bool
    func isWeComRunning() -> Bool
    func isDingRunning() -> Bool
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

    func isDingRunning() -> Bool {
        NSWorkspace.shared.runningApplications.contains { $0.bundleIdentifier == "5ZSL2CJU2T.com.dingtalk.mac" }
    }

    func isWeComRunning() -> Bool {
        NSWorkspace.shared.runningApplications.contains { app in
            let bundle = app.bundleIdentifier ?? ""
            return bundle == "com.tencent.WeWorkMac" || bundle.contains("WeWork")
        }
    }
}

enum IdleSource { case wecom, ding }

struct IdleTask {
    let id: String
    let isActive: Bool
    init(id: String, isActive: Bool) {
        self.id = id
        self.isActive = isActive
    }
    init(_ task: TaskInfo) {
        self.init(id: task.id, isActive: task.isActive)
    }
}

@MainActor
protocol IdleSyncTaskDriver {
    func startQuickSync(_ source: IdleSource) async throws -> IdleTask
    func stopTask(taskId: String) async throws -> IdleTask
    func hasActiveBlockingTask() -> Bool
    func activeTaskID() -> String?
    func stopAgentWork() async
}

extension IdleSyncTaskDriver {
    func stopAgentWork() async {}
}

enum IdleSyncPhase: String, Equatable {
    case disabled
    case userActive
    case screenLocked
    case wecomNotRunning
    case coolingDown
    case syncing
    case yielding
    case yieldedToUser
    case pausedByEmergencyStop

    var label: String {
        switch self {
        case .disabled: return "未开启"
        case .userActive: return "你正在使用电脑，待命中"
        case .screenLocked: return "屏幕已锁定，暂停接管"
        case .wecomNotRunning: return "已开启空闲同步的客户端均未运行"
        case .coolingDown: return "刚完成同步，冷却待命中"
        case .syncing: return "电脑空闲，正在快速更新消息…"
        case .yielding: return "正在请求停止，等待客户端释放控制权…"
        case .yieldedToUser: return "检测到你回到电脑，已让出控制权"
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
            updateMonitoring()
        }
    }
    private(set) var dingEnabled = false
    private var monitoringEnabled: Bool { enabled || dingEnabled }
    @ObservationIgnored private var lastSource: IdleSource?
    @ObservationIgnored private var pauseDingUntilRevoked = false

    // A manual DingTalk task can replace a just-completed automatic one. Never
    // use a late completion/stop from the old task to operate on the new one.
    func observeDing(_ work: NativeWork, now: Date = Date()) {
        if work.idleEnabled != true { pauseDingUntilRevoked = false }
        let allowed = !isPreviewMode && !pauseDingUntilRevoked && work.enabled == true && work.idleEnabled == true
        if allowed != dingEnabled {
            dingEnabled = allowed
            updateMonitoring()
        }
        if let id = activeAutoTaskID ?? yieldingTaskID, id.hasPrefix("ding-idle-"),
           !work.running || work.idleRun != id {
            notifyTaskFinished(taskId: id, isSyncTask: true, now: now)
        }
    }

    private func updateMonitoring() {
        generation &+= 1
        if monitoringEnabled {
            if phase == .disabled || phase == .pausedByEmergencyStop { phase = .userActive }
            startMonitoring()
        } else if activeAutoTaskID == nil && yieldingTaskID == nil {
            stopMonitoring()
            if phase != .pausedByEmergencyStop { phase = .disabled }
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
    @ObservationIgnored private var generation: Int = 0
    @ObservationIgnored private var isStartingSync: Bool = false
    @ObservationIgnored private var yieldingTaskID: String?
    @ObservationIgnored private var yieldTargetPhase: IdleSyncPhase = .yieldedToUser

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
        guard !isPreviewMode, monitoringEnabled, monitorTask == nil else { return }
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
        if yieldingTaskID == taskId {
            yieldingTaskID = nil
            activeAutoTaskID = nil
            lastTriggeredAt = now
            if monitoringEnabled {
                phase = yieldTargetPhase
            }
            return
        }
        if activeAutoTaskID == taskId {
            activeAutoTaskID = nil
            lastTriggeredAt = now
            if monitoringEnabled {
                phase = .coolingDown
            }
            return
        }
        if isSyncTask {
            lastTriggeredAt = now
            if monitoringEnabled && phase == .userActive {
                phase = .coolingDown
            }
        }
    }

    /// 一键急停：立即请求停止当前活跃任务并关闭空闲自动接管。
    func emergencyStop() async {
        generation &+= 1
        pauseDingUntilRevoked = dingEnabled
        dingEnabled = false
        enabled = false
        stopMonitoring()
        phase = .pausedByEmergencyStop
        lastError = nil
        let targetID = activeAutoTaskID ?? yieldingTaskID ?? driver.activeTaskID()
        if !isPreviewMode { await driver.stopAgentWork() }
        activeAutoTaskID = nil
        yieldingTaskID = nil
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
        guard monitoringEnabled || activeAutoTaskID != nil || yieldingTaskID != nil else {
            stopMonitoring()
            if phase != .pausedByEmergencyStop { phase = .disabled }
            return
        }

        let idle = probe.idleSeconds()
        let locked = probe.isScreenLocked()
        lastIdleSeconds = idle

        // 已请求让权等待后端停止确认期间，保持 yielding，直到任务真正结束
        if yieldingTaskID != nil {
            if !driver.hasActiveBlockingTask() {
                yieldingTaskID = nil
                activeAutoTaskID = nil
                phase = yieldTargetPhase
            } else {
                phase = .yielding
            }
            return
        }

        // 正在自动同步时：用户一动键鼠或锁屏，先进入 yielding 并保留任务追踪，直到停止成功及后端终止确认。
        if let autoTaskID = activeAutoTaskID {
            let stillEnabled = autoTaskID.hasPrefix("ding-idle-") ? dingEnabled : enabled
            if !stillEnabled || locked || idle < yieldIdleCutoff {
                let targetPhase: IdleSyncPhase = locked ? .screenLocked : .yieldedToUser
                yieldingTaskID = autoTaskID
                yieldTargetPhase = targetPhase
                phase = .yielding
                lastTriggeredAt = now
                lastYieldedAt = now
                do {
                    let stopped = try await driver.stopTask(taskId: autoTaskID)
                    activeAutoTaskID = nil
                    if !stopped.isActive {
                        yieldingTaskID = nil
                        phase = targetPhase
                    }
                } catch {
                    yieldingTaskID = nil
                    lastError = error.localizedDescription
                    phase = .yielding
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
        let wecom = enabled && probe.isWeComRunning()
        let ding = dingEnabled && probe.isDingRunning()
        guard wecom || ding else {
            phase = .wecomNotRunning
            return
        }
        let source: IdleSource = ding && (!wecom || lastSource == .wecom) ? .ding : .wecom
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

        guard !isStartingSync else { return }
        isStartingSync = true
        let startGen = generation
        defer { isStartingSync = false }
        lastError = nil
        do {
            lastSource = source
            let task = try await driver.startQuickSync(source)
            // 异步等待期间若用户已急停、关闭开关或代数变化，立即补停而不进入 syncing。
            if !monitoringEnabled || phase == .pausedByEmergencyStop || startGen != generation {
                activeAutoTaskID = nil
                lastTriggeredAt = now
                _ = try? await driver.stopTask(taskId: task.id)
                return
            }
            activeAutoTaskID = task.id
            lastTriggeredAt = now
            phase = .syncing
        } catch {
            lastError = error.localizedDescription
            lastTriggeredAt = now
            if monitoringEnabled && phase != .pausedByEmergencyStop {
                phase = .coolingDown
            }
        }
    }
}


@MainActor
final class AppIdleSyncDriver: IdleSyncTaskDriver {
    func stopAgentWork() async {
        await appModel?.stopAgentWork()
        if appModel?.agentActivity?.ding.idleEnabled == true {
            await appModel?.setDingGrant("idle", false)
        }
    }
    private weak var appModel: AppModel?

    init(appModel: AppModel) {
        self.appModel = appModel
    }

    func startQuickSync(_ source: IdleSource) async throws -> IdleTask {
        guard let appModel else { throw URLError(.cancelled) }
        if source == .ding {
            guard appModel.agentActivity?.ding.idleEnabled == true else { throw URLError(.cancelled) }
            struct Started: Decodable { let idleRun: String }
            let reply: Started = try await appModel.apiClient.postIslandAction("dingtalk", [
                "action":"sync", "mode":"quick","pages":10, "confirmation":"DING:sync:quick:10",
                "apply":true, "idle":true, "appSession":BackendProcessController.dingSession])
            guard reply.idleRun.hasPrefix("ding-idle-") else { throw URLError(.badServerResponse) }
            return IdleTask(id: reply.idleRun, isActive: true)
        }
        let task = try await appModel.apiClient.startTask(command: "sync-start", scanMode: "quick")
        appModel.trackBackgroundTask(task)
        return IdleTask(task)
    }

    func stopTask(taskId: String) async throws -> IdleTask {
        guard let appModel else { throw URLError(.cancelled) }
        if taskId.hasPrefix("ding-idle-") {
            struct Ack: Decodable { let state: String }
            let ack: Ack = try await appModel.apiClient.post("api/v1/dingtalk", body:["action":"stop","idleRun":taskId])
            return IdleTask(id:taskId, isActive:ack.state != "already_finished")
        }
        let task = try await appModel.apiClient.stopTask(taskId: taskId)
        appModel.trackBackgroundTask(task)
        return IdleTask(task)
    }

    func hasActiveBlockingTask() -> Bool {
        guard let appModel else { return true }
        return !appModel.backendStatus.isOnline || appModel.backgroundTasks.contains(where: \.isActive) || appModel.draftWorkspace.batchBusy
            || appModel.agentActivity?.ding.running == true || appModel.agentActivity?.fetch.running == true
    }

    func activeTaskID() -> String? {
        appModel?.backgroundTasks.first(where: \.isActive)?.id
    }
}
