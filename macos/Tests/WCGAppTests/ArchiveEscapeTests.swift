import AppKit
import XCTest
@testable import WCGApp

final class ArchiveEscapeTests: XCTestCase {
    @MainActor
    func testUnmodifiedEscapeOnly() async throws {
        func key(_ code: UInt16, _ modifiers: NSEvent.ModifierFlags = []) throws -> NSEvent {
            try XCTUnwrap(NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: modifiers,
                timestamp: 0, windowNumber: 0, context: nil, characters: "", charactersIgnoringModifiers: "",
                isARepeat: false, keyCode: code))
        }
        XCTAssertTrue(ArchiveEscape.isEscape(try key(53)))
        XCTAssertTrue(ArchiveEscape.isEscape(try key(53, .capsLock)))
        XCTAssertFalse(ArchiveEscape.isEscape(try key(53, .command)))
        XCTAssertFalse(ArchiveEscape.isEscape(try key(53, [.command, .option])))
        XCTAssertFalse(ArchiveEscape.isEscape(try key(36)))
    }

    @MainActor
    func testEscapeOnlyForActiveDesktopCapture() async throws {
        let idle = NativeWork(state: "idle", done: 0, total: 0)
        let busy = NativeWork(state: "running", done: 1, total: 3)
        XCTAssertFalse(ArchiveEscape.needsEscape(nil, []))
        XCTAssertTrue(ArchiveEscape.needsEscape(AgentActivity(ding: busy, library: idle, fetch: idle), []))
        XCTAssertTrue(ArchiveEscape.needsEscape(AgentActivity(ding: idle, library: idle, fetch: busy), []))
        XCTAssertFalse(ArchiveEscape.needsEscape(AgentActivity(ding: idle, library: busy, fetch: idle), []))
        for command in ["sync-start", "direction-repair", "draft-fill", "export"] {
            let json = #"{"id":"test","command":"\#(command)","status":"running"}"#
            let task = try JSONDecoder().decode(TaskInfo.self, from: Data(json.utf8))
            XCTAssertEqual(ArchiveEscape.needsEscape(nil,[task]), ["sync-start","direction-repair"].contains(command))
        }
    }
}
