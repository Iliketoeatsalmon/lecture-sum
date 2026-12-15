import AVFoundation
import Foundation
import LectureSumKit

struct RecoveryCandidate: Identifiable {
    var meta: RecordingMeta
    var durationSec: Double
    var id: String { meta.jobId }
}

@MainActor enum RecoveryCheck {
    /// Scans Recordings/*.json. Meta already "stopped" (crash between stop and queueing) is queued immediately;
    /// meta still "recording" (app was killed) is returned for the user to confirm.
    static func scan(dir: URL, discardedDir: URL, store: LocalStore,
                     enqueue: @MainActor (OutboxItem) async throws -> Void) async -> [RecoveryCandidate] {
        let files = (try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? []
        var out: [RecoveryCandidate] = []
        for f in files where f.pathExtension == "json" {
            guard let d = try? Data(contentsOf: f), var m = try? JSONDecoder().decode(RecordingMeta.self, from: d) else { continue }
            let audio = RecordingMeta.audioURL(dir, m.jobId)
            guard FileManager.default.fileExists(atPath: audio.path) else { continue }
            switch m.state {
            case "stopped":
                let dur = await duration(audio)
                try? await m.queueUpload(dir: dir, durationSec: dur, store: store, enqueue: enqueue)
            case "recording":
                let c = RecoveryCandidate(meta: m, durationSec: await duration(audio))
                if RecordingMeta.shouldDiscard(duration: c.durationSec) {
                    discard(c, dir: dir, discardedDir: discardedDir)   // empty/unreadable: nothing to recover
                } else { out.append(c) }
            default: break
            }
        }
        return out
    }

    static func recover(_ c: RecoveryCandidate, dir: URL, store: LocalStore,
                        enqueue: @MainActor (OutboxItem) async throws -> Void) async throws {
        var m = c.meta
        m.state = "stopped"
        try m.write(to: dir)
        try await m.queueUpload(dir: dir, durationSec: c.durationSec, store: store, enqueue: enqueue)
    }

    /// Moves the recording to Exports/discarded/ instead of deleting it.
    static func discard(_ c: RecoveryCandidate, dir: URL, discardedDir: URL) {
        let fm = FileManager.default
        try? fm.createDirectory(at: discardedDir, withIntermediateDirectories: true)
        for u in [RecordingMeta.audioURL(dir, c.meta.jobId), RecordingMeta.metaURL(dir, c.meta.jobId)] {
            let dest = discardedDir.appendingPathComponent(u.lastPathComponent)
            try? fm.removeItem(at: dest)
            try? fm.moveItem(at: u, to: dest)
        }
    }

    static func duration(_ url: URL) async -> Double {
        let d = (try? await AVURLAsset(url: url).load(.duration)) ?? .zero
        let s = d.seconds
        return s.isFinite ? s : 0
    }
}
