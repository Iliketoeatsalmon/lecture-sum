import LectureSumKit
import PDFKit
import PencilKit
import SwiftUI

struct NotebookView: View {
    let docId: String
    let title: String
    var startPage: Int = 1
    @Environment(AppModel.self) private var model
    @Environment(\.scenePhase) private var phase
    @State private var ink: InkController?
    @State private var pdf: PDFDocument?
    @State private var loading = true
    @State private var error: String?
    @State private var goTo = false
    @State private var goText = ""
    @State private var confirmClear = false
    @State private var exportItem: ExportItem?
    @State private var exporting = false
    @State private var jump: Int?

    private var pdfURL: URL { model.paths.pdf.appendingPathComponent("\(docId).pdf") }

    var body: some View {
        Group {
            if let pdf, let ink {
                PDFNotebookView(document: pdf, ink: ink, startPage: startPage, jump: $jump)
                    .ignoresSafeArea(edges: .bottom)
            } else if let error {
                ContentUnavailableView {
                    Label("เปิดสมุดไม่ได้", systemImage: "exclamationmark.triangle")
                } description: { Text(error) } actions: {
                    Button("ลองใหม่") { Task { await load() } }.buttonStyle(.borderedProminent)
                }
            } else {
                VStack(spacing: 12) { ProgressView(); Text("กำลังโหลดสไลด์…").foregroundStyle(.secondary) }
            }
        }
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { if let ink { toolbar(ink) } }
        .task { await load() }
        .onChange(of: phase) { _, p in if p != .active { ink?.flushAll() } }  // flushAll keeps a background task for the enqueue
        .onDisappear { ink?.flushAll() }
        .alert("ไปที่หน้า", isPresented: $goTo) {
            TextField("เลขหน้า", text: $goText).keyboardType(.numberPad)
            Button("ไป") { if let n = Int(goText), let ink, (1...max(ink.pageCount, 1)).contains(n) { jump = n } }
            Button("ยกเลิก", role: .cancel) {}
        }
        .confirmationDialog("ล้างลายมือหน้านี้?", isPresented: $confirmClear, titleVisibility: .visible) {
            Button("ล้างหน้านี้", role: .destructive) { ink?.clearCurrentPage() }
        }
        .sheet(item: $exportItem) { ShareSheet(url: $0.url) }
        .alert("ผิดพลาด", isPresented: .constant(ink?.lastError != nil)) {
            Button("ตกลง") { ink?.lastError = nil }
        } message: { Text(ink?.lastError ?? "") }
    }

    @ToolbarContentBuilder
    private func toolbar(_ ink: InkController) -> some ToolbarContent {
        ToolbarItemGroup(placement: .topBarTrailing) {
            Button { goText = ""; goTo = true } label: { Text("หน้า \(ink.currentPage)/\(ink.pageCount)").monospacedDigit() }
            Toggle("✍️ นิ้วเขียนได้", isOn: Binding(get: { ink.anyInput }, set: { ink.anyInput = $0 }))
                .toggleStyle(.button)
            Button { ink.undoManager?.undo() } label: { Image(systemName: "arrow.uturn.backward") }
            Button { ink.undoManager?.redo() } label: { Image(systemName: "arrow.uturn.forward") }
            Button("ล้างหน้านี้") { confirmClear = true }
            Button { Task { await export(ink) } } label: {
                if exporting { ProgressView() } else { Text("⤴︎ Export") }
            }.disabled(exporting)
        }
    }

    private func load() async {
        error = nil
        guard let store = model.store, let engine = model.engine else { error = "ยังไม่ได้เชื่อมต่อกับ Mac"; return }
        if !FileManager.default.fileExists(atPath: pdfURL.path) {
            do { try await engine.downloadPDF(docId: docId, to: pdfURL) } catch { self.error = AppModel.message(for: error); return }
        }
        guard let d = PDFDocument(url: pdfURL) else {
            // A pending import is the only copy: never delete it, move it aside (Files > Exports/unsent).
            if (try? store.document(id: docId))?.pending == true {
                try? FileManager.default.createDirectory(at: model.paths.unsent, withIntermediateDirectories: true)
                try? FileManager.default.moveItem(at: pdfURL, to: model.paths.unsent.appendingPathComponent("\(docId)-เสีย.pdf"))
                error = "ไฟล์ PDF ที่นำเข้าเสีย — เก็บไว้ที่ ไฟล์ > Lecture Sum > Exports > unsent"
            } else {
                try? FileManager.default.removeItem(at: pdfURL)
                error = "ไฟล์ PDF เสีย — กดลองใหม่เพื่อโหลดอีกครั้ง"
            }
            return
        }
        let c = InkController(docId: docId, store: store, engine: engine)
        c.pageCount = d.pageCount
        ink = c; pdf = d
    }

