import Foundation
import LectureSumKit
import Observation
import UIKit

@MainActor @Observable
final class AppModel {
    // Published state
    var courses: [Course] = []
    var selectedCourseId: String?
    var jobs: [Job] = []
    var docs: [Document] = []
    var pendingCount = 0
    var failed: [OutboxRow] = []
    var syncState: SyncState = .unpaired
    var isPaired = false
    var pairedFp: String?
    var pairingBusy = false
    var pairingError: String?
    var startupError: String?
    var actionError: String?
    var preferredHost: String?
    var showRecorder = false
    var incomingPDF: URL?
    var requestedTab: Int?
    var remapNotice: String?
    var recovery: [RecoveryCandidate] = []
    let recorder = Recorder()

    let paths: Paths
    private(set) var store: LocalStore?
    private(set) var engine: SyncEngine?
    private var transport: Transport?
    private let tokens = KeychainTokenStore()
    private var syncTask: Task<Void, Never>?
    private var eventTask: Task<Void, Never>?
    private var active = false
    private let discovery = Discovery()

    struct Paths {
        let root: URL
        var db: URL { root.appendingPathComponent("store.sqlite") }
        var pdf: URL { root.appendingPathComponent("PDF", isDirectory: true) }
        var recordings: URL { root.appendingPathComponent("Recordings", isDirectory: true) }
        var exports: URL { root.appendingPathComponent("Exports", isDirectory: true) }
        var discarded: URL { exports.appendingPathComponent("discarded", isDirectory: true) }
        var conflicts: URL { root.appendingPathComponent("conflicts", isDirectory: true) }
        var orphanInk: URL { root.appendingPathComponent("orphan-ink", isDirectory: true) }
    }

