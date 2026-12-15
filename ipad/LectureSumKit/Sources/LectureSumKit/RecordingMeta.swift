import Foundation

/// Sidecar metadata written next to a recording (`Recordings/<jobId>.json`).
public struct RecordingMeta: Codable, Equatable, Sendable {
    public var jobId: String
    public var courseId: String
    public var title: String
    public var type = "lecture"
    public var lang = "auto"
    public var startedAt: String
    public var pins: [Pin]
    public var state: String   // "recording" | "stopped" | "queued" | "discarded"

    public init(jobId: String, courseId: String, title: String, startedAt: String, pins: [Pin], state: String) {
        self.jobId = jobId; self.courseId = courseId; self.title = title
        self.startedAt = startedAt; self.pins = pins; self.state = state
    }

    public static func iso(_ d: Date = Date()) -> String {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        f.timeZone = .current
        return f.string(from: d)
    }

    public static func metaURL(_ dir: URL, _ id: String) -> URL { dir.appendingPathComponent("\(id).json") }
    public static func audioURL(_ dir: URL, _ id: String) -> URL { dir.appendingPathComponent("\(id).m4a") }

    public func write(to dir: URL) throws {
        let e = JSONEncoder(); e.outputFormatting = [.sortedKeys]
        try e.encode(self).write(to: Self.metaURL(dir, jobId), options: .atomic)
    }

    /// A recovered recording shorter than 1 s (or unreadable, reported as 0) is not worth offering.
    public static func shouldDiscard(duration: Double) -> Bool { !duration.isFinite || duration < 1 }
}
