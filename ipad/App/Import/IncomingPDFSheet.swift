import LectureSumKit
import SwiftUI

/// "นำเข้าสไลด์" sheet shown for files arriving via Open in / AirDrop.
struct IncomingPDFSheet: View {
    let url: URL
    @Environment(AppModel.self) private var model
    @State private var courseId = ""
    @State private var title = ""
    @State private var busy = false
    @State private var showNew = false
    @State private var newName = ""
    @State private var errorText: String?

    private var courses: [Course] { model.courses.filter { !$0.archived } }

    var body: some View {
        NavigationStack {
            Form {
                Section("ไฟล์") { Text(url.lastPathComponent) }
                Section("วิชา") {
                    if courses.isEmpty { Text("ยังไม่มีวิชา").foregroundStyle(.secondary) } else {
                        Picker("วิชา", selection: $courseId) {
                            ForEach(courses) { Text($0.name).tag($0.id) }
                        }
                    }
                    Button("＋ วิชาใหม่") { newName = ""; showNew = true }
                }
                if let errorText { Section { Text(errorText).foregroundStyle(.red) } }
                Section("ชื่อสไลด์") {
                    TextField(url.deletingPathExtension().lastPathComponent, text: $title)
                }
            }
            .navigationTitle("นำเข้าสไลด์")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("ยกเลิก") { finish() }.disabled(busy) }
                ToolbarItem(placement: .confirmationAction) {
                    Button("นำเข้า") { Task { await run() } }.disabled(busy || courseId.isEmpty)
                }
            }
            .alert("วิชาใหม่", isPresented: $showNew) {
                TextField("ชื่อวิชา", text: $newName)
                Button("สร้าง") { Task { await model.createCourse(name: newName); courseId = model.selectedCourseId ?? courseId } }
                Button("ยกเลิก", role: .cancel) {}
            }
        }
        .onAppear {
            if courseId.isEmpty { courseId = model.selectedCourseId.flatMap { id in courses.first { $0.id == id }?.id } ?? courses.first?.id ?? "" }
        }
        .interactiveDismissDisabled(busy)
    }

    private func run() async {
        busy = true; errorText = nil
        let errs = await model.importPDFs([url], courseId: courseId, title: title)
        busy = false
        if !errs.isEmpty { errorText = errs.joined(separator: "\n"); model.actionError = nil; return }
        model.selectCourse(courseId)
        model.requestedTab = 1
        finish()
    }

    private func finish() {
        if ImportHelpers.isAppOwnedInboxCopy(url: url, documents: FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0], tmp: FileManager.default.temporaryDirectory) { try? FileManager.default.removeItem(at: url) }
        model.incomingPDF = nil
    }
}
