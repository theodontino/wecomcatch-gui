// AppModel.swift - 全局状态与后端连接管理
// 第一版：探测本机已运行的 FastAPI，不嵌入 Python

import Foundation
import Observation

@Observable
final class AppModel {
    // 后端连接
    var apiBaseURL: URL = URL(string: "http://127.0.0.1:3210")!
    var backendStatus: BackendStatus = .unknown
    var lastOverview: OverviewData?

    // 导航
    var currentPage: Page = .overview

    // 任务状态（P1 对接 SSE 后填充）
    var runningTask: RunningTaskInfo?

    let apiClient: APIClient

    init() {
        self.apiClient = APIClient(baseURL: URL(string: "http://127.0.0.1:3210")!)
    }

    /// 探测后端是否在线，在线则拉取概览数据
    func probeBackend() async {
        do {
            let overview = try await apiClient.fetchOverview()
            lastOverview = overview
            backendStatus = .running
        } catch let error as URLError where error.code == .cannotConnectToHost {
            backendStatus = .stopped
        } catch let error as URLError where error.code == .timedOut {
            backendStatus = .stopped
        } catch {
            backendStatus = .error
        }
    }
}

enum BackendStatus: Equatable {
    case unknown
    case running
    case stopped  // 后端未启动，提示用户运行 make gui
    case error

    var label: String {
        switch self {
        case .unknown: "正在连接…"
        case .running: "已连接"
        case .stopped: "未启动"
        case .error: "连接异常"
        }
    }

    var isOnline: Bool { self == .running }
}

/// 10 个页面，对应 React 版导航
enum Page: String, CaseIterable, Identifiable {
    case overview
    case sync
    case conversations
    case handoff
    case exceptions
    case summaries
    case reports
    case settings
    case tools
    case about

    var id: String { rawValue }

    var label: String {
        switch self {
        case .overview: "概览"
        case .sync: "同步与日志"
        case .conversations: "已归档会话"
        case .handoff: "中转包"
        case .exceptions: "异常中心"
        case .summaries: "摘要"
        case .reports: "报告"
        case .settings: "设置"
        case .tools: "工具与诊断"
        case .about: "关于"
        }
    }

    var systemImage: String {
        switch self {
        case .overview: "house"
        case .sync: "arrow.triangle.2.circlepath"
        case .conversations: "message"
        case .handoff: "box"
        case .exceptions: "exclamationmark.triangle"
        case .summaries: "doc.text"
        case .reports: "chart.bar"
        case .settings: "gear"
        case .tools: "wrench.and.screwdriver"
        case .about: "info.circle"
        }
    }
}

struct RunningTaskInfo {
    let command: String
    let startedAt: Date
}
