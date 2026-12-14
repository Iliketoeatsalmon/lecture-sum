import XCTest
@testable import LectureSumKit

final class TransportTests: XCTestCase {
    let fp = String(repeating: "ab", count: 32)

    func testParseValid() throws {
        let s = #"{"v":1,"hosts":["a.local","10.0.0.2"],"port":47820,"fp":"\#(fp)","code":"123456"}"#
        let p = try PairingPayload.parse(s)
        XCTAssertEqual(p.hosts.count, 2); XCTAssertEqual(p.port, 47820); XCTAssertEqual(p.code, "123456")
    }

    func testParseInvalid() {
        for s in ["", "nope", #"{"v":2,"hosts":["a"],"port":1,"fp":"x","code":"1"}"#,
                  #"{"v":1,"hosts":[],"port":1,"fp":"\#(fp)","code":"1"}"#,
                  #"{"v":1,"hosts":["a"],"port":1,"fp":"short","code":"1"}"#] {
            XCTAssertThrowsError(try PairingPayload.parse(s), s) { XCTAssertEqual($0 as? SyncError, .badPayload) }
        }
    }

    func testMemoryStore() throws {
        let m = MemoryTokenStore()
        XCTAssertNil(m.load())
        try m.save("t"); XCTAssertEqual(m.load(), "t")
        m.clear(); XCTAssertNil(m.load())
    }

    func testFingerprint() {
        XCTAssertEqual(fingerprintHex(Data()), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
        XCTAssertTrue(fingerprintsMatch("AB", "ab")); XCTAssertFalse(fingerprintsMatch("ab", "ac"))
    }

    func testKeychain() throws {
        #if !os(iOS)
        try XCTSkipUnless(ProcessInfo.processInfo.environment["LS_KEYCHAIN_TEST"] == "1", "set LS_KEYCHAIN_TEST=1")
        #endif
        let k = KeychainTokenStore(service: "lecturesum.sync.test"); defer { k.clear() }
        try k.save("x"); XCTAssertEqual(k.load(), "x")
        try k.save("y"); XCTAssertEqual(k.load(), "y")
    }
}
