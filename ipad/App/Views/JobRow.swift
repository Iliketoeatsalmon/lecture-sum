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

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                if let job {
                    if let md = job.summaryMd, !md.isEmpty {
                        MarkdownView(markdown: md).frame(minHeight: 600)
                    } else {
                        Text(JobStatusText.text(job)).foregroundStyle(.secondary)
                    }
                    if !segments.isEmpty {
                        DisclosureGroup("ทรานสคริปต์") {
                            LazyVStack(alignment: .leading, spacing: 6) {
                                ForEach(Array(segments.enumerated()), id: \.offset) { _, s in
                                    Text("[\(Self.stamp(s.start))] \(s.text)").font(.callout).textSelection(.enabled)
                                }
                            }
                        }
                    }
                } else if let error { Text(error).foregroundStyle(.red) } else { ProgressView() }
            }
            .padding()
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
