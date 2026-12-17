// WCGApp.swift - SwiftUI 原生界面入口
// 第一版：本机适配，连接已运行的 FastAPI 后端（127.0.0.1:3210）

import SwiftUI
import AppKit

enum WindowLayout {
    static let minimumWidth: CGFloat = 1120
    static let minimumHeight: CGFloat = 680
    static let defaultWidth: CGFloat = 1280
    static let defaultHeight: CGFloat = 800
}

final class WCGApplicationDelegate: NSObject, NSApplicationDelegate {
    func applicationWillTerminate(_ notification: Notification) {
        BackendProcessController.shared.stop()
    }
}

@main
struct WCGApp: App {
    @Environment(\.openWindow) private var openWindow
    @NSApplicationDelegateAdaptor(WCGApplicationDelegate.self) private var appDelegate
    @State private var appModel = AppModel()
    @ObservedObject private var islandOverlay = WCGIslandOverlay.shared
    @ObservedObject private var redactionPanel = RedactionPanelController.shared
    @AppStorage("wcc-theme") private var theme: String = "system"

    var body: some Scene {
        WindowGroup(id: "wcg-main") {
            MainView()
                .background(AgentWindowAnchor())
                .environment(appModel)
                .environment(\.locale, Locale(identifier: "zh_CN"))
                .frame(minWidth: WindowLayout.minimumWidth, minHeight: WindowLayout.minimumHeight)
                .preferredColorScheme(colorScheme)
                .task {
                    let open = openWindow
                    islandOverlay.openMain = {
                        NSApp.activate(ignoringOtherApps: true)
                        if let window = AgentWindowAnchor.mainWindow {
                            if window.isMiniaturized { window.deminiaturize(nil) }
                            window.makeKeyAndOrderFront(nil)
                        } else { open(id: "wcg-main") }
                    }
                    islandOverlay.install(appModel: appModel)
                    redactionPanel.install(appModel: appModel)
                    await appModel.probeBackend()
                    ReminderCenter.shared.install(appModel.apiClient)
                    appModel.observeAgentActivity()
                }
        }
        .windowStyle(.titleBar)
        .windowToolbarStyle(.unified)
        .defaultSize(width: WindowLayout.defaultWidth, height: WindowLayout.defaultHeight)
        .windowResizability(.contentMinSize)
        // Dock 角标：显示待处理分诊项数
        .commands {
            CommandGroup(replacing: .sidebar) {
                Button("驾驶舱") { appModel.currentPage = .overview }
                    .keyboardShortcut("1", modifiers: .command)
                Button("聊天与文件") { appModel.currentPage = .conversations }
                    .keyboardShortcut("2", modifiers: .command)
                Button("同步与日志") { appModel.currentPage = .sync }
                    .keyboardShortcut("3", modifiers: .command)
                Button("处理流水线") { appModel.currentPage = .pipeline }
                    .keyboardShortcut("4", modifiers: .command)
                Button("中转包") { appModel.currentPage = .handoff }
                    .keyboardShortcut("5", modifiers: .command)
                Button("设置") { appModel.currentPage = .settings }
                    .keyboardShortcut(",", modifiers: .command)
            }
            CommandMenu("控制") {
                Toggle("允许按需展开企微记录、下载附件", isOn: appModel.fetchGrant)
                    .disabled(appModel.agentActivity == nil)
                Divider()
                Button("立即同步") {
                    Task { await appModel.startRecommendedSync() }
                }
                .keyboardShortcut("r", modifiers: [.command, .shift])

                Button("一键急停") {
                    Task { await appModel.idleSync.emergencyStop() }
                }
                .keyboardShortcut(".", modifiers: [.command, .shift])

                Divider()

                Toggle("顶部灵动岛提示", isOn: $islandOverlay.enabled)
                Toggle("刘海空闲常驻", isOn: $islandOverlay.persistent)

                Toggle(
                    "强制 Agent 出口脱敏",
                    isOn: Binding(
                        get: { redactionPanel.enabled },
                        set: { value in Task { await redactionPanel.setEnabled(value) } }
                    )
                )

                Button("真名转译浮窗") {
                    redactionPanel.openManualPanel()
                }
                .keyboardShortcut("u", modifiers: [.command, .shift])

                Button("一键还原剪贴板代号") {
                    Task { await redactionPanel.revealClipboard() }
                }
                .keyboardShortcut("v", modifiers: [.command, .shift])

                Button("复制最新 Agent 技能") {
                    if AgentSkillClipboard.copyLatestSkill() {
                        appModel.notify("已复制最新 Agent 技能到剪贴板，去聊天框 ⌘V 粘贴即可")
                    } else {
                        appModel.notify("未能读取内置 Agent 技能说明书")
                    }
                }
            }
            CommandMenu("主题") {
                Button("跟随系统") { theme = "system" }
                Button("浅色") { theme = "light" }
                Button("深色") { theme = "dark" }
            }
        }

    }

    private var colorScheme: ColorScheme? {
        switch theme {
        case "light": .light
        case "dark": .dark
        default: nil
        }
    }
}
