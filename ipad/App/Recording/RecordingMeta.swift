import Foundation
import LectureSumKit

struct RecordingMeta: Codable, Equatable {
    var jobId: String
    var courseId: String
    var title: String
    var type = "lecture"
    var lang = "auto"
    var startedAt: String
    var pins: [Pin]
    var state: String   // "recording" | "stopped" | "queued"

    static func iso(_ d: Date = Date()) -> String {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        f.timeZone = .current
        return f.string(from: d)
    }

    static func metaURL(_ dir: URL, _ id: String) -> URL { dir.appendingPathComponent("\(id).json") }
    static func audioURL(_ dir: URL, _ id: String) -> URL { dir.appendingPathComponent("\(id).m4a") }

    func write(to dir: URL) throws {
        let e = JSONEncoder(); e.outputFormatting = [.sortedKeys]
        try e.encode(self).write(to: Self.metaURL(dir, jobId), options: .atomic)
    }

    /// Creates the local pending Job and queues the upload. `enqueue` must persist to the outbox.
    @MainActor mutating func queueUpload(dir: URL, durationSec: Double?, store: LocalStore,
                              enqueue: @MainActor (OutboxItem) async throws -> Void) async throws {
        try store.upsert(Job(id: jobId, courseId: courseId, title: title, type: type, status: "pending",
                             lang: lang, durationSec: durationSec, createdAt: startedAt, pins: pins, pending: true))
        try await enqueue(.uploadRecording(jobId: jobId, courseId: courseId, title: title, type: type, lang: lang,
                                           recordedAt: startedAt, pins: pins, file: "Recordings/\(jobId).m4a"))
        state = "queued"
        try write(to: dir)
    }
}
