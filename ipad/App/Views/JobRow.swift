import LectureSumKit
import SwiftUI

enum JobStatusText {
    static func text(_ j: Job) -> String {
        if j.pending { return "รอส่ง" }
        switch j.status {
        case "queued": return "รอคิว"
        case "transcribing": return "กำลังถอดเสียง \(Int((j.progress * (j.progress <= 1 ? 100 : 1)).rounded()))%"
        case "summarizing": return "กำลังสรุป"
        case "done": return "เสร็จ"
        case "error": return "ผิดพลาด"
        default: return j.status
        }
    }
}

struct JobRow: View {
    let job: Job
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(job.title.isEmpty ? "(ไม่มีชื่อ)" : job.title).font(.headline)
            HStack {
                Text(String((job.createdAt ?? "").prefix(10))).foregroundStyle(.secondary)
                Spacer()
                Text(JobStatusText.text(job)).font(.caption)
                    .foregroundStyle(job.status == "error" ? .red : job.status == "done" ? .green : .secondary)
            }.font(.subheadline)
        }
    }
}

struct JobDetailView: View {
    let jobId: String
    @Environment(AppModel.self) private var model
    @State private var job: Job?
    @State private var segments: [Segment] = []
    @State private var error: String?

    @State private var tab = 0

    private struct Row: Identifiable { let id: Int; let t: Double; let text: String }

    private var rows: [Row] {
        var r = segments.enumerated().map { Row(id: $0.offset, t: $0.element.start, text: "[\(Self.stamp($0.element.start))] \($0.element.text)") }
        for (i, p) in (job?.pins ?? []).enumerated() { r.append(Row(id: 100_000 + i, t: p.t, text: "📌 [\(Self.stamp(p.t))] \(p.label)")) }
        return r.sorted { ($0.t, $0.id) < ($1.t, $1.id) }
    }

    var body: some View {
        VStack(spacing: 0) {
            if let job {
                LocalPlaybackButton(url: RecordingMeta.audioURL(model.paths.recordings, jobId), isRecording: model.recorder.isActive)
                Picker("", selection: $tab) {
                    Text("สรุป").tag(0)
                    Text("ทรานสคริปต์").tag(1)
                }
                .pickerStyle(.segmented).padding()
                if tab == 0 {
                    if let md = job.summaryMd, !md.isEmpty {
                        MarkdownView(markdown: md)
                            .padding(.horizontal)
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                    } else {
                        Text(JobStatusText.text(job)).foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                    }
                } else if rows.isEmpty {
                    Text("ยังไม่มีทรานสคริปต์").foregroundStyle(.secondary).frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    List(rows) { Text($0.text).font(.callout).textSelection(.enabled) }
                }
            } else if let error {
                Text(error).foregroundStyle(.red).padding()
                Spacer()
            } else {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .navigationTitle(job?.title ?? "คลาส")
        .task(id: jobId) {
            job = model.jobs.first { $0.id == jobId }
            do { (job, segments) = try await model.fetchJob(jobId) } catch { if job == nil { self.error = AppModel.message(for: error) } }
        }
    }

    static func stamp(_ s: Double) -> String {
        let t = Int(max(0, s)); return String(format: "%d:%02d:%02d", t / 3600, t % 3600 / 60, t % 60)
    }
}
