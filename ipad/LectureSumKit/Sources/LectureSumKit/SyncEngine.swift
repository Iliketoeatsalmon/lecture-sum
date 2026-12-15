import Foundation

/// Fan-out of SyncEvents to any number of subscribers.
final class EventHub: @unchecked Sendable {
    private let lock = NSLock()
    private var subs: [UUID: AsyncStream<SyncEvent>.Continuation] = [:]

    func stream() -> AsyncStream<SyncEvent> {
        let id = UUID()
        return AsyncStream { c in
            lock.lock(); subs[id] = c; lock.unlock()
            c.onTermination = { [weak self] _ in
                guard let self else { return }
                self.lock.lock(); self.subs[id] = nil; self.lock.unlock()
            }
        }
    }

    func emit(_ evs: [SyncEvent]) {
        lock.lock(); let cs = Array(subs.values); lock.unlock()
        for c in cs { for e in evs { c.yield(e) } }
    }
}

struct TransportSource: FeedSource {
    let transport: Transport

    func changes(since: Int, wait: Int) async throws -> ChangesPage {
        let (st, data, _) = try await transport.request("GET", "/changes?since=\(since)&limit=500&wait=\(wait)",
                                                         timeout: TimeInterval(wait + 15))
        if st == 401 { throw SyncError.unauthorized }
        guard st == 200 else { throw SyncError.http(st, String(decoding: data.prefix(200), as: UTF8.self)) }
        return try ChangesPage.parse(data)
    }

    func inkBlob(docId: String, page: Int) async throws -> (Data, String) {
        let (st, data, h) = try await transport.request("GET", "/documents/\(docId)/ink/\(page)")
        if st == 401 { throw SyncError.unauthorized }
        guard st == 200 else { throw SyncError.http(st, String(decoding: data.prefix(200), as: UTF8.self)) }
        let ts = h.first { $0.key.lowercased() == "x-updated-at" }?.value ?? ""
        return (data, ts)
    }
}

public actor SyncEngine {
    public private(set) var state: SyncState = .connecting
    let store: LocalStore
    private let transport: Transport?
    private var inflight: Task<Int, Error>?
    private let apply: FeedApply
    let pdfDir: URL
    let hub = EventHub()
    /// Hook run after every successful pull (push of pending changes is added by a later task).
    private var afterPull: (@Sendable () async -> Void)?

    // Push (outbox) state; see Push.swift.
    var api: PushAPI?
    var uploader: BackgroundUploader?
    var containerDir: URL
    /// Where overwritten local ink is kept (the app points this at Documents/Exports/conflicts).
    var conflictsDir: URL?
    var pushing = false
    var rerun = false
    /// When set (foreground run loop), `enqueue` kicks `pushPending()` immediately instead of waiting for the long-poll.
    var wakeOnEnqueue = false
    func setWakeOnEnqueue(_ on: Bool) { wakeOnEnqueue = on }

    /// `containerDir`: base for relative outbox file paths and `conflicts/` (defaults to the parent of `pdfDir`).
    public init(store: LocalStore, transport: Transport, pdfDir: URL, orphanInkDir: URL,
                containerDir: URL? = nil, conflictsDir: URL? = nil, uploader: BackgroundUploader? = nil) {
        self.conflictsDir = conflictsDir
        self.store = store; self.transport = transport; self.pdfDir = pdfDir
        self.api = transport; self.uploader = uploader ?? ForegroundUploader(transport: transport)
        self.containerDir = containerDir ?? pdfDir.deletingLastPathComponent()
        self.apply = FeedApply(store: store, source: TransportSource(transport: transport),
                               pdfDir: pdfDir, orphanInkDir: orphanInkDir)
    }

    init(store: LocalStore, apply: FeedApply) {
        self.store = store; self.transport = nil; self.apply = apply; self.pdfDir = apply.pdfDir
        self.containerDir = apply.pdfDir.deletingLastPathComponent()
    }

    init(store: LocalStore, apply: FeedApply, api: PushAPI, uploader: BackgroundUploader, containerDir: URL) {
        self.store = store; self.transport = nil; self.apply = apply; self.pdfDir = apply.pdfDir
        self.api = api; self.uploader = uploader; self.containerDir = containerDir
    }

    private func tr() throws -> Transport {
        guard let transport else { throw SyncError.noHost }
        return transport
    }

    public func setAfterPull(_ f: (@Sendable () async -> Void)?) { afterPull = f }

    public nonisolated func changes() -> AsyncStream<SyncEvent> { hub.stream() }

    func setState(_ s: SyncState) { set(s) }

    private func set(_ s: SyncState) {
        guard s != state else { return }
        state = s; hub.emit([.stateChanged])
    }

    @discardableResult
    public func pullOnce(wait: Int = 0) async throws -> Int {
        if let t = inflight { return try await join(t) }
        let hub = self.hub, apply = self.apply
        let t = Task { try await apply.pull(wait: wait) { hub.emit($0) }.0 }
        inflight = t
        defer { inflight = nil }
        return try await join(t)
    }

    private func join(_ t: Task<Int, Error>) async throws -> Int {
        try await withTaskCancellationHandler { try await t.value } onCancel: { t.cancel() }
    }

    public func runForeground() async {
        var backoff = 1.0
        wakeOnEnqueue = true
        defer { wakeOnEnqueue = false }
        while !Task.isCancelled {
            set(.connecting)
            do {
                let host = try await tr().selectHost()
                set(.online(host))
                while !Task.isCancelled {
                    try await pullOnce(wait: 25)
                    backoff = 1
                    await pushPending()
                    await afterPull?()
                }
            } catch {
                if Task.isCancelled || (error as? URLError)?.code == .cancelled { break }
                if error as? SyncError == .unauthorized { set(.unpaired); break }
                set(.offline(String(describing: error)))
                try? await Task.sleep(for: .seconds(backoff))
                backoff = min(backoff * 2, 30)
            }
        }
    }

    /// Quick reachability probe for the "retry" button: selects a host and publishes the state without a long-poll.
    public func reconnectProbe() async {
        guard let transport else { return }
        do { set(.online(try await transport.selectHost())) }
        catch SyncError.fingerprintMismatch { set(.offline("fingerprint mismatch")) }
        catch { set(.offline(String(describing: error))) }
    }

    public func fetchJobDetail(id: String) async throws -> (Job, [Segment]) {
        let obj = try await detail("/jobs/\(id)")
        let job = try JSONDecoder().decode(Job.self, from: obj)
        let segs = ((try? JSONSerialization.jsonObject(with: obj)) as? [String: Any])?["segments"]
        let segments = (segs as? [Any]).flatMap { try? JSONDecoder().decode([Segment].self, from: JSONSerialization.data(withJSONObject: $0)) } ?? []
        try store.upsert(job)
        hub.emit([.jobsChanged(courseId: job.courseId)])
        return (job, segments)
    }

    public func fetchDocumentDetail(id: String) async throws -> Document {
        let d = try JSONDecoder().decode(Document.self, from: try await detail("/documents/\(id)"))
        try store.upsert(d)
        hub.emit([.documentsChanged(courseId: d.courseId)])
        return d
    }

    private func detail(_ path: String) async throws -> Data {
        let (st, data, _) = try await tr().request("GET", path)
        if st == 401 { throw SyncError.unauthorized }
        guard st == 200 else { throw SyncError.http(st, String(decoding: data.prefix(200), as: UTF8.self)) }
        return data
    }

    public func downloadPDF(docId: String, to dest: URL) async throws {
        try await tr().download(path: "/documents/\(docId)/file", to: dest)
    }
}
