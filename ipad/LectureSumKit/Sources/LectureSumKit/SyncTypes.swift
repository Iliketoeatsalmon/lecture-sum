import Foundation

public enum SyncState: Sendable, Equatable {
    case unpaired, connecting, online(String), offline(String)
}

public enum SyncEvent: Sendable, Equatable {
    case coursesChanged
    case documentsChanged(courseId: String)
    case jobsChanged(courseId: String?)
    case inkChanged(docId: String, page: Int)
    case stateChanged
    case outboxChanged
}

public struct Segment: Codable, Sendable, Equatable {
    public var start: Double
    public var end: Double
    public var text: String
    public init(start: Double, end: Double, text: String) { self.start = start; self.end = end; self.text = text }
    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: K.self)
        start = try c.decodeIfPresent(Double.self, forKey: .start) ?? 0
        end = try c.decodeIfPresent(Double.self, forKey: .end) ?? 0
        text = try c.decodeIfPresent(String.self, forKey: .text) ?? ""
    }
    enum K: String, CodingKey { case start, end, text }
}

public struct FeedItem: Sendable, Equatable {
    public var entity: String
    public var id: String
    public var op: String
    public var data: Data?   // re-serialised JSON object of the entity (nil on delete)
    public init(entity: String, id: String, op: String, data: Data? = nil) {
        self.entity = entity; self.id = id; self.op = op; self.data = data
    }
}

public struct ChangesPage: Sendable, Equatable {
    public var cursor: Int
    public var more: Bool
    public var reset: Bool
    public var epoch: String
    public var items: [FeedItem]
    public init(cursor: Int, more: Bool = false, reset: Bool = false, epoch: String = "", items: [FeedItem] = []) {
        self.cursor = cursor; self.more = more; self.reset = reset; self.epoch = epoch; self.items = items
    }

    public static func parse(_ data: Data) throws -> ChangesPage {
        guard let o = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { throw SyncError.badPayload }
        var items: [FeedItem] = []
        for case let it as [String: Any] in (o["items"] as? [Any] ?? []) {
            guard let e = it["entity"] as? String, let id = it["id"] as? String else { continue }
            var d: Data?
            if let obj = it["data"] as? [String: Any] { d = try JSONSerialization.data(withJSONObject: obj) }
            items.append(FeedItem(entity: e, id: id, op: it["op"] as? String ?? "upsert", data: d))
        }
        return ChangesPage(cursor: (o["cursor"] as? Int) ?? 0, more: o["more"] as? Bool ?? false,
                           reset: o["reset"] as? Bool ?? false, epoch: o["epoch"] as? String ?? "", items: items)
    }
}

/// The two server calls FeedApply needs; faked in unit tests.
public protocol FeedSource: Sendable {
    func changes(since: Int, wait: Int) async throws -> ChangesPage
    func inkBlob(docId: String, page: Int) async throws -> (Data, String)
}

enum ISOTime {
    /// Parses ISO 8601 with or without offset / fractional seconds; naive values are local time (as the server does).
    static func parse(_ s: String) -> Date? {
        let f = ISO8601DateFormatter()
        for o: ISO8601DateFormatter.Options in [[.withInternetDateTime], [.withInternetDateTime, .withFractionalSeconds]] {
            f.formatOptions = o
            if let d = f.date(from: s) { return d }
        }
        let n = DateFormatter()
        n.locale = Locale(identifier: "en_US_POSIX"); n.timeZone = .current
        for fmt in ["yyyy-MM-dd'T'HH:mm:ss.SSSSSS", "yyyy-MM-dd'T'HH:mm:ss.SSS", "yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd HH:mm:ss"] {
            n.dateFormat = fmt
            if let d = n.date(from: s) { return d }
        }
        return nil
    }
    /// True when `a` is strictly newer than `b`; unparsable -> string comparison.
    static func newer(_ a: String, than b: String) -> Bool {
        if let x = parse(a), let y = parse(b) { return x > y }
        return a > b
    }
}
