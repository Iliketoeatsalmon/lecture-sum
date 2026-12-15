import CoreGraphics
import XCTest
@testable import LectureSumKit

final class PullIntegrationTests: XCTestCase {
    nonisolated(unsafe) static var server: TestServer?
    var tmp: URL!

    override func setUpWithError() throws {
        Self.server = try TestServer.start()
        tmp = FileManager.default.temporaryDirectory.appendingPathComponent("pull-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
    }
    override func tearDown() {
        Self.server?.stop(); Self.server = nil
        if let tmp { try? FileManager.default.removeItem(at: tmp) }
    }

    func makeEngine() async throws -> (SyncEngine, LocalStore) {
        let p = try await Self.server!.pairPayload()
        let tokens = MemoryTokenStore()
        let ep = try await Transport.pair(payload: p, deviceName: "iPad Test", deviceId: IDs.new(), tokens: tokens)
        let store = try LocalStore(url: tmp.appendingPathComponent("db.sqlite"))
        let e = SyncEngine(store: store, transport: Transport(endpoint: ep, tokens: tokens),
                           pdfDir: tmp.appendingPathComponent("pdf"), orphanInkDir: tmp.appendingPathComponent("orphan"))
        return (e, store)
    }

    func createCourse(_ name: String) async throws -> String {
        let (st, d) = try await Self.server!.mainAPI("POST", "/api/courses", body: try JSONSerialization.data(withJSONObject: ["name": name]))
        XCTAssertEqual(st, 201)
        return (try JSONSerialization.jsonObject(with: d) as! [String: Any])["id"] as! String
    }

    func tinyPDF() -> Data {
        let data = NSMutableData()
        var box = CGRect(x: 0, y: 0, width: 200, height: 200)
        let ctx = CGContext(consumer: CGDataConsumer(data: data)!, mediaBox: &box, nil)!
        ctx.beginPDFPage(nil); ctx.setFillColor(CGColor(red: 1, green: 0, blue: 0, alpha: 1))
        ctx.fill(CGRect(x: 10, y: 10, width: 50, height: 50)); ctx.endPDFPage(); ctx.closePDF()
        return data as Data
    }

    func upload(_ pdf: Data, course: String) async throws -> (Int, Data) {
        let b = "BOUND\(UUID().uuidString)"
        var body = Data()
        body.append(Data("--\(b)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"t.pdf\"\r\nContent-Type: application/pdf\r\n\r\n".utf8))
        body.append(pdf); body.append(Data("\r\n--\(b)--\r\n".utf8))
        let port = Self.server!.port
        var r = URLRequest(url: URL(string: "http://127.0.0.1:\(port)/api/courses/\(course)/documents")!)
        r.httpMethod = "POST"; r.httpBody = body
        r.setValue("127.0.0.1:\(port)", forHTTPHeaderField: "Host")
        r.setValue("multipart/form-data; boundary=\(b)", forHTTPHeaderField: "Content-Type")
        let (d, resp) = try await URLSession.shared.data(for: r)
        return ((resp as! HTTPURLResponse).statusCode, d)
    }

    func testCreateArchiveAndRepeatPull() async throws {
        let (e, store) = try await makeEngine()
        let id = try await createCourse("Algebra")
        let n = try await e.pullOnce()
        XCTAssertGreaterThanOrEqual(n, 1)
        XCTAssertEqual(try store.course(id: id)?.name, "Algebra")
        let n2 = try await e.pullOnce(); XCTAssertEqual(n2, 0)
        let (st, _) = try await Self.server!.mainAPI("DELETE", "/api/courses/\(id)")
        XCTAssertTrue((200..<300).contains(st))
        _ = try await e.pullOnce()
        XCTAssertNil(try store.course(id: id))
        XCTAssertNotNil(try store.kv("sync.epoch"))
    }

    func testLongPollWakesOnCreate() async throws {
        let (e, store) = try await makeEngine()
        _ = try await e.pullOnce()
        let start = Date()
        async let pulled = e.pullOnce(wait: 25)
        try await Task.sleep(for: .seconds(1))
        let id = try await createCourse("Wake")
        let n = try await pulled
        XCTAssertGreaterThanOrEqual(n, 1)
        XCTAssertLessThan(Date().timeIntervalSince(start), 3.5)
        XCTAssertNotNil(try store.course(id: id))
    }

    func testPDFDownload() async throws {
        let (e, store) = try await makeEngine()
        let cid = try await createCourse("Docs")
        let pdf = tinyPDF()
        let (st, d) = try await upload(pdf, course: cid)
        XCTAssertTrue((200..<300).contains(st), String(decoding: d, as: UTF8.self))
        let did = (try JSONSerialization.jsonObject(with: d) as! [String: Any])["id"] as! String
        _ = try await e.pullOnce()
        XCTAssertEqual(try store.document(id: did)?.courseId, cid)
        let dest = tmp.appendingPathComponent("pdf/\(did).pdf")
        try await e.downloadPDF(docId: did, to: dest)
        XCTAssertEqual(try Data(contentsOf: dest), pdf)
        let detail = try await e.fetchDocumentDetail(id: did)
        XCTAssertEqual(detail.id, did)
        // document delete -> row gone after pull
        let (dst, _) = try await Self.server!.mainAPI("DELETE", "/api/documents/\(did)")
        XCTAssertTrue((200..<300).contains(dst))
        _ = try await e.pullOnce()
        XCTAssertNil(try store.document(id: did))
        // archive a non-empty course
        let (_, d2) = try await upload(pdf + Data(), course: cid)
        _ = d2
        let (ast, _) = try await Self.server!.mainAPI("DELETE", "/api/courses/\(cid)?archive=1")
        XCTAssertTrue((200..<300).contains(ast))
        _ = try await e.pullOnce()
        XCTAssertEqual(try store.course(id: cid)?.archived, true)
    }

    func testRunForegroundCancelsPromptly() async throws {
        let (e, store) = try await makeEngine()
        let t = Task { await e.runForeground() }
        let id = try await createCourse("Live")
        for _ in 0..<40 where try store.course(id: id) == nil { try await Task.sleep(for: .milliseconds(250)) }
        XCTAssertNotNil(try store.course(id: id))
        let s = Date(); t.cancel(); await t.value
        XCTAssertLessThan(Date().timeIntervalSince(s), 3)
    }
}
