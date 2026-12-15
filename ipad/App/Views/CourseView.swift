import LectureSumKit
import SwiftUI
import UniformTypeIdentifiers

enum CourseRoute: Hashable { case job(String), doc(String) }

struct CourseView: View {
    let course: Course
    @Environment(AppModel.self) private var model
    @State private var tab = 0
    @State private var picking = false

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
                        NavigationLink(value: CourseRoute.job(j.id)) { JobRow(job: j) }
                    }
                }
            } else {
                if model.docs.isEmpty { empty("ยังไม่มีสไลด์", "doc.richtext") } else {
                    List(model.docs) { d in
                        NavigationLink(value: CourseRoute.doc(d.id)) { DocRow(doc: d) }
                    }
                }
            }
        }
        .navigationTitle(course.name)
        .navigationDestination(for: CourseRoute.self) { r in
            switch r {
            case .job(let id): JobDetailView(jobId: id)
            case .doc(let id): DocDetailView(docId: id)
            }
        }
        .toolbar {
            ToolbarItemGroup(placement: .primaryAction) {
                Button { model.showRecorder = true } label: { Image(systemName: "record.circle") }
                Button { picking = true } label: { Image(systemName: "doc.badge.plus") }
            }
        }
        .fileImporter(isPresented: $picking, allowedContentTypes: [.pdf], allowsMultipleSelection: true) { r in
            if case .success(let urls) = r { Task { await importFiles(urls) } }
            else if case .failure(let e) = r { model.actionError = e.localizedDescription }
        }
        .dropDestination(for: URL.self) { urls, _ in
            let pdfs = urls.filter { $0.pathExtension.lowercased() == "pdf" }
            guard !pdfs.isEmpty else { return false }
            Task { await importFiles(pdfs) }
            return true
        }
        .onChange(of: model.requestedTab) { _, t in if let t { tab = t; model.requestedTab = nil } }
        .onAppear { model.selectCourse(course.id) }
    }

    private func importFiles(_ urls: [URL]) async {
        let errs = await model.importPDFs(urls, courseId: course.id)
        if errs.count < urls.count { tab = 1 }
    }

    private func empty(_ t: String, _ icon: String) -> some View {
        ContentUnavailableView(t, systemImage: icon).frame(maxHeight: .infinity)
    }
}
