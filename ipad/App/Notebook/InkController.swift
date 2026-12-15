import LectureSumKit
import Observation
import PDFKit
import PencilKit
import UIKit

@MainActor @Observable
final class InkController: NSObject, PKCanvasViewDelegate {
    let docId: String
    private let store: LocalStore
    private let engine: SyncEngine
    var anyInput = false { didSet { applyPolicy() } }
    var currentPage = 1
    var pageCount = 0
    @ObservationIgnored weak var pdfView: PDFView?
    @ObservationIgnored private var canvases: [Int: PKCanvasView] = [:]
    @ObservationIgnored private var pending: [Int: Task<Void, Never>] = [:]
    @ObservationIgnored private var pendingId: [Int: UUID] = [:]
    @ObservationIgnored private var lastChange: [Int: Date] = [:]
    @ObservationIgnored private var isDrawing = Set<Int>()
    @ObservationIgnored private var loading = Set<Int>()
    @ObservationIgnored private let picker = PKToolPicker()
    @ObservationIgnored private var eventTask: Task<Void, Never>?

    init(docId: String, store: LocalStore, engine: SyncEngine) {
        self.docId = docId; self.store = store; self.engine = engine
        super.init()
        let stream = engine.changes()
        eventTask = Task { [weak self] in
            for await ev in stream {
                if case let .inkChanged(d, p) = ev { self?.reload(doc: d, page: p) }
            }
        }
    }
    deinit { eventTask?.cancel() }

    private var defaultPolicy: PKCanvasViewDrawingPolicy {
        #if targetEnvironment(simulator)
        return .anyInput
        #else
        return anyInput ? .anyInput : .pencilOnly
        #endif
    }
    private func applyPolicy() { for c in canvases.values { c.drawingPolicy = defaultPolicy } }

    // MARK: Canvas lifecycle

    func makeCanvas(pageNumber: Int, size: CGSize) -> PKCanvasView {
        let c = PKCanvasView(frame: CGRect(origin: .zero, size: size))
        c.backgroundColor = .clear
        c.isOpaque = false
        c.drawingPolicy = defaultPolicy
        c.delegate = self
        c.tag = pageNumber
        loading.insert(pageNumber)
        if let row = try? store.ink(docId: docId, page: pageNumber), let d = try? PKDrawing(data: row.data) { c.drawing = d }
        loading.remove(pageNumber)
        return c
    }

    func willDisplay(_ c: PKCanvasView, pageNumber: Int) {
        c.tag = pageNumber
        canvases[pageNumber] = c
        picker.addObserver(c)
        if canvases.count == 1 || !canvases.values.contains(where: { $0.isFirstResponder }) { activate(c) }
    }

    func didEndDisplaying(_ c: PKCanvasView, pageNumber: Int) {
        flush(page: pageNumber, canvas: c)
        isDrawing.remove(pageNumber)
        if canvases[pageNumber] === c { canvases[pageNumber] = nil }
        picker.removeObserver(c)
    }

    private func activate(_ c: PKCanvasView) {
        picker.setVisible(true, forFirstResponder: c)
        c.becomeFirstResponder()
    }

    func showPicker() {
        if let c = canvases[currentPage] ?? canvases.values.first { activate(c) }
    }

    var activeCanvas: PKCanvasView? { canvases[currentPage] ?? canvases.values.first(where: { $0.isFirstResponder }) }
    var undoManager: UndoManager? { activeCanvas?.undoManager }

    // MARK: Saving

    nonisolated func canvasViewDrawingDidChange(_ canvasView: PKCanvasView) {
        MainActor.assumeIsolated {
            let page = canvasView.tag
            guard !loading.contains(page) else { return }
            lastChange[page] = Date()
            schedule(page: page, canvas: canvasView)
        }
    }

    nonisolated func canvasViewDidBeginUsingTool(_ canvasView: PKCanvasView) {
        MainActor.assumeIsolated { _ = isDrawing.insert(canvasView.tag) }
    }

