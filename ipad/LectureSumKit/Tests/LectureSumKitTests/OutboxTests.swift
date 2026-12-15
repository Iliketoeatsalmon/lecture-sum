import XCTest
@testable import LectureSumKit

final class FakeAPI: PushAPI, @unchecked Sendable {
    typealias Handler = @Sendable (String, String, Data?, [String: String]) -> (Int, Data)
    private let lock = NSLock()
    private var _calls: [String] = []
    private var _bodies: [Data] = []
    var bodies: [Data] { lock.withLock { _bodies } }
    var handler: Handler
    init(_ h: @escaping Handler) { handler = h }
    var calls: [String] { lock.withLock { _calls } }
    func request(_ method: String, _ path: String, body: Data?, headers: [String: String],
                 timeout: TimeInterval) async throws -> (Int, Data, [String: String]) {
        lock.withLock { _calls.append("\(method) \(path)"); if let body { _bodies.append(body) } }
        let (st, d) = handler(method, path, body, headers)
        return (st, d, ["X-Updated-At": "2026-01-01T00:00:00+00:00"])
    }
}

final class FakeUploader: BackgroundUploader, @unchecked Sendable {
    private let lock = NSLock()
    private var _offsets: [Int] = []
    var offsets: [Int] { lock.withLock { _offsets } }
    func upload(file: URL, uploadId: String, offset: Int) async throws { lock.withLock { _offsets.append(offset) } }
}

func j(_ o: Any) -> Data { try! JSONSerialization.data(withJSONObject: o) }

func courseJSON(_ id: String, _ name: String) -> Data { j(["id": id, "name": name, "archived": 0]) }
func docJSON(_ id: String, _ c: String) -> Data { j(["id": id, "course_id": c, "title": "T", "filename": "t.pdf", "pages": 1, "pack_status": "none"]) }