    init() {
        let base = (try? FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                                 appropriateFor: nil, create: true)) ?? FileManager.default.temporaryDirectory
        paths = Paths(root: base.appendingPathComponent("LectureSum", isDirectory: true))
        do {
            for d in [paths.root, paths.pdf, paths.recordings, paths.exports, paths.conflicts, paths.orphanInk] {
                try FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
            }
            store = try LocalStore(url: paths.db)
        } catch {
            startupError = "เปิดฐานข้อมูลในเครื่องไม่ได้: \(error.localizedDescription)"
        }
        reloadCourses()
        recorder.configure(dir: paths.recordings, store: store) { [weak self] item in try await self?.enqueueItem(item) }
        if let ep = loadEndpoint(), tokens.load() != nil { activate(ep) }
        #if DEBUG
        // Test seam (DEBUG only, never in Release): if the launch environment has LS_DEBUG_PAIR_PAYLOAD
        // (pairing payload JSON) and the app is unpaired, pair on launch via the same path as the paste button.
        if !isPaired, let p = ProcessInfo.processInfo.environment["LS_DEBUG_PAIR_PAYLOAD"], !p.isEmpty {
            Task { await pair(payloadText: p) }
        }
        #endif
    }

    // MARK: Pairing

    private func loadEndpoint() -> Endpoint? {
        guard let s = try? store?.kv("pair.endpoint"), let d = s.data(using: .utf8) else { return nil }
        return try? JSONDecoder().decode(Endpoint.self, from: d)
    }

    private func deviceId() -> String {
        if let id = try? store?.kv("device.id"), IDs.isValid(id) { return id }
        let id = IDs.new()
        try? store?.setKV("device.id", id)
        return id
    }

    func pair(payloadText: String) async {
        guard !pairingBusy, let store else { return }
        pairingBusy = true; pairingError = nil
        defer { pairingBusy = false }
        do {
            let payload = try PairingPayload.parse(payloadText.trimmingCharacters(in: .whitespacesAndNewlines))
            let ep = try await Transport.pair(payload: payload, deviceName: UIDevice.current.name,
                                              deviceId: deviceId(), tokens: tokens)
            if let d = try? JSONEncoder().encode(ep) { try store.setKV("pair.endpoint", String(decoding: d, as: UTF8.self)) }
            activate(ep)
            if active { startSync() }
        } catch {
            pairingError = Self.message(for: error)
        }
    }

    static func message(for error: Error) -> String {
        switch error as? SyncError {
        case .fingerprintMismatch: return "ลายนิ้วมือไม่ตรง — สแกน QR ใหม่จากหน้าตั้งค่าบน Mac"
        case .unauthorized: return "รหัสหมดอายุหรือใช้แล้ว — กด 'สร้างใหม่' บน Mac"
        case .noHost: return "หา Mac ไม่เจอ — ต่อ Wi-Fi เดียวกันหรือเปิด Tailscale"
        case .badPayload: return "อ่านรหัสจับคู่ไม่ได้ — ลองสแกน QR ใหม่"
        case .http(let c, _): return "Mac ตอบกลับผิดปกติ (HTTP \(c))"
        case nil:
            let ns = error as NSError
            if ns.domain == NSOSStatusErrorDomain { return "บันทึกกุญแจลง Keychain ไม่ได้ (รหัส \(ns.code))" }
            return "จับคู่ไม่สำเร็จ: \(error.localizedDescription)"
        }
    }

    private func activate(_ ep: Endpoint) {
        guard let store else { return }
        let t = Transport(endpoint: ep, tokens: tokens)
        transport = t
        URLSessionUploader.shared.attach(transport: t, fp: ep.fp)
        engine = SyncEngine(store: store, transport: t, pdfDir: paths.pdf, orphanInkDir: paths.orphanInk,
                            containerDir: paths.root, uploader: URLSessionUploader.shared)
        pairedFp = ep.fp
        preferredHost = ep.host
        isPaired = true
        syncState = .connecting
        listen()
    }

    func unpair() {
        stopSync()
        eventTask?.cancel(); eventTask = nil
        tokens.clear()
        try? store?.setKV("pair.endpoint", nil)
        let t = transport
        Task { await t?.close() }
        transport = nil; engine = nil
        URLSessionUploader.shared.attach(transport: nil, fp: nil)
        isPaired = false; pairedFp = nil; syncState = .unpaired
        pairingError = nil
    }

    // MARK: Sync lifecycle

    func setActive(_ on: Bool) {
        active = on
        on ? startSync() : stopSync()
    }

    func startSync() {
        guard let engine, syncTask == nil else { return }
        syncTask = Task { await engine.runForeground() }
        if let fp = pairedFp, let transport {
            discovery.start(fp: fp, verify: { host in (try? await transport.hello(host: host)) != nil }) { [weak self] host in
                self?.preferredHost = host
                Task { await transport.setPreferredHost(host) }
            }
        }
    }

    func stopSync() {
        syncTask?.cancel(); syncTask = nil
        discovery.stop()
    }

    func retryConnect() async {
        guard let engine else { return }
        _ = try? await engine.pullOnce()
        await refresh()
    }

    private func listen() {
        eventTask?.cancel()
        guard let engine else { return }
        let stream = engine.changes()
        eventTask = Task { [weak self] in
            await self?.refresh()
            for await _ in stream { await self?.refresh() }
        }
    }

    // MARK: Reload

    private func reloadCourses() {
        courses = (try? store?.courses()) ?? []
        if let id = selectedCourseId, !courses.contains(where: { $0.id == id }) { selectedCourseId = nil }
    }

    func selectCourse(_ id: String?) {
        selectedCourseId = id
        reloadCourseContent()
    }

    private func reloadCourseContent() {
        guard let id = selectedCourseId, let store else { jobs = []; docs = []; return }
        jobs = (try? store.jobs(courseId: id)) ?? []
        docs = (try? store.documents(courseId: id)) ?? []
    }

    func refresh() async {
        reloadCourses()
        reloadCourseContent()
        if let engine {
            syncState = await engine.state
            pendingCount = await engine.pendingCount()
            failed = await engine.failedItems()
        }
    }

    // MARK: Recording

    /// Queues via the engine when paired (wakes push); otherwise straight into the persistent outbox.
    func enqueueItem(_ item: OutboxItem) async throws {
        if let engine { try await engine.enqueue(item) } else { _ = try store?.enqueueOutbox(item) }
    }

    func checkRecovery() async {
        guard let store, !recorder.isActive else { return }
        recovery = await RecoveryCheck.scan(dir: paths.recordings, discardedDir: paths.discarded, store: store) { [weak self] in
            try await self?.enqueueItem($0)
        }
        await refresh()
    }

    func recover(_ c: RecoveryCandidate, keep: Bool) async {
        recovery.removeAll { $0.id == c.id }
        guard let store else { return }
        if keep {
            do { try await RecoveryCheck.recover(c, dir: paths.recordings, store: store) { [weak self] in try await self?.enqueueItem($0) } }
            catch { actionError = "กู้คืนไม่สำเร็จ: \(error.localizedDescription)" }
        } else {
            RecoveryCheck.discard(c, dir: paths.recordings, discardedDir: paths.discarded)
        }
        await refresh()
    }

    // MARK: Actions

    func createCourse(name: String) async {
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !n.isEmpty, let store, let engine else { return }
        let id = IDs.new()
        do {
            try store.upsert(Course(id: id, name: n, pending: true))
            try await engine.enqueue(.createCourse(id: id, name: n, color: nil))
        } catch {
            actionError = "สร้างวิชาไม่สำเร็จ: \(error.localizedDescription)"
            await refresh()
            return
        }
        await refresh()
        selectCourse(id)
    }

    func fetchJob(_ id: String) async throws -> (Job, [Segment]) {
        guard let engine else { throw SyncError.noHost }
        return try await engine.fetchJobDetail(id: id)
    }

    func fetchDocument(_ id: String) async throws -> Document {
        guard let engine else { throw SyncError.noHost }
        return try await engine.fetchDocumentDetail(id: id)
    }

    func requestPack(docId: String) async {
        try? await engine?.enqueue(.requestPack(docId: docId))
        await refresh()
    }

    func retryFailed(_ seq: Int) async { await engine?.retry(seq: seq); await refresh() }
    func discardFailed(_ seq: Int) async { await engine?.discard(seq: seq); await refresh() }
}
