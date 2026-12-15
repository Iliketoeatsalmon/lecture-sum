import Foundation

/// One-time (idempotent) move of user-visible files from Application Support into Documents/Exports, which is
/// visible in the Files app (UIFileSharingEnabled). Names that already exist at the destination are suffixed.
enum ExportsMigration {
    static func run(oldRoot: URL, exports: URL) {
        let fm = FileManager.default
        try? fm.createDirectory(at: exports, withIntermediateDirectories: true)
        let moves: [(URL, URL)] = [
            (oldRoot.appendingPathComponent("conflicts"), exports.appendingPathComponent("conflicts")),
            (oldRoot.appendingPathComponent("orphan-ink"), exports.appendingPathComponent("orphan-ink")),
        ]
        merge(oldRoot.appendingPathComponent("Exports"), into: exports)
        for (src, dst) in moves { merge(src, into: dst) }
    }

    /// Moves every entry of `src` into `dst` (creating it), then removes `src` if it ended up empty.
    private static func merge(_ src: URL, into dst: URL) {
        let fm = FileManager.default
        guard let items = try? fm.contentsOfDirectory(at: src, includingPropertiesForKeys: nil) else { return }
        try? fm.createDirectory(at: dst, withIntermediateDirectories: true)
        for u in items {
            var target = dst.appendingPathComponent(u.lastPathComponent)
            if fm.fileExists(atPath: target.path) {
                var isDir: ObjCBool = false
                if fm.fileExists(atPath: u.path, isDirectory: &isDir), isDir.boolValue { merge(u, into: target); continue }
                let base = target.deletingPathExtension().lastPathComponent, ext = target.pathExtension
                target = dst.appendingPathComponent("\(base)-migrated-\(Int(Date().timeIntervalSince1970))" + (ext.isEmpty ? "" : ".\(ext)"))
            }
            try? fm.moveItem(at: u, to: target)
        }
        if (try? fm.contentsOfDirectory(atPath: src.path))?.isEmpty == true { try? fm.removeItem(at: src) }
    }

    /// Recordings/PDF are re-creatable from the Mac or already copied there: keep them out of iCloud/iTunes backups.
    static func excludeFromBackup(_ dirs: [URL]) {
        for var d in dirs {
            var v = URLResourceValues(); v.isExcludedFromBackup = true
            try? d.setResourceValues(v)
        }
    }
}