final class OutboxTests: XCTestCase {
    var tmp: URL!
    var store: LocalStore!
    override func setUpWithError() throws {
        tmp = FileManager.default.temporaryDirectory.appendingPathComponent("ob-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        store = try LocalStore(url: tmp.appendingPathComponent("db.sqlite"))
    }
    override func tearDown() { try? FileManager.default.removeItem(at: tmp) }

    func engine(_ api: FakeAPI, _ up: FakeUploader = FakeUploader()) -> SyncEngine {
        let fa = FeedApply(store: store, source: ThrowingTail(pages: []), pdfDir: tmp.appendingPathComponent("pdf"),
                           orphanInkDir: tmp.appendingPathComponent("orphan"))
        return SyncEngine(store: store, apply: fa, api: api, uploader: up, containerDir: tmp)
    }

    func writeFile(_ name: String, _ n: Int = 10) throws {
        try Data(repeating: 7, count: n).write(to: tmp.appendingPathComponent(name))
    }


    /// Standard server: course create ok, uploads report full size once PUT, finish returns doc.
    func okAPI(size: Int = 10) -> FakeAPI {
        FakeAPI { m, p, _, _ in
            if p == "/courses" { return (201, courseJSON("aaaaaaaaaaaa", "X")) }
            if m == "GET", p.hasPrefix("/uploads/") { return (200, j(["offset": size])) }
            if p.hasSuffix("/finish") { return (201, docJSON("dddddddddddd", "aaaaaaaaaaaa")) }
            return (404, Data())
        }
    }

    func testDependencyWaitAndOrdering() async throws {
        try writeFile("d.pdf")
        let api = okAPI()
        let e = engine(api)
        try await e.enqueue(.uploadDocument(id: "dddddddddddd", courseId: "aaaaaaaaaaaa", title: "T", file: "d.pdf"))
        try await e.enqueue(.createCourse(id: "aaaaaaaaaaaa", name: "X", color: nil))
        try await e.enqueue(.requestPack(docId: "eeeeeeeeeeee"))
        await e.pushPending()
        // doc waits for the course; the unrelated pack request still runs (404 -> failed, no block)
        XCTAssertEqual(api.calls.first, "POST /courses")
        XCTAssertFalse(api.calls.contains { $0.hasSuffix("/finish") })
        await e.pushPending()
        XCTAssertTrue(api.calls.contains("POST /uploads/dddddddddddd/finish"))
        let pend = await e.pendingCount()
        XCTAssertEqual(pend, 0)
    }

    func testBackoffPerItem() async throws {
        let api = FakeAPI { _, _, _, _ in (500, Data("boom".utf8)) }
        let e = engine(api)
        try await e.enqueue(.createCourse(id: "aaaaaaaaaaaa", name: "X", color: nil))
        await e.pushPending()
        await e.pushPending()
        XCTAssertEqual(api.calls.count, 1, "second push is inside the backoff window")
        let r = try XCTUnwrap(store.outboxRows().first)
        XCTAssertEqual(r.attempts, 1)
        XCTAssertEqual(r.state, "queued")
        XCTAssertEqual(r.nextAt - Date().timeIntervalSince1970, 1, accuracy: 1.5)
    }

    func testInkCoalescing() async throws {
        let e = engine(okAPI())
        try await e.enqueue(.putInk(docId: "dddddddddddd", page: 1))
        try await e.enqueue(.putInk(docId: "dddddddddddd", page: 1))
        try await e.enqueue(.putInk(docId: "dddddddddddd", page: 1))
        var n = await e.pendingCount(); XCTAssertEqual(n, 1)
        try await e.enqueue(.putInk(docId: "dddddddddddd", page: 2))
        n = await e.pendingCount(); XCTAssertEqual(n, 2)
    }

    func testCourseRemapRewritesQueuedPayloads() async throws {
        try writeFile("d.pdf")
        try store.upsert(Course(id: "aaaaaaaaaaaa", name: "X", pending: true))
        let api = FakeAPI { m, p, _, _ in
            if p == "/courses" { return (409, j(["detail": "dup", "id": "bbbbbbbbbbbb"])) }
            if m == "GET" { return (200, j(["offset": 10])) }
            if p.hasSuffix("/finish") { return (201, docJSON("dddddddddddd", "bbbbbbbbbbbb")) }
            return (404, Data())
        }
        let e = engine(api)
        try await e.enqueue(.createCourse(id: "aaaaaaaaaaaa", name: "X", color: nil))
        try await e.enqueue(.uploadDocument(id: "dddddddddddd", courseId: "aaaaaaaaaaaa", title: "T", file: "d.pdf"))
        await e.pushPending()
        XCTAssertNil(try store.course(id: "aaaaaaaaaaaa"))
        XCTAssertEqual(try store.course(id: "bbbbbbbbbbbb")?.pending, false)
        // queued upload was rewritten to the server course id and ran in the same pass
        XCTAssertTrue(api.calls.contains("POST /uploads/dddddddddddd/finish"))
        XCTAssertEqual(api.bodies.last.flatMap { (try? JSONSerialization.jsonObject(with: $0)) as? [String: Any] }?["course_id"] as? String, "bbbbbbbbbbbb")
        XCTAssertEqual(try store.document(id: "dddddddddddd")?.courseId, "bbbbbbbbbbbb")
    }

    func testDocumentDuplicateRemap() async throws {
        try writeFile("d.pdf")
        try store.upsert(Document(id: "dddddddddddd", courseId: "aaaaaaaaaaaa", title: "T", filename: "t.pdf", pending: true))
        let api = FakeAPI { m, p, _, _ in
            if m == "GET" { return (200, j(["offset": 10])) }
            if p.hasSuffix("/finish") {
                var o = try! JSONSerialization.jsonObject(with: docJSON("ffffffffffff", "aaaaaaaaaaaa")) as! [String: Any]
                o["duplicate"] = true
                return (200, j(o))
            }
            return (200, docJSON("ffffffffffff", "aaaaaaaaaaaa"))
        }
        let e = engine(api)
        try await e.enqueue(.uploadDocument(id: "dddddddddddd", courseId: "aaaaaaaaaaaa", title: "T", file: "d.pdf"))
        try await e.enqueue(.putInk(docId: "dddddddddddd", page: 1))
        try await e.enqueue(.requestPack(docId: "dddddddddddd"))
        await e.pushPending()
        XCTAssertNil(try store.document(id: "dddddddddddd"))
        XCTAssertEqual(try store.document(id: "ffffffffffff")?.pending, false)
        XCTAssertFalse(FileManager.default.fileExists(atPath: tmp.appendingPathComponent("d.pdf").path))
        XCTAssertTrue(api.calls.contains("POST /documents/ffffffffffff/pack"))
        XCTAssertFalse(api.calls.contains("POST /documents/dddddddddddd/pack"))
    }

    func testDuplicateRemapKeepsNotebookPDF() async throws {
        let pdf = tmp.appendingPathComponent("pdf"); try FileManager.default.createDirectory(at: pdf, withIntermediateDirectories: true)
        try Data(repeating: 7, count: 10).write(to: pdf.appendingPathComponent("dddddddddddd.pdf"))
        try store.upsert(Document(id: "dddddddddddd", courseId: "aaaaaaaaaaaa", title: "T", filename: "t.pdf", pending: true))
        let api = FakeAPI { m, p, _, _ in
            if m == "GET" { return (200, j(["offset": 10])) }
            return (200, docJSON("ffffffffffff", "aaaaaaaaaaaa"))
        }
        let e = engine(api)
        try await e.enqueue(.uploadDocument(id: "dddddddddddd", courseId: "aaaaaaaaaaaa", title: "T", file: "pdf/dddddddddddd.pdf"))
        await e.pushPending()
        XCTAssertTrue(FileManager.default.fileExists(atPath: pdf.appendingPathComponent("ffffffffffff.pdf").path))
        XCTAssertFalse(FileManager.default.fileExists(atPath: pdf.appendingPathComponent("dddddddddddd.pdf").path))
    }

    func testEnqueueWakesPush() async throws {
        let api = FakeAPI { _, p, _, _ in p == "/courses" ? (201, courseJSON("aaaaaaaaaaaa", "X")) : (404, Data()) }
        let e = engine(api)
        await e.setWakeOnEnqueue(true)
        try store.upsert(Course(id: "aaaaaaaaaaaa", name: "X", pending: true))
        try await e.enqueue(.createCourse(id: "aaaaaaaaaaaa", name: "X", color: nil))
        for _ in 0..<10 where !api.calls.contains("POST /courses") { try await Task.sleep(for: .milliseconds(100)) }
        XCTAssertTrue(api.calls.contains("POST /courses"))
    }

    func testResumeUsesServerOffsetAndMismatchRetry() async throws {
        try writeFile("d.pdf", 10)
        final class Up: BackgroundUploader, @unchecked Sendable {
            let lock = NSLock(); var offs: [Int] = []; var served = 4
            func upload(file: URL, uploadId: String, offset: Int) async throws {
                lock.withLock { offs.append(offset) }
                if offset == 4 { throw UploadError.offsetMismatch(6) }
                lock.withLock { served = 10 }
            }
        }
        let up = Up()
        let api = FakeAPI { m, p, _, _ in
            if m == "GET" { return (200, j(["offset": up.lock.withLock { up.served }])) }
            return (201, docJSON("dddddddddddd", "aaaaaaaaaaaa"))
        }
        // server starts at 4; first PUT says "actually 6" -> we retry from 6
        up.served = 4
        let e = engine(api, FakeUploader())
        let e2 = SyncEngine(store: store, apply: FeedApply(store: store, source: ThrowingTail(pages: []), pdfDir: tmp, orphanInkDir: tmp),
                            api: api, uploader: up, containerDir: tmp)
        _ = e
        try await e2.enqueue(.uploadDocument(id: "dddddddddddd", courseId: "aaaaaaaaaaaa", title: "T", file: "d.pdf"))
        await e2.pushPending()
        XCTAssertEqual(up.offs, [4, 6])
        let pend = await e2.pendingCount(); XCTAssertEqual(pend, 0)
    }

    func testPermanentFailureSurfacesAndRetryDiscard() async throws {
        let api = FakeAPI { _, _, _, _ in (422, Data("{\"detail\":\"bad\"}".utf8)) }
        let e = engine(api)
        try await e.enqueue(.createCourse(id: "aaaaaaaaaaaa", name: "X", color: nil))
        await e.pushPending()
        let pend = await e.pendingCount(); XCTAssertEqual(pend, 0)
        let f = await e.failedItems()
        XCTAssertEqual(f.count, 1)
        XCTAssertTrue(f[0].lastError?.contains("422") == true)
        await e.pushPending()
        XCTAssertEqual(api.calls.count, 1)
        await e.retry(seq: f[0].seq)
        let again = await e.pendingCount(); XCTAssertEqual(again, 1)
        await e.pushPending()
        let f2 = await e.failedItems()
        await e.discard(seq: f2[0].seq)
        let f3 = await e.failedItems(); XCTAssertTrue(f3.isEmpty)
    }

    func testInkPutCleansWhenUnchanged() async throws {
        try store.putInk(InkPage(docId: "dddddddddddd", page: 1, data: Data("abc".utf8), updatedAt: "2026-02-01T10:00:00", dirty: true))
        let api = FakeAPI { _, _, _, h in
            XCTAssertTrue(h["X-Updated-At"]!.contains("+") || h["X-Updated-At"]!.hasSuffix("Z") || h["X-Updated-At"]!.dropFirst(11).contains("-"))
            return (200, j(["page": 1]))
        }
        let e = engine(api)
        try await e.enqueue(.putInk(docId: "dddddddddddd", page: 1))
        await e.pushPending()
        XCTAssertEqual(try store.ink(docId: "dddddddddddd", page: 1)?.dirty, false)
    }

    func testInkConflictWritesFileAndAdoptsServer() async throws {
        try store.putInk(InkPage(docId: "dddddddddddd", page: 1, data: Data("mine".utf8), updatedAt: "2026-02-01T10:00:00+00:00", dirty: true))
        let api = FakeAPI { m, _, _, _ in m == "PUT" ? (409, j(["updated_at": "2026-02-02T00:00:00+00:00"])) : (200, Data("theirs".utf8)) }
        let e = engine(api)
        try await e.enqueue(.putInk(docId: "dddddddddddd", page: 1))
        await e.pushPending()
        let files = try FileManager.default.contentsOfDirectory(atPath: tmp.appendingPathComponent("conflicts").path)
        XCTAssertEqual(files.count, 1)
        XCTAssertTrue(files[0].hasPrefix("dddddddddddd-1-") && files[0].hasSuffix(".drawing"))
        XCTAssertEqual(try Data(contentsOf: tmp.appendingPathComponent("conflicts/\(files[0])")), Data("mine".utf8))
        let l = try XCTUnwrap(store.ink(docId: "dddddddddddd", page: 1))
        XCTAssertEqual(l.data, Data("theirs".utf8)); XCTAssertFalse(l.dirty)
    }

    func testWithOffset() {
        XCTAssertEqual(SyncEngine.withOffset("2026-02-01T10:00:00+07:00"), "2026-02-01T10:00:00+07:00")
        XCTAssertEqual(SyncEngine.withOffset("2026-02-01T10:00:00Z"), "2026-02-01T10:00:00Z")
        let n = SyncEngine.withOffset("2026-02-01T10:00:00.123456")
        XCTAssertTrue(n.range(of: #"[+-]\d\d:\d\d$|Z$"#, options: .regularExpression) != nil, n)
    }

    func testInkEditedMidPushIsRequeued() async throws {
        try store.putInk(InkPage(docId: "dddddddddddd", page: 1, data: Data("v1".utf8), updatedAt: "2026-02-01T10:00:00+00:00", dirty: true))
        let store = self.store!
        let api = FakeAPI { m, _, _, _ in
            if m == "PUT" {   // user edits and the app re-enqueues while the PUT is in flight
                try? store.putInk(InkPage(docId: "dddddddddddd", page: 1, data: Data("v2".utf8), updatedAt: "2026-02-01T10:00:05+00:00", dirty: true))
                _ = try? store.enqueueOutbox(.putInk(docId: "dddddddddddd", page: 1))
            }
            return (200, j(["page": 1]))
        }
        let e = engine(api)
        try await e.enqueue(.putInk(docId: "dddddddddddd", page: 1))
        await e.pushPending()
        let n = await e.pendingCount(); XCTAssertEqual(n, 1)
        XCTAssertEqual(try store.ink(docId: "dddddddddddd", page: 1)?.dirty, true)
        await e.pushPending()
        XCTAssertEqual(try store.ink(docId: "dddddddddddd", page: 1)?.dirty, false)
    }

    func testUnauthorizedSetsUnpaired() async throws {
        let e = engine(FakeAPI { _, _, _, _ in (401, Data()) })
        try await e.enqueue(.createCourse(id: "aaaaaaaaaaaa", name: "X", color: nil))
        await e.pushPending()
        let st = await e.state; XCTAssertEqual(st, .unpaired)
    }

    func testCourse409WithoutIdFails() async throws {
        let e = engine(FakeAPI { _, _, _, _ in (409, j(["detail": "x"])) })
        try await e.enqueue(.createCourse(id: "aaaaaaaaaaaa", name: "X", color: nil))
        await e.pushPending()
        let f = await e.failedItems(); XCTAssertEqual(f.count, 1)
    }
}
