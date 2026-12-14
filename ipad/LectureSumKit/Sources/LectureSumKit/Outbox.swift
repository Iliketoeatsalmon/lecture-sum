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
    public func enqueueOutbox(_ item: OutboxItem) throws -> Int {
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

    public func outboxQueuedCount() throws -> Int {
        try locked { try db.query("SELECT COUNT(*) FROM outbox WHERE state='queued'") { $0.int(0) }.first ?? 0 }
    }

    func outboxMarkDone(seq: Int) throws {
        try locked { try db.exec("UPDATE outbox SET state='done', last_error=NULL WHERE seq=?", [.int(Int64(seq))]) }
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

    func outboxDefer(seq: Int, seconds: Double, now: Date = Date()) throws {
        try locked { try db.exec("UPDATE outbox SET next_at=? WHERE seq=?", [.double(now.timeIntervalSince1970 + seconds), .int(Int64(seq))]) }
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
