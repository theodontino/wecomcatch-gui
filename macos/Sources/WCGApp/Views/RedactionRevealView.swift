// RedactionRevealView.swift - 本机真名报告展示与一键代号转译浮窗

import SwiftUI

struct RedactionRevealView: View {
    @ObservedObject var controller: RedactionPanelController
    @State private var showRotateConfirm = false
    @State private var showManualInput = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            headerBar

            if let note = controller.statusNote, !note.isEmpty {
                HStack(spacing: 6) {
                    Image(systemName: "lock.shield.fill")
                        .foregroundStyle(.green)
                    Text(note)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Spacer()
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(.green.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
            }

            if !controller.unresolvedTokens.isEmpty {
                HStack(spacing: 6) {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .foregroundStyle(.orange)
                    Text("存在未识别代号：\(controller.unresolvedTokens.joined(separator: "、"))")
                        .font(.caption)
                        .foregroundStyle(.orange)
                    Spacer()
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(.orange.opacity(0.1), in: RoundedRectangle(cornerRadius: 8))
            }

            if showManualInput {
                VStack(alignment: .leading, spacing: 6) {
                    Text("粘贴含代号文本（如 学生#C001、家长#C002）")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    TextEditor(text: $controller.manualInput)
                        .font(.body)
                        .frame(height: 110)
                        .overlay(
                            RoundedRectangle(cornerRadius: 8)
                                .stroke(.quaternary, lineWidth: 1)
                        )
                    HStack {
                        Spacer()
                        Button("立即本地还原") {
                            Task {
                                await controller.unmaskAndShow(
                                    title: "手动真名转译",
                                    maskedText: controller.manualInput
                                )
                            }
                        }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.small)
                        .disabled(controller.isBusy)
                    }
                }
            }

            ScrollView {
                if controller.currentText.isEmpty {
                    VStack(spacing: 8) {
                        Image(systemName: "eye.slash.circle")
                            .font(.largeTitle)
                            .foregroundStyle(.secondary)
                        Text("暂无可显示的还原内容")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                        Text("当外部 Agent 调用 present-report 或你复制含 #Cxxx 代号的文本后，真名会自动呈现在这里。")
                            .font(.caption)
                            .foregroundStyle(.tertiary)
                            .multilineTextAlignment(.center)
                    }
                    .frame(maxWidth: .infinity, minHeight: 240)
                    .padding()
                } else {
                    Text(controller.currentText)
                        .font(.body)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(12)
                }
            }
            .background(.background.secondary, in: RoundedRectangle(cornerRadius: 10))
            .overlay(
                RoundedRectangle(cornerRadius: 10)
                    .stroke(.quaternary, lineWidth: 1)
            )

            footerBar
        }
        .padding(16)
        .frame(minWidth: 540, minHeight: 420)
        .alert("确认手动轮换代号库？", isPresented: $showRotateConfirm) {
            Button("取消", role: .cancel) {}
            Button("确认轮换", role: .destructive) {
                Task { await controller.rotateLedger() }
            }
        } message: {
            Text("轮换后所有学生/家长/会话都会分配全新代号，之前外部 Agent 聊天记录中的旧代号将不再匹配。")
        }
    }

    private var headerBar: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(controller.currentTitle)
                    .font(.headline)
                Text("本地映射 \(controller.entryCount) 条 · 永久稳定（仅手动轮换）")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Spacer()
            Toggle(
                "强制脱敏",
                isOn: Binding(
                    get: { controller.enabled },
                    set: { value in Task { await controller.setEnabled(value) } }
                )
            )
            .toggleStyle(.switch)
            .controlSize(.small)
            .disabled(controller.isBusy)
        }
    }

    private var footerBar: some View {
        HStack(spacing: 8) {
            Button {
                Task { await controller.revealClipboard() }
            } label: {
                Label("还原剪贴板", systemImage: "doc.on.clipboard")
            }
            .buttonStyle(.bordered)
            .controlSize(.small)

            Button {
                withAnimation { showManualInput.toggle() }
            } label: {
                Label(showManualInput ? "收起输入框" : "粘贴转译", systemImage: "square.and.pencil")
            }
            .buttonStyle(.bordered)
            .controlSize(.small)

            Button(role: .destructive) {
                showRotateConfirm = true
            } label: {
                Label("轮换代号库", systemImage: "arrow.triangle.2.circlepath")
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(controller.isBusy)

            Spacer()

            Button {
                controller.copyRestoredToPasteboard()
            } label: {
                Label("复制真名版", systemImage: "doc.on.doc")
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.small)
            .disabled(controller.currentText.isEmpty)
        }
    }
}
