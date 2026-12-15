import XCTest
@testable import LectureSumKit

final class TransportFallbackTests: XCTestCase {
    nonisolated(unsafe) static var server: TestServer?
    override func setUpWithError() throws { Self.server = try TestServer.start() }
    override func tearDown() { Self.server?.stop(); Self.server = nil }

    func testFallsBackFromDeadAndInvalidHosts() async throws {
        let p = try await Self.server!.pairPayload()
        let tokens = MemoryTokenStore()
        let ep = try await Transport.pair(payload: p, deviceName: "t", deviceId: IDs.new(), tokens: tokens)
        var bad = ep
        bad.host = "203.0.113.1"
        bad.hosts = ["203.0.113.1", "127.0.0.1"]
        let t = Transport(endpoint: bad, tokens: tokens)
        await t.setPreferredHost("bad host")
        let start = Date()
        let (st, _, _) = try await t.request("GET", "/changes?since=0&limit=1&wait=0")
        XCTAssertEqual(st, 200)
        XCTAssertLessThan(Date().timeIntervalSince(start), 30)
        let cur = await t.currentEndpoint().host
        XCTAssertEqual(cur, "127.0.0.1")
    }
}
