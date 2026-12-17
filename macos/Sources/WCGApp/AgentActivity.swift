import AppKit
import SwiftUI

struct NativeWork: Decodable, Equatable {
  let state: String
  let done, total: Int
  var enabled: Bool?
  var draftEnabled, idleEnabled: Bool?
  var idleRun: String?
  var skipped, pending, gaps, unread: Int?
  var page, pageBudget, historyBreaks: Int?
  var failed: Int?
  var reason: String?

  var running: Bool { state == "running" }
  var completionLabel: String {
    if state == "complete" { return "已完成" }
    if state == "stopped" { return "已停止，进度已保留" }
    switch reason {
    case "foregroundChanged": return "已切走，让出控制权"
    case "viewportCovered": return "聊天区被挡住，已停止"
    case "selectionChanged": return "会话已变化，已停止"
    case "profileChanged": return "账号已变化，已停止"
    case "restore_failed": return "未能恢复滚动位置"
    default: return "请核对结果"
    }
  }
  var label: String { total > 0 ? "\(done)/\(total)" : "准备中" }
}

struct AgentActivity: Decodable, Equatable {
  let ding, library, fetch: NativeWork
  var running: Bool { ding.running || library.running || fetch.running }
  var primary: NativeWork { fetch.running ? fetch : ding.running ? ding : library }
  var title: String { fetch.running ? "企微补抓" : ding.running ? "钉钉归档" : "资料索引" }
}

@MainActor
extension AppModel {
  func observeAgentActivity() {
    guard agentMonitor == nil,
      Bundle.main.object(forInfoDictionaryKey: "WCGPreviewMode") as? Bool != true
    else { return }
    agentMonitor = Task { [weak self] in
      while !Task.isCancelled {
        if let self, self.backendStatus == .running {
          do {
            let live = try await self.apiClient.agentActivity()
            let before = self.agentActivity
            if live != before { self.agentActivity = live }
            self.idleSync.observeDing(live.ding)
            if let before, before.running && !live.running {
              let finished = before.fetch.running ? live.fetch : before.ding.running ? live.ding : live.library
              WCGIslandOverlay.shared.showCompletion(
                title: before.title, detail: finished.completionLabel,
                isSuccess: finished.state == "complete", playSound: false)
            }
          } catch { self.agentActivity = nil }
        }
        try? await Task.sleep(for: .milliseconds(self?.agentActivity?.running == true ? 500 : 1000))
      }
    }
  }

  func setDingGrant(_ scope: String, _ enabled: Bool) async {
    struct Grant: Encodable {
      let secret, scope: String
      let enabled: Bool
    }
    do {
      let _: NativeWork = try await apiClient.post(
        "api/v1/dingtalk/grant",
        body: Grant(secret: BackendProcessController.dingSession, scope: scope, enabled: enabled))
      agentActivity = try await apiClient.agentActivity()
      if let agentActivity { idleSync.observeDing(agentActivity.ding) }
      agentNote = enabled ? "已绑定当前钉钉账号" : "已停用所选权限"
    } catch { agentNote = "授权失败，请检查内置服务、钉钉窗口与辅助功能。" }
  }

  func stopAgentWork() async {
    struct Ack: Decodable { let state: String }
    for path in ["api/v1/workflows/stop","api/v1/dingtalk", "api/v1/library/action"] {
      do {
        let _: Ack = try await apiClient.post(path, body: ["action": "stop"])
      } catch { agentNote = "停止请求未确认，请核对任务状态。" }
    }
  }

  var fetchGrant: Binding<Bool> {
    Binding(get: { self.agentActivity?.fetch.enabled == true },
            set: { value in Task { await self.setFetchGrant(value) } })
  }

  func setFetchGrant(_ enabled: Bool) async {
    struct Grant: Encodable { let secret:String;let enabled:Bool }
    do {
      let _:NativeWork = try await apiClient.post("api/v1/workflows/grant",body:Grant(secret:BackendProcessController.fetchSession,enabled:enabled))
      agentActivity = try await apiClient.agentActivity()
      agentNote = enabled ? "仅在指定会话执行补抓" : "已停用附件补抓"
    } catch { agentNote = "授权未生效，请检查内置服务。" }
  }

  func copyMCP() {
    let config = [
      "mcpServers": [
        "wcg": ["command": AgentSkillClipboard.resolvedCLIPath(), "args": ["mcp"]] as [String: Any]
      ]
    ]
    guard
      let data = try? JSONSerialization.data(
        withJSONObject: config, options: [.prettyPrinted, .sortedKeys]),
      let json = String(data: data, encoding: .utf8)
    else { return }
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(json, forType: .string)
    agentNote = "已复制本机只读 MCP 配置"
  }
}

struct AgentWindowAnchor: NSViewRepresentable {
  @MainActor static weak var mainWindow: NSWindow?
  @MainActor private static var launched = false

  final class Anchor: NSView {
    override func viewDidMoveToWindow() {
      guard let window else { return }
      AgentWindowAnchor.mainWindow = window
      guard !AgentWindowAnchor.launched else { return }
      AgentWindowAnchor.launched = true
      if UserDefaults.standard.bool(forKey: "wcg.agent.startHidden") {
        DispatchQueue.main.async { window.orderOut(nil) }
      }
    }
  }
  func makeNSView(context: Context) -> Anchor { Anchor() }
  func updateNSView(_ view: Anchor, context: Context) {}
}
