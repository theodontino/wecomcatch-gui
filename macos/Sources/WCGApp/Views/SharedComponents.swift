// SharedComponents.swift - 跨页共享组件
// 包含 PipelineActivityInfo、PageHeader、WCGCard、AmberBanner、Pill、EmptyState、ProgressBar、ToastView、GlobalActivityBar
// 以及通用的理由码、时长格式化与失败提示工具函数

import SwiftUI

// MARK: - PipelineActivityInfo

/// 处理流水线活动状态：由 PipelineView 上抛，供 GlobalActivityBar 展示
struct PipelineActivityInfo: Equatable {
    let kind: String           // deterministic-screen / llm-ingestion
    let title: String
    let phase: String?
    let progress: Double?      // nil 表示 indeterminate
    let etaSeconds: TimeInterval
    let startedAt: Date?
    var targetTitle: String? = nil
    var controlsWeCom: Bool = false
}

// MARK: - PageHeader

/// 页面标题区：eyebrow 小标签 + title 主标题 + description 副标题 + 可选 action 按钮
struct PageHeader: View {
    let eyebrow: String
    let title: String
    let description: String
    var action: AnyView? = nil

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .top, spacing: 16) {
                titleBlock
                Spacer(minLength: 12)
                if let action { action }
            }
            VStack(alignment: .leading, spacing: 12) {
                titleBlock
                if let action { action }
            }
        }
    }

    private var titleBlock: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(eyebrow)
                .font(.caption)
                .foregroundStyle(.secondary)
                .textCase(.uppercase)
            Text(title)
                .font(.title.bold())
            Text(description)
                .font(.body)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

// MARK: - Liquid Glass

/// Liquid Glass 背景修饰符：macOS 26+ 用 .glassEffect，降级到 .regularMaterial + 描边 + 阴影
struct GlassBackgroundModifier: ViewModifier {
    var cornerRadius: CGFloat = 12
    var tint: Color? = nil

    func body(content: Content) -> some View {
        if #available(macOS 26, *) {
            if let tint {
                content
                    .glassEffect(.regular.tint(tint), in: RoundedRectangle(cornerRadius: cornerRadius))
            } else {
                content
                    .glassEffect(.regular, in: RoundedRectangle(cornerRadius: cornerRadius))
            }
        } else {
            content
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: cornerRadius))
                .overlay(
                    RoundedRectangle(cornerRadius: cornerRadius)
                        .strokeBorder(.white.opacity(0.1), lineWidth: 1)
                )
                .shadow(color: .black.opacity(0.06), radius: 2, y: 1)
        }
    }
}

extension View {
    /// 应用 Liquid Glass 背景（macOS 26+ 原生，降级到 regularMaterial）
    func glassBackground(cornerRadius: CGFloat = 12, tint: Color? = nil) -> some View {
        modifier(GlassBackgroundModifier(cornerRadius: cornerRadius, tint: tint))
    }
}

// MARK: - WCGCard

/// 通用卡片容器：Liquid Glass 背景，用于所有页面区块
struct WCGCard<Content: View>: View {
    var tint: Color? = nil
    var usesGlass: Bool = true
    @ViewBuilder var content: Content

    var body: some View {
        content
            .padding(16)
            .modifier(CardSurfaceModifier(usesGlass: usesGlass, tint: tint))
    }
}

private struct CardSurfaceModifier: ViewModifier {
    let usesGlass: Bool
    let tint: Color?

    @ViewBuilder
    func body(content: Content) -> some View {
        if usesGlass {
            content.glassBackground(cornerRadius: 12, tint: tint)
        } else {
            content
                .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
                .overlay(
                    RoundedRectangle(cornerRadius: 12)
                        .strokeBorder(Color.primary.opacity(0.10), lineWidth: 1)
                )
        }
    }
}

// MARK: - Searchable single selection

/// 单选搜索项。searchText 只用于筛选，title/subtitle 用于安全展示和区分同名结果。
struct SearchableChoice: Identifiable, Hashable {
    let id: String
    let title: String
    let searchText: String
    let subtitle: String?

    init(id: String, title: String, searchText: String? = nil, subtitle: String? = nil) {
        self.id = id
        self.title = title
        self.searchText = searchText ?? title
        self.subtitle = subtitle
    }
}

enum SearchableChoiceFiltering {
    static func filter(_ choices: [SearchableChoice], query: String) -> [SearchableChoice] {
        let needle = normalized(query)
        guard !needle.isEmpty else { return choices }
        return choices.filter { normalized($0.searchText).contains(needle) }
    }

    private static func normalized(_ value: String) -> String {
        value
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
    }
}

