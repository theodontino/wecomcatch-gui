import XCTest
@testable import WCGApp

final class IslandOverlayTests: XCTestCase {
    func testNotchPlacementAndFallback() {
        XCTAssertEqual(
            WCGIslandPresentation.placement(
                usesIsland: true,
                safeTop: 32,
                frameWidth: 1512,
                leftAuxWidth: 650,
                rightAuxWidth: 650
            ),
            .notch(width: 212)
        )

        // 用户关闭“贴在刘海两侧”或无刘海外接屏，均回落到菜单栏下方
        XCTAssertEqual(
            WCGIslandPresentation.placement(
                usesIsland: false,
                safeTop: 32,
                frameWidth: 1512,
                leftAuxWidth: 650,
                rightAuxWidth: 650
            ),
            .belowMenuBar
        )
        XCTAssertEqual(
            WCGIslandPresentation.placement(
                usesIsland: true,
                safeTop: 0,
                frameWidth: 1920,
                leftAuxWidth: nil,
                rightAuxWidth: nil
            ),
            .belowMenuBar
        )
    }

    func testIslandEarLabelsReflectTargetAndProgress() throws {
        let syncJSON = #"""
        {"id":"t1","command":"sync-start","status":"running","progress":42,"currentTargetTitle":"高一化学虚构群","controlsWeComWindow":true}
        """#
        let syncTask = try JSONDecoder().decode(TaskInfo.self, from: Data(syncJSON.utf8))
        XCTAssertEqual(WCGIslandPresentation.leftEarLabel(for: syncTask), "抓取 高一化学虚构群")
        XCTAssertEqual(WCGIslandPresentation.rightEarLabel(for: syncTask), "42%")

        let initialJSON = #"""
        {"id":"t2","command":"sync-start","status":"running","controlsWeComWindow":true}
        """#
        let initialTask = try JSONDecoder().decode(TaskInfo.self, from: Data(initialJSON.utf8))
        XCTAssertEqual(WCGIslandPresentation.leftEarLabel(for: initialTask), "同步企微")
        XCTAssertEqual(WCGIslandPresentation.rightEarLabel(for: initialTask), "勿动企微")
    }
}
