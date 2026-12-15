import Foundation

public enum SyncError: Error, Equatable {
    case fingerprintMismatch, unauthorized, http(Int, String), noHost, badPayload
}

public struct PairingPayload: Codable, Sendable, Equatable {
    public let v: Int
    public let hosts: [String]
    public let port: Int
    public let fp: String
    public let code: String

    public init(v: Int, hosts: [String], port: Int, fp: String, code: String) {
        self.v = v; self.hosts = hosts; self.port = port; self.fp = fp; self.code = code
    }

    public static func parse(_ s: String) throws -> PairingPayload {
        guard let d = s.data(using: .utf8),
              let p = try? JSONDecoder().decode(PairingPayload.self, from: d),
              p.v == 1, !p.hosts.isEmpty, (1...65535).contains(p.port), !p.code.isEmpty,
              p.fp.count == 64, p.fp.utf8.allSatisfy({ ($0 >= 48 && $0 <= 57) || ($0 >= 97 && $0 <= 102) || ($0 >= 65 && $0 <= 70) })
        else { throw SyncError.badPayload }
        return PairingPayload(v: p.v, hosts: p.hosts, port: p.port, fp: p.fp.lowercased(), code: p.code)
    }
}

public struct Endpoint: Sendable, Codable, Equatable {
    public var hosts: [String]
    public var host: String?
    public var port: Int
    public var fp: String
    public init(hosts: [String], host: String? = nil, port: Int, fp: String) {
        self.hosts = hosts; self.host = host; self.port = port; self.fp = fp
    }
}

public struct Hello: Codable, Sendable {
    public let name: String
    public let version: String
    public let fp: String
    public let epoch: String
    public let server_time: String
}