    private func export(_ ink: InkController) async {
        guard pdf != nil else { return }
        exporting = true; defer { exporting = false }
        ink.flushAll()
        let drawings = ink.allDrawings()
        let dir = model.paths.exports
        let url = dir.appendingPathComponent("\(PDFExporter.sanitize(title)) (เขียนแล้ว).pdf")
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let src = pdfURL
            try await Task.detached(priority: .userInitiated) {
                guard let doc = PDFDocument(url: src) else { throw CocoaError(.fileReadCorruptFile) }
                try PDFExporter.export(source: doc, drawings: drawings, to: url)
            }.value
            exportItem = ExportItem(url: url)
        } catch { ink.lastError = "Export ไม่สำเร็จ: \(error.localizedDescription)" }
    }
}

struct ExportItem: Identifiable { let url: URL; var id: String { url.absoluteString } }

struct ShareSheet: UIViewControllerRepresentable {
    let url: URL
    func makeUIViewController(context: Context) -> UIActivityViewController { UIActivityViewController(activityItems: [url], applicationActivities: nil) }
    func updateUIViewController(_ vc: UIActivityViewController, context: Context) {}
}

final class LayoutPDFView: PDFView {
    var onLayout: (() -> Void)?
    override func layoutSubviews() { super.layoutSubviews(); onLayout?() }
}

struct PDFNotebookView: UIViewRepresentable {
    let document: PDFDocument
    let ink: InkController
    let startPage: Int
    @Binding var jump: Int?

    func makeCoordinator() -> Coordinator { Coordinator(ink: ink) }

    func makeUIView(context: Context) -> PDFView {
        let v = LayoutPDFView()
        let coord = context.coordinator
        v.onLayout = { [weak coord, weak v] in if let v { coord?.applyStart(v, page: startPage) } }
        v.displayMode = .singlePageContinuous
        v.displayDirection = .vertical
        v.autoScales = true
        v.pageShadowsEnabled = true
        v.backgroundColor = .secondarySystemBackground
        v.isInMarkupMode = true   // PDFKit only delivers touches to page overlay views in markup mode
        v.pageOverlayViewProvider = context.coordinator.provider
        v.document = document
        ink.pdfView = v
        ink.currentPage = max(1, min(startPage, document.pageCount))
        NotificationCenter.default.addObserver(context.coordinator, selector: #selector(Coordinator.pageChanged(_:)),
                                               name: .PDFViewPageChanged, object: v)
        DispatchQueue.main.async { ink.showPicker() }
        return v
    }

    func updateUIView(_ v: PDFView, context: Context) {
        if !v.isInMarkupMode { v.isInMarkupMode = true }
        context.coordinator.applyStart(v, page: startPage)
        if let n = jump, let p = document.page(at: n - 1) {
            v.go(to: p)
            DispatchQueue.main.async { jump = nil }
        }
    }

    @MainActor final class Coordinator: NSObject {
        let ink: InkController
        let provider: PageOverlayProvider
        private var appliedStart: Int?
        /// Apply the start page once the view has a document and a real layout (re-applies if a new page is requested).
        func applyStart(_ v: PDFView, page: Int) {
            guard appliedStart != page, v.document != nil, v.bounds.width > 0,
                  let d = v.document, let p = d.page(at: max(0, min(page, d.pageCount) - 1)) else { return }
            appliedStart = page
            v.go(to: p)
            ink.currentPage = max(1, min(page, d.pageCount))
            for delay in [0.1, 0.4, 1.0] {
                DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [ink] in ink.showPicker() }
            }
        }
        init(ink: InkController) { self.ink = ink; provider = PageOverlayProvider(ink: ink) }
        @objc func pageChanged(_ n: Notification) {
            guard let v = n.object as? PDFView, let d = v.document else { return }
            // Page under the top edge of the viewport (currentPage can report the next page while page 1 is still on screen).
            let top = CGPoint(x: v.bounds.midX, y: v.safeAreaInsets.top + 8)
            guard let p = v.page(for: top, nearest: true) ?? v.currentPage else { return }
            ink.currentPage = d.index(for: p) + 1
            ink.showPicker()
        }
    }
}
