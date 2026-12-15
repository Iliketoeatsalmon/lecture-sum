import XCTest
@testable import LectureSumKit

final class NotebookHelpersTests: XCTestCase {
    func testSanitize() {
        XCTAssertEqual(NotebookHelpers.sanitize("a/b:c"), "a_b_c")
        XCTAssertEqual(NotebookHelpers.sanitize("  "), "สไลด์")
    }
    func testIsoOffset() {
        let s = NotebookHelpers.isoNow(Date(timeIntervalSince1970: 0), tz: TimeZone(secondsFromGMT: 7 * 3600)!)
        XCTAssertEqual(s, "1970-01-01T07:00:00.000+07:00")
    }
    func testRotation() {
        XCTAssertEqual(NotebookHelpers.displaySize(width: 10, height: 20, rotation: 90), CGSize(width: 20, height: 10))
        XCTAssertEqual(NotebookHelpers.displaySize(width: 10, height: 20, rotation: 180), CGSize(width: 10, height: 20))
        XCTAssertEqual(NotebookHelpers.displaySize(width: 10, height: 20, rotation: -90), CGSize(width: 20, height: 10))
    }
}
