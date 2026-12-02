// RedactionPanelController.swift - 强制出口脱敏总开关、代号库轮换、剪贴板代号感知与自动真名浮窗

import AppKit
import Combine
import Foundation
import SwiftUI

struct RedactionStatusResponse: Codable, Sendable {
    let enabled: Bool
    let entryCount: Int
    let rotatedAt: String?
    let latestReportId: Int
}

struct RedactionToggleRequest: Codable, Sendable {
    let enabled: Bool
}

struct RedactionUnmaskRequest: Codable, Sendable {
    let text: String
}

struct RedactionUnmaskResponse: Codable, Sendable {
    let text: String
    let replacedCount: Int
    let unresolvedTokens: [String]
}

struct PresentedReportItem: Codable, Sendable, Identifiable {
    let id: Int
    let title: String
    let markdown: String
    let replacedCount: Int
    let unresolvedTokens: [String]
    let createdAt: String
}

struct PresentedReportEnvelope: Codable, Sendable {
    let report: PresentedReportItem?
}

@MainActor
final class RedactionPanelController: ObservableObject {
    static let shared = RedactionPanelController()

    @Published var enabled: Bool = true
    @Published var entryCount: Int = 0
    @Published var rotatedAt: String? = nil
    @Published var clipboardTokenCount: Int = 0
    @Published var currentTitle: String = "本地真名转译"
    @Published var currentText: String = ""
    @Published var unresolvedTokens: [String] = []
    @Published var replacedCount: Int = 0
    @Published var manualInput: String = ""
    @Published var statusNote: String? = nil
    @Published var isBusy: Bool = false

    private weak var appModel: AppModel?
    private var panel: NSPanel?
    private var timer: Timer?
    private var lastReportId: Int = 0
    private var lastPasteboardChangeCount: Int = NSPasteboard.general.changeCount
    private var lastClipboardText: String = ""

    private static let tokenRegex = try! NSRegularExpression(
        pattern: "(?:学生|家长|会话|成员)#C\\d{3,}"
    )

    private init() {}

    func install(appModel: AppModel) {
        self.appModel = appModel
        guard timer == nil else { return }
        Task { await refreshStatus() }
        timer = Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.tick()
            }
        }
    }

    func refreshStatus() async {
        guard let api = appModel?.apiClient else { return }
        if let status = try? await api.fetchRedactionStatus() {
            enabled = status.enabled
            entryCount = status.entryCount
            rotatedAt = status.rotatedAt
            if lastReportId == 0 {
                lastReportId = status.latestReportId
            }
        }
    }

    func setEnabled(_ newValue: Bool) async {
        guard let api = appModel?.apiClient else { return }
        isBusy = true
        defer { isBusy = false }
        do {
            let status = try await api.toggleRedaction(enabled: newValue)
            enabled = status.enabled
            entryCount = status.entryCount
            rotatedAt = status.rotatedAt
            appModel?.notify(newValue ? "已开启强制 Agent 出口脱敏" : "已暂停强制 Agent 出口脱敏（仅本机直出）")
        } catch {
            appModel?.notify("切换脱敏开关失败：\(error.localizedDescription)")
        }
    }

    func rotateLedger() async {
        guard let api = appModel?.apiClient else { return }
        isBusy = true
        defer { isBusy = false }
        do {
            let status = try await api.rotateRedactionLedger()
            entryCount = status.entryCount
            rotatedAt = status.rotatedAt
            statusNote = "已重新轮换 \(status.entryCount) 条代号映射"
            appModel?.notify("代号库已手动轮换（共 \(status.entryCount) 条）")
        } catch {
            appModel?.notify("轮换代号库失败：\(error.localizedDescription)")
        }
    }

    func unmaskAndShow(title: String = "本地真名转译", maskedText: String) async {
        guard let api = appModel?.apiClient else { return }
        let trimmed = maskedText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        isBusy = true
        defer { isBusy = false }
        do {
            let result = try await api.unmaskRedactionText(maskedText)
            currentTitle = title
            currentText = result.text
            replacedCount = result.replacedCount
            unresolvedTokens = result.unresolvedTokens
            statusNote = "已还原 \(result.replacedCount) 处代号（纯本机显示，不会回传给云端 Agent）"
            showPanel()
        } catch {
            statusNote = "本地转译失败：\(error.localizedDescription)"
            showPanel()
        }
    }

    func revealClipboard() async {
        let clip = NSPasteboard.general.string(forType: .string) ?? lastClipboardText
        guard !clip.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            openManualPanel()
            return
        }
        manualInput = clip
        await unmaskAndShow(title: "剪贴板真名转译", maskedText: clip)
    }

    func copyRestoredToPasteboard() {
        guard !currentText.isEmpty else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(currentText, forType: .string)
        lastPasteboardChangeCount = NSPasteboard.general.changeCount
        statusNote = "已复制真名版到剪贴板"
    }

    func openManualPanel() {
        showPanel()
    }

    func closePanel() {
        panel?.orderOut(nil)
    }

    private func tick() {
        inspectPasteboard()
        guard appModel?.backendStatus == .running else { return }
        Task { await pollLatestReport() }
    }

    private func inspectPasteboard() {
        let count = NSPasteboard.general.changeCount
        guard count != lastPasteboardChangeCount else { return }
        lastPasteboardChangeCount = count
        guard let text = NSPasteboard.general.string(forType: .string), !text.isEmpty else {
            clipboardTokenCount = 0
            return
        }
        let range = NSRange(text.startIndex..., in: text)
        let matches = Self.tokenRegex.numberOfMatches(in: text, range: range)
        clipboardTokenCount = matches
        if matches > 0 {
            lastClipboardText = text
        }
    }

    private func pollLatestReport() async {
        guard let api = appModel?.apiClient else { return }
        guard let envelope = try? await api.fetchLatestPresentedReport(afterId: lastReportId),
              let report = envelope.report else { return }
        lastReportId = report.id
        currentTitle = report.title
        currentText = report.markdown
        replacedCount = report.replacedCount
        unresolvedTokens = report.unresolvedTokens
        statusNote = "由外部 Agent 触发本机展示 · 已还原 \(report.replacedCount) 处代号（未回传云端）"
        showPanel()
    }

    private func showPanel() {
        if panel == nil {
            let p = NSPanel(
                contentRect: NSRect(x: 0, y: 0, width: 620, height: 520),
                styleMask: [.titled, .closable, .resizable, .utilityWindow],
                backing: .buffered,
                defer: false
            )
            p.title = "WCG 本地真名转译"
            p.isFloatingPanel = true
            p.level = .floating
            p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
            p.isReleasedWhenClosed = false
            p.contentView = NSHostingView(rootView: RedactionRevealView(controller: self))
            p.center()
            panel = p
        }
        panel?.title = currentTitle.isEmpty ? "WCG 本地真名转译" : "WCG · \(currentTitle)"
        panel?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }
}
