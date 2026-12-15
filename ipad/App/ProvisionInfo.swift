import Foundation

/// Reads the free-profile expiry from the app bundle's `embedded.mobileprovision` (a CMS-signed plist).
/// Absent in the simulator and App Store builds -> nil (UI hides the expiry).
enum ProvisionInfo {
    static func expirationDate(bundle: Bundle = .main) -> Date? {
        guard let url = bundle.url(forResource: "embedded", withExtension: "mobileprovision"),
              let data = try? Data(contentsOf: url) else { return nil }
        return expirationDate(fromProvision: data)
    }

    /// Finds the embedded `<?xml` ... `</plist>` byte range inside the CMS envelope and parses it.
    static func expirationDate(fromProvision data: Data) -> Date? {
        guard let start = data.range(of: Data("<?xml".utf8)),
              let end = data.range(of: Data("</plist>".utf8), in: start.lowerBound..<data.endIndex) else { return nil }
        let plist = data.subdata(in: start.lowerBound..<end.upperBound)
        guard let obj = try? PropertyListSerialization.propertyList(from: plist, format: nil) as? [String: Any] else { return nil }
        return obj["ExpirationDate"] as? Date
    }

    /// "เหลือ 3 วัน" / "เหลือ 5 ชม." / "หมดอายุแล้ว"
    static func remainingText(_ exp: Date, now: Date = Date()) -> String {
        let s = exp.timeIntervalSince(now)
        if s <= 0 { return "หมดอายุแล้ว" }
        if s < 86400 { return "เหลือ \(max(1, Int(s / 3600))) ชม." }
        return "เหลือ \(Int(s / 86400)) วัน"
    }
}
