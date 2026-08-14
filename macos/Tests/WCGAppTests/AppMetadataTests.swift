import XCTest
@testable import WCGApp

final class AppMetadataTests: XCTestCase {
    func testReadsFullVersionBuildNumberAndUTCBuildTime() {
        let metadata = WCGAppMetadata(infoDictionary: [
            "WCGFullVersion": "0.7.0-beta.1",
            "CFBundleShortVersionString": "0.7.0",
            "CFBundleVersion": "7",
            "WCGBuildTime": "2026-08-11T08:30:00Z",
        ])

        XCTAssertEqual(metadata.version, "0.7.0-beta.1")
        XCTAssertEqual(metadata.buildNumber, "7")
        XCTAssertEqual(metadata.buildTime, "2026-08-11T08:30:00Z")
        XCTAssertEqual(metadata.versionLabel, "0.7.0-beta.1 (7)")
        XCTAssertEqual(metadata.buildTimeLabel, "2026-08-11T08:30:00Z UTC")
    }

    func testFallsBackToBundleVersionAndMarksMissingMetadata() {
        let metadata = WCGAppMetadata(infoDictionary: [
            "CFBundleShortVersionString": "0.7.0",
        ])

        XCTAssertEqual(metadata.version, "0.7.0")
        XCTAssertEqual(metadata.buildNumber, "未记录")
        XCTAssertEqual(metadata.buildTime, "未记录")
        XCTAssertEqual(metadata.versionLabel, "0.7.0")
        XCTAssertEqual(metadata.buildTimeLabel, "未记录")
    }
}
