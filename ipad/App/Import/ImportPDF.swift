import Foundation
import LectureSumKit
import PDFKit

enum ImportError: LocalizedError {
    case tooLarge, unreadable, locked, noStore
    var errorDescription: String? {
        switch self {
        case .tooLarge: "ไฟล์ใหญ่เกิน 200 MB"
        case .unreadable: "เปิดไฟล์ PDF ไม่ได้"
        case .locked: "PDF ถูกล็อกรหัสผ่าน"
        case .noStore: "ฐานข้อมูลในเครื่องยังไม่พร้อม"
        }
    }
}

extension AppModel {
    static let maxPDFBytes = 200 * 1024 * 1024

    /// Copies a PDF into `PDF/<newId>.pdf`, creates a pending local Document and queues its upload.
    @discardableResult
    func importPDF(from url: URL, courseId: String, title: String?) async throws -> Document {
        guard let store else { throw ImportError.noStore }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }

        if let n = try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize, n > Self.maxPDFBytes { throw ImportError.tooLarge }
        let id = IDs.new()
        let rel = "PDF/\(id).pdf"
        let dest = paths.pdf.appendingPathComponent("\(id).pdf")
        try await Self.coordinatedCopy(from: url, to: dest)
        do {
            let size = (try? dest.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
            if size > Self.maxPDFBytes { throw ImportError.tooLarge }
            guard let pdf = PDFDocument(url: dest) else { throw ImportError.unreadable }
            if pdf.isLocked { throw ImportError.locked }
            let base = url.deletingPathExtension().lastPathComponent
            let raw = (title ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let name = String(Self.oneLine(raw.isEmpty ? base : raw).prefix(120))
            let doc = Document(id: id, courseId: courseId, title: name, filename: url.lastPathComponent,
                               pages: pdf.pageCount, size: size, packStatus: "none", pending: true)
            try store.upsert(doc)
            do { try await enqueueItem(.uploadDocument(id: id, courseId: courseId, title: name, file: rel)) }
            catch { try? store.deleteDocument(id: id); throw error }
            await refresh()
            return doc
        } catch {
            try? FileManager.default.removeItem(at: dest)
            throw error
        }
    }

    static func oneLine(_ s: String) -> String {
        s.components(separatedBy: .newlines).joined(separator: " ").trimmingCharacters(in: .whitespaces)
    }

    private static func coordinatedCopy(from src: URL, to dest: URL) async throws {
        try await Task.detached {
            var coordErr: NSError?
            var inner: Error?
            NSFileCoordinator().coordinate(readingItemAt: src, options: [], error: &coordErr) { readURL in
                do {
                    try? FileManager.default.removeItem(at: dest)
                    try FileManager.default.copyItem(at: readURL, to: dest)
                } catch { inner = error }
            }
            if let e = coordErr ?? inner { throw e }
        }.value
    }

    /// Imports several files; returns Thai failure messages.
    func importPDFs(_ urls: [URL], courseId: String, title: String? = nil) async -> [String] {
        var errs: [String] = []
        for u in urls {
            do { try await importPDF(from: u, courseId: courseId, title: urls.count == 1 ? title : nil) }
            catch { errs.append("\(u.lastPathComponent): \(error.localizedDescription)") }
        }
        if !errs.isEmpty { actionError = errs.joined(separator: "\n") }
        return errs
    }
}
