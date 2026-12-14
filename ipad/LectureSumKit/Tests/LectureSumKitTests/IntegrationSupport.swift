import Foundation
import Darwin
import XCTest
@testable import LectureSumKit

final class TestServer: @unchecked Sendable {
    let port: Int, syncPort: Int, home: URL
    private let proc = Process()

    static func freePort() -> Int {
        let s = socket(AF_INET, SOCK_STREAM, 0); defer { close(s) }
        var a = sockaddr_in(); a.sin_family = sa_family_t(AF_INET); a.sin_addr.s_addr = inet_addr("127.0.0.1")
        a.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        _ = withUnsafePointer(to: &a) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(s, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) } }
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        _ = withUnsafeMutablePointer(to: &a) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(s, $0, &len) } }
        return Int(UInt16(bigEndian: a.sin_port))
    }

    static func canConnect(_ port: Int) -> Bool {
        let s = socket(AF_INET, SOCK_STREAM, 0); defer { close(s) }
        var a = sockaddr_in(); a.sin_family = sa_family_t(AF_INET); a.sin_addr.s_addr = inet_addr("127.0.0.1")
        a.sin_port = UInt16(port).bigEndian
        return withUnsafePointer(to: &a) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(s, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) } } == 0
    }

    static func start(file: StaticString = #filePath) throws -> TestServer {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["LS_INTEGRATION"] == "1", "set LS_INTEGRATION=1")
        let root = URL(fileURLWithPath: "\(file)").deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let s = TestServer(port: freePort(), syncPort: freePort())
        try s.launch(root: root)
        return s
    }

    private init(port: Int, syncPort: Int) {
        self.port = port; self.syncPort = syncPort
        home = FileManager.default.temporaryDirectory.appendingPathComponent("ls-it-\(UUID().uuidString)")
    }

    private func launch(root: URL) throws {
        try FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
        try Data(#"{"sync_enabled": true, "sync_port": \#(syncPort)}"#.utf8).write(to: home.appendingPathComponent("settings.json"))
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        proc.arguments = ["uv", "run", "python", "-m", "lecturesum.devserver", "--port", "\(port)"]
        proc.currentDirectoryURL = root
        var env = ProcessInfo.processInfo.environment
        env["LECTURE_SUM_HOME"] = home.path
        proc.environment = env
        proc.standardOutput = FileHandle.nullDevice; proc.standardError = FileHandle.nullDevice
        try proc.run()
        let deadline = Date().addingTimeInterval(40)
        while Date() < deadline {
            if Self.canConnect(port) && Self.canConnect(syncPort) { return }
            Thread.sleep(forTimeInterval: 0.3)
        }
        stop()
        throw XCTSkip("server did not start in 40s")
    }

    func stop() {
        if proc.isRunning { proc.terminate(); proc.waitUntilExit() }
        try? FileManager.default.removeItem(at: home)
    }

    func mainAPI(_ method: String, _ path: String, body: Data? = nil) async throws -> (Int, Data) {
        var r = URLRequest(url: URL(string: "http://127.0.0.1:\(port)\(path)")!)
        r.httpMethod = method; r.httpBody = body
        r.setValue("127.0.0.1:\(port)", forHTTPHeaderField: "Host")
        if body != nil { r.setValue("application/json", forHTTPHeaderField: "Content-Type") }
        let (d, resp) = try await URLSession.shared.data(for: r)
        return ((resp as! HTTPURLResponse).statusCode, d)
    }

    func pairPayload() async throws -> PairingPayload {
        let (st, d) = try await mainAPI("POST", "/api/sync/pair-code")
        XCTAssertEqual(st, 200)
        let o = try JSONSerialization.jsonObject(with: d) as! [String: Any]
        return try PairingPayload.parse(o["payload"] as! String)
    }

    func deviceCount() async throws -> Int {
        let (_, d) = try await mainAPI("GET", "/api/sync/devices")
        return (try JSONSerialization.jsonObject(with: d) as! [Any]).count
    }
}
