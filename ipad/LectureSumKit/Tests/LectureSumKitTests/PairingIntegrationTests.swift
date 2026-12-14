import XCTest
@testable import LectureSumKit

final class PairingIntegrationTests: XCTestCase {
    nonisolated(unsafe) static var server: TestServer?

    override func setUpWithError() throws { Self.server = try TestServer.start() }
    override func tearDown() { Self.server?.stop(); Self.server = nil }

    func testPairAndHello() async throws {
        let s = Self.server!
        let p = try await s.pairPayload()
        let tokens = MemoryTokenStore()
        let ep = try await Transport.pair(payload: p, deviceName: "iPad Test", deviceId: IDs.new(), tokens: tokens)
        XCTAssertNotNil(tokens.load())
        let t = Transport(endpoint: ep, tokens: tokens)
        let h = try await t.hello(host: ep.host!)
        XCTAssertEqual(h.fp, p.fp)
        let c = try await t.json("GET", "/courses")
        XCTAssertTrue(c is [Any] || c is [String: Any])
        let n = try await s.deviceCount(); XCTAssertEqual(n, 1)
    }

    func testFingerprintMismatch() async throws {
        let s = Self.server!
        var p = try await s.pairPayload()
        p = PairingPayload(v: 1, hosts: p.hosts, port: p.port, fp: String(repeating: "0", count: 64), code: p.code)
        let tokens = MemoryTokenStore()
        do {
            _ = try await Transport.pair(payload: p, deviceName: "x", deviceId: IDs.new(), tokens: tokens)
            XCTFail("expected mismatch")
        } catch { XCTAssertEqual(error as? SyncError, .fingerprintMismatch) }
        XCTAssertNil(tokens.load())
        let n = try await s.deviceCount(); XCTAssertEqual(n, 0)
    }

    func testBadToken() async throws {
        let s = Self.server!
        let p = try await s.pairPayload()
        let tokens = MemoryTokenStore()
        let ep = try await Transport.pair(payload: p, deviceName: "x", deviceId: IDs.new(), tokens: tokens)
        try tokens.save("bogus")
        let t = Transport(endpoint: ep, tokens: tokens)
        do { _ = try await t.json("GET", "/courses"); XCTFail() }
        catch { XCTAssertEqual(error as? SyncError, .unauthorized) }
    }

    func testHostFailover() async throws {
        let s = Self.server!
        let p = try await s.pairPayload()
        let p2 = PairingPayload(v: 1, hosts: ["10.255.255.1", "127.0.0.1"], port: p.port, fp: p.fp, code: p.code)
        let start = Date()
        let ep = try await Transport.pair(payload: p2, deviceName: "x", deviceId: IDs.new(), tokens: MemoryTokenStore())
        XCTAssertEqual(ep.host, "127.0.0.1")
        XCTAssertLessThan(Date().timeIntervalSince(start), 10)
    }
}
