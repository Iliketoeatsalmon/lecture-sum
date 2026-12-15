import Foundation
import SQLite3

public struct SQLiteError: Error, CustomStringConvertible, Sendable {
    public let code: Int32
    public let message: String
    public var description: String { "SQLite error \(code): \(message)" }
}

private let SQLITE_TRANSIENT_ = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

/// Bound parameter / column value.
enum SQLValue {
    case null, int(Int64), double(Double), text(String), blob(Data)
    init(_ s: String?) { self = s.map { .text($0) } ?? .null }
    init(_ i: Int?) { self = i.map { .int(Int64($0)) } ?? .null }
    init(_ b: Bool) { self = .int(b ? 1 : 0) }
}

/// Thin wrapper over a `sqlite3*`. NOT thread-safe by itself; LocalStore serialises access.
final class SQLiteDB {
    private var db: OpaquePointer?

    init(path: String) throws {
        let flags = SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_FULLMUTEX
        guard sqlite3_open_v2(path, &db, flags, nil) == SQLITE_OK else {
            let e = SQLiteError(code: sqlite3_errcode(db), message: String(cString: sqlite3_errmsg(db)))
            sqlite3_close(db)
            throw e
        }
    }

    deinit { sqlite3_close(db) }

    private func err() -> SQLiteError {
        SQLiteError(code: sqlite3_errcode(db), message: String(cString: sqlite3_errmsg(db)))
    }

    func exec(_ sql: String, _ params: [SQLValue] = []) throws {
        _ = try query(sql, params) { _ in () }
    }

    @discardableResult
    func query<T>(_ sql: String, _ params: [SQLValue] = [], _ row: (Row) throws -> T) throws -> [T] {
        var st: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &st, nil) == SQLITE_OK else { throw err() }
        defer { sqlite3_finalize(st) }
        for (i, p) in params.enumerated() {
            let idx = Int32(i + 1)
            let rc: Int32
            switch p {
            case .null: rc = sqlite3_bind_null(st, idx)
            case .int(let v): rc = sqlite3_bind_int64(st, idx, v)
            case .double(let v): rc = sqlite3_bind_double(st, idx, v)
            case .text(let v): rc = sqlite3_bind_text(st, idx, v, -1, SQLITE_TRANSIENT_)
            case .blob(let v):
                // Empty Data has a nil baseAddress, which would bind as NULL; use a zero-length blob.
                rc = v.isEmpty ? sqlite3_bind_zeroblob(st, idx, 0)
                    : v.withUnsafeBytes { sqlite3_bind_blob(st, idx, $0.baseAddress, Int32(v.count), SQLITE_TRANSIENT_) }
            }
            guard rc == SQLITE_OK else { throw err() }
        }
        var out: [T] = []
        while true {
            let rc = sqlite3_step(st)
            if rc == SQLITE_ROW { out.append(try row(Row(st: st))) }
            else if rc == SQLITE_DONE { break }
            else { throw err() }
        }
        return out
    }

    struct Row {
        let st: OpaquePointer?
        func text(_ i: Int32) -> String? {
            sqlite3_column_type(st, i) == SQLITE_NULL ? nil : String(cString: sqlite3_column_text(st, i))
        }
        func str(_ i: Int32) -> String { text(i) ?? "" }
        func int(_ i: Int32) -> Int { Int(sqlite3_column_int64(st, i)) }
        func optInt(_ i: Int32) -> Int? { sqlite3_column_type(st, i) == SQLITE_NULL ? nil : int(i) }
        func double(_ i: Int32) -> Double { sqlite3_column_double(st, i) }
        func optDouble(_ i: Int32) -> Double? { sqlite3_column_type(st, i) == SQLITE_NULL ? nil : double(i) }
        func bool(_ i: Int32) -> Bool { int(i) != 0 }
        func blob(_ i: Int32) -> Data {
            let n = Int(sqlite3_column_bytes(st, i))
            guard n > 0, let p = sqlite3_column_blob(st, i) else { return Data() }
            return Data(bytes: p, count: n)
        }
    }
}
