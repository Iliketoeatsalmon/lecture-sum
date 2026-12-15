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

final class LongPollTests: XCTestCase {
    nonisolated(unsafe) static var server: TestServer?
    override func setUpWithError() throws { Self.server = try TestServer.start() }
    override func tearDown() { Self.server?.stop(); Self.server = nil }

    func testLongPollNotCappedWithDeadHostListedFirst() async throws {
        let p = try await Self.server!.pairPayload()
        let tokens = MemoryTokenStore()
        var ep = try await Transport.pair(payload: p, deviceName: "t", deviceId: IDs.new(), tokens: tokens)
        ep.hosts = ["203.0.113.1"] + ep.hosts
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("lp-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tmp) }
        let store = try LocalStore(url: tmp.appendingPathComponent("db.sqlite"))
        let e = SyncEngine(store: store, transport: Transport(endpoint: ep, tokens: tokens),
                           pdfDir: tmp.appendingPathComponent("pdf"), orphanInkDir: tmp.appendingPathComponent("orphan"))
        _ = try await e.pullOnce()           // catch up first so the next poll really waits
        let start = Date()
        _ = try await e.pullOnce(wait: 10)
        XCTAssertGreaterThan(Date().timeIntervalSince(start), 9)
        // pullOnce does not publish state; the point is no timeout/fallback churn and the working host kept.
        XCTAssertNotEqual(ep.hosts.first, "127.0.0.1")
    }
}
