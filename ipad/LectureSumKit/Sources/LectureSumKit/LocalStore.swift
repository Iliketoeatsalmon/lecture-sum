import Foundation

public enum StoreEntity: String, Sendable { case course = "courses", document = "documents", job = "jobs" }

/// SQLite-backed local cache. The connection is opened FULLMUTEX and every public call
/// additionally runs under `lock` so multi-statement operations (transactions) are atomic.
public final class LocalStore: @unchecked Sendable {
    let db: SQLiteDB
    let lock = NSLock()  // guards every use of `db`; never held across awaits

    static let schemaVersion = 3

    public init(url: URL) throws {
        db = try SQLiteDB(path: url.path)
        try db.exec("PRAGMA journal_mode=WAL")
        try db.exec("PRAGMA busy_timeout=5000")
        try db.exec("PRAGMA synchronous=NORMAL")
        try db.exec("PRAGMA foreign_keys=OFF")
        try migrate()
    }

    private func migrate() throws {
        let v = try db.query("PRAGMA user_version") { $0.int(0) }.first ?? 0
        if v < 1 {
            try tx {
                try db.exec("""
                CREATE TABLE IF NOT EXISTS courses(id TEXT PRIMARY KEY, name TEXT NOT NULL, color TEXT,
                  archived INTEGER NOT NULL DEFAULT 0, created_at TEXT, updated_at TEXT, pending INTEGER NOT NULL DEFAULT 0)
                """)
                try db.exec("""
                CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, course_id TEXT NOT NULL, title TEXT NOT NULL,
                  filename TEXT NOT NULL, pages INTEGER NOT NULL DEFAULT 0, size INTEGER, pack_status TEXT NOT NULL DEFAULT 'none',
                  pack_md TEXT, updated_at TEXT, pending INTEGER NOT NULL DEFAULT 0)
                """)
                try db.exec("CREATE INDEX IF NOT EXISTS documents_course ON documents(course_id)")
                try db.exec("""
                CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, course_id TEXT, title TEXT NOT NULL, type TEXT NOT NULL,
                  status TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0, lang TEXT, duration_sec REAL, created_at TEXT,
                  updated_at TEXT, segment_count INTEGER NOT NULL DEFAULT 0, summary_md TEXT, pins TEXT NOT NULL DEFAULT '[]',
                  pending INTEGER NOT NULL DEFAULT 0)
                """)
                try db.exec("CREATE INDEX IF NOT EXISTS jobs_course ON jobs(course_id)")
                try db.exec("""
                CREATE TABLE IF NOT EXISTS ink(doc_id TEXT NOT NULL, page INTEGER NOT NULL, data BLOB NOT NULL,
                  updated_at TEXT NOT NULL, dirty INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(doc_id, page))
                """)
                try db.exec("CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT)")
                try db.exec("PRAGMA user_version = 1")
            }
        }
        if v < 2 {
            try tx {
                try db.exec("""
                CREATE TABLE IF NOT EXISTS outbox(seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, payload BLOB NOT NULL,
                  state TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL DEFAULT 0, last_error TEXT)
                """)
                try db.exec("PRAGMA user_version = 2")
            }
        }
        if v < 3 {
            try tx {
                try db.exec("ALTER TABLE outbox ADD COLUMN done_at REAL")
                try db.exec("UPDATE outbox SET done_at=? WHERE state='done'", [.double(Date().timeIntervalSince1970)])
                try db.exec("PRAGMA user_version = 3")
            }
        }
    }

    func tx(_ body: () throws -> Void) throws {
        try db.exec("BEGIN IMMEDIATE")
        do { try body(); try db.exec("COMMIT") } catch { try? db.exec("ROLLBACK"); throw error }
    }

    func locked<T>(_ body: () throws -> T) rethrows -> T {
        lock.lock(); defer { lock.unlock() }
        return try body()
    }

    // MARK: Courses
    private static let courseCols = "id, name, color, archived, created_at, updated_at, pending"
    private static func course(_ r: SQLiteDB.Row) -> Course {
        Course(id: r.str(0), name: r.str(1), color: r.text(2), archived: r.bool(3),
               createdAt: r.text(4), updatedAt: r.text(5), pending: r.bool(6))
    }

