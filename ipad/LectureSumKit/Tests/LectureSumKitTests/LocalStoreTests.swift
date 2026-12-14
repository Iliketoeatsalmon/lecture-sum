import XCTest
@testable import LectureSumKit

final class LocalStoreTests: XCTestCase {
    var url: URL!
    override func setUp() { url = FileManager.default.temporaryDirectory.appendingPathComponent("ls-\(IDs.new()).sqlite") }
    override func tearDown() { for s in ["", "-wal", "-shm"] { try? FileManager.default.removeItem(atPath: url.path + s) } }

    func testIDs() {
        let a = IDs.new()
        XCTAssertTrue(IDs.isValid(a)); XCTAssertNotEqual(a, IDs.new())
        XCTAssertFalse(IDs.isValid("xyz")); XCTAssertFalse(IDs.isValid("ABCDEF123456"))
    }

    func testCourseCRUD() throws {
        let s = try LocalStore(url: url)
        let c = Course(id: "aaaaaaaaaaaa", name: "Math", color: "#fff", archived: false, createdAt: "t1", updatedAt: "t2", pending: true)
        try s.upsert(c)
        XCTAssertEqual(try s.course(id: c.id), c)
        var a = c; a.archived = true; a.name = "Algebra"; try s.upsert(a)
        XCTAssertEqual(try s.courses().count, 0)
        XCTAssertEqual(try s.courses(includeArchived: true), [a])
        XCTAssertEqual(try s.allIds(entity: .course), [c.id])
        try s.deleteCourse(id: c.id)
        XCTAssertNil(try s.course(id: c.id))
    }

    func testDocumentCRUD() throws {
        let s = try LocalStore(url: url)
        let d = Document(id: "d1", courseId: "c1", title: "T", filename: "t.pdf", pages: 3, size: 99, packStatus: "ready", packMd: "md", updatedAt: "u", pending: true)
        try s.upsert(d)
        XCTAssertEqual(try s.document(id: "d1"), d)
        XCTAssertEqual(try s.documents(courseId: "c1"), [d])
        XCTAssertEqual(try s.documents(courseId: "zz"), [])
        try s.deleteDocument(id: "d1")
        XCTAssertNil(try s.document(id: "d1"))
    }

    func testJobCRUD() throws {
        let s = try LocalStore(url: url)
        let j = Job(id: "j1", courseId: "c1", title: "L", type: "lecture", status: "done", progress: 1, lang: "en", durationSec: 12.5,
                    createdAt: "a", updatedAt: "b", segmentCount: 4, summaryMd: "# s", pins: [Pin(t: 1.5, label: "x")], pending: false)
        try s.upsert(j)
        XCTAssertEqual(try s.job(id: "j1"), j)
        XCTAssertEqual(try s.jobs(courseId: "c1"), [j])
        XCTAssertEqual(try s.jobs().count, 1)
        try s.deleteJob(id: "j1")
        XCTAssertNil(try s.job(id: "j1"))
    }

    func testInkAndKV() throws {
        let s = try LocalStore(url: url)
        let p = InkPage(docId: "d1", page: 2, data: Data([1, 2, 3]), updatedAt: "u1", dirty: true)
        try s.putInk(p)
        XCTAssertEqual(try s.ink(docId: "d1", page: 2), p)
        try s.markInkClean(docId: "d1", page: 2, updatedAt: "stale")
        XCTAssertTrue(try s.ink(docId: "d1", page: 2)!.dirty)
        try s.markInkClean(docId: "d1", page: 2, updatedAt: "u1")
        XCTAssertFalse(try s.ink(docId: "d1", page: 2)!.dirty)
        XCTAssertEqual(try s.inkPages(docId: "d1").count, 1)
        XCTAssertNil(try s.kv("k"))
        try s.setKV("k", "v"); XCTAssertEqual(try s.kv("k"), "v")
        try s.setKV("k", nil); XCTAssertNil(try s.kv("k"))
    }

    func testRemap() throws {
        let s = try LocalStore(url: url)
        try s.upsert(Course(id: "tmpc", name: "C"))
        try s.upsert(Document(id: "tmpd", courseId: "tmpc", title: "D", filename: "d.pdf"))
        try s.upsert(Job(id: "j1", courseId: "tmpc", title: "J"))
        try s.putInk(InkPage(docId: "tmpd", page: 0, data: Data([9]), updatedAt: "u"))
        try s.remapCourse(from: "tmpc", to: "realc")
        try s.remapDocument(from: "tmpd", to: "reald")
        XCTAssertNil(try s.course(id: "tmpc")); XCTAssertNotNil(try s.course(id: "realc"))
        XCTAssertEqual(try s.document(id: "reald")?.courseId, "realc")
        XCTAssertEqual(try s.job(id: "j1")?.courseId, "realc")
        XCTAssertEqual(try s.ink(docId: "reald", page: 0)?.data, Data([9]))
        XCTAssertNil(try s.ink(docId: "tmpd", page: 0))
    }

    func testReopenPersists() throws {
        do { let s = try LocalStore(url: url); try s.upsert(Course(id: "c", name: "N")); try s.setKV("a", "b") }
        let s2 = try LocalStore(url: url)
        XCTAssertEqual(try s2.course(id: "c")?.name, "N"); XCTAssertEqual(try s2.kv("a"), "b")
    }

    func testConcurrentAccess() throws {
        let s = try LocalStore(url: url)
        DispatchQueue.concurrentPerform(iterations: 50) { i in try? s.upsert(Course(id: "c\(i)", name: "n\(i)")) }
        XCTAssertEqual(try s.allIds(entity: .course).count, 50)
    }

