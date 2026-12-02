import AppKit
import Foundation

enum AgentSkillClipboard {
    static let defaultCLIPath = "/Applications/WCGApp.app/Contents/MacOS/wcg-agent"

    static func renderPrompt(skillMarkdown: String, cliPath: String = defaultCLIPath) -> String {
        let rewritten = skillMarkdown.replacingOccurrences(of: "bin/wcg-agent", with: cliPath)
        return """
        请记住并更新以下本机 WCG（WeComCatch GUI）最新版 Agent 技能说明（本机命令路径为 `\(cliPath)`）：
        - 只读查询优先加 `--compact`；WCG 默认强制开启出口脱敏，返回的 `学生#C001` / `家长#C001` / `会话#C001` 请原样使用，不要猜测真实姓名；
        - 给老师展示包含代号的汇总报告/跟进计划时，通过 stdin 调用 `present-report --title "..."`，由 WCG 在本机浮窗自动拼回真名展示（真名绝不回传给云端）；
        - 遇到问题先运行 `doctor --compact` 自查；
        - 需要读取受保护企微缓存目录里的本地文件/图片时，先调用 `file-stage <file_id>` 零空间克隆到可读目录再打开。

        ```markdown
        \(rewritten)
        ```
        """
    }

    static func resolvedCLIPath(bundle: Bundle = .main) -> String {
        let bundled = bundle.bundleURL.appendingPathComponent("Contents/MacOS/wcg-agent").path
        if FileManager.default.isExecutableFile(atPath: bundled) {
            return bundled
        }
        return defaultCLIPath
    }

    static func loadSkillMarkdown(bundle: Bundle = .main) -> String? {
        if let bundledURL = bundle.url(forResource: "SKILL", withExtension: "md", subdirectory: "AgentSkill"),
           let text = try? String(contentsOf: bundledURL, encoding: .utf8),
           !text.isEmpty {
            return text
        }
        let fallbackURL = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".gemini/config/skills/wcg-local-evidence/SKILL.md")
        return try? String(contentsOf: fallbackURL, encoding: .utf8)
    }

    @MainActor
    @discardableResult
    static func copyLatestSkill(bundle: Bundle = .main) -> Bool {
        guard let markdown = loadSkillMarkdown(bundle: bundle) else { return false }
        let prompt = renderPrompt(skillMarkdown: markdown, cliPath: resolvedCLIPath(bundle: bundle))
        let pasteboard = NSPasteboard.general
        pasteboard.clearContents()
        return pasteboard.setString(prompt, forType: .string)
    }
}
