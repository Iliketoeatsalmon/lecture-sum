import Foundation
import Testing
@testable import LectureSumKit

@Suite struct RecordingMetaTests {
    @Test func roundTrip() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let m = RecordingMeta(jobId: "0123456789ab", courseId: "c1", title: "คลาส", startedAt: RecordingMeta.iso(),
                              pins: [Pin(t: 1.5, label: "ช่วงสำคัญ")], state: "recording")
        try m.write(to: dir)
        let back = try JSONDecoder().decode(RecordingMeta.self, from: Data(contentsOf: RecordingMeta.metaURL(dir, m.jobId)))
        #expect(back == m)
        #expect(m.startedAt.range(of: #"(Z|[+-]\d\d:\d\d)$"#, options: .regularExpression) != nil)
    }

    @Test func discardDecision() {
        #expect(RecordingMeta.shouldDiscard(duration: 0))
        #expect(RecordingMeta.shouldDiscard(duration: 0.9))
        #expect(RecordingMeta.shouldDiscard(duration: .nan))
        #expect(!RecordingMeta.shouldDiscard(duration: 21.1))
    }

    @Test func conflictMapping() {
        #expect(UploadError.conflict(body: Data(#"{"offset":5}"#.utf8), requested: 9) == .offsetMismatch(5))
        #expect(UploadError.conflict(body: Data(#"{"offset":5,"detail":"busy"}"#.utf8), requested: 9) == .busy(5))
        #expect(UploadError.conflict(body: Data("x".utf8), requested: 9) == .offsetMismatch(9))
    }
}