/// macOS 原生 Picker 菜单没有稳定的搜索体验；此控件用弹窗提供可搜索的单选列表。
struct SearchableSingleChoicePicker: View {
    let title: String
    let placeholder: String
    let choices: [SearchableChoice]
    @Binding var selection: String

    @State private var presented = false
    @State private var query = ""

    private var selectedChoice: SearchableChoice? {
        choices.first { $0.id == selection }
    }

    private var filteredChoices: [SearchableChoice] {
        SearchableChoiceFiltering.filter(choices, query: query)
    }

    var body: some View {
        Button {
            query = ""
            presented = true
        } label: {
            HStack(spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(selectedChoice?.title ?? placeholder)
                        .lineLimit(1)
                    if let subtitle = selectedChoice?.subtitle, !subtitle.isEmpty {
                        Text(subtitle)
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                    }
                }
                Spacer(minLength: 8)
                Image(systemName: "chevron.up.chevron.down")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
            .frame(minWidth: 180, alignment: .leading)
        }
        .buttonStyle(.bordered)
        .accessibilityLabel(title)
        .popover(isPresented: $presented, arrowEdge: .bottom) {
            VStack(alignment: .leading, spacing: 10) {
                Text(title)
                    .font(.headline)

                TextField("搜索\(title)", text: $query)
                    .textFieldStyle(.roundedBorder)

                if !selection.isEmpty {
                    Button("清除当前选择") {
                        selection = ""
                        presented = false
                    }
                    .buttonStyle(.borderless)
                    .foregroundStyle(.secondary)
                }

                if filteredChoices.isEmpty {
                    ContentUnavailableView("没有匹配结果", systemImage: "magnifyingglass")
                        .frame(width: 300, height: 100)
                } else {
                    List(filteredChoices) { choice in
                        Button {
                            selection = choice.id
                            presented = false
                        } label: {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(choice.title)
                                    .lineLimit(1)
                                if let subtitle = choice.subtitle, !subtitle.isEmpty {
                                    Text(subtitle)
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                        .lineLimit(1)
                                }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                    }
                    .listStyle(.plain)
                    .frame(width: 300, height: 240)
                }
            }
            .padding(12)
        }
    }
}

/// Liquid Glass 卡片（设计规范 3.1/3.2）
struct GlassCard<Content: View>: View {
    var tint: Color? = nil
    @ViewBuilder var content: Content

    var body: some View {
        content
            .padding(16)
            .glassBackground(cornerRadius: 12, tint: tint)
    }
}

// MARK: - WCGButtonStyle

/// 按钮样式：primary / secondary / ghost / destructive
struct WCGButtonStyle: ButtonStyle {
    enum Variant {
        case primary, secondary, ghost, destructive
    }
    let variant: Variant

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 12, weight: .semibold))
            .padding(.horizontal, 14)
            .frame(height: 32)
            .foregroundStyle(foregroundColor)
            .background(backgroundColor)
            .clipShape(Capsule())
            .overlay(
                Capsule()
                    .strokeBorder(.white.opacity(0.12), lineWidth: 1)
            )
            .scaleEffect(configuration.isPressed ? 0.97 : 1)
            .animation(.easeOut(duration: 0.15), value: configuration.isPressed)
    }

    private var foregroundColor: Color {
        switch variant {
        case .primary: .white
        case .secondary: .primary
        case .ghost: .secondary
        case .destructive: .white
        }
    }

    private var backgroundColor: Color {
        switch variant {
        case .primary: .accentColor.opacity(0.7)
        case .secondary: Color(nsColor: .controlBackgroundColor).opacity(0.5)
        case .ghost: .clear
        case .destructive: .red
        }
    }
}

// MARK: - AmberBanner

/// 琥珀色提示条；slim=true 时压缩内边距，用于行内提醒
struct AmberBanner: View {
    let text: String
    var description: String? = nil
    var slim: Bool = false

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(.orange)
                .font(slim ? .caption : .body)
            VStack(alignment: .leading, spacing: slim ? 2 : 4) {
                Text(text)
                    .font(slim ? .caption.bold() : .body.bold())
                if let description, !description.isEmpty {
                    Text(description)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(slim ? 8 : 12)
        .background(Color.orange.opacity(0.1), in: RoundedRectangle(cornerRadius: 8))
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .strokeBorder(Color.orange.opacity(0.25), lineWidth: 0.5)
        )
    }
}

// MARK: - Pill

enum PillTone: String, CaseIterable {
    case neutral
    case blue
    case green
    case amber
    case red
}

/// 状态标签胶囊
struct Pill: View {
    let text: String
    var tone: PillTone = .neutral

    var body: some View {
        Text(text)
            .font(.caption.weight(.semibold))
            .foregroundStyle(color)
            .padding(.horizontal, 8)
            .padding(.vertical, 2)
            .background(color.opacity(0.15), in: Capsule())
    }

