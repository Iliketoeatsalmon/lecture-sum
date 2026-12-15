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
    var blocked: [OutboxRow] = []
    let profileExpiry = ProvisionInfo.expirationDate()
    private var savedHost: String?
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

    /// True when the free-profile expires in under 2 days (never in the simulator: no profile there).
    var expiryWarning: Bool { profileExpiry.map { $0.timeIntervalSinceNow < 2 * 86400 } ?? false }

    struct Paths {
        let root: URL
        let documents: URL
        var db: URL { root.appendingPathComponent("store.sqlite") }
        var pdf: URL { root.appendingPathComponent("PDF", isDirectory: true) }
        var recordings: URL { root.appendingPathComponent("Recordings", isDirectory: true) }
        /// Visible in the Files app (UIFileSharingEnabled): everything the app keeps for the user lives here.
        var exports: URL { documents.appendingPathComponent("Exports", isDirectory: true) }
        var discarded: URL { exports.appendingPathComponent("discarded", isDirectory: true) }
        var unsent: URL { exports.appendingPathComponent("unsent", isDirectory: true) }
        var conflicts: URL { exports.appendingPathComponent("conflicts", isDirectory: true) }
        var orphanInk: URL { exports.appendingPathComponent("orphan-ink", isDirectory: true) }
    }

    init() {
        let base = (try? FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                                 appropriateFor: nil, create: true)) ?? FileManager.default.temporaryDirectory
        let docs = (try? FileManager.default.url(for: .documentDirectory, in: .userDomainMask, appropriateFor: nil, create: true))
            ?? base
        paths = Paths(root: base.appendingPathComponent("LectureSum", isDirectory: true), documents: docs)
        ExportsMigration.run(oldRoot: paths.root, exports: paths.exports)
        do {
            for d in [paths.root, paths.pdf, paths.recordings, paths.exports, paths.conflicts, paths.orphanInk] {
                try FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
            }
            ExportsMigration.excludeFromBackup([paths.pdf, paths.recordings])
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
        savedHost = ep.host
        URLSessionUploader.shared.setOnCompleted { [weak self] id in MainActor.assumeIsolated { self?.uploadFinished(id) } }
        URLSessionUploader.shared.attach(transport: t, fp: ep.fp)
        engine = SyncEngine(store: store, transport: t, pdfDir: paths.pdf, orphanInkDir: paths.orphanInk,
                            containerDir: paths.root, conflictsDir: paths.conflicts, uploader: URLSessionUploader.shared)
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
        URLSessionUploader.shared.setOnCompleted(nil)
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

    /// Quick host probe (not a long-poll pull) so the spinner never waits 25 s.
    func retryConnect() async {
        guard let engine else { return }
        await engine.reconnectProbe()
        await refresh()
    }

    /// A background upload task ended (possibly while the app was suspended/relaunched): send `finish` now, under a
    /// background task so it can complete even if the screen is locked.
    private func uploadFinished(_ uploadId: String) {
        guard let engine else { return }
        let app = UIApplication.shared
        let box = BGBox()
        box.id = app.beginBackgroundTask { app.endBackgroundTask(box.id) }
        Task {
            await engine.uploadCompleted(uploadId: uploadId)
            app.endBackgroundTask(box.id)
        }
    }

    /// Persist the last good host so the next launch starts from it.
    private func rememberHost() {
        guard case .online(let h) = syncState, h != savedHost, let store, let s = try? store.kv("pair.endpoint"),
              var ep = (s.data(using: .utf8)).flatMap({ try? JSONDecoder().decode(Endpoint.self, from: $0) }) else { return }
        ep.host = h
        if let d = try? JSONEncoder().encode(ep) { try? store.setKV("pair.endpoint", String(decoding: d, as: UTF8.self)); savedHost = h }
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
            blocked = await engine.blockedItems()
            rememberHost()
        }
    }

    // MARK: Recording

    /// Queues via the engine when paired (wakes push); otherwise straight into the persistent outbox.
    func enqueueItem(_ item: OutboxItem) async throws {
        if let engine { try await engine.enqueue(item) } else { _ = try store?.enqueueOutbox(item) }
    }

    func checkRecovery() async {
        guard let store, !recorder.isActive else { return }
        pruneRecordings()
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
    /// Discarding an upload never destroys the file: it moves to Exports/unsent/ (visible in Files) and the
    /// pending local row goes away so it doesn't show "รอส่ง" forever.
    func discardFailed(_ seq: Int) async {
        if let row = failed.first(where: { $0.seq == seq }), !keepUnsent(row.item) {
            actionError = "ย้ายไฟล์ไปไว้ที่ unsent ไม่สำเร็จ จึงยังไม่ทิ้งรายการนี้ (พื้นที่เต็มหรือไฟล์ถูกล็อก?)"
            return
        }
        await engine?.discard(seq: seq)
        await refresh()
    }

    @discardableResult
    private func keepUnsent(_ item: OutboxItem) -> Bool {
        let fm = FileManager.default
        var ok = true
        func move(_ rel: String) {
            let src = paths.root.appendingPathComponent(rel)
            guard fm.fileExists(atPath: src.path) else { return }
            do { try fm.createDirectory(at: paths.unsent, withIntermediateDirectories: true) } catch { ok = false; return }
            var dest = paths.unsent.appendingPathComponent(src.lastPathComponent)
            if fm.fileExists(atPath: dest.path) { dest = paths.unsent.appendingPathComponent("\(Int(Date().timeIntervalSince1970))-\(src.lastPathComponent)") }
            do { try fm.moveItem(at: src, to: dest) } catch { ok = false }
        }
        switch item {
        case let .uploadDocument(id, _, _, file):
            move(file); if ok { try? store?.deleteDocument(id: id) }
        case let .uploadRecording(jobId, _, _, _, _, _, _, file):
            move(file); move("Recordings/\(jobId).json"); if ok { try? store?.deleteJob(id: jobId) }
        default: break
        }
        return ok
    }

    // MARK: Housekeeping

    /// Deletes a recording's audio 14 days after its job finished on the Mac (kept while not done).
    func pruneRecordings() {
        guard let store else { return }
        let fm = FileManager.default
        for f in (try? fm.contentsOfDirectory(at: paths.recordings, includingPropertiesForKeys: nil)) ?? [] where f.pathExtension == "json" {
            guard let d = try? Data(contentsOf: f), let m = try? JSONDecoder().decode(RecordingMeta.self, from: d), m.state == "queued",
                  let job = try? store.job(id: m.jobId), !job.pending, job.status == "done",
                  let started = ISO8601DateFormatter().date(from: m.startedAt), Date().timeIntervalSince(started) > 14 * 86400 else { continue }
            try? fm.removeItem(at: RecordingMeta.audioURL(paths.recordings, m.jobId))
        }
    }
}
