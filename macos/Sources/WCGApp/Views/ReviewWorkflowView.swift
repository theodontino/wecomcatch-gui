import SwiftUI

struct ReviewWorkflowView: View {
    @Environment(AppModel.self) private var appModel
    @State private var acknowledged = false
    private var workspace: ReviewWorkflowWorkspace { appModel.reviewWorkflow }

    var body: some View {
        WCGCard(usesGlass: false) {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("逐项证据复核与中转").font(.headline)
                        Text("查看来源 → 明确确认 → 本地发布 → 核对回执与恢复")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("刷新复核与回执") { Task { await workspace.refresh() } }
                        .buttonStyle(.bordered).disabled(workspace.loading || workspace.busy)
                }
                if workspace.loading { ProgressView("读取复核状态…") }
                if let error = workspace.error { Text(error).font(.caption).foregroundStyle(.orange) }
                if let notice = workspace.notice { Text(notice).font(.caption).foregroundStyle(.secondary) }
                if workspace.hasLoaded && workspace.candidates.isEmpty {
                    Text("当前没有可复核的就绪候选。姓名或模型例外仍在下方队列处理。")
                        .font(.caption).foregroundStyle(.secondary)
                }
                ForEach(workspace.candidates) { candidate in
                    Button {
                        acknowledged = false
                        Task { await workspace.select(candidate.id) }
                    } label: {
                        HStack {
                            Text(candidate.conversationTitle)
                            Text(candidate.id).font(.caption.monospaced()).foregroundStyle(.secondary)
                            Spacer()
                            Text(candidate.approval == nil ? "待核对证据" : "证据已确认").font(.caption)
                            if workspace.selectedID == candidate.id { Image(systemName: "checkmark.circle.fill") }
                        }
                    }
                    .buttonStyle(.bordered).disabled(workspace.busy)
                }
                if let candidate = workspace.detail { detail(candidate) }
            }
        }
        .task { await workspace.refresh() }
        .onChange(of: workspace.plan?.action) { _, _ in acknowledged = false }
        .onDisappear { acknowledged = false; workspace.cancelPlan() }
    }

    @ViewBuilder
    private func detail(_ candidate: ReviewWorkflowCandidate) -> some View {
        Divider()
        VStack(alignment: .leading, spacing: 10) {
            Text("目标 \(candidate.id) · 来源 \(candidate.sourceId)")
                .font(.caption.monospaced()).textSelection(.enabled)
            Text("证据时间：\(candidate.timeRange.start ?? "未知") 至 \(candidate.timeRange.end ?? "未知")")
                .font(.caption).foregroundStyle(.secondary)
            if candidate.unknownDirections > 0 {
                Text("\(candidate.unknownDirections) 条方向未知；必须人工核对，不能据此确认待回复。")
                    .font(.caption).foregroundStyle(.orange)
            }
            if let evidence = candidate.evidence {
                ForEach(evidence.messages) { message in
                    VStack(alignment: .leading, spacing: 4) {
                        Text("\(messageDirectionLabel(message.direction)) · \(message.sentAt ?? message.timeContext ?? "时间未知")")
                            .font(.caption).foregroundStyle(.secondary)
                        Text(message.content ?? "（无正文）").textSelection(.enabled)
                        Text("来源消息 \(message.id)").font(.caption2.monospaced()).foregroundStyle(.secondary)
                    }
                    .padding(10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color.secondary.opacity(0.06), in: RoundedRectangle(cornerRadius: 8))
                }
            } else {
                Text("来源证据无法重建：\(candidate.evidenceError ?? "证据不可用")")
                    .font(.caption).foregroundStyle(.orange)
            }
            Text(candidate.approval == nil ? "这份证据版本尚未确认。" : "这份证据版本已确认 · \(candidate.approval?.confirmedAt ?? "时间未知")")
                .font(.caption)
            Text(candidate.durableState.markerValid ? "不可变中转包已完成写入。" : candidate.durableState.packageExists ? "中转包写入未完成，可先预演恢复。" : "尚未发布到本地中转目录。")
                .font(.caption).foregroundStyle(.secondary)
            Text(ReceiptPresentation.label(candidate.receipt)).font(.caption.bold())
            if candidate.receipt?.outcome == "pending_review" {
                Text("接收回执表示 ST 已收件；正式教学记录仍需 ST 人工审核。")
                    .font(.caption).foregroundStyle(.secondary)
            } else if candidate.receipt?.status == "retryable_failure" || candidate.receipt?.status == "rejected" {
                Text("请在 ST 核对或恢复消费。这里的发布恢复用于修复本地包写入，回执仍由 ST 产生。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            HStack {
                Button("预演证据确认") { Task { await workspace.prepare(.confirm) } }
                Button("预演本地发布") { Task { await workspace.prepare(.publish) } }
                    .disabled(candidate.approval == nil)
                Button("预演发布恢复") { Task { await workspace.prepare(.recover) } }
                    .disabled(candidate.approval == nil || !candidate.recoverable)
            }
            .buttonStyle(.bordered)
            .disabled(workspace.busy || candidate.evidence == nil)
            if let plan = workspace.plan, let action = workspace.pendingAction {
                VStack(alignment: .leading, spacing: 8) {
                    Text("预演完成：\(action.label) · \(plan.candidate.id)").font(.subheadline.bold())
                    Text(plan.reversibility == "local_record" ? "将保存本机教师确认记录；证据变化后须重新确认。" : "将提交不可变本地中转包。发布完成后，WCG 不删除或覆盖该包。")
                        .font(.caption).foregroundStyle(.secondary)
                    Toggle("我已核对目标、来源时间和上述证据，确认执行本次操作", isOn: $acknowledged)
                        .font(.caption)
                    HStack {
                        Button("明确执行：\(action.label)") { Task { await workspace.applyPreparedAction() } }
                            .buttonStyle(.borderedProminent).disabled(!acknowledged || workspace.busy)
                        Button("取消本次计划") { workspace.cancelPlan(); acknowledged = false }
                            .buttonStyle(.bordered).disabled(workspace.busy)
                        if workspace.busy { ProgressView().controlSize(.small) }
                    }
                }
                .padding(12)
                .background(Color.accentColor.opacity(0.07), in: RoundedRectangle(cornerRadius: 8))
            }
        }
    }
}
