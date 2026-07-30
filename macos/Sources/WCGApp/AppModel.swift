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

    // 通知与活动状态：跨页共享，由 SSE 事件流和各页操作更新
    var toastMessage: String?
    var backgroundTasks: [TaskInfo] = []
    var pipelineActivity: PipelineActivityInfo?

    let apiClient: APIClient

    // SSE 监听任务句柄，避免重复启动
    private var listenerTask: Task<Void, Never>?
    private var toastTask: Task<Void, Never>?

    init() {
        self.apiClient = APIClient(baseURL: URL(string: "http://127.0.0.1:3210")!)
    }

    /// 探测后端是否在线，在线则拉取概览数据
    func probeBackend() async {
        do {
            let overview = try await apiClient.fetchOverview()
            lastOverview = overview
            backendStatus = .running
            await refreshBackgroundTasks()
            startEventListener()
        } catch let error as URLError where error.code == .cannotConnectToHost {
            backendStatus = .stopped
        } catch let error as URLError where error.code == .timedOut {
            backendStatus = .stopped
        } catch {
            backendStatus = .error
        }
    }

    /// 显示一条 toast 通知，约 3.6 秒后自动清除
    func notify(_ message: String) {
        toastMessage = message
        toastTask?.cancel()
        let snapshot = message
        toastTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 3_600_000_000)
            if Task.isCancelled { return }
            await MainActor.run {
                if self?.toastMessage == snapshot {
                    self?.toastMessage = nil
                }
            }
        }
    }

    /// 拉取 /api/v1/overview 原始 JSON，提取 tasks 字段更新 backgroundTasks。
    /// OverviewData 模型不保留 tasks，这里用 JSONSerialization 直接取数组后解码。
    func refreshBackgroundTasks() async {
        do {
            let url = apiClient.baseURL.appendingPathComponent("api/v1/overview")
            let (data, _) = try await URLSession.shared.data(from: url)
            guard let dict = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let tasks = dict["tasks"] as? [[String: Any]] else { return }
            let taskData = try JSONSerialization.data(withJSONObject: tasks)
            let decoded = (try? JSONDecoder().decode([TaskInfo].self, from: taskData)) ?? []
            await MainActor.run {
                backgroundTasks = decoded
            }
        } catch {
            // 静默失败：任务列表非关键路径
        }
    }

    /// 启动 SSE 事件监听器，消费 task 事件并维护 backgroundTasks 前台状态。
    /// listenerTask 已存在时直接返回，避免重复订阅。
    func startEventListener() {
        guard listenerTask == nil else { return }
        let client = apiClient
        listenerTask = Task { [weak self] in
            for await event in client.events() {
                if Task.isCancelled { return }
                guard let self else { return }
                await MainActor.run {
                    self.handleServerEvent(event)
                }
            }
        }
    }

    private func handleServerEvent(_ event: ServerEvent) {
        guard event.event == "task" else { return }
        guard let task = try? JSONDecoder().decode(TaskInfo.self, from: event.data) else { return }
        // 替换同 id 任务，最多保留 20 条
        var updated = [task] + backgroundTasks.filter { $0.id != task.id }
        if updated.count > 20 { updated = Array(updated.prefix(20)) }
        backgroundTasks = updated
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

/// 11 个页面，处理流水线为一级导航（主工作流）
enum Page: String, CaseIterable, Identifiable {
    case overview
    case pipeline
    case sync
    case conversations
    case handoff
    case exceptions
    case summaries
    case reports
    case packages
    case settings
    case about

    var id: String { rawValue }

    var label: String {
        switch self {
        case .overview: "概览"
        case .pipeline: "处理流水线"
        case .sync: "同步与日志"
        case .conversations: "已归档会话"
        case .handoff: "中转包"
        case .exceptions: "异常中心"
        case .summaries: "摘要"
        case .reports: "报告"
        case .packages: "候选消息包"
        case .settings: "设置"
        case .about: "关于"
        }
    }

    var systemImage: String {
        switch self {
        case .overview: "house"
        case .pipeline: "flowchart.fill"
        case .sync: "arrow.triangle.2.circlepath"
        case .conversations: "message"
        case .handoff: "box"
        case .exceptions: "exclamationmark.triangle"
        case .summaries: "doc.text"
        case .reports: "chart.bar"
        case .packages: "shippingbox"
        case .settings: "gear"
        case .about: "info.circle"
        }
    }
}

struct RunningTaskInfo {
    let command: String
    let startedAt: Date
}
