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
    @NSApplicationDelegateAdaptor(WCGApplicationDelegate.self) private var appDelegate
    @State private var appModel = AppModel()
    @AppStorage("wcc-theme") private var theme: String = "system"

    var body: some Scene {
        WindowGroup {
            MainView()
                .environment(appModel)
                .environment(\.locale, Locale(identifier: "zh_CN"))
                .frame(minWidth: WindowLayout.minimumWidth, minHeight: WindowLayout.minimumHeight)
                .preferredColorScheme(colorScheme)
                .task {
                    await appModel.probeBackend()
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
                Button("立即同步") {
                    Task { await appModel.startRecommendedSync() }
                }
                .keyboardShortcut("r", modifiers: [.command, .shift])

                Button("一键急停") {
                    Task { await appModel.idleSync.emergencyStop() }
                }
                .keyboardShortcut(".", modifiers: [.command, .shift])
            }
            CommandMenu("主题") {
                Button("跟随系统") { theme = "system" }
                Button("浅色") { theme = "light" }
                Button("深色") { theme = "dark" }
            }
        }

        // 菜单栏常驻：显示后端状态与快捷操作
        MenuBarExtra {
            MenuBarView()
                .environment(appModel)
                .environment(\.locale, Locale(identifier: "zh_CN"))
        } label: {
            Label {
                Text("WCG")
            } icon: {
                Image(
                    systemName: appModel.idleSync.phase == .syncing
                        ? "arrow.triangle.2.circlepath.circle.fill"
                        : appModel.backendStatus == .running
                        ? "tray.full.fill"
                        : "tray"
                )
                .symbolRenderingMode(.hierarchical)
            }
        }
        .menuBarExtraStyle(.window)
    }

    private var colorScheme: ColorScheme? {
        switch theme {
        case "light": .light
        case "dark": .dark
        default: nil
        }
    }
}
