import Foundation
import Network

/// Looks for the paired Mac on the LAN via Bonjour. The TXT `fp` is only used to recognise
/// the same Mac; trust always comes from the pinned fingerprint in Transport.
@MainActor
final class Discovery {
    private var browser: NWBrowser?
    private var probes: [String: NWConnection] = [:]
    private var gotV4: Set<String> = []
    private var fp = ""
    private var onHost: (@MainActor (String) -> Void)?
    private var verify: (@MainActor (String) async -> Bool)?

    /// `verify` must confirm hello + fingerprint on the candidate; hosts that fail are never reported.
    func start(fp: String, verify: @escaping @MainActor (String) async -> Bool,
               onHost: @escaping @MainActor (String) -> Void) {
        stop()
        self.fp = fp.lowercased(); self.onHost = onHost; self.verify = verify
        let b = NWBrowser(for: .bonjourWithTXTRecord(type: "_lecturesum._tcp", domain: nil), using: .tcp)
        b.browseResultsChangedHandler = { [weak self] results, _ in
            MainActor.assumeIsolated { self?.handle(Array(results)) }
        }
        b.start(queue: .main)
        browser = b
    }

    func stop() {
        browser?.cancel(); browser = nil
        probes.values.forEach { $0.cancel() }; probes = [:]; gotV4 = []
    }

    private func handle(_ results: [NWBrowser.Result]) {
        for r in results {
            guard case let .bonjour(txt) = r.metadata, let seen = txt["fp"]?.lowercased(), matches(seen) else { continue }
            resolve(r.endpoint)
        }
    }

    private func matches(_ seen: String) -> Bool {
        seen.count >= 8 && (fp == seen || fp.hasPrefix(seen) || seen.hasPrefix(fp))
    }

    private func resolve(_ endpoint: NWEndpoint) {
        let key = "\(endpoint)"
        guard probes[key] == nil else { return }  // probe already in flight
        let c = NWConnection(to: endpoint, using: .tcp)
        probes[key] = c
        c.stateUpdateHandler = { [weak self, weak c] state in
            MainActor.assumeIsolated {
                guard let self, let c else { return }
                switch state {
                case .ready:
                    if case let .hostPort(host, _)? = c.currentPath?.remoteEndpoint, let h = Self.hostString(host) {
                        if case .ipv4 = host { self.gotV4.insert(key); self.report(h) }
                        else if !self.gotV4.contains(key) { self.report(h) }  // IPv6 only when no IPv4 seen
                    }
                    c.cancel()
                case .failed, .cancelled:
                    self.probes[key] = nil
                default: break
                }
            }
        }
        c.start(queue: .main)
    }

    private func report(_ h: String) {
        Task { [weak self] in
            guard let self, let verify = self.verify else { return }
            if await verify(h) { self.onHost?(h) }
        }
    }

    private static func hostString(_ h: NWEndpoint.Host) -> String? {
        switch h {
        case .ipv4(let a): return stripScope("\(a)")  // IPv4 never carries a zone
        case .ipv6(let a):
            let t = "\(a)"
            // keep %scope only for link-local fe80::/10
            return t.lowercased().hasPrefix("fe8") || t.lowercased().hasPrefix("fe9") || t.lowercased().hasPrefix("fea") || t.lowercased().hasPrefix("feb") ? t : stripScope(t)
        case .name(let n, _): return n
        @unknown default: return nil
        }
    }

    private static func stripScope(_ s: String) -> String { s.split(separator: "%", maxSplits: 1).first.map(String.init) ?? s }
}
