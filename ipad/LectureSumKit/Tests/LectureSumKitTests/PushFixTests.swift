import XCTest
@testable import LectureSumKit

/// Uploader that behaves like the app's background-session one: starts the transfer and returns "in flight".
final class InFlightUploader: BackgroundUploader, @unchecked Sendable {
    func upload(file: URL, uploadId: String, offset: Int) async throws { throw UploadError.inFlight }
}

final class ThrowingUploader: BackgroundUploader, @unchecked Sendable {
    let error: Error
    init(_ e: Error) { error = e }
    func upload(file: URL, uploadId: String, offset: Int) async throws { throw error }
}

final class PushFixTests: XCTestCase {
    var tmp: URL!
    var store: LocalStore!
    override func setUpWithError() throws {
        tmp = FileManager.default.temporaryDirectory.appendingPathComponent("pf-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        store = try LocalStore(url: tmp.appendingPathComponent("db.sqlite"))
    }
    override func tearDown() { try? FileManager.default.removeItem(at: tmp) }

    func engine(_ api: FakeAPI, _ up: BackgroundUploader = FakeUploader()) -> SyncEngine {
        let fa = FeedApply(store: store, source: ThrowingTail(pages: []), pdfDir: tmp.appendingPathComponent("pdf"),
                           orphanInkDir: tmp.appendingPathComponent("orphan"))
        return SyncEngine(store: store, apply: fa, api: api, uploader: up, containerDir: tmp)
    }
    func writeFile(_ name: String, _ n: Int = 10) throws { try Data(repeating: 7, count: n).write(to: tmp.appendingPathComponent(name)) }
    func body(_ api: FakeAPI, last: Bool = true) -> [String: Any]? {
        (last ? api.bodies.last : api.bodies.first).flatMap { (try? JSONSerialization.jsonObject(with: $0)) as? [String: Any] }
    }

    // I4
    func testInFlightUploadDoesNotBlockInk() async throws {
        try writeFile("a.pdf")
        try store.putInk(InkPage(docId: "222222222222", page: 1, data: Data([1]), updatedAt: "2026-01-01T00:00:00Z", dirty: true))
        let api = FakeAPI { m, p, _, _ in
            if m == "GET", p.hasPrefix("/uploads/") { return (200, j(["offset": 3])) }
            if m == "PUT", p.contains("/ink/") { return (204, Data()) }
            return (404, Data())
        }
        let e = engine(api, InFlightUploader())
        try await e.enqueue(.uploadDocument(id: "111111111111", courseId: "aaaaaaaaaaaa", title: "T", file: "a.pdf"))
        try await e.enqueue(.putInk(docId: "222222222222", page: 1))
        await e.pushPending()
        XCTAssertTrue(api.calls.contains("PUT /documents/222222222222/ink/1"))
        let rows = try store.outboxRows()
        let up = try XCTUnwrap(rows.first { $0.item.kind == "uploadDocument" })
        XCTAssertEqual(up.state, "queued"); XCTAssertEqual(up.attempts, 0)
        XCTAssertGreaterThan(up.nextAt, Date().timeIntervalSince1970 + 5)
        // completion wakes the row immediately and finish runs
        let api2Calls = api.calls.count
        await e.uploadCompleted(uploadId: "111111111111")
        XCTAssertGreaterThan(api.calls.count, api2Calls)
    }

    func testCancellationIsNotAFailure() async throws {
        try writeFile("a.pdf")
        let api = FakeAPI { m, p, _, _ in m == "GET" && p.hasPrefix("/uploads/") ? (200, j(["offset": 0])) : (404, Data()) }
        let e = engine(api, ThrowingUploader(CancellationError()))
        try await e.enqueue(.uploadDocument(id: "111111111111", courseId: "aaaaaaaaaaaa", title: "T", file: "a.pdf"))
        await e.pushPending()
        let r = try XCTUnwrap(store.outboxRows().first)
        XCTAssertEqual(r.attempts, 0); XCTAssertEqual(r.state, "queued"); XCTAssertEqual(r.nextAt, 0)
        let e2 = engine(api, ThrowingUploader(URLError(.cancelled)))
        await e2.pushPending()
        XCTAssertEqual(try store.outboxRows().first?.attempts, 0)
    }

    // I1
    func testRemappedIdsAreResolvedForRecordingAndInk() async throws {
        try writeFile("Recordings-a.m4a")
        try store.upsert(Course(id: "aaaaaaaaaaaa", name: "X", pending: true))
        let api = FakeAPI { m, p, _, _ in
            if m == "GET", p.hasPrefix("/uploads/") { return (200, j(["offset": 10])) }
            if p.hasSuffix("/finish") { return (201, j(["id": "jjjjjjjjjjjj", "course_id": "bbbbbbbbbbbb", "title": "t", "type": "lecture", "status": "queued"])) }
            if m == "PUT" { return (204, Data()) }
            return (404, Data())
        }
        let e = engine(api)
        // rows written with the temp ids BEFORE the remap happens
        try await e.enqueue(.uploadRecording(jobId: "jjjjjjjjjjjj", courseId: "aaaaaaaaaaaa", title: "t", type: "lecture", lang: "auto",
                                             recordedAt: "2026-01-01T00:00:00Z", pins: [], file: "Recordings-a.m4a"))
        try store.remapCourse(from: "aaaaaaaaaaaa", to: "bbbbbbbbbbbb")
        XCTAssertEqual(store.resolveCourse("aaaaaaaaaaaa"), "bbbbbbbbbbbb")
        await e.pushPending()
        XCTAssertEqual(body(api)?["course_id"] as? String, "bbbbbbbbbbbb")

        // ink: enqueue AFTER the remap with the stale doc id (notebook still open)
        try store.upsert(Document(id: "dddddddddddd", courseId: "bbbbbbbbbbbb", title: "T", filename: "t.pdf"))
        try store.remapDocument(from: "oooooooooooo", to: "dddddddddddd")
        try store.putInk(InkPage(docId: "dddddddddddd", page: 1, data: Data([1]), updatedAt: "2026-01-01T00:00:00Z", dirty: true))
        try await e.enqueue(.putInk(docId: "oooooooooooo", page: 1))
        await e.pushPending()
        XCTAssertTrue(api.calls.contains("PUT /documents/dddddddddddd/ink/1"), "\(api.calls)")
    }

    // I3
    func testPinLimits() {
        let long = String(repeating: "😀", count: 300)
        let pins = (0..<600).map { Pin(t: Double($0), label: long) }
        let base: [String: Any] = ["kind": "job", "id": "x"]
        let out = SyncEngine.finishPins(pins, base: base)
        XCTAssertLessThanOrEqual(out.count, 500)
        XCTAssertTrue(out.allSatisfy { ($0["label"] as! String).unicodeScalars.count <= 200 })
        var b = base; b["pins"] = out
        XCTAssertLessThan(try JSONSerialization.data(withJSONObject: b).count, 60 * 1024)
        XCTAssertEqual(SyncEngine.finishPins([Pin(t: 1, label: "ok")], base: base).count, 1)
    }

    // Snapshot
    func testSnapshotBlocksPush() async throws {
        let api = FakeAPI { _, _, _, _ in (201, courseJSON("aaaaaaaaaaaa", "X")) }
        let e = engine(api)
        try store.setKV("sync.snapshot", "1")
        try await e.enqueue(.createCourse(id: "aaaaaaaaaaaa", name: "X", color: nil))
        await e.pushPending()
        XCTAssertTrue(api.calls.isEmpty)
        try store.setKV("sync.snapshot", "0")
        await e.pushPending()
        XCTAssertEqual(api.calls, ["POST /courses"])
    }

    // offset == 0 after finish
    func testZeroOffsetAfterFinishUsesGetNotReupload() async throws {
        try writeFile("d.pdf")
        let up = FakeUploader()
        let api = FakeAPI { m, p, _, _ in
            if p == "/documents/dddddddddddd" { return (200, docJSON("dddddddddddd", "aaaaaaaaaaaa")) }
            if m == "GET", p.hasPrefix("/uploads/") { return (200, j(["offset": 0])) }
            return (500, Data())
        }
        let e = engine(api, up)
        try store.upsert(Document(id: "dddddddddddd", courseId: "aaaaaaaaaaaa", title: "T", filename: "t.pdf", pending: true))
        try await e.enqueue(.uploadDocument(id: "dddddddddddd", courseId: "aaaaaaaaaaaa", title: "T", file: "d.pdf"))
        await e.pushPending()
        XCTAssertTrue(up.offsets.isEmpty)
        XCTAssertFalse(api.calls.contains { $0.hasSuffix("/finish") })
        XCTAssertEqual(try store.document(id: "dddddddddddd")?.pending, false)
        XCTAssertEqual(try store.outboxQueuedCount(), 0)
    }

    func testDocumentAlreadyFinishedWithFileMovedIsDone() async throws {
        let api = FakeAPI { _, _, _, _ in (500, Data()) }
        let e = engine(api)
        try store.upsert(Document(id: "dddddddddddd", courseId: "aaaaaaaaaaaa", title: "T", filename: "t.pdf", pending: false))
        try await e.enqueue(.uploadDocument(id: "dddddddddddd", courseId: "aaaaaaaaaaaa", title: "T", file: "gone.pdf"))
        await e.pushPending()
        XCTAssertTrue(api.calls.isEmpty)
        XCTAssertTrue(try store.outboxRows().isEmpty)
    }

    // isBlocked / failed dependency
    func testItemsBehindFailedCourseAreReported() async throws {
        try writeFile("d.pdf")
        let api = FakeAPI { _, _, _, _ in (400, Data("bad".utf8)) }
        let e = engine(api)
        try await e.enqueue(.createCourse(id: "aaaaaaaaaaaa", name: "X", color: nil))
        try await e.enqueue(.uploadDocument(id: "dddddddddddd", courseId: "aaaaaaaaaaaa", title: "T", file: "d.pdf"))
        await e.pushPending()
        await e.pushPending()
        let blocked = await e.blockedItems()
        XCTAssertEqual(blocked.map(\.item.kind), ["uploadDocument"])
        XCTAssertEqual(api.calls, ["POST /courses"])
    }

    func testPruneDropsOldDoneRows() throws {
        let s = try store.enqueueOutbox(.createCourse(id: "aaaaaaaaaaaa", name: "X", color: nil))
        try store.outboxMarkDone(seq: s)
        try store.outboxPrune(now: Date())
        XCTAssertEqual(try rowCount(), 1)
        try store.outboxPrune(now: Date().addingTimeInterval(31 * 86400))
        XCTAssertEqual(try rowCount(), 0)
    }
    private func rowCount() throws -> Int { try store.outboxRowsIncludingDone() }
}

// I6: a host presenting another fingerprint is skipped; the next host is used.
final class StubProtocol: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var fpByHost: [String: String] = [:]
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let host = request.url?.host ?? ""
        let path = request.url?.path ?? ""
        var data = Data("{}".utf8)
        if path.hasSuffix("/hello") {
            data = try! JSONSerialization.data(withJSONObject: ["name": "m", "version": "1", "fp": Self.fpByHost[host] ?? "", "epoch": "e", "server_time": "t"])
        }
        let resp = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

final class FailoverMismatchTests: XCTestCase {
    func session() -> URLSession {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [StubProtocol.self]
        return URLSession(configuration: cfg)
    }

