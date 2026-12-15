import PDFKit
import PencilKit
import UIKit

enum PDFExporter {
    /// Size of a page as displayed (cropBox, width/height swapped for 90/270 rotation).
    static func displaySize(_ page: PDFPage) -> CGSize {
        let b = page.bounds(for: .cropBox)
        return page.rotation % 180 == 0 ? b.size : CGSize(width: b.height, height: b.width)
    }

    /// Safe file name: strips path/control characters.
    static func sanitize(_ title: String) -> String {
        let bad = CharacterSet(charactersIn: "/\\:*?\"<>|").union(.controlCharacters)
        let s = title.components(separatedBy: bad).joined(separator: "_").trimmingCharacters(in: .whitespacesAndNewlines)
        return s.isEmpty ? "สไลด์" : String(s.prefix(80))
    }

    /// Drawings are keyed by 1-based page and live in displayed-page coordinates (origin top-left, points).
    static func export(source: PDFDocument, drawings: [Int: PKDrawing], to url: URL) throws {
        guard source.pageCount > 0 else { throw CocoaError(.fileReadCorruptFile) }
        let first = displaySize(source.page(at: 0)!)
        let renderer = UIGraphicsPDFRenderer(bounds: CGRect(origin: .zero, size: first))
        try renderer.writePDF(to: url) { ctx in
            for i in 0..<source.pageCount {
                guard let page = source.page(at: i) else { continue }
                let size = displaySize(page)
                let rect = CGRect(origin: .zero, size: size)
                ctx.beginPage(withBounds: rect, pageInfo: [:])
                let cg = ctx.cgContext
                if let ref = page.pageRef {
                    cg.saveGState()
                    cg.translateBy(x: 0, y: size.height)
                    cg.scaleBy(x: 1, y: -1)
                    cg.concatenate(ref.getDrawingTransform(.cropBox, rect: rect, rotate: 0, preserveAspectRatio: true))
                    cg.drawPDFPage(ref)
                    cg.restoreGState()
                }
                if let d = drawings[i + 1], !d.strokes.isEmpty {
                    d.image(from: rect, scale: 2).draw(in: rect)
                }
            }
        }
    }
}
