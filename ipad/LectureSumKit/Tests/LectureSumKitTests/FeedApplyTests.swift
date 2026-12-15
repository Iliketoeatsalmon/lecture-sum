import XCTest
@testable import LectureSumKit

final class FakeSource: FeedSource, @unchecked Sendable {
    private let lock = NSLock()
    var pages: [ChangesPage] = []
    var requests: [Int] = []
    var blobs: [String: (Data, String)] = [:]
    var blobFetches = 0
    var onBlob: (() -> Void)?
    var failAfterFirstPage = false
    private var served = 0

    func changes(since: Int, wait: Int) async throws -> ChangesPage {
        try lock.withLock {
            requests.append(since)
            if failAfterFirstPage && served >= 1 { failAfterFirstPage = false; throw URLError(.notConnectedToInternet) }
            guard !pages.isEmpty else { return ChangesPage(cursor: since, epoch: "e1") }
            served += 1
            return pages.removeFirst()
        }
    }
    func inkBlob(docId: String, page: Int) async throws -> (Data, String) {
        onBlob?()
        return lock.withLock {
            blobFetches += 1
            return blobs["\(docId):\(page)"] ?? (Data(), "")
        }
    }
}

final class FeedApplyTests: XCTestCase {
    var store: LocalStore!, src: FakeSource!, fa: FeedApply!, tmp: URL!

