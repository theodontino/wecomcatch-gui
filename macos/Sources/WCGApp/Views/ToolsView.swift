// ToolsView.swift - 工具与诊断页
// 顶部三 tab：处理流水线 / 候选消息包 / 运行概览

import SwiftUI

struct ToolsView: View {
    @Environment(AppModel.self) private var appModel

    @State private var view: ToolsTab = .pipeline

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // 顶部 tab 切换条
            HStack(spacing: 8) {
                ForEach(ToolsTab.allCases) { tab in
                    Button {
                        view = tab
                    } label: {
                        HStack(spacing: 6) {
                            Image(systemName: tab.systemImage)
                            Text(tab.label)
                        }
                        .font(.caption.weight(view == tab ? .semibold : .regular))
                        .foregroundColor(view == tab ? .accentColor : .secondary)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 6)
                        .background(
                            view == tab ? Color.accentColor.opacity(0.12) : Color.clear,
                            in: RoundedRectangle(cornerRadius: 6)
                        )
                    }
                    .buttonStyle(.plain)
                }
                Spacer()
            }
            .padding(.horizontal, 24)
            .padding(.top, 16)
            .padding(.bottom, 8)

            Divider()

            // 内容区
            Group {
                switch view {
                case .pipeline:
                    pipelineTab
                case .packages:
                    MessagePackagesView()
                case .overview:
                    overviewTab
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    /// 处理流水线 tab：三层消息入库主工作流
    private var pipelineTab: some View {
        PipelineView(
            notify: { appModel.notify($0) },
            onActivityChange: { appModel.pipelineActivity = $0 }
        )
    }

    /// 运行概览 tab：跳转入口
    private var overviewTab: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                PageHeader(
                    eyebrow: "工具与诊断",
                    title: "运行概览",
                    description: "快速跳转到诊断与处理入口。"
                )

                WCGCard {
                    VStack(alignment: .leading, spacing: 12) {
                        overviewLink(
                            icon: "exclamationmark.triangle",
                            title: "异常中心",
                            description: "处理确定性初筛、LLM 筛选与中转发布失败",
                            action: { appModel.currentPage = .exceptions }
                        )
                        Divider()
                        overviewLink(
                            icon: "box",
                            title: "候选消息包",
                            description: "浏览按水位切分的候选消息包与判定理由",
                            action: { view = .packages }
                        )
                        Divider()
                        overviewLink(
                            icon: "wrench.and.screwdriver",
                            title: "处理流水线",
                            description: "查看确定性初筛与 LLM 筛选实时进度",
                            action: { view = .pipeline }
                        )
                    }
                }
            }
            .padding(24)
        }
    }

    /// 概览跳转按钮
    private func overviewLink(
        icon: String,
        title: String,
        description: String,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: icon)
                    .font(.title3)
                    .foregroundColor(.accentColor)
                    .frame(width: 28)
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(.body.bold())
                    Text(description)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Image(systemName: "chevron.right")
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

// MARK: - ToolsTab

enum ToolsTab: String, CaseIterable, Identifiable {
    case pipeline
    case packages
    case overview

    var id: String { rawValue }

    var label: String {
        switch self {
        case .pipeline: "处理流水线"
        case .packages: "候选消息包"
        case .overview: "运行概览"
        }
    }

    var systemImage: String {
        switch self {
        case .pipeline: "wrench.and.screwdriver"
        case .packages: "box"
        case .overview: "gauge"
        }
    }
}