    public func courses(includeArchived: Bool = false) throws -> [Course] {
        try locked {
            try db.query("SELECT \(Self.courseCols) FROM courses \(includeArchived ? "" : "WHERE archived=0") ORDER BY name COLLATE NOCASE", [], Self.course)
        }
    }

    public func course(id: String) throws -> Course? {
        try locked { try db.query("SELECT \(Self.courseCols) FROM courses WHERE id=?", [.text(id)], Self.course).first }
    }

    /// Upsert keeps cached heavy fields when the incoming value is nil. `pending` means "created locally,
    /// not yet confirmed by the server" (no offline edits of existing rows in v1), so an upsert writes the
    /// caller's value; server-sourced rows carry pending=false and thereby clear it.
    public func upsert(_ c: Course) throws {
        try locked {
            try db.exec("INSERT INTO courses(\(Self.courseCols)) VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, color=excluded.color, archived=excluded.archived, created_at=excluded.created_at, updated_at=excluded.updated_at, pending=excluded.pending",
                        [.text(c.id), .text(c.name), SQLValue(c.color), SQLValue(c.archived),
                         SQLValue(c.createdAt), SQLValue(c.updatedAt), SQLValue(c.pending)])
        }
    }

    public func deleteCourse(id: String) throws { try locked { try db.exec("DELETE FROM courses WHERE id=?", [.text(id)]) } }

    // MARK: Documents
    private static let docCols = "id, course_id, title, filename, pages, size, pack_status, pack_md, updated_at, pending"
    private static func doc(_ r: SQLiteDB.Row) -> Document {
        Document(id: r.str(0), courseId: r.str(1), title: r.str(2), filename: r.str(3), pages: r.int(4),
                 size: r.optInt(5), packStatus: r.str(6), packMd: r.text(7), updatedAt: r.text(8), pending: r.bool(9))
    }

    public func documents(courseId: String) throws -> [Document] {
        try locked { try db.query("SELECT \(Self.docCols) FROM documents WHERE course_id=? ORDER BY title COLLATE NOCASE", [.text(courseId)], Self.doc) }
    }

    public func document(id: String) throws -> Document? {
        try locked { try db.query("SELECT \(Self.docCols) FROM documents WHERE id=?", [.text(id)], Self.doc).first }
    }

    /// Upsert keeps cached heavy fields when the incoming value is nil. `pending` means "created locally,
    /// not yet confirmed by the server" (no offline edits of existing rows in v1), so an upsert writes the
    /// caller's value; server-sourced rows carry pending=false and thereby clear it.
    public func upsert(_ d: Document) throws {
        try locked {
            try db.exec("INSERT INTO documents(\(Self.docCols)) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET course_id=excluded.course_id, title=excluded.title, filename=excluded.filename, pages=excluded.pages, size=excluded.size, pack_status=excluded.pack_status, pack_md=COALESCE(excluded.pack_md, documents.pack_md), updated_at=excluded.updated_at, pending=excluded.pending",
                        [.text(d.id), .text(d.courseId), .text(d.title), .text(d.filename), .int(Int64(d.pages)),
                         SQLValue(d.size), .text(d.packStatus), SQLValue(d.packMd), SQLValue(d.updatedAt), SQLValue(d.pending)])
        }
    }

    public func deleteDocument(id: String) throws {
        try locked {
            try tx {
                try db.exec("DELETE FROM documents WHERE id=?", [.text(id)])
                try db.exec("DELETE FROM ink WHERE doc_id=?", [.text(id)])
            }
        }
    }

    // MARK: Jobs
    private static let jobCols = "id, course_id, title, type, status, progress, lang, duration_sec, created_at, updated_at, segment_count, summary_md, pins, pending"
    private static func job(_ r: SQLiteDB.Row) -> Job {
        // try?: a corrupt pins column degrades to no pins instead of failing the read.
        let pins = (r.text(12)?.data(using: .utf8)).flatMap { try? JSONDecoder().decode([Pin].self, from: $0) } ?? []
        return Job(id: r.str(0), courseId: r.text(1), title: r.str(2), type: r.str(3), status: r.str(4),
                   progress: r.double(5), lang: r.text(6), durationSec: r.optDouble(7), createdAt: r.text(8),
                   updatedAt: r.text(9), segmentCount: r.int(10), summaryMd: r.text(11), pins: pins, pending: r.bool(13))
    }

