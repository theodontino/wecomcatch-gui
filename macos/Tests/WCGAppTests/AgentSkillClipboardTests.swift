import XCTest
@testable import WCGApp

final class AgentSkillClipboardTests: XCTestCase {
    func testRenderPromptRewritesCLIPathAndIncludesKeyFlags() {
        let rendered = AgentSkillClipboard.renderPrompt(
            skillMarkdown: "Run `bin/wcg-agent status` first.",
            cliPath: "/Applications/WCGApp.app/Contents/MacOS/wcg-agent"
        )
        XCTAssertTrue(rendered.contains("/Applications/WCGApp.app/Contents/MacOS/wcg-agent status"))
        XCTAssertFalse(rendered.contains("bin/wcg-agent"))
        XCTAssertTrue(rendered.contains("--compact"))
        XCTAssertTrue(rendered.contains("强制开启出口脱敏"))
        XCTAssertTrue(rendered.contains("present-report"))
        XCTAssertTrue(rendered.contains("file-stage"))
    }
}