    private var color: Color {
        switch tone {
        case .neutral: .secondary
        case .blue: .blue
        case .green: .green
        case .amber: .orange
        case .red: .red
        }
    }
}

// MARK: - EmptyState

/// 空状态视图：基于 ContentUnavailableView，参数名 body 与 View.body 冲突，存为 message
struct EmptyState: View {
    let title: String
    let message: String

    init(title: String, body: String) {
        self.title = title
        self.message = body
    }

    var body: some View {
        ContentUnavailableView {
            Label(title, systemImage: "tray")
        } description: {
            Text(message)
        }
        .frame(maxWidth: .infinity, minHeight: 120)
    }
}

// MARK: - ProgressBar

/// 进度条；value=nil 时显示 indeterminate，phase 可选展示阶段文字
struct ProgressBar: View {
    var value: Double?
    var phase: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            if let phase {
                Text(phase)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let value {
                ProgressView(value: min(1, max(0, value)))
            } else {
                ProgressView()
                    .controlSize(.small)
            }
        }
    }
}

// MARK: - ToastView

/// 通知浮层：由 MainView 在页面顶层叠加显示
struct ToastView: View {
    let message: String

    var body: some View {
        Text(message)
            .font(.body)
            .multilineTextAlignment(.leading)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: 620, alignment: .leading)
            .padding(.horizontal, 16)
            .padding(.vertical, 10)
            .glassBackground(cornerRadius: 10)
            .shadow(color: .black.opacity(0.12), radius: 8, y: 2)
    }
}

// MARK: - GlobalActivityBar

/// 全局活动条：在页面内容上方显示当前活动任务与目标会话，点击跳转对应页
struct GlobalActivityBar: View {
    let activity: PipelineActivityInfo?
    var onTap: () -> Void

    var body: some View {
        if let activity {
            Button(action: onTap) {
                HStack(spacing: 12) {
                    ProgressView()
                        .controlSize(.small)
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 8) {
                            Text(activity.title)
                                .font(.headline)
                            if activity.controlsWeCom {
                                Pill(text: "请暂勿操作企微", tone: .amber)
                            }
                        }
                        let detail = detailLine(activity)
                        if !detail.isEmpty {
                            Text(detail)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .lineLimit(1)
                        }
                    }
                    Spacer()
                    if let progress = activity.progress {
                        Text("\(Int(min(1, max(0, progress)) * 100))%")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(.secondary)
                    }
                    Text("查看进度")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Image(systemName: "chevron.right")
                        .font(.caption2)
                        .foregroundStyle(.tertiary)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 8)
                .glassBackground(cornerRadius: 8)
            }
            .buttonStyle(.plain)
            .padding(.horizontal, 24)
            .padding(.top, 8)
        }
    }

    private func detailLine(_ activity: PipelineActivityInfo) -> String {
        var parts: [String] = []
        if let target = activity.targetTitle, !target.isEmpty {
            parts.append("正在抓取：「\(target)」")
        }
        if let phase = activity.phase, !phase.isEmpty {
            parts.append(phase)
        }
        return parts.joined(separator: " · ")
    }
}

// MARK: - 工具函数：时长、理由码、失败提示

/// 将秒数格式化为「X 小时 Y 分钟」/「X 分钟 Y 秒」/「X 秒」
func formatDuration(_ seconds: TimeInterval) -> String {
    guard seconds.isFinite, seconds > 0 else { return "不到 1 分钟" }
    if seconds < 60 { return "约 \(Int(ceil(seconds))) 秒" }
    let minutes = Int(ceil(seconds / 60))
    if minutes < 60 { return "约 \(minutes) 分钟" }
    let hours = minutes / 60
    let rest = minutes % 60
    return rest == 0 ? "约 \(hours) 小时" : "约 \(hours) 小时 \(rest) 分钟"
}

/// 将已运行秒数格式化为「X 分 Y 秒」/「X 小时 Y 分」
func formatElapsed(_ seconds: TimeInterval) -> String {
    let s = max(0, Int(seconds))
    if s < 60 { return "\(s) 秒" }
    let minutes = s / 60
    if minutes < 60 { return "\(minutes) 分 \(s % 60) 秒" }
    return "\(minutes / 60) 小时 \(minutes % 60) 分"
}

