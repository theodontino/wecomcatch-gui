// ReportsView.swift - 日报与周报页
// 附加工具：基于已生成摘要做确定性聚合，生成 Markdown 报表并导出

import SwiftUI

struct ReportsView: View {
    @Environment(AppModel.self) private var appModel

    @State private var items: [SummaryReport] = []
    @State private var selected: SummaryReport? = nil
    @State private var periodType: String = "daily"
    @State private var anchorDate: Date = Date()
    @State private var scope: String = "feedback_only"
    @State private var loading: Bool = false
    @State private var generating: Bool = false
    @State private var exporting: Bool = false

    private let periodLabels: [String: String] = [
        "daily": "日报",
        "weekly": "周报",
    ]

    private let scopeLabels: [String: String] = [
        "feedback_only": "仅反馈相关",
        "important": "全部重要内容",
        "all": "完整会话",
    ]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                PageHeader(
                    eyebrow: "附加工具 · 确定性聚合",
                    title: "日报与周报",
                    description: "基于已生成的会话摘要聚合出日报或周报，不调用模型。报表可导出为 Markdown 与 JSON。"
                )

                // 顶部控制条
                WCGCard {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack(spacing: 16) {
                            // 周期选择
                            VStack(alignment: .leading, spacing: 4) {
                                Text("周期类型").font(.caption).foregroundStyle(.secondary)
                                Picker("周期", selection: $periodType) {
                                    ForEach(periodLabels.sorted(by: { $0.key < $1.key }), id: \.key) { key, label in
                                        Text(label).tag(key)
                                    }
                                }
                                .pickerStyle(.segmented)
                                .frame(width: 160)
                            }

                            // 锚点日期
                            VStack(alignment: .leading, spacing: 4) {
                                Text("锚点日期").font(.caption).foregroundStyle(.secondary)
                                DatePicker("", selection: $anchorDate, displayedComponents: .date)
                                    .labelsHidden()
                                    .frame(width: 160)
                            }

                            // 有效消息池范围
                            VStack(alignment: .leading, spacing: 4) {
                                Text("有效消息池").font(.caption).foregroundStyle(.secondary)
                                Picker("范围", selection: $scope) {
                                    ForEach(scopeLabels.sorted(by: { $0.key < $1.key }), id: \.key) { key, label in
                                        Text(label).tag(key)
                                    }
                                }
                                .pickerStyle(.menu)
                                .frame(width: 180)
                            }

                            Spacer()

                            // 生成按钮
                            Button {
                                Task { await generate() }
                            } label: {
                                if generating {
                                    ProgressView().controlSize(.small).tint(.white)
                                    Text("生成中…")
                                } else {
                                    Text("生成报表")
                                }
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(generating)
                        }
                    }
                }

