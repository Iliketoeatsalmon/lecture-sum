import Foundation

// Server payloads use snake_case keys. Decoding is lenient: unknown keys are ignored
// and optional/missing keys fall back to defaults. `pending` is local-only.

public struct Course: Codable, Sendable, Identifiable, Equatable {
    public var id: String
    public var name: String
    public var color: String?
    public var archived: Bool
    public var createdAt: String?
    public var updatedAt: String?
    public var pending: Bool

    public init(id: String, name: String, color: String? = nil, archived: Bool = false,
                createdAt: String? = nil, updatedAt: String? = nil, pending: Bool = false) {
        self.id = id; self.name = name; self.color = color; self.archived = archived
        self.createdAt = createdAt; self.updatedAt = updatedAt; self.pending = pending
    }

    enum CodingKeys: String, CodingKey {
        case id, name, color, archived, pending
        case createdAt = "created_at", updatedAt = "updated_at"
    }

    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        color = try c.decodeIfPresent(String.self, forKey: .color)
        archived = c.lenientBool(.archived)
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt)
        updatedAt = try c.decodeIfPresent(String.self, forKey: .updatedAt)
        pending = false
    }

}

public struct Document: Codable, Sendable, Identifiable, Equatable {
    public var id: String
    public var courseId: String
    public var title: String
    public var filename: String
    public var pages: Int
    public var size: Int?
    public var packStatus: String
    public var packMd: String?
    public var updatedAt: String?
    public var pending: Bool

    public init(id: String, courseId: String, title: String, filename: String, pages: Int = 0,
                size: Int? = nil, packStatus: String = "none", packMd: String? = nil,
                updatedAt: String? = nil, pending: Bool = false) {
        self.id = id; self.courseId = courseId; self.title = title; self.filename = filename
        self.pages = pages; self.size = size; self.packStatus = packStatus; self.packMd = packMd
        self.updatedAt = updatedAt; self.pending = pending
    }

    enum CodingKeys: String, CodingKey {
        case id, title, filename, pages, size, pending
        case courseId = "course_id", packStatus = "pack_status", packMd = "pack_md", updatedAt = "updated_at"
    }

    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        courseId = try c.decode(String.self, forKey: .courseId)
        title = try c.decodeIfPresent(String.self, forKey: .title) ?? ""
        filename = try c.decodeIfPresent(String.self, forKey: .filename) ?? ""
        pages = try c.decodeIfPresent(Int.self, forKey: .pages) ?? 0
        size = try c.decodeIfPresent(Int.self, forKey: .size)
        packStatus = try c.decodeIfPresent(String.self, forKey: .packStatus) ?? "none"
        packMd = try c.decodeIfPresent(String.self, forKey: .packMd)
        updatedAt = try c.decodeIfPresent(String.self, forKey: .updatedAt)
        pending = false
    }
}

public struct Pin: Codable, Sendable, Equatable {
    public var t: Double
    public var label: String
    public init(t: Double, label: String) { self.t = t; self.label = label }
}

public struct Job: Codable, Sendable, Identifiable, Equatable {
    public var id: String
    public var courseId: String?
    public var title: String
    public var type: String
    public var status: String
    public var progress: Double
    public var lang: String?
    public var durationSec: Double?
    public var createdAt: String?
    public var updatedAt: String?
    public var segmentCount: Int
    public var summaryMd: String?
    public var pins: [Pin]
    public var pending: Bool

    public init(id: String, courseId: String? = nil, title: String, type: String = "lecture",
                status: String = "queued", progress: Double = 0, lang: String? = nil,
                durationSec: Double? = nil, createdAt: String? = nil, updatedAt: String? = nil,
                segmentCount: Int = 0, summaryMd: String? = nil, pins: [Pin] = [], pending: Bool = false) {
        self.id = id; self.courseId = courseId; self.title = title; self.type = type
        self.status = status; self.progress = progress; self.lang = lang; self.durationSec = durationSec
        self.createdAt = createdAt; self.updatedAt = updatedAt; self.segmentCount = segmentCount
        self.summaryMd = summaryMd; self.pins = pins; self.pending = pending
    }

    enum CodingKeys: String, CodingKey {
        case id, title, type, status, progress, lang, pins, pending, duration
        case courseId = "course_id", durationSec = "duration_sec", createdAt = "created_at"
        case updatedAt = "updated_at", segmentCount = "segment_count", summaryMd = "summary_md"
    }

    /// Server sends the length as `duration` (seconds); `duration_sec` is accepted too.
    public init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        courseId = try c.decodeIfPresent(String.self, forKey: .courseId)
        title = try c.decodeIfPresent(String.self, forKey: .title) ?? ""
        type = try c.decodeIfPresent(String.self, forKey: .type) ?? "lecture"
        status = try c.decodeIfPresent(String.self, forKey: .status) ?? "queued"
        progress = try c.decodeIfPresent(Double.self, forKey: .progress) ?? 0
        lang = try c.decodeIfPresent(String.self, forKey: .lang)
        durationSec = try c.decodeIfPresent(Double.self, forKey: .durationSec)
            ?? c.decodeIfPresent(Double.self, forKey: .duration)
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt)
        updatedAt = try c.decodeIfPresent(String.self, forKey: .updatedAt)
        segmentCount = try c.decodeIfPresent(Int.self, forKey: .segmentCount) ?? 0
        summaryMd = try c.decodeIfPresent(String.self, forKey: .summaryMd)
        pins = try c.decodeIfPresent([Pin].self, forKey: .pins) ?? []
        pending = false
    }

    public func encode(to e: Encoder) throws {
        var c = e.container(keyedBy: CodingKeys.self)
        try c.encode(id, forKey: .id); try c.encodeIfPresent(courseId, forKey: .courseId)
        try c.encode(title, forKey: .title); try c.encode(type, forKey: .type)
        try c.encode(status, forKey: .status); try c.encode(progress, forKey: .progress)
        try c.encodeIfPresent(lang, forKey: .lang); try c.encodeIfPresent(durationSec, forKey: .durationSec)
        try c.encodeIfPresent(createdAt, forKey: .createdAt); try c.encodeIfPresent(updatedAt, forKey: .updatedAt)
        try c.encode(segmentCount, forKey: .segmentCount); try c.encodeIfPresent(summaryMd, forKey: .summaryMd)
        try c.encode(pins, forKey: .pins); try c.encode(pending, forKey: .pending)
    }
}

public struct InkPage: Sendable, Equatable {
    public var docId: String
    public var page: Int
    public var data: Data
    public var updatedAt: String
    public var dirty: Bool
    public init(docId: String, page: Int, data: Data, updatedAt: String, dirty: Bool = false) {
        self.docId = docId; self.page = page; self.data = data; self.updatedAt = updatedAt; self.dirty = dirty
    }
}

extension KeyedDecodingContainer {
    /// Accepts true/false or 0/1; missing -> false.
    func lenientBool(_ key: Key) -> Bool {
        if let b = try? decodeIfPresent(Bool.self, forKey: key) { return b }
        if let i = try? decodeIfPresent(Int.self, forKey: key) { return i != 0 }
        return false
    }
}
