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
    @ObservationIgnored private var lastChange: [Int: Date] = [:]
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

    static func isoNow(_ date: Date = Date(), tz: TimeZone = .current) -> String {
        let f = ISO8601DateFormatter()
        f.timeZone = tz
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f.string(from: date)
    }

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
        flush(page: pageNumber)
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
            schedule(page: page)
        }
    }

    private func schedule(page: Int) {
        pending[page]?.cancel()
        pending[page] = Task { [weak self] in
            try? await Task.sleep(for: .seconds(1))
            guard !Task.isCancelled else { return }
            await self?.save(page: page)
        }
    }

    func flushAll() { for p in Array(pending.keys) { flush(page: p) } }

    private func flush(page: Int) {
        guard let t = pending[page] else { return }
        t.cancel()
        Task { await save(page: page) }
    }

    private func save(page: Int) async {
        pending[page] = nil
        guard let c = canvases[page] else { return }
        let row = InkPage(docId: docId, page: page, data: c.drawing.dataRepresentation(), updatedAt: Self.isoNow(), dirty: true)
        do {
            try store.putInk(row)
            try await engine.enqueue(.putInk(docId: docId, page: page))
        } catch { lastError = "บันทึกลายมือไม่สำเร็จ: \(error.localizedDescription)" }
    }

    var lastError: String?

    func clearCurrentPage() {
        guard let c = activeCanvas else { return }
        c.drawing = PKDrawing()   // fires delegate -> saved as empty drawing (never deleted)
    }

    // MARK: Incoming

    private func reload(doc: String, page: Int) {
        guard doc == docId, let c = canvases[page] else { return }
        guard let row = try? store.ink(docId: docId, page: page), !row.dirty, pending[page] == nil else { return }
        if c.isFirstResponder, let t = lastChange[page], Date().timeIntervalSince(t) < 2 { return }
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