    func testMismatchOnFirstHostFallsThroughToHealthyHost() async throws {
        StubProtocol.fpByHost = ["a.test": "ff00", "b.test": "aa11"]
        let t = Transport(endpoint: Endpoint(hosts: ["a.test", "b.test"], host: "a.test", port: 8443, fp: "aa11"),
                          tokens: MemoryTokenStore(), session: session())
        let (st, _, _) = try await t.request("GET", "/changes")
        XCTAssertEqual(st, 200)
        let h = await t.currentEndpoint().host
        XCTAssertEqual(h, "b.test")
        let sel = try await t.selectHost()
        XCTAssertEqual(sel, "b.test")
    }

    func testAllMismatchThrowsMismatch() async throws {
        StubProtocol.fpByHost = ["a.test": "ff00", "b.test": "ee00"]
        let t = Transport(endpoint: Endpoint(hosts: ["a.test", "b.test"], host: "a.test", port: 8443, fp: "aa11"),
                          tokens: MemoryTokenStore(), session: session())
        do { _ = try await t.request("GET", "/changes"); XCTFail("expected throw") }
        catch SyncError.fingerprintMismatch {}
        do { _ = try await t.selectHost(); XCTFail("expected throw") }
        catch SyncError.fingerprintMismatch {}
    }
}
