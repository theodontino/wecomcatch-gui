import AppKit
import Observation
import SwiftUI

enum WCGIslandPlacement: Equatable {
    case notch(width: CGFloat)
    case belowMenuBar
}

enum WCGIslandPresentation {
    static let earWidth: CGFloat = 128

    static func notchWidth(
        safeTop: CGFloat,
        frameWidth: CGFloat,
        leftAuxWidth: CGFloat?,
        rightAuxWidth: CGFloat?
    ) -> CGFloat? {
        guard safeTop > 0, let leftAuxWidth, let rightAuxWidth else { return nil }
        let width = frameWidth - leftAuxWidth - rightAuxWidth
        return width > 40 ? width : nil
    }

    static func placement(
        usesIsland: Bool,
        safeTop: CGFloat,
        frameWidth: CGFloat,
        leftAuxWidth: CGFloat?,
        rightAuxWidth: CGFloat?
    ) -> WCGIslandPlacement {
        if usesIsland,
           let width = notchWidth(
               safeTop: safeTop,
               frameWidth: frameWidth,
               leftAuxWidth: leftAuxWidth,
               rightAuxWidth: rightAuxWidth
           ) {
            return .notch(width: width)
        }
        return .belowMenuBar
    }

    static func leftEarLabel(for task: TaskInfo) -> String {
        if task.command == "draft-fill" {
            if let done = task.completedCount, let rem = task.remainingCount {
                let total = max(1, done + rem)
                return "填草稿 \(min(done + 1, total))/\(total)"
            }
            return "填入草稿"
        }
        if let target = task.currentTargetTitle?.trimmingCharacters(in: .whitespacesAndNewlines),
           !target.isEmpty {
            return "抓取 \(target)"
        }
        return task.command == "sync-start" ? "同步企微" : "后台处理"
    }

    static func rightEarLabel(for task: TaskInfo) -> String {
        if let progress = task.progress {
            return "\(progress)%"
        }
        return task.controlsWeComWindow ? "勿动企微" : "运行中"
    }
}

private final class IslandFloatingPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
    override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect { frameRect }
}

struct WCGIslandCompletionBanner: Equatable {
    let title: String
    let detail: String
    let isSuccess: Bool
}

@MainActor
final class WCGIslandOverlay: ObservableObject {
    static let shared = WCGIslandOverlay()

    @Published var enabled: Bool = UserDefaults.standard.object(forKey: "wcg.island.enabled") as? Bool ?? true {
        didSet { UserDefaults.standard.set(enabled, forKey: "wcg.island.enabled"); refresh() }
    }
    @Published var usesIsland: Bool = UserDefaults.standard.object(forKey: "wcg.island.usesNotch") as? Bool ?? true {
        didSet { UserDefaults.standard.set(usesIsland, forKey: "wcg.island.usesNotch"); refresh() }
    }
    @Published var expanded = false
    @Published var persistent = UserDefaults.standard.object(forKey: "wcg.island.persistent") as? Bool ?? true {
        didSet { UserDefaults.standard.set(persistent, forKey: "wcg.island.persistent"); refresh() }
    }
    var openMain: (() -> Void)?
    private var hoverTask: Task<Void, Never>?

