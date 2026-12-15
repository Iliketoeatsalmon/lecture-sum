import LectureSumKit
import SwiftUI

struct DocRow: View {
    let doc: Document
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(doc.title.isEmpty ? doc.filename : doc.title).font(.headline)
            HStack {
                Text("\(doc.pages) หน้า").foregroundStyle(.secondary)
                Spacer()
                Text(packText).font(.caption).foregroundStyle(.secondary)
            }.font(.subheadline)
        }
    }
    private var packText: String {
        if doc.pending { return "รอส่ง" }
        switch doc.packStatus {
        case "ready", "done": return "ชุดทบทวนพร้อม"
        case "queued", "running", "generating": return "กำลังสร้างชุดทบทวน"
        case "error": return "ชุดทบทวนผิดพลาด"
        default: return "ยังไม่มีชุดทบทวน"
        }
    }
}

struct DocDetailView: View {
    let docId: String
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var doc: Document?
    @State private var showPack = false
    @State private var note: String?
    @State private var loadingPack = false
    @State private var notebookPage: Int?
    @State private var requestedPage: Int?
    @State private var openNotebook = false

    var body: some View {
        VStack(spacing: 16) {
            if let doc {
                Text(doc.title.isEmpty ? doc.filename : doc.title).font(.title2.bold())
                Text("\(doc.pages) หน้า").foregroundStyle(.secondary)
            }
            Button { Task { await openPack() } } label: {
                if loadingPack { ProgressView() } else { Text("📖 ชุดทบทวน") }
            }.buttonStyle(.borderedProminent).disabled(loadingPack || !["ready", "done"].contains(doc?.packStatus))
            Button(packLabel) {
                Task {
                    if ["ready", "done"].contains(doc?.packStatus) { await openPack(); return }
                    doc?.packStatus = "queued"
                    await model.requestPack(docId: docId)
                }
            }
                .buttonStyle(.bordered).disabled(packDisabled)
            if doc?.pending == true { Text("ส่งไฟล์ให้ Mac ก่อน").font(.caption).foregroundStyle(.secondary) }
            Button("เปิดสมุด") { notebookPage = 1; openNotebook = true }.buttonStyle(.bordered)
            if let note { Text(note).foregroundStyle(.secondary) }
        }
        .padding()
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .navigationTitle(doc?.title ?? "สไลด์")
        .task(id: docId) { doc = model.docs.first { $0.id == docId } }
        .onChange(of: model.docs) { _, new in
            if let d = new.first(where: { $0.id == docId }) { doc = d }
            else if doc != nil, (try? model.store?.document(id: docId)) == nil {   // remapped by server (duplicate PDF)
                model.remapNotice = "สไลด์นี้มีอยู่บน Mac แล้ว จึงรวมเข้ากับไฟล์เดิม — เปิดใหม่จากรายการ"
                dismiss()
            }
        }
        .navigationDestination(isPresented: $openNotebook) {
            NotebookView(docId: docId, title: doc?.title.isEmpty == false ? doc!.title : (doc?.filename ?? "สไลด์"),
                         startPage: notebookPage ?? 1)
        }
        .sheet(isPresented: $showPack, onDismiss: { if let n = requestedPage { requestedPage = nil; notebookPage = n; openNotebook = true } }) {
            NavigationStack {
                MarkdownView(markdown: doc?.packMd ?? "", mode: .pack, onPage: { n in
                    requestedPage = n; showPack = false
                })
                    .padding()
                    .navigationTitle("ชุดทบทวน")
                    .toolbar { Button("ปิด") { showPack = false } }
            }
            .presentationSizing(.page)
        }
    }

    private var packDisabled: Bool {
        guard let doc else { return true }
        return doc.pending || ["queued", "running", "generating"].contains(doc.packStatus)
    }

    private var packLabel: String {
        // Plain String switch (not Optional pattern) — the Xcode 27.3 compiler
        // crashed type-checking the Optional<String> switch-expression form.
        let status: String = doc?.packStatus ?? ""
        switch status {
        case "queued": return "✨ รอคิว"
        case "running", "generating": return "✨ กำลังสรุป…"
        case "ready", "done": return "✨ เสร็จ — 📖 เปิดชุดทบทวน"
        case "error": return "✨ ผิดพลาด — ลองใหม่"
        default: return "✨ สรุปสไลด์"
        }
    }

    private func openPack() async {
        loadingPack = true; defer { loadingPack = false }
        do {
            let d = try await model.fetchDocument(docId)
            doc = d
            if (d.packMd ?? "").isEmpty { note = "ยังไม่มีชุดทบทวน — กด ✨ สรุปสไลด์" } else { showPack = true }
        } catch { note = AppModel.message(for: error) }
    }
}
