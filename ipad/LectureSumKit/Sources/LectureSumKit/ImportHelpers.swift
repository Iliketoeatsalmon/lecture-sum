import Foundation

public enum ImportHelpers {
    /// True only for a copy the app itself owns: `<documents>/Inbox/…` or anything under `tmp`.
    /// Paths are standardized and symlink-resolved first, so `..` and symlink tricks (and files opened in place
    /// from iCloud/other providers that merely contain "/Inbox/") are never treated as ours.
    public static func isAppOwnedInboxCopy(url: URL, documents: URL, tmp: URL) -> Bool {
        let std = url.standardizedFileURL
        // Resolve symlinks via the parent so it works even if the file itself is already gone.
        let f = std.deletingLastPathComponent().resolvingSymlinksInPath().appendingPathComponent(std.lastPathComponent).path
        let inbox = documents.appendingPathComponent("Inbox", isDirectory: true).standardizedFileURL.resolvingSymlinksInPath().path + "/"
        let t = tmp.standardizedFileURL.resolvingSymlinksInPath().path + "/"
        return f.hasPrefix(inbox) || f.hasPrefix(t)
    }
}