    func hover(_ inside: Bool) {
        hoverTask?.cancel()
        hoverTask = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(inside ? 170 : 340))
            guard let self, !Task.isCancelled, let panel, panel.isVisible,
                  panel.frame.contains(NSEvent.mouseLocation) == inside, expanded != inside else { return }
            expanded = inside
            refresh()
        }
    }
    @Published private(set) var notchWidth: CGFloat?
    @Published private(set) var barHeight: CGFloat = 34
    @Published private(set) var completionBanner: WCGIslandCompletionBanner?

    private weak var appModel: AppModel?
    private var panel: NSPanel?
    private var installed = false
    private var screenObserver: NSObjectProtocol?
    private var completionDismissTask: Task<Void, Never>?

    func showCompletion(title: String, detail: String, isSuccess: Bool = true, playSound: Bool = true) {
        completionDismissTask?.cancel()
        completionBanner = WCGIslandCompletionBanner(title: title, detail: detail, isSuccess: isSuccess)
        expanded = false
        if playSound {
            NSSound(named: NSSound.Name(isSuccess ? "Glass" : "Basso"))?.play()
        }
        refresh()
        completionDismissTask = Task { @MainActor [weak self] in
            try? await Task.sleep(nanoseconds: 5_000_000_000)
            guard !Task.isCancelled else { return }
            self?.dismissCompletion()
        }
    }

    func dismissCompletion() {
        completionDismissTask?.cancel()
        completionDismissTask = nil
        completionBanner = nil
        refresh()
    }

    func install(appModel: AppModel) {
        self.appModel = appModel
        guard !installed else { refresh(); return }
        installed = true
        screenObserver = NotificationCenter.default.addObserver(
            forName: NSApplication.didChangeScreenParametersNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor in self?.refresh() }
        }
        observe()
    }

    func toggleExpanded() {
        hoverTask?.cancel()
        expanded.toggle()
        refresh()
    }

    private func observe() {
        guard let appModel else { return }
        withObservationTracking {
            _ = appModel.backgroundTasks
            _ = appModel.backendStatus
            _ = appModel.agentActivity
            _ = appModel.idleSync.phase
            _ = appModel.draftWorkspace.batchBusy
            _ = appModel.draftWorkspace.progressText
        } onChange: { [weak self] in
            Task { @MainActor in
                self?.refresh()
                self?.observe()
            }
        }
        refresh()
    }

    @Published private(set) var escapeReady = false

    func refresh() {
        if let appModel {
            let ready = ArchiveEscape.shared.update(appModel)
            if escapeReady != ready { escapeReady = ready }
        }
        let activeTask = appModel?.backgroundTasks.first(where: \.isActive)
        let draftBusy = appModel?.draftWorkspace.batchBusy ?? false
        let idle = activeTask == nil && !draftBusy && completionBanner == nil && appModel?.agentActivity?.running != true
        let builtIn = NSScreen.screens.first { $0.safeAreaInsets.top > 0 }
        guard enabled,
              let appModel,
              persistent || !idle,
              let screen = (usesIsland ? builtIn : nil) ?? NSScreen.main ?? NSScreen.screens.first else {
            hoverTask?.cancel()
            panel?.orderOut(nil)
            expanded = false
            return
        }
        let inset = max(screen.safeAreaInsets.top, screen.frame.maxY - screen.visibleFrame.maxY)
        let allowExpand = expanded && (idle || activeTask != nil || appModel.agentActivity?.running == true)
        // Keep the whole hit area below the menu bar, including when expanded.
        notchWidth = nil
        barHeight = idle ? 26 : 34
        let width: CGFloat = allowExpand ? 394 : (idle ? 158 : 320)
        let height = barHeight + (allowExpand ? (idle ? 532 : 245) : 0)
        let top = screen.frame.maxY - inset
        if panel == nil {
            let created = IslandFloatingPanel(
                contentRect: .zero,
                styleMask: [.borderless, .nonactivatingPanel],
                backing: .buffered,
                defer: false
            )
            created.isOpaque = false
            created.backgroundColor = .clear
            created.hasShadow = false
            created.level = NSWindow.Level(rawValue: NSWindow.Level.mainMenu.rawValue + 2)
            created.hidesOnDeactivate = false
            created.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
            let host = NSHostingView(rootView: WCGIslandBarView(appModel: appModel, overlay: self))
            host.sizingOptions = []
            created.acceptsMouseMovedEvents = true
            created.contentView = host
            panel = created
        }
        panel?.setFrame(NSRect(x: screen.frame.midX - width / 2, y: top - height, width: width, height: height), display: true)
        panel?.orderFrontRegardless()
    }
}
