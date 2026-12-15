import CoreGraphics
import XCTest
@testable import LectureSumKit

final class PushIntegrationTests: XCTestCase {
    nonisolated(unsafe) static var server: TestServer?
    var tmp: URL!
    let C1 = "a1a1a1a1a1a1", D1 = "d1d1d1d1d1d1"

    override func setUpWithError() throws {
        Self.server = try TestServer.start()
        tmp = FileManager.default.temporaryDirectory.appendingPathComponent("push-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
    }
    override func tearDown() {
        Self.server?.stop(); Self.server = nil
        if let tmp { try? FileManager.default.removeItem(at: tmp) }
    }

    func makeEngine() async throws -> (SyncEngine, LocalStore, Transport) {
        let p = try await Self.server!.pairPayload()
        let tokens = MemoryTokenStore()
        let ep = try await Transport.pair(payload: p, deviceName: "iPad Test", deviceId: IDs.new(), tokens: tokens)
        let store = try LocalStore(url: tmp.appendingPathComponent("db.sqlite"))
        let t = Transport(endpoint: ep, tokens: tokens)
        let e = SyncEngine(store: store, transport: t, pdfDir: tmp.appendingPathComponent("pdf"),
                           orphanInkDir: tmp.appendingPathComponent("orphan"), containerDir: tmp)
        return (e, store, t)
    }

    func tinyPDF() -> Data {
        let data = NSMutableData()
        var box = CGRect(x: 0, y: 0, width: 200, height: 200)
        let ctx = CGContext(consumer: CGDataConsumer(data: data)!, mediaBox: &box, nil)!
        ctx.beginPDFPage(nil); ctx.fill(CGRect(x: 10, y: 10, width: 50, height: 50)); ctx.endPDFPage(); ctx.closePDF()
        return data as Data
    }

    func getJSON(_ t: Transport, _ path: String) async throws -> (Int, [String: Any]) {
        let (st, d, _) = try await t.request("GET", path)
        return (st, (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] ?? [:])
    }

    /// Local course + pdf doc pushed to the server; returns once uploaded.
    func seedDocument(_ e: SyncEngine, _ s: LocalStore) async throws {
        try tinyPDF().write(to: tmp.appendingPathComponent("d1.pdf"))
        try s.upsert(Course(id: C1, name: "Algebra", pending: true))
        try await e.enqueue(.createCourse(id: C1, name: "Algebra", color: nil))
        try await e.enqueue(.uploadDocument(id: D1, courseId: C1, title: "Notes", file: "d1.pdf"))
        await e.pushPending(); await e.pushPending()
        let n = await e.pendingCount(); XCTAssertEqual(n, 0)
    }

    func testCreateCoursePush() async throws {
        let (e, s, t) = try await makeEngine()
        try s.upsert(Course(id: C1, name: "Algebra", pending: true))
        try await e.enqueue(.createCourse(id: C1, name: "Algebra", color: nil))
        await e.pushPending()
        XCTAssertEqual(try s.course(id: C1)?.pending, false)
        let (st, _) = try await getJSON(t, "/courses/\(C1)")
        _ = st
        let (_, d, _) = try await t.request("GET", "/courses")
        XCTAssertTrue(String(decoding: d, as: UTF8.self).contains(C1))
    }

    func testNameClashRemapsAndUploadsUnderServerId() async throws {
        let (e, s, t) = try await makeEngine()
        let (st, d) = try await Self.server!.mainAPI("POST", "/api/courses", body: try JSONSerialization.data(withJSONObject: ["name": "X"]))
        XCTAssertEqual(st, 201)
        let serverId = (try JSONSerialization.jsonObject(with: d) as! [String: Any])["id"] as! String
        try tinyPDF().write(to: tmp.appendingPathComponent("d1.pdf"))
        try s.upsert(Course(id: C1, name: "X", pending: true))
        try await e.enqueue(.createCourse(id: C1, name: "X", color: nil))
        try await e.enqueue(.uploadDocument(id: D1, courseId: C1, title: "N", file: "d1.pdf"))
        await e.pushPending()
        XCTAssertNil(try s.course(id: C1))
        let doc = try XCTUnwrap(s.document(id: D1))
        XCTAssertEqual(doc.courseId, serverId)
        let (dst, o) = try await getJSON(t, "/documents/\(D1)")
        XCTAssertEqual(dst, 200); XCTAssertEqual(o["course_id"] as? String, serverId)
    }

    func testPDFUploadAppearsInFeed() async throws {
        let (e, s, _) = try await makeEngine()
        try await seedDocument(e, s)
        XCTAssertEqual(try s.document(id: D1)?.pending, false)
        try await e.pullOnce()
        XCTAssertEqual(try s.documents(courseId: C1).map(\.id), [D1])
    }

    func testInterruptedUploadResumes() async throws {
        let (e, s, t) = try await makeEngine()
        let pdf = tinyPDF()
        try pdf.write(to: tmp.appendingPathComponent("d1.pdf"))
        try s.upsert(Course(id: C1, name: "Algebra", pending: true))
        try await e.enqueue(.createCourse(id: C1, name: "Algebra", color: nil))
        await e.pushPending()
        let half = pdf.count / 2
        let (st, _, _) = try await t.request("PUT", "/uploads/\(D1)?offset=0", body: pdf.prefix(half),
                                             headers: ["Content-Type": "application/octet-stream"])
        XCTAssertEqual(st, 200)
        let off = try await e.uploadOffset(uploadId: D1)
        XCTAssertEqual(off, half)
        try await e.enqueue(.uploadDocument(id: D1, courseId: C1, title: "Notes", file: "d1.pdf"))
        await e.pushPending()
        let (dst, o) = try await getJSON(t, "/documents/\(D1)")
        XCTAssertEqual(dst, 200); XCTAssertEqual(o["size"] as? Int, pdf.count)
    }

    func testRecordingWithPins() async throws {
        let say = "/usr/bin/say", conv = "/usr/bin/afconvert"
        try XCTSkipUnless(FileManager.default.isExecutableFile(atPath: say) && FileManager.default.isExecutableFile(atPath: conv), "say/afconvert missing")
        let aiff = tmp.appendingPathComponent("x.aiff"), m4a = tmp.appendingPathComponent("x.m4a")
        for (exe, args) in [(say, ["-o", aiff.path, "test"]), (conv, ["-f", "m4af", "-d", "aac", aiff.path, m4a.path])] {
            let p = Process(); p.executableURL = URL(fileURLWithPath: exe); p.arguments = args
            try p.run(); p.waitUntilExit()
            try XCTSkipUnless(p.terminationStatus == 0, "\(exe) failed")
        }
        let (e, s, t) = try await makeEngine()
        let jid = "b2b2b2b2b2b2"
        try s.upsert(Course(id: C1, name: "Algebra", pending: true))
        try await e.enqueue(.createCourse(id: C1, name: "Algebra", color: nil))
        try await e.enqueue(.uploadRecording(jobId: jid, courseId: C1, title: "Lec", type: "lecture", lang: "en",
                                         recordedAt: "2026-12-14T10:00:00+07:00",
                                         pins: [Pin(t: 1.5, label: "a"), Pin(t: 3, label: "b")], file: "x.m4a"))
        await e.pushPending(); await e.pushPending()
        let (st, o) = try await getJSON(t, "/jobs/\(jid)")
        XCTAssertEqual(st, 200)
        XCTAssertEqual((o["pins"] as? [Any])?.count, 2)
        XCTAssertEqual(try s.job(id: jid)?.pins.count, 2)
        Self.server?.stop(); Self.server = nil   // kill the worker before it starts whisper
    }

    func testInkRoundTripAndConflict() async throws {
        let (e, s, t) = try await makeEngine()
        try await seedDocument(e, s)
        try s.putInk(InkPage(docId: D1, page: 1, data: Data("first".utf8), updatedAt: "2026-06-01T10:00:00+00:00", dirty: true))
        try await e.enqueue(.putInk(docId: D1, page: 1))
        await e.pushPending()
        XCTAssertEqual(try s.ink(docId: D1, page: 1)?.dirty, false)
        let (st, d, _) = try await t.request("GET", "/documents/\(D1)/ink/1")
        XCTAssertEqual(st, 200); XCTAssertEqual(d, Data("first".utf8))
        // stale local edit
        try s.putInk(InkPage(docId: D1, page: 1, data: Data("stale".utf8), updatedAt: "2026-05-01T10:00:00+00:00", dirty: true))
        try await e.enqueue(.putInk(docId: D1, page: 1))
        await e.pushPending()
        let files = try FileManager.default.contentsOfDirectory(atPath: tmp.appendingPathComponent("conflicts").path)
        XCTAssertEqual(files.count, 1)
        let l = try XCTUnwrap(s.ink(docId: D1, page: 1))
        XCTAssertEqual(l.data, Data("first".utf8)); XCTAssertFalse(l.dirty)
    }

    func testRequestPack() async throws {
        let (e, s, t) = try await makeEngine()
        try await seedDocument(e, s)
        try await e.enqueue(.requestPack(docId: D1))
        await e.pushPending()
        let (_, o) = try await getJSON(t, "/documents/\(D1)")
        XCTAssertNotEqual(o["pack_status"] as? String, "none")
        XCTAssertNotEqual(try s.document(id: D1)?.packStatus, "none")
        Self.server?.stop(); Self.server = nil
    }
}