    /// Ordering by created_at relies on the server's uniform ISO-8601 format.
    /// `courseId == nil` returns all jobs, newest first.
    public func jobs(courseId: String? = nil) throws -> [Job] {
        try locked {
            if let courseId {
                return try db.query("SELECT \(Self.jobCols) FROM jobs WHERE course_id=? ORDER BY created_at DESC", [.text(courseId)], Self.job)
            }
            return try db.query("SELECT \(Self.jobCols) FROM jobs ORDER BY created_at DESC", [], Self.job)
        }
    }

    public func job(id: String) throws -> Job? {
        try locked { try db.query("SELECT \(Self.jobCols) FROM jobs WHERE id=?", [.text(id)], Self.job).first }
    }

    /// Upsert keeps cached heavy fields when the incoming value is nil. `pending` means "created locally,
    /// not yet confirmed by the server" (no offline edits of existing rows in v1), so an upsert writes the
    /// caller's value; server-sourced rows carry pending=false and thereby clear it.
    public func upsert(_ j: Job) throws {
        // try?: [Pin] always encodes; fall back to an empty list rather than failing the whole upsert.
        let pins = String(data: (try? JSONEncoder().encode(j.pins)) ?? Data("[]".utf8), encoding: .utf8) ?? "[]"
        try locked {
            try db.exec("INSERT INTO jobs(\(Self.jobCols)) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET course_id=excluded.course_id, title=excluded.title, type=excluded.type, status=excluded.status, progress=excluded.progress, lang=excluded.lang, duration_sec=excluded.duration_sec, created_at=excluded.created_at, updated_at=excluded.updated_at, segment_count=excluded.segment_count, summary_md=COALESCE(excluded.summary_md, jobs.summary_md), pins=excluded.pins, pending=excluded.pending",
                        [.text(j.id), SQLValue(j.courseId), .text(j.title), .text(j.type), .text(j.status), .double(j.progress),
                         SQLValue(j.lang), j.durationSec.map { .double($0) } ?? .null, SQLValue(j.createdAt), SQLValue(j.updatedAt),
                         .int(Int64(j.segmentCount)), SQLValue(j.summaryMd), .text(pins), SQLValue(j.pending)])
        }
    }

    public func deleteJob(id: String) throws { try locked { try db.exec("DELETE FROM jobs WHERE id=?", [.text(id)]) } }

    // MARK: Ink
    private static func ink(_ r: SQLiteDB.Row) -> InkPage {
        InkPage(docId: r.str(0), page: r.int(1), data: r.blob(2), updatedAt: r.str(3), dirty: r.bool(4))
    }

    public func ink(docId: String, page: Int) throws -> InkPage? {
        try locked {
            try db.query("SELECT doc_id, page, data, updated_at, dirty FROM ink WHERE doc_id=? AND page=?",
                         [.text(docId), .int(Int64(page))], Self.ink).first
        }
    }

    public func inkPages(docId: String) throws -> [InkPage] {
        try locked {
            try db.query("SELECT doc_id, page, data, updated_at, dirty FROM ink WHERE doc_id=? ORDER BY page", [.text(docId)], Self.ink)
        }
    }

    public func putInk(_ p: InkPage) throws {
        try locked {
            try db.exec("INSERT OR REPLACE INTO ink(doc_id, page, data, updated_at, dirty) VALUES(?,?,?,?,?)",
                        [.text(p.docId), .int(Int64(p.page)), .blob(p.data), .text(p.updatedAt), SQLValue(p.dirty)])
        }
    }

    /// Atomic: writes only if no dirty local page exists. Returns whether it wrote.
    public func putInkIfNotDirty(_ p: InkPage) throws -> Bool {
        try locked {
            try db.exec("INSERT INTO ink(doc_id, page, data, updated_at, dirty) VALUES(?,?,?,?,?) ON CONFLICT(doc_id, page) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at, dirty=excluded.dirty WHERE ink.dirty=0",
                        [.text(p.docId), .int(Int64(p.page)), .blob(p.data), .text(p.updatedAt), SQLValue(p.dirty)])
            return try db.query("SELECT changes()") { $0.int(0) }.first == 1
        }
    }

    /// Atomic: deletes only a non-dirty page. Returns whether a row was deleted.
    public func deleteInkIfNotDirty(docId: String, page: Int) throws -> Bool {
        try locked {
            try db.exec("DELETE FROM ink WHERE doc_id=? AND page=? AND dirty=0", [.text(docId), .int(Int64(page))])
            return try db.query("SELECT changes()") { $0.int(0) }.first == 1
        }
    }