    override func setUpWithError() throws {
        tmp = FileManager.default.temporaryDirectory.appendingPathComponent("fa-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        store = try LocalStore(url: tmp.appendingPathComponent("db.sqlite"))
        src = FakeSource()
        fa = FeedApply(store: store, source: src, pdfDir: tmp.appendingPathComponent("pdf"), orphanInkDir: tmp.appendingPathComponent("orphan"))
    }
    override func tearDown() { try? FileManager.default.removeItem(at: tmp) }

    func item(_ e: String, _ id: String, _ obj: [String: Any]?, op: String = "upsert") -> FeedItem {
        FeedItem(entity: e, id: id, op: op, data: obj.map { try! JSONSerialization.data(withJSONObject: $0) })
    }
    func course(_ id: String, name: String = "C") -> FeedItem { item("course", id, ["id": id, "name": name]) }

    func testUpsertDeleteAcrossPages() async throws {
        src.pages = [
            ChangesPage(cursor: 2, more: true, epoch: "e1", items: [
                course("c1"), item("document", "d1", ["id": "d1", "course_id": "c1", "title": "T", "filename": "a.pdf"])]),
            ChangesPage(cursor: 3, epoch: "e1", items: [item("job", "j1", ["id": "j1", "course_id": "c1", "title": "L"])]),
        ]
        let (n, _) = try await fa.pull(wait: 0)
        XCTAssertEqual(n, 3)
        XCTAssertNotNil(try store.course(id: "c1")); XCTAssertNotNil(try store.document(id: "d1")); XCTAssertNotNil(try store.job(id: "j1"))
        XCTAssertEqual(try store.kv("sync.cursor"), "3")
        XCTAssertEqual(src.requests, [0, 2])
        src.pages = [ChangesPage(cursor: 5, epoch: "e1", items: [
            item("job", "j1", nil, op: "delete"), item("document", "d1", nil, op: "delete"), item("course", "c1", nil, op: "delete"),
            item("job", "ghost", nil, op: "delete")])]
        _ = try await fa.pull(wait: 0)
        XCTAssertNil(try store.course(id: "c1")); XCTAssertNil(try store.document(id: "d1")); XCTAssertNil(try store.job(id: "j1"))
        XCTAssertEqual(src.requests.last, 3)
    }

    func testArchivedKept() async throws {
        src.pages = [ChangesPage(cursor: 1, epoch: "e1", items: [item("course", "c1", ["id": "c1", "name": "C", "archived": true])])]
        _ = try await fa.pull(wait: 0)
        XCTAssertEqual(try store.course(id: "c1")?.archived, true)
        XCTAssertTrue(try store.courses().isEmpty)
    }

    func testResetReconcilesKeepsPending() async throws {
        try store.upsert(Course(id: "old", name: "old"))
        try store.upsert(Course(id: "mine", name: "mine", pending: true))
        try store.upsert(Course(id: "keep", name: "keep"))
        try store.upsert(Document(id: "dold", courseId: "old", title: "t", filename: "f"))
        try store.upsert(Job(id: "jold", courseId: "old", title: "t"))
        try FileManager.default.createDirectory(at: tmp.appendingPathComponent("pdf"), withIntermediateDirectories: true)
        try Data("x".utf8).write(to: fa.pdfURL("dold"))
        try store.setKV("sync.cursor", "50"); try store.setKV("sync.epoch", "e1")
        src.pages = [
            ChangesPage(cursor: 0, more: true, reset: true, epoch: "e1"),
            ChangesPage(cursor: 4, epoch: "e1", items: [course("keep", name: "keep2")]),
        ]
        _ = try await fa.pull(wait: 0)
        XCTAssertEqual(src.requests, [50, 0])
        XCTAssertNil(try store.course(id: "old")); XCTAssertNil(try store.document(id: "dold")); XCTAssertNil(try store.job(id: "jold"))
        XCTAssertFalse(FileManager.default.fileExists(atPath: fa.pdfURL("dold").path))
        XCTAssertNotNil(try store.course(id: "mine"))
        XCTAssertEqual(try store.course(id: "keep")?.name, "keep2")
        XCTAssertNil(try store.kv("sync.snapshot"))
    }

    func testEpochChangeTriggersReset() async throws {
        try store.upsert(Course(id: "gone", name: "g"))
        try store.setKV("sync.cursor", "9"); try store.setKV("sync.epoch", "e1")
        src.pages = [
            ChangesPage(cursor: 12, epoch: "e2", items: [course("stale")]),   // discarded
            ChangesPage(cursor: 1, epoch: "e2", items: [course("new")]),
        ]
        _ = try await fa.pull(wait: 0)
        XCTAssertEqual(src.requests, [9, 0])
        XCTAssertNil(try store.course(id: "gone")); XCTAssertNil(try store.course(id: "stale"))
        XCTAssertNotNil(try store.course(id: "new"))
        XCTAssertEqual(try store.kv("sync.epoch"), "e2")
    }

    func testInterruptedSnapshotRestartsFromZero() async throws {
        try store.upsert(Course(id: "gone", name: "g"))
        try store.setKV("sync.cursor", "9"); try store.setKV("sync.epoch", "e1")
        src.pages = [
            ChangesPage(cursor: 0, more: true, reset: true, epoch: "e1"),
            ChangesPage(cursor: 2, more: true, epoch: "e1", items: [course("a")]),
        ]
        let fa3 = FeedApply(store: store, source: ThrowingTail(pages: src.pages), pdfDir: tmp, orphanInkDir: tmp)
        do { _ = try await fa3.pull(wait: 0); XCTFail() } catch {}
        XCTAssertEqual(try store.kv("sync.snapshot"), "1")
        XCTAssertNotNil(try store.course(id: "gone"))   // not reconciled yet
        let resume = FakeSource()
        resume.pages = [ChangesPage(cursor: 3, epoch: "e1", items: [course("a"), course("b")])]
        let fa4 = FeedApply(store: store, source: resume, pdfDir: tmp, orphanInkDir: tmp)
        _ = try await fa4.pull(wait: 0)
        XCTAssertEqual(resume.requests, [0])
        XCTAssertNil(try store.course(id: "gone"))
        XCTAssertNil(try store.kv("sync.snapshot"))
    }

    func testDocumentDeleteSavesDirtyInkToOrphans() async throws {
        try store.upsert(Document(id: "d1", courseId: "c", title: "t", filename: "f"))
        try store.putInk(InkPage(docId: "d1", page: 2, data: Data("dirty".utf8), updatedAt: "2026-01-01T00:00:00+00:00", dirty: true))
        try store.putInk(InkPage(docId: "d1", page: 3, data: Data("clean".utf8), updatedAt: "2026-01-01T00:00:00+00:00"))
        src.pages = [ChangesPage(cursor: 1, epoch: "e1", items: [item("document", "d1", nil, op: "delete")])]
        _ = try await fa.pull(wait: 0)
        let o = tmp.appendingPathComponent("orphan")
        XCTAssertEqual(try Data(contentsOf: o.appendingPathComponent("d1-2.drawing")), Data("dirty".utf8))
        XCTAssertFalse(FileManager.default.fileExists(atPath: o.appendingPathComponent("d1-3.drawing").path))
        XCTAssertTrue(try store.inkPages(docId: "d1").isEmpty)
    }

    func inkItem(_ id: String, _ ts: String) -> FeedItem { item("ink", id, ["updated_at": ts, "size": 3]) }

    func testInkFetchRules() async throws {
        src.blobs["d1:1"] = (Data("new".utf8), "2026-02-01T10:00:00+00:00")
        src.pages = [ChangesPage(cursor: 1, epoch: "e1", items: [inkItem("d1:1", "2026-02-01T10:00:00+00:00")])]
        _ = try await fa.pull(wait: 0)                       // missing locally -> fetch
        XCTAssertEqual(src.blobFetches, 1)
        XCTAssertEqual(try store.ink(docId: "d1", page: 1)?.data, Data("new".utf8))
        src.pages = [ChangesPage(cursor: 2, epoch: "e1", items: [inkItem("d1:1", "2026-02-01T10:00:00+00:00")])]
        _ = try await fa.pull(wait: 0)                       // same ts -> skip
        src.pages = [ChangesPage(cursor: 3, epoch: "e1", items: [inkItem("d1:1", "2026-01-31T10:00:00+00:00")])]
        _ = try await fa.pull(wait: 0)                       // older -> skip
        XCTAssertEqual(src.blobFetches, 1)
        // newer, expressed in a different offset (10:00+00:00 == 12:00+02:00 ; 11:30+00:00 is newer)
        src.blobs["d1:1"] = (Data("newer".utf8), "2026-02-01T13:30:00+02:00")
        src.pages = [ChangesPage(cursor: 4, epoch: "e1", items: [inkItem("d1:1", "2026-02-01T13:30:00+02:00")])]
        _ = try await fa.pull(wait: 0)
        XCTAssertEqual(src.blobFetches, 2)
        XCTAssertEqual(try store.ink(docId: "d1", page: 1)?.data, Data("newer".utf8))
        // dirty local -> skip even when server newer
        try store.putInk(InkPage(docId: "d1", page: 1, data: Data("mine".utf8), updatedAt: "2026-02-01T00:00:00+00:00", dirty: true))
        src.pages = [ChangesPage(cursor: 5, epoch: "e1", items: [inkItem("d1:1", "2026-03-01T00:00:00+00:00")])]
        _ = try await fa.pull(wait: 0)
        XCTAssertEqual(src.blobFetches, 2)
        XCTAssertEqual(try store.ink(docId: "d1", page: 1)?.data, Data("mine".utf8))
    }

    func testInkBecomesDirtyDuringFetchIsPreserved() async throws {
        try store.putInk(InkPage(docId: "d1", page: 1, data: Data("old".utf8), updatedAt: "2026-01-01T00:00:00+00:00"))
        src.blobs["d1:1"] = (Data("server".utf8), "2026-02-01T10:00:00+00:00")
        let st = store!
        src.onBlob = { try? st.putInk(InkPage(docId: "d1", page: 1, data: Data("mine".utf8), updatedAt: "2026-02-02T00:00:00+00:00", dirty: true)) }
        src.pages = [ChangesPage(cursor: 1, epoch: "e1", items: [inkItem("d1:1", "2026-02-01T10:00:00+00:00")])]
        _ = try await fa.pull(wait: 0)
        XCTAssertEqual(try store.ink(docId: "d1", page: 1)?.data, Data("mine".utf8))
        XCTAssertFalse(try store.deleteInkIfNotDirty(docId: "d1", page: 1))
    }

    func testCourseDeleteCascades() async throws {
        try store.upsert(Course(id: "c1", name: "c"))
        try store.upsert(Document(id: "d1", courseId: "c1", title: "t", filename: "f"))
        try store.upsert(Document(id: "dp", courseId: "c1", title: "p", filename: "f", pending: true))
        try store.upsert(Job(id: "j1", courseId: "c1", title: "t"))
        try store.putInk(InkPage(docId: "d1", page: 0, data: Data("dirty".utf8), updatedAt: "2026-01-01T00:00:00+00:00", dirty: true))
        try FileManager.default.createDirectory(at: tmp.appendingPathComponent("pdf"), withIntermediateDirectories: true)
        try Data("x".utf8).write(to: fa.pdfURL("d1"))
        src.pages = [ChangesPage(cursor: 1, epoch: "e1", items: [item("course", "c1", nil, op: "delete")])]
        let (_, evs) = try await fa.pull(wait: 0)
        XCTAssertNil(try store.course(id: "c1")); XCTAssertNil(try store.document(id: "d1")); XCTAssertNil(try store.job(id: "j1"))
        XCTAssertNotNil(try store.document(id: "dp"))
        XCTAssertFalse(FileManager.default.fileExists(atPath: fa.pdfURL("d1").path))
        XCTAssertTrue(FileManager.default.fileExists(atPath: tmp.appendingPathComponent("orphan/d1-0.drawing").path))
        XCTAssertTrue(evs.contains(.documentsChanged(courseId: "c1"))); XCTAssertTrue(evs.contains(.jobsChanged(courseId: "c1")))
    }

    func testReconcileCascadesAndDropsUnseenInk() async throws {
        try store.upsert(Course(id: "gone", name: "g")); try store.upsert(Course(id: "keep", name: "k"))
        try store.upsert(Document(id: "dg", courseId: "gone", title: "t", filename: "f"))
        try store.upsert(Document(id: "dk", courseId: "keep", title: "t", filename: "f"))
        try store.putInk(InkPage(docId: "dk", page: 1, data: Data("a".utf8), updatedAt: "2026-01-01T00:00:00+00:00"))
        try store.putInk(InkPage(docId: "dk", page: 2, data: Data("b".utf8), updatedAt: "2026-01-01T00:00:00+00:00", dirty: true))
        try store.setKV("sync.cursor", "5"); try store.setKV("sync.epoch", "e1")
        src.pages = [ChangesPage(cursor: 0, more: true, reset: true, epoch: "e1"),
                     ChangesPage(cursor: 3, epoch: "e1", items: [course("keep"),
                        item("document", "dk", ["id": "dk", "course_id": "keep", "title": "t", "filename": "f"])])]
        _ = try await fa.pull(wait: 0)
        XCTAssertNil(try store.course(id: "gone")); XCTAssertNil(try store.document(id: "dg"))
        XCTAssertNil(try store.ink(docId: "dk", page: 1))
        XCTAssertNotNil(try store.ink(docId: "dk", page: 2))
    }

    func testFirstPullWithExistingServerRowsReconciles() async throws {
        try store.upsert(Course(id: "other-mac", name: "x"))
        try store.upsert(Course(id: "mine", name: "m", pending: true))
        src.pages = [ChangesPage(cursor: 1, epoch: "eNew", items: [course("c1")])]
        _ = try await fa.pull(wait: 0)
        XCTAssertNil(try store.course(id: "other-mac")); XCTAssertNotNil(try store.course(id: "mine"))
        XCTAssertNotNil(try store.course(id: "c1"))
    }

    func testSingleFlightPull() async throws {
        let slow = SlowSource()
        let e = SyncEngine(store: store, apply: FeedApply(store: store, source: slow, pdfDir: tmp, orphanInkDir: tmp))
        async let a = e.pullOnce(wait: 0)
        async let b = e.pullOnce(wait: 0)
        let (x, y) = try await (a, b)
        XCTAssertEqual(x, y)
        XCTAssertEqual(slow.calls, [0, 2])
        XCTAssertEqual(try store.kv("sync.cursor"), "3")
    }

    func testInkIdSplitsOnLastColon() async throws {
        src.blobs["a:b:7"] = (Data("z".utf8), "2026-02-01T10:00:00")
        src.pages = [ChangesPage(cursor: 1, epoch: "e1", items: [inkItem("a:b:7", "2026-02-01T10:00:00")])]
        _ = try await fa.pull(wait: 0)
        XCTAssertNotNil(try store.ink(docId: "a:b", page: 7))
    }

    func testNaiveTimestampComparesAsLocal() {
        XCTAssertTrue(ISOTime.newer("2026-02-01T10:00:01", than: "2026-02-01T10:00:00"))
        XCTAssertFalse(ISOTime.newer("2026-02-01T10:00:00.000000", than: "2026-02-01T10:00:00"))
    }
}

/// Serves the given pages, then throws on the next request.
final class ThrowingTail: FeedSource, @unchecked Sendable {
    private let lock = NSLock()
    private var pages: [ChangesPage]
    init(pages: [ChangesPage]) { self.pages = pages }
    func changes(since: Int, wait: Int) async throws -> ChangesPage {
        try lock.withLock {
            if pages.isEmpty { throw URLError(.notConnectedToInternet) }
            return pages.removeFirst()
        }
    }
    func inkBlob(docId: String, page: Int) async throws -> (Data, String) { (Data(), "") }
}


final class SlowSource: FeedSource, @unchecked Sendable {
    private let lock = NSLock()
    private var _calls: [Int] = []
    var calls: [Int] { lock.withLock { _calls } }
    func changes(since: Int, wait: Int) async throws -> ChangesPage {
        lock.withLock { _calls.append(since) }
        try await Task.sleep(for: .milliseconds(300))
        if since == 0 { return ChangesPage(cursor: 2, more: true, epoch: "e1") }
        return ChangesPage(cursor: 3, epoch: "e1")
    }
    func inkBlob(docId: String, page: Int) async throws -> (Data, String) { (Data(), "") }
}
