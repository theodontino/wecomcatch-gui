import AppKit
import Carbon.HIToolbox

/// Reserve only unmodified Escape and only while a desktop capture owns the UI.
/// The hotkey consumes Escape instead of forwarding it to the active chat.
@MainActor
final class ArchiveEscape {
    static let shared = ArchiveEscape()
    private var hotKey: EventHotKeyRef?
    private var handler: EventHandlerRef?
    private var localMonitor: Any?

    nonisolated static func isEscape(_ event: NSEvent) -> Bool {
        event.type == .keyDown && event.keyCode == UInt16(kVK_Escape) &&
          event.modifierFlags.intersection([.command, .option, .control, .shift, .function]).isEmpty
    }
    private var stopping = false
    private weak var model: AppModel?

    static func needsEscape(_ activity: AgentActivity?, _ tasks: [TaskInfo]) -> Bool {
        activity?.ding.running == true || activity?.fetch.running == true ||
        tasks.contains { $0.controlsWeComWindow && $0.command != "draft-fill" && $0.canStop }
    }

    @discardableResult
    func update(_ model: AppModel) -> Bool {
        self.model = model
        if !Self.needsEscape(model.agentActivity, model.backgroundTasks) {
            if let hotKey { UnregisterEventHotKey(hotKey) }
            hotKey = nil
            if let localMonitor { NSEvent.removeMonitor(localMonitor) }
            localMonitor = nil
            return false
        }
        if localMonitor == nil {
            // Directly delivered app key events bypass the system hotkey dispatcher.
            localMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
                guard ArchiveEscape.isEscape(event) else { return event }
                if !event.isARepeat { Task { @MainActor in await ArchiveEscape.shared.stop() } }
                return nil
            }
        }
        if hotKey != nil { return true }
        if handler == nil {
            var kind = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
            let result = InstallEventHandler(GetApplicationEventTarget(), { _, event, _ in
                var id = EventHotKeyID()
                guard let event,
                      GetEventParameter(event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID),
                                        nil, MemoryLayout<EventHotKeyID>.size, nil, &id) == noErr,
                      id.signature == 0x57434745, id.id == 1 else { return OSStatus(eventNotHandledErr) }
                Task { @MainActor in await ArchiveEscape.shared.stop() }
                return noErr
            }, 1, &kind, nil, &handler)
            guard result == noErr else { return false }
        }
        return RegisterEventHotKey(UInt32(kVK_Escape), 0, EventHotKeyID(signature: 0x57434745, id: 1),
                                   GetApplicationEventTarget(), UInt32(kEventHotKeyExclusive), &hotKey) == noErr
    }

    func stop() async {
        guard !stopping, let model, Self.needsEscape(model.agentActivity, model.backgroundTasks) else { return }
        stopping = true
        defer { stopping = false }
        if model.agentActivity?.ding.running == true || model.agentActivity?.fetch.running == true {
            struct Ack: Decodable { let state: String }
            let path = model.agentActivity?.ding.running == true ? "api/v1/dingtalk" : "api/v1/workflows/stop"
            do {
                let _: Ack = try await model.apiClient.post(path, body: ["action":"stop"])
                model.agentNote = "已请求停止，保留归档"
                model.agentActivity = try await model.apiClient.agentActivity()
            } catch {
                model.notify("未确认停止，请检查 WCG 本机服务")
            }
        } else if let task = model.backgroundTasks.first(where: { $0.controlsWeComWindow && $0.command != "draft-fill" && $0.canStop }) {
            _ = await model.stopBackgroundTask(task)
        }
    }
}
