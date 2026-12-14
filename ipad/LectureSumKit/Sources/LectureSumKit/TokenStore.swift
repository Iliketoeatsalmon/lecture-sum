import Foundation
import Security

public protocol TokenStore: Sendable {
    func load() -> String?
    func save(_ token: String) throws
    func clear()
}

public final class MemoryTokenStore: TokenStore, @unchecked Sendable {
    private let lock = NSLock()
    private var token: String?
    public init() {}
    public func load() -> String? { lock.lock(); defer { lock.unlock() }; return token }
    public func save(_ token: String) throws { lock.lock(); self.token = token; lock.unlock() }
    public func clear() { lock.lock(); token = nil; lock.unlock() }
}

public final class KeychainTokenStore: TokenStore {
    private let service: String
    private let account = "token"
    public init(service: String = "lecturesum.sync") { self.service = service }

    private var base: [String: Any] {
        var q: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                kSecAttrService as String: service,
                                kSecAttrAccount as String: account]
        #if !os(macOS)
        q[kSecUseDataProtectionKeychain as String] = true  // macOS needs entitlements for this; unsigned test runs use the file keychain
        #endif
        return q
    }

    public func load() -> String? {
        var q = base
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
        return String(data: d, encoding: .utf8)
    }

    public func save(_ token: String) throws {
        let data = Data(token.utf8)
        var st = SecItemUpdate(base as CFDictionary, [kSecValueData as String: data] as CFDictionary)
        if st == errSecItemNotFound {
            var q = base
            q[kSecValueData as String] = data
            q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            st = SecItemAdd(q as CFDictionary, nil)
        }
        guard st == errSecSuccess else { throw NSError(domain: NSOSStatusErrorDomain, code: Int(st)) }
    }

    public func clear() { SecItemDelete(base as CFDictionary) }
}