                // 左右双栏
                HSplitView {
                    // 左：报表列表
                    VStack(spacing: 0) {
                        HStack {
                            Text("报表列表").font(.headline)
                            Spacer()
                            Text("\(items.count) 份").font(.caption).foregroundStyle(.secondary)
                        }
                        .padding(12)

                        Divider()

                        if loading {
                            HStack(spacing: 8) {
                                ProgressView().controlSize(.small)
                                Text("正在加载…").foregroundStyle(.secondary)
                            }
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                        } else if items.isEmpty {
                            EmptyState(
                                title: "暂无报表",
                                body: "选择周期与锚点日期后生成首份报表。"
                            )
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                        } else {
                            List(selection: Binding(
                                get: { selected },
                                set: { newValue in selected = newValue }
                            )) {
                                ForEach(items, id: \.id) { report in
                                    ReportRow(report: report, scopeLabel: scopeLabels[report.scope ?? ""] ?? report.scope ?? "")
                                        .tag(report)
                                }
                            }
                            .listStyle(.plain)
                        }
                    }
                    .frame(minWidth: 280)

                    // 右：选中报表预览
                    VStack(alignment: .leading, spacing: 0) {
                        if let selected {
                            ReportPreview(
                                report: selected,
                                exporting: exporting,
                                onExport: { Task { await exportReport(selected) } }
                            )
                        } else {
                            EmptyState(
                                title: "选择一份报表",
                                body: "右侧会展示 Markdown 预览，可导出为 Markdown 与 JSON 文件。"
                            )
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                        }
                    }
                    .frame(minWidth: 420)
                }
            }
            .padding(24)
        }
        .task {
            await refresh()
        }
    }

    /// 拉取已有报表列表
    private func refresh() async {
        await MainActor.run { loading = true }
        do {
            let result = try await appModel.apiClient.fetchReports(limit: 50)
            await MainActor.run {
                items = result
                if selected == nil { selected = result.first }
                loading = false
            }
        } catch {
            await MainActor.run {
                loading = false
                appModel.notify(error.localizedDescription)
            }
        }
    }

    /// 生成新报表
    private func generate() async {
        await MainActor.run { generating = true }
        do {
            let report = try await appModel.apiClient.createReport(
                periodType: periodType,
                anchorDate: stringFromDate(anchorDate),
                scope: scope
            )
            await MainActor.run {
                generating = false
                appModel.notify("已生成\(periodLabels[periodType] ?? periodType)")
                selected = report
            }
            await refresh()
        } catch {
            await MainActor.run {
                generating = false
                appModel.notify(error.localizedDescription)
            }
        }
    }

    /// 导出选中报表
    private func exportReport(_ report: SummaryReport) async {
        await MainActor.run { exporting = true }
        do {
            _ = try await appModel.apiClient.exportReport(reportId: report.id)
            await MainActor.run {
                exporting = false
                appModel.notify("已导出 Markdown 与 JSON")
            }
        } catch {
            await MainActor.run {
                exporting = false
                appModel.notify(error.localizedDescription)
            }
        }
    }

    /// 日期转字符串
    private func stringFromDate(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.dateFormat = "yyyy-MM-dd"
        formatter.locale = Locale(identifier: "en_US_POSIX")
        return formatter.string(from: date)
    }
}

// MARK: - 报表列表项

private struct ReportRow: View {
    let report: SummaryReport
    let scopeLabel: String

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: report.periodType == "weekly" ? "calendar.badge.clock" : "calendar")
                .foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 4) {
                Text(report.title ?? "未命名报表")
                    .font(.body.bold())
                    .lineLimit(1)
                HStack(spacing: 8) {
                    Text("\(report.summaryIds.count) 条摘要")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    if !scopeLabel.isEmpty {
                        Pill(text: scopeLabel, tone: .blue)
                    }
                    if let created = report.createdAt {
                        Text(String(created.prefix(10)))
                            .font(.caption2)
                            .foregroundStyle(.tertiary)
                    }
                }
            }
            Spacer()
        }
        .padding(.vertical, 4)
    }
}

// MARK: - 报表预览

private struct ReportPreview: View {
    let report: SummaryReport
    let exporting: Bool
    let onExport: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // 头部
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(report.title ?? "未命名报表")
                        .font(.title3.bold())
                    Text("\(report.summaryIds.count) 条摘要 · \(report.periodType == "weekly" ? "周报" : "日报")")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Button {
                    onExport()
                } label: {
                    if exporting {
                        ProgressView().controlSize(.small)
                        Text("导出中…")
                    } else {
                        Text("导出 Markdown + JSON")
                    }
                }
                .buttonStyle(.bordered)
                .disabled(exporting)
            }
            .padding(16)

            Divider()

            // Markdown 预览
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if let markdown = report.contentMarkdown, !markdown.isEmpty {
                        Text(markdown)
                            .font(.body)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                    } else {
                        Text("该报表没有可预览的正文。")
                            .foregroundStyle(.secondary)
                    }
                }
                .padding(16)
            }
        }
    }
}
