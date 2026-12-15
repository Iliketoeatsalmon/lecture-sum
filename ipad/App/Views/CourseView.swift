import LectureSumKit
import SwiftUI

struct CourseView: View {
    let course: Course
    @Environment(AppModel.self) private var model
    @State private var tab = 0
    @State private var soon = false

    var body: some View {
        VStack(spacing: 0) {
            Picker("", selection: $tab) {
                Text("คลาส").tag(0)
                Text("สไลด์").tag(1)
            }
            .pickerStyle(.segmented).padding()
            if tab == 0 {
                if model.jobs.isEmpty { empty("ยังไม่มีคลาส", "waveform") } else {
                    List(model.jobs) { j in
                        NavigationLink(value: j.id) { JobRow(job: j) }
                    }
                }
            } else {
                if model.docs.isEmpty { empty("ยังไม่มีสไลด์", "doc.richtext") } else {
                    List(model.docs) { d in
                        NavigationLink(value: d.id) { DocRow(doc: d) }
                    }
                }
            }
        }
        .navigationTitle(course.name)
        .navigationDestination(for: String.self) { id in
            if tab == 0 { JobDetailView(jobId: id) } else { DocDetailView(docId: id) }
        }
        .toolbar {
            ToolbarItemGroup(placement: .primaryAction) {
                Button { soon = true } label: { Image(systemName: "record.circle") }.disabled(true)
                Button { soon = true } label: { Image(systemName: "doc.badge.plus") }.disabled(true)
                Text("เร็วๆ นี้").font(.caption).foregroundStyle(.secondary)
            }
        }
        .onAppear { model.selectCourse(course.id) }
    }

    private func empty(_ t: String, _ icon: String) -> some View {
        ContentUnavailableView(t, systemImage: icon).frame(maxHeight: .infinity)
    }
}
