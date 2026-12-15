import Foundation
import LectureSumKit

extension RecordingMeta {
    /// Creates the local pending Job and queues the upload. `enqueue` must persist to the outbox.
    @MainActor mutating func queueUpload(dir: URL, durationSec: Double?, store: LocalStore,
                              enqueue: @MainActor (OutboxItem) async throws -> Void) async throws {
        courseId = store.resolveCourse(courseId)   // course may have been remapped while recording
        try store.upsert(Job(id: jobId, courseId: courseId, title: title, type: type, status: "pending",
                             lang: lang, durationSec: durationSec, createdAt: startedAt, pins: pins, pending: true))
        try await enqueue(.uploadRecording(jobId: jobId, courseId: courseId, title: title, type: type, lang: lang,
                                           recordedAt: startedAt, pins: pins, file: "Recordings/\(jobId).m4a"))
        state = "queued"
        try write(to: dir)
    }
}