    func testEmptyInkBlob() throws {
        let s = try LocalStore(url: url)
        try s.putInk(InkPage(docId: "d", page: 0, data: Data(), updatedAt: "u"))
        XCTAssertEqual(try s.ink(docId: "d", page: 0)?.data, Data())
    }

    func testRemapCourseCollision() throws {
        let s = try LocalStore(url: url)
        try s.upsert(Course(id: "real", name: "Server"))
        try s.upsert(Course(id: "tmp", name: "Local", pending: true))
        try s.upsert(Document(id: "d", courseId: "tmp", title: "D", filename: "d.pdf"))
        try s.upsert(Job(id: "j", courseId: "tmp", title: "J"))
        try s.remapCourse(from: "tmp", to: "real")
        XCTAssertNil(try s.course(id: "tmp"))
        XCTAssertEqual(try s.course(id: "real")?.name, "Server")
        XCTAssertEqual(try s.document(id: "d")?.courseId, "real")
        XCTAssertEqual(try s.job(id: "j")?.courseId, "real")
    }

    func testRemapDocumentCollision() throws {
        let s = try LocalStore(url: url)
        try s.upsert(Document(id: "real", courseId: "c", title: "S", filename: "s.pdf"))
        try s.upsert(Document(id: "tmp", courseId: "c", title: "L", filename: "l.pdf", pending: true))
        try s.putInk(InkPage(docId: "real", page: 0, data: Data([1]), updatedAt: "s0"))
        try s.putInk(InkPage(docId: "real", page: 1, data: Data([2]), updatedAt: "s1"))
        try s.putInk(InkPage(docId: "tmp", page: 0, data: Data([7]), updatedAt: "l0", dirty: true))
        try s.putInk(InkPage(docId: "tmp", page: 1, data: Data([8]), updatedAt: "l1", dirty: false))
        try s.putInk(InkPage(docId: "tmp", page: 2, data: Data([9]), updatedAt: "l2", dirty: true))
        try s.remapDocument(from: "tmp", to: "real")
        XCTAssertNil(try s.document(id: "tmp"))
        XCTAssertEqual(try s.document(id: "real")?.title, "S")
        XCTAssertEqual(try s.ink(docId: "real", page: 0)?.data, Data([7]))
        XCTAssertEqual(try s.ink(docId: "real", page: 1)?.data, Data([2]))
        XCTAssertEqual(try s.ink(docId: "real", page: 2)?.data, Data([9]))
        XCTAssertEqual(try s.inkPages(docId: "tmp").count, 0)
    }

    func testUpsertPreservesHeavyFieldsAndClearsPending() throws {
        let s = try LocalStore(url: url)
        try s.upsert(Document(id: "d", courseId: "c", title: "T", filename: "f", packMd: "PACK", pending: true))
        try s.upsert(Document(id: "d", courseId: "c", title: "T2", filename: "f"))
        let d = try XCTUnwrap(try s.document(id: "d"))
        XCTAssertEqual(d.packMd, "PACK"); XCTAssertEqual(d.title, "T2"); XCTAssertFalse(d.pending)
        try s.upsert(Job(id: "j", title: "J", summaryMd: "SUM", pending: true))
        try s.upsert(Job(id: "j", title: "J", status: "done"))
        let j = try XCTUnwrap(try s.job(id: "j"))
        XCTAssertEqual(j.summaryMd, "SUM"); XCTAssertEqual(j.status, "done"); XCTAssertFalse(j.pending)
    }

    // Payloads shaped like lecturesum/sync/feed.py output (after scrub; extra keys must be ignored).
    func testDecodeServerPayloads() throws {
        let dec = JSONDecoder()
        let c = try dec.decode(Course.self, from: Data(##"{"id":"0123456789ab","name":"Physics","color":"#aabbcc","created_at":"2026-01-01T00:00:00.000000","updated_at":"2026-01-02T00:00:00.000000","archived":false}"##.utf8))
        XCTAssertEqual(c.name, "Physics"); XCTAssertFalse(c.archived); XCTAssertEqual(c.updatedAt, "2026-01-02T00:00:00.000000")
        let d = try dec.decode(Document.self, from: Data(##"{"id":"d1d1d1d1d1d1","course_id":"0123456789ab","title":"Slides","filename":"s.pdf","pages":12,"size":2048,"sha256":"ff","created_at":"x","updated_at":"y","pack_status":"ready","pack_error":null,"pack_model":"m","pack_updated_at":"z"}"##.utf8))
        XCTAssertEqual(d.courseId, "0123456789ab"); XCTAssertEqual(d.pages, 12); XCTAssertEqual(d.packStatus, "ready"); XCTAssertNil(d.packMd)
        let j = try dec.decode(Job.self, from: Data(##"{"id":"j1j1j1j1j1j1","title":"Lec 1","type":"lecture","course":"Physics","lang":"en","status":"done","progress":1.0,"error":null,"duration":3600.5,"created_at":"c","language":"en","summary_md":"# Sum","mime":"audio/mp4","segment_count":120,"course_id":"0123456789ab","updated_at":"u","audio_reachable":true,"pins":[{"t":12.5,"label":"key"}]}"##.utf8))
        XCTAssertEqual(j.durationSec, 3600.5); XCTAssertEqual(j.segmentCount, 120); XCTAssertEqual(j.pins, [Pin(t: 12.5, label: "key")])
        XCTAssertEqual(j.status, "done"); XCTAssertEqual(j.courseId, "0123456789ab")
        let m = try dec.decode(Job.self, from: Data(##"{"id":"j2"}"##.utf8))
        XCTAssertEqual(m.pins, []); XCTAssertNil(m.courseId); XCTAssertEqual(m.progress, 0)
    }
}
