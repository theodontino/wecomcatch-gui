// OverviewView.swift - 概览页

import SwiftUI

struct OverviewView: View {
    @Environment(AppModel.self) private var appModel

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                // 页面标题
                headerSection

                // 指标卡片网格
                if let overview = appModel.lastOverview {
                    metricsGrid(overview)
                } else if appModel.backendStatus == .unknown {
                    loadingView
                }

                // 工作流流水线（P1 扩展）
                pipelineSection

                Spacer(minLength: 32)
            }
            .padding(24)
        }
    }

    private var headerSection: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("WCC 理想工作流")
                .font(.caption)
                .foregroundStyle(.secondary)
                .textCase(.uppercase)
            Text("把散落的企微消息，变成下游可直接处理的信息流")
                .font(.title.bold())
            Text("WeComCatch 负责采集、整理和减负：发现新增消息，保存可追溯原文，完成去重、切段与基础过滤，再交付通用候选消息包。")
                .font(.body)
                .foregroundStyle(.secondary)
                .padding(.top, 4)
        }
    }

    private func metricsGrid(_ overview: OverviewData) -> some View {
        LazyVGrid(columns: [
            GridItem(.flexible(), spacing: 12),
            GridItem(.flexible(), spacing: 12),
            GridItem(.flexible(), spacing: 12),
        ], spacing: 12) {
            MetricCard(label: "会话", value: "\(overview.conversations)", systemImage: "message")
            MetricCard(label: "消息", value: "\(overview.messages)", systemImage: "text.bubble")
            MetricCard(label: "消息包", value: "\(overview.messagePackages)", systemImage: "box")
            MetricCard(label: "待分诊", value: "\(overview.pendingTriage)", systemImage: "funnel", accent: overview.pendingTriage > 0 ? .orange : nil)
            MetricCard(label: "待中转", value: "\(overview.pendingHandoff)", systemImage: "paperplane", accent: overview.pendingHandoff > 0 ? .blue : nil)
            MetricCard(label: "异常", value: "\(overview.openExceptions)", systemImage: "exclamationmark.triangle", accent: overview.openExceptions > 0 ? .red : nil)
        }
    }

    private var loadingView: some View {
        HStack(spacing: 8) {
            ProgressView().controlSize(.small)
            Text("正在加载概览…")
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity)
        .padding(40)
    }

    private var pipelineSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("工作流")
                .font(.headline)
            HStack(spacing: 0) {
                PipelineStep(number: 1, title: "抓取", systemImage: "arrow.down", done: true)
                PipelineArrow()
                PipelineStep(number: 2, title: "确定性初筛", systemImage: "funnel", done: true)
                PipelineArrow()
                PipelineStep(number: 3, title: "LLM 筛选", systemImage: "brain", done: false)
                PipelineArrow()
                PipelineStep(number: 4, title: "异常中心", systemImage: "exclamationmark.triangle", done: false)
                PipelineArrow()
                PipelineStep(number: 5, title: "中转仓库", systemImage: "box.truck", done: false)
            }
        }
    }
}

/// 指标卡片
struct MetricCard: View {
    let label: String
    let value: String
    let systemImage: String
    var accent: Color?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Image(systemName: systemImage)
                    .foregroundStyle(accent ?? .accentColor)
                Spacer()
            }
            Text(value)
                .font(.system(size: 28, weight: .semibold, design: .rounded))
            Text(label)
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .padding(16)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
    }
}

/// 流水线步骤
struct PipelineStep: View {
    let number: Int
    let title: String
    let systemImage: String
    let done: Bool

    var body: some View {
        VStack(spacing: 6) {
            ZStack {
                Circle()
                    .fill(done ? Color.accentColor : Color.secondary.opacity(0.2))
                    .frame(width: 32, height: 32)
                Image(systemName: systemImage)
                    .font(.system(size: 14))
                    .foregroundStyle(done ? .white : .secondary)
            }
            Text(title)
                .font(.caption2)
                .foregroundStyle(done ? .primary : .secondary)
        }
        .frame(maxWidth: .infinity)
    }
}

struct PipelineArrow: View {
    var body: some View {
        Image(systemName: "chevron.right")
            .font(.caption2)
            .foregroundStyle(.tertiary)
            .frame(width: 16)
    }
}
