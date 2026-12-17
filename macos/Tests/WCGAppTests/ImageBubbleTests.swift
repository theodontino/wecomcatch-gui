import WCGAX
import XCTest

final class ImageBubbleTests: XCTestCase {
  func testTimeLabelUsesNearestPrecedingSeparatorInEitherEnumerationOrder() {
    let row = CGRect(x: 70, y: 160, width: 320, height: 28)
    let dates = [
      (CGRect(x: 0, y: 210, width: 440, height: 20), "newer"),
      (CGRect(x: 0, y: 126, width: 440, height: 20), "matching"),
      (CGRect(x: 0, y: 20, width: 440, height: 20), "older"),
    ]
    XCTAssertEqual(precedingTimeLabel(row, separators: dates), "matching")
    XCTAssertEqual(precedingTimeLabel(row, separators: dates.reversed()), "matching")
    XCTAssertEqual(precedingTimeLabel(.zero, separators: dates), "")
    XCTAssertEqual(precedingTimeLabel(row, separators: [dates[0]]), "")
    XCTAssertEqual(precedingTimeLabel(row, separators: dates + [(dates[1].0, "conflict")]), "")
  }

  func testContentVersusAvatarAndDecorations() {
    let table = CGRect(x: 0, y: -200, width: 921, height: 1406)
    let avatar = CGRect(x: 869, y: 454, width: 38, height: 38)
    let frame = CGRect(x: 621, y: 454, width: 242, height: 157)
    XCTAssertEqual(imageBubbleAvatar(frame, table: table, icons: [avatar]), avatar)
    XCTAssertNil(imageBubbleAvatar(avatar, table: table, icons: [avatar]))
    XCTAssertNil(imageBubbleAvatar(frame, table: table, icons: [avatar, avatar]))
    XCTAssertNil(imageBubbleAvatar(frame, table: table, icons: []))
    XCTAssertNil(imageBubbleAvatar(frame.offsetBy(dx: -80, dy: 0), table: table, icons: [avatar]))
    XCTAssertNil(imageBubbleAvatar(frame.offsetBy(dx: 0, dy: 80), table: table, icons: [avatar]))
    XCTAssertNil(
      imageBubbleAvatar(
        CGRect(x: 865, y: 445, width: 47, height: 47), table: table, icons: [avatar]))
    let left = CGRect(x: 14, y: 20, width: 38, height: 38)
    XCTAssertEqual(
      imageBubbleAvatar(CGRect(x: 70, y: 51, width: 160, height: 186), table: table, icons: [left]),
      left)
  }
}
