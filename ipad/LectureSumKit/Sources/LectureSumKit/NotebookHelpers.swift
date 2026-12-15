import CoreGraphics
import Foundation

public enum NotebookHelpers {
    /// ISO 8601 with fractional seconds and the timezone offset (e.g. 2026-12-15T10:00:00.123+07:00).
    public static func isoNow(_ date: Date = Date(), tz: TimeZone = .current) -> String {
        let f = ISO8601DateFormatter()
        f.timeZone = tz
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f.string(from: date)
    }

    /// Safe file name: strips path/control characters; never empty.
    public static func sanitize(_ title: String) -> String {
        let bad = CharacterSet(charactersIn: "/\\:*?\"<>|").union(.controlCharacters)
        let s = title.components(separatedBy: bad).joined(separator: "_").trimmingCharacters(in: .whitespacesAndNewlines)
        return s.isEmpty ? "สไลด์" : String(s.prefix(80))
    }

    /// Displayed size of a page: width/height swapped for 90/270 rotation.
    public static func displaySize(width: CGFloat, height: CGFloat, rotation: Int) -> CGSize {
        ((rotation % 180) + 180) % 180 == 0 ? CGSize(width: width, height: height) : CGSize(width: height, height: width)
    }
}
