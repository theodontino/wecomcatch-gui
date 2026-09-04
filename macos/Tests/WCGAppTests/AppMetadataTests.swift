import XCTest
@testable import WCGApp

final class AppMetadataTests: XCTestCase {
    func testReadsFullVersionBuildNumberAndUTCBuildTime() {
        let metadata = WCGAppMetadata(infoDictionary: [
            "WCGFullVersion": "0.8.0-beta.1",
            "CFBundleShortVersionString": "0.8.0",
            "CFBundleVersion": "8",
            "WCGBuildTime": "2026-08-11T08:30:00Z",
        ])

        XCTAssertEqual(metadata.version, "0.8.0-beta.1")
        XCTAssertEqual(metadata.buildNumber, "8")
        XCTAssertEqual(metadata.buildTime, "2026-08-11T08:30:00Z")
        XCTAssertEqual(metadata.versionLabel, "0.8.0-beta.1 (8)")
        XCTAssertEqual(metadata.buildTimeLabel, "2026-08-11T08:30:00Z UTC")
    }

    func testFallsBackToBundleVersionAndMarksMissingMetadata() {
        let metadata = WCGAppMetadata(infoDictionary: [
            "CFBundleShortVersionString": "0.8.0",
        ])

        XCTAssertEqual(metadata.version, "0.8.0")
        XCTAssertEqual(metadata.buildNumber, "未记录")
        XCTAssertEqual(metadata.buildTime, "未记录")
        XCTAssertEqual(metadata.versionLabel, "0.8.0")
        XCTAssertEqual(metadata.buildTimeLabel, "未记录")
    }
}
