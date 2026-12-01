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
    @Published private(set) var notchWidth: CGFloat?
    @Published private(set) var barHeight: CGFloat = 34

    private weak var appModel: AppModel?
    private var panel: NSPanel?
    private var installed = false
    private var screenObserver: NSObjectProtocol?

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
        expanded.toggle()
        refresh()
    }

    private func observe() {
        guard let appModel else { return }
        withObservationTracking {
            _ = appModel.backgroundTasks
            _ = appModel.idleSync.phase
        } onChange: { [weak self] in
            Task { @MainActor in
                self?.refresh()
                self?.observe()
            }
        }
        refresh()
    }

    func refresh() {
        guard enabled,
              let appModel,
              let task = appModel.backgroundTasks.first(where: \.isActive),
              let screen = NSScreen.main ?? NSScreen.screens.first else {
            panel?.orderOut(nil)
            expanded = false
            return
        }
        let inset = max(screen.safeAreaInsets.top, screen.frame.maxY - screen.visibleFrame.maxY)
        let placement = WCGIslandPresentation.placement(
            usesIsland: usesIsland,
            safeTop: screen.safeAreaInsets.top,
            frameWidth: screen.frame.width,
            leftAuxWidth: screen.auxiliaryTopLeftArea?.width,
            rightAuxWidth: screen.auxiliaryTopRightArea?.width
        )
        let contentHeight: CGFloat = task.controlsWeComWindow ? 245 : 210
        let width: CGFloat
        let height: CGFloat
        let top: CGFloat
        switch placement {
        case .notch(let notch):
            notchWidth = notch
            barHeight = inset
            width = notch + 2 * WCGIslandPresentation.earWidth
            height = expanded ? inset + contentHeight : inset
            top = screen.frame.maxY
        case .belowMenuBar:
            notchWidth = nil
            barHeight = 34
            width = expanded ? 360 : 300
            height = expanded ? contentHeight : 34
            top = screen.frame.maxY - inset
        }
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
            created.contentView = NSHostingView(rootView: WCGIslandBarView(appModel: appModel, overlay: self))
            panel = created
        }
        panel?.setFrame(NSRect(x: screen.frame.midX - width / 2, y: top - height, width: width, height: height), display: true)
        panel?.orderFrontRegardless()
    }
}
