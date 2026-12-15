import PDFKit
import PencilKit
import UIKit

/// Gives PDFKit one transparent PKCanvasView per page.
/// Coordinate decision: PDFKit lays the overlay out at the page's bounds in page space (points, top-left origin,
/// rotation applied) and scales it together with the page, so the canvas bounds ARE page coordinates and a
/// drawing made at one zoom renders identically at another. Drawings are stored as-is (no extra normalising).
@MainActor
final class PageOverlayProvider: NSObject, @preconcurrency PDFPageOverlayViewProvider {
    unowned let ink: InkController
    init(ink: InkController) { self.ink = ink }

    func pdfView(_ view: PDFView, overlayViewFor page: PDFPage) -> UIView? {
        guard let doc = view.document else { return nil }
        return ink.makeCanvas(pageNumber: doc.index(for: page) + 1, size: PDFExporter.displaySize(page))
    }

    func pdfView(_ pdfView: PDFView, willDisplayOverlayView overlayView: UIView, for page: PDFPage) {
        guard let c = overlayView as? PKCanvasView, let doc = pdfView.document else { return }
        ink.willDisplay(c, pageNumber: doc.index(for: page) + 1)
    }

    func pdfView(_ pdfView: PDFView, willEndDisplayingOverlayView overlayView: UIView, for page: PDFPage) {
        guard let c = overlayView as? PKCanvasView, let doc = pdfView.document else { return }
        ink.didEndDisplaying(c, pageNumber: doc.index(for: page) + 1)
    }
}
