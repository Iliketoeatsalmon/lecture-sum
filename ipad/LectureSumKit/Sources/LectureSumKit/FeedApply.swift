import Foundation

/// Applies change-feed pages to the LocalStore (pull half of the sync engine).
public final class FeedApply: Sendable {
    static let cursorKey = "sync.cursor", epochKey = "sync.epoch", snapKey = "sync.snapshot"
    let store: LocalStore
    let source: FeedSource
    let pdfDir: URL
    let orphanInkDir: URL

    public init(store: LocalStore, source: FeedSource, pdfDir: URL, orphanInkDir: URL) {
        self.store = store; self.source = source; self.pdfDir = pdfDir; self.orphanInkDir = orphanInkDir
    }

    public func pdfURL(_ docId: String) -> URL { pdfDir.appendingPathComponent("\(docId).pdf") }

    /// Pull until `more == false`. Returns (items applied, events).
    public func pull(wait: Int, onPage: (@Sendable ([SyncEvent]) -> Void)? = nil) async throws -> (Int, [SyncEvent]) {
        var storedEpoch = try store.kv(Self.epochKey)
        var inSnapshot = try store.kv(Self.snapKey) == "1"
        if storedEpoch == nil, !inSnapshot, try hasServerRows() {
            try store.setKV(Self.snapKey, "1"); inSnapshot = true
        }
        var cursor = inSnapshot ? 0 : Int(try store.kv(Self.cursorKey) ?? "") ?? 0
        var seen: [StoreEntity: Set<String>] = [:]
        var seenInk: Set<String> = []
        var applied = 0
        var all: [SyncEvent] = []
        var first = true
        var guardLoops = 0
        while true {
            let page = try await source.changes(since: cursor, wait: first ? wait : 0)
            first = false
            let epochChanged = storedEpoch != nil && !page.epoch.isEmpty && page.epoch != storedEpoch
            if page.reset || epochChanged {
                guardLoops += 1
                if guardLoops > 5 { throw SyncError.badPayload }
                if !page.epoch.isEmpty { storedEpoch = page.epoch; try store.setKV(Self.epochKey, page.epoch) }
                try store.setKV(Self.snapKey, "1"); try store.setKV(Self.cursorKey, "0")
                inSnapshot = true; cursor = 0; seen = [:]; seenInk = []; applied = 0
                continue
            }
            if storedEpoch == nil, !page.epoch.isEmpty { storedEpoch = page.epoch; try store.setKV(Self.epochKey, page.epoch) }
            var evs: [SyncEvent] = []
            for it in page.items {
                if it.entity == "ink" { if inSnapshot, it.op != "delete" { seenInk.insert(it.id) }; evs += try await applyInk(it) }
                else { evs += try apply(it, seen: inSnapshot ? { seen[$0, default: []].insert($1) } : { _, _ in }) }
                applied += 1
            }
            cursor = page.cursor
            try store.setKV(Self.cursorKey, String(cursor))
            var uniq: [SyncEvent] = []
            for e in evs where !uniq.contains(e) { uniq.append(e) }
            if !uniq.isEmpty { onPage?(uniq) }
            all += uniq
            if !page.more {
                if inSnapshot {
                    all += try reconcile(seen, seenInk)
                    try store.setKV(Self.snapKey, nil)
                }
                return (applied, all)
            }
        }
    }

    private func hasServerRows() throws -> Bool {
        for e in [StoreEntity.course, .document, .job] {
            for id in try store.allIds(entity: e) {
                switch e {
                case .course: if try store.course(id: id)?.pending == false { return true }
                case .document: if try store.document(id: id)?.pending == false { return true }
                case .job: if try store.job(id: id)?.pending == false { return true }
                }
            }
        }
        return false
    }

