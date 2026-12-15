import XCTest
@testable import LectureSumKit

final class ImportHelpersTests: XCTestCase {
    func testOwnership() throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent("ih-\(UUID().uuidString)")
        let docs = root.appendingPathComponent("Documents"), tmp = root.appendingPathComponent("tmp")
        try fm.createDirectory(at: docs.appendingPathComponent("Inbox"), withIntermediateDirectories: true)
        try fm.createDirectory(at: tmp, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: root) }
        func own(_ u: URL) -> Bool { ImportHelpers.isAppOwnedInboxCopy(url: u, documents: docs, tmp: tmp) }
        XCTAssertTrue(own(docs.appendingPathComponent("Inbox/x.pdf")))
        XCTAssertTrue(own(tmp.appendingPathComponent("y.pdf")))
        XCTAssertFalse(own(URL(fileURLWithPath: "/private/var/mobile/Library/Mobile Documents/com~apple~CloudDocs/Inbox/x.pdf")))
        XCTAssertFalse(own(docs.appendingPathComponent("Inbox/../Secret/x.pdf")))
        XCTAssertFalse(own(docs.appendingPathComponent("Other/x.pdf")))
        let outside = root.appendingPathComponent("outside"); try fm.createDirectory(at: outside, withIntermediateDirectories: true)
        try fm.createSymbolicLink(at: docs.appendingPathComponent("Inbox/link"), withDestinationURL: outside)
        XCTAssertFalse(own(docs.appendingPathComponent("Inbox/link/x.pdf")))
    }
}
