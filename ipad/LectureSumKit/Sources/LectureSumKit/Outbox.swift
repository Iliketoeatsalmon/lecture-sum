import Foundation

public enum OutboxItem: Codable, Sendable, Equatable {
    case createCourse(id: String, name: String, color: String?)
    /// `file` is relative to the app container directory.
    case uploadDocument(id: String, courseId: String, title: String, file: String)
    case uploadRecording(jobId: String, courseId: String, title: String, type: String, lang: String,
                         recordedAt: String, pins: [Pin], file: String)
    case putInk(docId: String, page: Int)
    case requestPack(docId: String)

    var kind: String {
        switch self {
        case .createCourse: "createCourse"
        case .uploadDocument: "uploadDocument"
        case .uploadRecording: "uploadRecording"
        case .putInk: "putInk"
        case .requestPack: "requestPack"
        }
    }

    func replacingCourse(_ old: String, with new: String) -> OutboxItem {
        switch self {
        case let .uploadDocument(id, c, t, f) where c == old: .uploadDocument(id: id, courseId: new, title: t, file: f)
        case let .uploadRecording(j, c, t, ty, l, r, p, f) where c == old:
            .uploadRecording(jobId: j, courseId: new, title: t, type: ty, lang: l, recordedAt: r, pins: p, file: f)
        default: self
        }
    }

    /// Current ids for a payload written before a remap happened (see `LocalStore.resolveCourse/Document`).
    func resolved(by store: LocalStore) -> OutboxItem {
        switch self {
        case let .uploadDocument(id, c, t, f): .uploadDocument(id: id, courseId: store.resolveCourse(c), title: t, file: f)
        case let .uploadRecording(j, c, t, ty, l, r, p, f):
            .uploadRecording(jobId: j, courseId: store.resolveCourse(c), title: t, type: ty, lang: l, recordedAt: r, pins: p, file: f)
        case let .putInk(d, p): .putInk(docId: store.resolveDocument(d), page: p)
        case let .requestPack(d): .requestPack(docId: store.resolveDocument(d))
        case .createCourse: self
        }
    }

    func replacingDocument(_ old: String, with new: String) -> OutboxItem {
        switch self {
        case let .putInk(d, p) where d == old: .putInk(docId: new, page: p)
        case let .requestPack(d) where d == old: .requestPack(docId: new)
        default: self
        }
    }
}

public struct OutboxRow: Sendable, Equatable {
    public var seq: Int
    public var item: OutboxItem
    public var state: String       // queued | done | failed
    public var attempts: Int
    public var nextAt: Double
    public var lastError: String?
}

extension LocalStore {
    private static let outboxCols = "seq, payload, state, attempts, next_at, last_error"
    private static func outboxRow(_ r: SQLiteDB.Row) -> OutboxRow? {
        guard let item = try? JSONDecoder().decode(OutboxItem.self, from: r.blob(1)) else { return nil }
        return OutboxRow(seq: r.int(0), item: item, state: r.str(2), attempts: r.int(3), nextAt: r.double(4), lastError: r.text(5))
    }

    /// Appends an item. A `.putInk` for a (doc,page) that already has a queued row is coalesced (nothing added).
    @discardableResult
    public func enqueueOutbox(_ raw: OutboxItem) throws -> Int {
        let item = raw.resolved(by: self)
        let data = try JSONEncoder().encode(item)
        return try locked {
            if case let .putInk(d, p) = item {
                for row in try db.query("SELECT \(Self.outboxCols) FROM outbox WHERE kind='putInk' AND state='queued'", [], Self.outboxRow) {
                    if case .putInk(d, p)? = row?.item { return row!.seq }
                }
            }
            try db.exec("INSERT INTO outbox(kind, payload) VALUES(?,?)", [.text(item.kind), .blob(data)])
            return try db.query("SELECT last_insert_rowid()") { $0.int(0) }.first ?? 0
        }
    }

    public func outboxRows(state: String? = nil) throws -> [OutboxRow] {
        try locked {
            let rows = try state.map { try db.query("SELECT \(Self.outboxCols) FROM outbox WHERE state=? ORDER BY seq", [.text($0)], Self.outboxRow) }
                ?? db.query("SELECT \(Self.outboxCols) FROM outbox WHERE state<>'done' ORDER BY seq", [], Self.outboxRow)
            return rows.compactMap { $0 }
        }
    }

    func outboxRowsIncludingDone() throws -> Int {
        try locked { try db.query("SELECT COUNT(*) FROM outbox") { $0.int(0) }.first ?? 0 }
    }

    public func outboxQueuedCount() throws -> Int {
        try locked { try db.query("SELECT COUNT(*) FROM outbox WHERE state='queued'") { $0.int(0) }.first ?? 0 }
    }

