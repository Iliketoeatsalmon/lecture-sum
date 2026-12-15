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
    @State private var doc: Document?
    @State private var showPack = false
    @State private var note: String?

    var body: some View {
        VStack(spacing: 16) {
            if let doc {
                Text(doc.title.isEmpty ? doc.filename : doc.title).font(.title2.bold())
                Text("\(doc.pages) หน้า").foregroundStyle(.secondary)
            }
            Button("📖 ชุดทบทวน") { Task { await openPack() } }.buttonStyle(.borderedProminent)
            Button("✨ สรุปสไลด์") { Task { await model.requestPack(docId: docId); note = "ส่งคำขอสรุปแล้ว" } }
                .buttonStyle(.bordered)
            Button("เปิดสมุด") {}.buttonStyle(.bordered).disabled(true)
            Text("สมุดเขียนมือ: เร็วๆ นี้").font(.caption).foregroundStyle(.secondary)
            if let note { Text(note).foregroundStyle(.secondary) }
        }
        .padding()
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .navigationTitle(doc?.title ?? "สไลด์")
        .task(id: docId) { doc = model.docs.first { $0.id == docId } }
        .sheet(isPresented: $showPack) {
            NavigationStack {
                MarkdownView(markdown: doc?.packMd ?? "", mode: .pack)
                    .padding()
                    .navigationTitle("ชุดทบทวน")
                    .toolbar { Button("ปิด") { showPack = false } }
            }
        }
    }

    private func openPack() async {
        do {
            let d = try await model.fetchDocument(docId)
            doc = d
            if (d.packMd ?? "").isEmpty { note = "ยังไม่มีชุดทบทวน — กด ✨ สรุปสไลด์" } else { showPack = true }
        } catch { note = AppModel.message(for: error) }
    }
}
