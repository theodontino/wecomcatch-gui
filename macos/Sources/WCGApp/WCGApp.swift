// WCGApp.swift - SwiftUI 原生界面入口
// 第一版：本机适配，连接已运行的 FastAPI 后端（127.0.0.1:3210）

import SwiftUI

@main
struct WCGApp: App {
    @State private var appModel = AppModel()

    var body: some Scene {
        WindowGroup {
            MainView()
                .environment(appModel)
                .frame(minWidth: 960, minHeight: 600)
                .task {
                    await appModel.probeBackend()
                }
        }
        .windowStyle(.titleBar)
        .windowToolbarStyle(.unified)

        // 菜单栏常驻（P2，先放骨架）
        MenuBarExtra("WCG", systemImage: "tray.full") {
            MenuBarView()
                .environment(appModel)
        }
        .menuBarExtraStyle(.window)
    }
}