    nonisolated func canvasViewDidEndUsingTool(_ canvasView: PKCanvasView) {
        MainActor.assumeIsolated { _ = isDrawing.remove(canvasView.tag); lastChange[canvasView.tag] = Date() }
    }

    private func schedule(page: Int, canvas: PKCanvasView) {
        pending[page]?.cancel()
        let id = UUID()
        pendingId[page] = id
        pending[page] = Task { [weak self, weak canvas] in
            try? await Task.sleep(for: .seconds(1))
            guard !Task.isCancelled, let self, let canvas else { return }
            if self.pendingId[page] == id { self.pending[page] = nil; self.pendingId[page] = nil }
            await self.commit(page: page, canvas: canvas)
        }
    }

    /// Synchronous local write (never depends on the canvas still being tracked); only the enqueue is async.
    private func writeLocal(page: Int, canvas: PKCanvasView) -> Bool {
        let row = InkPage(docId: store.resolveDocument(docId), page: page, data: canvas.drawing.dataRepresentation(),
                          updatedAt: NotebookHelpers.isoNow(), dirty: true)
        do { try store.putInk(row); return true } catch {
            lastError = "บันทึกลายมือไม่สำเร็จ: \(error.localizedDescription)"; return false
        }
    }

    private func commit(page: Int, canvas: PKCanvasView) async {
        guard writeLocal(page: page, canvas: canvas) else { return }
        do { try await engine.enqueue(.putInk(docId: store.resolveDocument(docId), page: page)) } catch { lastError = "ส่งลายมือไม่สำเร็จ: \(error.localizedDescription)" }
    }

    /// Cancel the debounce and save now. Local write is synchronous; enqueue runs under a background task.
    private func flush(page: Int, canvas: PKCanvasView) {
        guard let t = pending[page] else { return }
        t.cancel(); pending[page] = nil; pendingId[page] = nil
        guard writeLocal(page: page, canvas: canvas) else { return }
        let app = UIApplication.shared
        let box = BGBox()
        box.id = app.beginBackgroundTask { app.endBackgroundTask(box.id) }
        let (docId, engine) = (store.resolveDocument(docId), engine)
        Task {
            do { try await engine.enqueue(.putInk(docId: docId, page: page)) }
            catch { lastError = "ส่งลายมือไม่สำเร็จ: \(error.localizedDescription)" }
            app.endBackgroundTask(box.id)
        }
    }

    func flushAll() {
        for p in Array(pending.keys) { if let c = canvases[p] { flush(page: p, canvas: c) } }
    }

    var lastError: String?

    func clearCurrentPage() {
        guard let c = activeCanvas else { return }
        let page = c.tag
        c.drawing = PKDrawing()   // saved as an empty drawing (never deleted)
        lastChange[page] = Date()
        pending[page]?.cancel()
        let id = UUID()
        pendingId[page] = id
        pending[page] = Task { [weak self] in
            await self?.commit(page: page, canvas: c)
            if let self, self.pendingId[page] == id { self.pending[page] = nil; self.pendingId[page] = nil }
        }
    }

    // MARK: Incoming

    private func reload(doc: String, page: Int) {
        guard doc == docId, let c = canvases[page] else { return }
        guard let row = try? store.ink(docId: docId, page: page), !row.dirty, pending[page] == nil else { return }
        if isDrawing.contains(page) { return }
        if let t = lastChange[page], Date().timeIntervalSince(t) < 2 { return }
        guard let d = try? PKDrawing(data: row.data), d.dataRepresentation() != c.drawing.dataRepresentation() else { return }
        loading.insert(page)
        c.drawing = d
        loading.remove(page)
    }

    // MARK: Export

    func allDrawings() -> [Int: PKDrawing] {
        var out: [Int: PKDrawing] = [:]
        for r in (try? store.inkPages(docId: docId)) ?? [] { if let d = try? PKDrawing(data: r.data) { out[r.page] = d } }
        for (p, c) in canvases { out[p] = c.drawing }
        return out
    }
}

final class BGBox: @unchecked Sendable { var id = UIBackgroundTaskIdentifier.invalid }