    public func deleteInk(docId: String, page: Int) throws {
        try locked { try db.exec("DELETE FROM ink WHERE doc_id=? AND page=?", [.text(docId), .int(Int64(page))]) }
    }

    /// Clears `dirty` only if the page still carries `updatedAt` (i.e. wasn't re-edited meanwhile).
    public func markInkClean(docId: String, page: Int, updatedAt: String) throws {
        try locked {
            try db.exec("UPDATE ink SET dirty=0 WHERE doc_id=? AND page=? AND updated_at=?",
                        [.text(docId), .int(Int64(page)), .text(updatedAt)])
        }
    }

    // MARK: KV
    public func kv(_ key: String) throws -> String? {
        try locked { try db.query("SELECT value FROM kv WHERE key=?", [.text(key)]) { $0.text(0) }.first ?? nil }
    }

    public func setKV(_ key: String, _ value: String?) throws {
        try locked {
            if let value { try db.exec("INSERT OR REPLACE INTO kv(key, value) VALUES(?,?)", [.text(key), .text(value)]) }
            else { try db.exec("DELETE FROM kv WHERE key=?", [.text(key)]) }
        }
    }

    // MARK: Remap (temp client id -> server id), one transaction each
    /// If `new` already exists (server returned an existing id, or a pull inserted it) the server row wins:
    /// the temp row is dropped and children are repointed.
    public func remapCourse(from old: String, to new: String) throws {
        try locked {
            try tx {
                if try db.query("SELECT 1 FROM courses WHERE id=?", [.text(new)], { $0.int(0) }).isEmpty {
                    try db.exec("UPDATE courses SET id=? WHERE id=?", [.text(new), .text(old)])
                } else {
                    try db.exec("DELETE FROM courses WHERE id=?", [.text(old)])
                }
                try db.exec("UPDATE documents SET course_id=? WHERE course_id=?", [.text(new), .text(old)])
                try db.exec("UPDATE jobs SET course_id=? WHERE course_id=?", [.text(new), .text(old)])
                try db.exec("INSERT OR REPLACE INTO kv(key, value) VALUES(?,?)", [.text("remap.course.\(old)"), .text(new)])
            }
        }
    }

    /// Collision: the temp document row is dropped; per ink page a dirty local page replaces the existing
    /// (new,page), otherwise the existing one is kept and the local page dropped.
    public func remapDocument(from old: String, to new: String) throws {
        try locked {
            try tx {
                if try db.query("SELECT 1 FROM documents WHERE id=?", [.text(new)], { $0.int(0) }).isEmpty {
                    try db.exec("UPDATE documents SET id=? WHERE id=?", [.text(new), .text(old)])
                } else {
                    try db.exec("DELETE FROM documents WHERE id=?", [.text(old)])
                }
                try db.exec("DELETE FROM ink WHERE doc_id=? AND page IN (SELECT page FROM ink WHERE doc_id=?) AND EXISTS (SELECT 1 FROM ink o WHERE o.doc_id=? AND o.page=ink.page AND o.dirty=1)",
                            [.text(new), .text(old), .text(old)])
                try db.exec("DELETE FROM ink WHERE doc_id=? AND page IN (SELECT page FROM ink WHERE doc_id=?)",
                            [.text(old), .text(new)])
                try db.exec("UPDATE ink SET doc_id=? WHERE doc_id=?", [.text(new), .text(old)])
                try db.exec("INSERT OR REPLACE INTO kv(key, value) VALUES(?,?)", [.text("remap.doc.\(old)"), .text(new)])
            }
        }
    }

    /// Follows `remap.course.<old>` links (temp client id -> server id) to the current id.
    public func resolveCourse(_ id: String) -> String { resolve("remap.course.", id) }
    public func resolveDocument(_ id: String) -> String { resolve("remap.doc.", id) }

    private func resolve(_ prefix: String, _ id: String) -> String {
        var cur = id
        for _ in 0..<8 {
            guard let n = (try? kv(prefix + cur)) ?? nil, n != cur else { break }
            cur = n
        }
        return cur
    }

    public func allIds(entity: StoreEntity) throws -> Set<String> {
        try locked { Set(try db.query("SELECT id FROM \(entity.rawValue)") { $0.str(0) }) }
    }
}