    private func reconcile(_ seen: [StoreEntity: Set<String>], _ seenInk: Set<String>) throws -> [SyncEvent] {
        var evs: [SyncEvent] = []
        for ent in [StoreEntity.job, .document, .course] {
            let keep = seen[ent] ?? []
            for id in try store.allIds(entity: ent) where !keep.contains(id) {
                switch ent {
                case .course:
                    guard let c = try store.course(id: id), !c.pending else { continue }
                    evs += try deleteCourseCascade(id); evs.append(.coursesChanged)
                case .document:
                    guard let d = try store.document(id: id), !d.pending else { continue }
                    try removeDocument(id); evs.append(.documentsChanged(courseId: d.courseId))
                case .job:
                    guard let j = try store.job(id: id), !j.pending else { continue }
                    try store.deleteJob(id: id); evs.append(.jobsChanged(courseId: j.courseId))
                }
            }
        }
        for did in try store.allIds(entity: .document) {
            for p in try store.inkPages(docId: did) where !p.dirty && !seenInk.contains("\(did):\(p.page)") {
                if try store.deleteInkIfNotDirty(docId: did, page: p.page) { evs.append(.inkChanged(docId: did, page: p.page)) }
            }
        }
        return evs
    }

    /// Deletes a course with its non-pending documents (PDF cache, orphan ink) and jobs.
    private func deleteCourseCascade(_ id: String) throws -> [SyncEvent] {
        var evs: [SyncEvent] = []
        for d in try store.documents(courseId: id) where !d.pending {
            try removeDocument(d.id); evs.append(.documentsChanged(courseId: id))
        }
        for j in try store.jobs(courseId: id) where !j.pending {
            try store.deleteJob(id: j.id); evs.append(.jobsChanged(courseId: id))
        }
        try store.deleteCourse(id: id)
        return evs
    }

    private func removeDocument(_ id: String) throws {
        let fm = FileManager.default
        try? fm.removeItem(at: pdfURL(id))
        for p in try store.inkPages(docId: id) where p.dirty {
            try fm.createDirectory(at: orphanInkDir, withIntermediateDirectories: true)
            try p.data.write(to: orphanInkDir.appendingPathComponent("\(id)-\(p.page).drawing"), options: .atomic)
        }
        try store.deleteDocument(id: id)
    }

    private func apply(_ it: FeedItem, seen: (StoreEntity, String) -> Void) throws -> [SyncEvent] {
        let dec = JSONDecoder()
        switch (it.entity, it.op == "delete" || it.data == nil) {
        case ("course", false):
            try store.upsert(try dec.decode(Course.self, from: it.data!)); seen(.course, it.id); return [.coursesChanged]
        case ("course", true):
            return try deleteCourseCascade(it.id) + [.coursesChanged]
        case ("document", false):
            let d = try dec.decode(Document.self, from: it.data!)
            try store.upsert(d); seen(.document, it.id); return [.documentsChanged(courseId: d.courseId)]
        case ("document", true):
            let cid = try store.document(id: it.id)?.courseId
            try removeDocument(it.id)
            return [.documentsChanged(courseId: cid ?? "")]
        case ("job", false):
            let j = try dec.decode(Job.self, from: it.data!)
            try store.upsert(j); seen(.job, it.id); return [.jobsChanged(courseId: j.courseId)]
        case ("job", true):
            let cid = try store.job(id: it.id)?.courseId
            try store.deleteJob(id: it.id); return [.jobsChanged(courseId: cid)]
        default: return []
        }
    }

    /// Ink id is `<doc_id>:<page>`, split on the LAST colon.
    private func applyInk(_ it: FeedItem) async throws -> [SyncEvent] {
        guard let i = it.id.lastIndex(of: ":"), let page = Int(it.id[it.id.index(after: i)...]) else { return [] }
        let docId = String(it.id[..<i])
        let local = try store.ink(docId: docId, page: page)
        if it.op == "delete" || it.data == nil {
            guard local != nil, try store.deleteInkIfNotDirty(docId: docId, page: page) else { return [] }
            return [.inkChanged(docId: docId, page: page)]
        }
        let meta = (try? JSONSerialization.jsonObject(with: it.data!)) as? [String: Any]
        let serverTs = meta?["updated_at"] as? String ?? ""
        if let local {
            if local.dirty { return [] }
            if !serverTs.isEmpty, !ISOTime.newer(serverTs, than: local.updatedAt) { return [] }
        }
        let (blob, ts) = try await source.inkBlob(docId: docId, page: page)
        // Atomic: refuses if the page became dirty while the download ran.
        guard try store.putInkIfNotDirty(InkPage(docId: docId, page: page, data: blob, updatedAt: ts.isEmpty ? serverTs : ts, dirty: false)) else { return [] }
        return [.inkChanged(docId: docId, page: page)]
    }
}
