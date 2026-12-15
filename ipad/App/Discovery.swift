import Foundation
import Network

/// Looks for the paired Mac on the LAN via Bonjour. The TXT `fp` is only used to recognise
/// the same Mac; trust always comes from the pinned fingerprint in Transport.
@MainActor
final class Discovery {
    private var browser: NWBrowser?
    private var probes: [NWConnection] = []
    private var fp = ""
    private var onHost: (@MainActor (String) -> Void)?

    func start(fp: String, onHost: @escaping @MainActor (String) -> Void) {
        stop()
        self.fp = fp.lowercased(); self.onHost = onHost
        let b = NWBrowser(for: .bonjourWithTXTRecord(type: "_lecturesum._tcp", domain: nil), using: .tcp)
        b.browseResultsChangedHandler = { [weak self] results, _ in
            MainActor.assumeIsolated { self?.handle(Array(results)) }
        }
        b.start(queue: .main)
        browser = b
    }

    func stop() {
        browser?.cancel(); browser = nil
        probes.forEach { $0.cancel() }; probes = []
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
        let c = NWConnection(to: endpoint, using: .tcp)
        probes.append(c)
        c.stateUpdateHandler = { [weak self, weak c] state in
            MainActor.assumeIsolated {
                guard let self, let c else { return }
                switch state {
                case .ready:
                    if case let .hostPort(host, _)? = c.currentPath?.remoteEndpoint, let h = Self.hostString(host) {
                        self.onHost?(h)
                    }
                    c.cancel()
                case .failed, .cancelled:
                    self.probes.removeAll { $0 === c }
                default: break
                }
            }
        }
        c.start(queue: .main)
    }

    private static func hostString(_ h: NWEndpoint.Host) -> String? {
        switch h {
        case .ipv4(let a): return "\(a)"
        case .ipv6(let a): return "\(a)".split(separator: "%").first.map(String.init)
        case .name(let n, _): return n
        @unknown default: return nil
        }
    }
}