/// 中转发布失败提示：已知错误码翻译成人话，未知错误回退原始 message
func deliveryFailureHint(_ message: String, code: String = "") -> String {
    let known: [String: String] = [
        "auth_failed": "Student Track 集成凭据无效，请在设置中重新配置",
        "directory_conflict": "学生身份已变化，需要重新对齐后再入库",
        "invalid_batch": "这一项候选数据未通过校验，已单独隔离",
        "evidence_mismatch": "这一项的模型证据与原始消息不一致，已单独隔离",
        "revision_requires_confirmation": "已发布证据发生变化，请在“中转包 → 待确认修订”重新确认；原包不会被覆盖",
        "package_conflict": "同一交接编号已存在不同证据包；为保护已交付内容，系统没有覆盖旧包。如需使用当前证据请走更正包流程",
        "model_not_found": "Student Track 配置的模型不存在或不可用",
        "model_output_invalid": "这一项的模型结果未通过校验，已单独隔离",
        "service_unavailable": "Student Track 或模型服务暂时不可用",
        "internal_error": "Student Track 返回了无法安全识别的错误",
    ]
    if let hint = known[code] { return hint }
    if message == "CSRF token rejected" { return "页面安全令牌已过期，请刷新页面后重试" }
    if message == "Student Track candidate delivery failed" {
        return "无法连接 StudentTrack 或 ST 拒绝了候选数据，请确认 ST 正在运行并检查集成配置"
    }
    if message == "Failed to fetch" {
        return "无法连接本机 WCC 服务，请确认服务仍在运行并刷新页面"
    }
    return message.isEmpty ? "未知交付错误" : message
}

/// 流水线状态码 → 中文标签
let pipelineStatusLabels: [String: String] = [
    "pending_alignment": "待姓名对齐",
    "ready_delivery": "等待发布",
    "delivery_failed": "转交失败",
    "other_review": "其他重要信息",
    "needs_triage": "模型未判定",
    "delivered": "已交付",
    "handoff_published": "已发布到中转仓库",
    "archived_only": "仅归档",
    "retired_archived": "过去学生 · 停止追踪",
    "pending_triage": "待 LLM 入库",
    "complete": "已完成",
    "client_limit": "已完成（客户端限制）",
    "partial": "部分完成",
    "failed": "归档失败",
    "running": "归档中",
    "pending": "等待归档",
    "not_started": "未开始",
]

/// 归档状态的中文标签与颜色，避免把后端内部状态码直接展示给用户。
func archiveStatusTone(_ status: String) -> PillTone {
    switch status {
    case "complete": .green
    case "client_limit", "partial": .amber
    case "failed": .red
    case "running": .blue
    default: .neutral
    }
}

/// 候选包判定理由码 → 中文标签
let reasonLabels: [String: String] = [
    "student_specific_fact": "学生具体信息",
    "student_academic_update": "学习进展",
    "student_attendance": "出勤与请假",
    "student_assignment": "作业与任务",
    "operational_notice": "运营通知",
    "system_notice": "系统通知",
    "advertising": "推广信息",
    "generic_acknowledgement": "简单确认",
    "empty_or_attachment": "无正文或附件",
    "ambiguous_context": "上下文不足",
    "name_not_in_directory": "姓名不在当前目录",
    "past_student_archived": "过去学生已归档",
    "past_message_without_current_student": "过期且无当前在库学生",
    "not_in_current_roster": "未命中当前 ST 花名册，已直接归档",
]

/// 把 reasonCodes 转成最多 3 个可读标签；model_failed:* 折叠成统一提示
func readableReasons(_ reasonCodes: [String]) -> [String] {
    var reasons: [String] = []
    for code in reasonCodes {
        if code.hasPrefix("model_failed:ValueError") {
            reasons.append("旧版姓名校验失败")
        } else if code.hasPrefix("model_failed:JSONDecodeError") || code.hasPrefix("model_failed:invalid_json") {
            reasons.append("模型返回了非法 JSON")
        } else if code.hasPrefix("model_failed:timeout") {
            reasons.append("模型调用超时")
        } else if code.hasPrefix("model_failed:connection") {
            reasons.append("无法连接模型服务")
        } else if code.hasPrefix("model_failed:http_") {
            let suffix = String(code.dropFirst("model_failed:http_".count))
            reasons.append("模型服务 HTTP \(suffix)")
        } else if code.hasPrefix("model_failed:invalid_message_reference") {
            reasons.append("模型引用了无效消息")
        } else if code.hasPrefix("model_failed:missing_evidence") {
            reasons.append("模型没有返回证据消息")
        } else if code.hasPrefix("model_failed:invalid_output") {
            reasons.append("模型输出未通过校验")
        } else if code.hasPrefix("model_failed") {
            reasons.append("模型调用失败")
        } else {
            reasons.append(reasonLabels[code] ?? code)
        }
    }
    // 去重并截断到前 3 个
    var seen = Set<String>()
    let unique = reasons.filter { seen.insert($0).inserted }
    return Array(unique.prefix(3))
}