    func outboxMarkDone(seq: Int) throws {
        try locked { try db.exec("UPDATE outbox SET state='done', last_error=NULL, done_at=? WHERE seq=?",
                                 [.double(Date().timeIntervalSince1970), .int(Int64(seq))]) }
    }

    /// Drops `done` rows older than `days` days.
    func outboxPrune(days: Double = 30, now: Date = Date()) throws {
        try locked { try db.exec("DELETE FROM outbox WHERE state='done' AND done_at IS NOT NULL AND done_at<?",
                                 [.double(now.timeIntervalSince1970 - days * 86400)]) }
    }

    /// Makes the rows for `uploadId` (document or job) eligible immediately (their background upload finished).
    func outboxWake(uploadId: String) throws {
        for r in try outboxRows(state: "queued") {
            switch r.item {
            case let .uploadDocument(id, _, _, _) where id == uploadId, let .uploadRecording(id, _, _, _, _, _, _, _) where id == uploadId:
                try locked { try db.exec("UPDATE outbox SET next_at=0 WHERE seq=?", [.int(Int64(r.seq))]) }
            default: break
            }
        }
    }

    /// Queued rows that wait on a prerequisite which has permanently failed (they would otherwise sit unseen).
    public func outboxBlockedByFailed() throws -> [OutboxRow] {
        let rows = try outboxRows()
        let failed = rows.filter { $0.state == "failed" }.map(\.item)
        return rows.filter { $0.state == "queued" && Self.dependsOn($0.item, failed: failed) }
    }

    static func dependsOn(_ item: OutboxItem, failed: [OutboxItem]) -> Bool {
        failed.contains { f in
            switch (item, f) {
            case let (.uploadDocument(_, c, _, _), .createCourse(id, _, _)), let (.uploadRecording(_, c, _, _, _, _, _, _), .createCourse(id, _, _)): c == id
            case let (.putInk(d, _), .uploadDocument(id, _, _, _)), let (.requestPack(d), .uploadDocument(id, _, _, _)): d == id
            default: false
            }
        }
    }

    /// Records a failed attempt. Permanent -> state failed; otherwise next_at = now + min(2^attempts, 300) s.
    func outboxFailed(seq: Int, error: String, permanent: Bool, now: Date = Date()) throws {
        try locked {
            let n = try db.query("SELECT attempts FROM outbox WHERE seq=?", [.int(Int64(seq))]) { $0.int(0) }.first ?? 0
            let delay = min(pow(2.0, Double(min(n, 20))), 300)
            try db.exec("UPDATE outbox SET attempts=?, state=?, next_at=?, last_error=? WHERE seq=?",
                        [.int(Int64(n + 1)), .text(permanent ? "failed" : "queued"),
                         .double(now.timeIntervalSince1970 + delay), .text(error), .int(Int64(seq))])
        }
    }

    /// `expectedNextAt`: only defer if the row still has the next_at it was picked with (a concurrent wake sets 0).
    func outboxDefer(seq: Int, seconds: Double, expectedNextAt: Double? = nil, now: Date = Date()) throws {
        try locked {
            if let e = expectedNextAt {
                try db.exec("UPDATE outbox SET next_at=? WHERE seq=? AND next_at=?", [.double(now.timeIntervalSince1970 + seconds), .int(Int64(seq)), .double(e)])
            } else {
                try db.exec("UPDATE outbox SET next_at=? WHERE seq=?", [.double(now.timeIntervalSince1970 + seconds), .int(Int64(seq))])
            }
        }
    }

    func outboxRewrite(seq: Int, _ item: OutboxItem) throws {
        let data = try JSONEncoder().encode(item)
        try locked { try db.exec("UPDATE outbox SET payload=? WHERE seq=?", [.blob(data), .int(Int64(seq))]) }
    }

    /// Rewrites queued/failed payloads that reference a remapped course id.
    func outboxRemapCourse(from old: String, to new: String) throws {
        for r in try outboxRows() { let n = r.item.replacingCourse(old, with: new); if n != r.item { try outboxRewrite(seq: r.seq, n) } }
    }

    func outboxRemapDocument(from old: String, to new: String) throws {
        for r in try outboxRows() { let n = r.item.replacingDocument(old, with: new); if n != r.item { try outboxRewrite(seq: r.seq, n) } }
    }

    func outboxRetry(seq: Int) throws {
        try locked { try db.exec("UPDATE outbox SET state='queued', attempts=0, next_at=0 WHERE seq=? AND state='failed'", [.int(Int64(seq))]) }
    }

    func outboxDiscard(seq: Int) throws {
        try locked { try db.exec("DELETE FROM outbox WHERE seq=? AND state='failed'", [.int(Int64(seq))]) }
    }
}
