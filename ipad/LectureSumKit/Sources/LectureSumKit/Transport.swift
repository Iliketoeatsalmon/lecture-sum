import Foundation

public actor Transport {
    private var endpoint: Endpoint
    private let tokens: TokenStore
    private let session: URLSession
    private let ownsSession: Bool
    private var preferred: String?
    private var verified = false

    public init(endpoint: Endpoint, tokens: TokenStore, session: URLSession? = nil) {
        self.endpoint = endpoint
        self.tokens = tokens
        if let session {
            self.session = session; self.ownsSession = false
        } else {
            let cfg = URLSessionConfiguration.ephemeral
            cfg.waitsForConnectivity = false
            cfg.timeoutIntervalForRequest = 60
            let d = PinningDelegate(fp: endpoint.fp)
            self.ownsSession = true
            self.session = URLSession(configuration: cfg, delegate: d, delegateQueue: nil)
        }
        self.preferred = endpoint.host
    }

    deinit { if ownsSession { session.finishTasksAndInvalidate() } }

    /// Release the URLSession (and its delegate). Call when a Transport is no longer needed.
    public func close() { if ownsSession { session.finishTasksAndInvalidate() } }

    func hostsInOrder() -> [String] { orderedHosts() }

    func sendFile(host: String, path: String, file: URL, headers: [String: String]) async throws -> (Int, Data, [String: String]) {
        var req = URLRequest(url: try url(host, path), timeoutInterval: 300)
        req.httpMethod = "PUT"
        for (k, v) in headers { req.setValue(v, forHTTPHeaderField: k) }
        if let t = tokens.load() { req.setValue("Bearer \(t)", forHTTPHeaderField: "Authorization") }
        let pin = PinningDelegate(fp: endpoint.fp)
        do {
            let (data, resp) = try await session.upload(for: req, fromFile: file, delegate: pin)
            guard let http = resp as? HTTPURLResponse else { throw SyncError.noHost }
            var h: [String: String] = [:]
            for (k, v) in http.allHeaderFields { h["\(k)"] = "\(v)" }
            preferred = host; endpoint.host = host
            return (http.statusCode, data, h)
        } catch let e as URLError {
            if pin.takePinFailure() { throw SyncError.fingerprintMismatch }
            throw e
        }
    }

    public func setPreferredHost(_ h: String?) { preferred = h; verified = false }
    public func currentEndpoint() -> Endpoint { endpoint }

    /// Full URL under `/sync/v1` on the verified host (probes via `selectHost()` when none is known healthy).
    public func uploadURL(path: String) async throws -> URL {
        if verified, let h = preferred { return try url(h, path) }
        return try url(try await selectHost(), path)
    }

    private func url(_ host: String, _ path: String) throws -> URL {
        var h = host
        // A zone id is only meaningful on IPv6 link-local; strip it from IPv4 literals / names.
        if !h.contains(":"), let r = h.range(of: "%") { h = String(h[..<r.lowerBound]) }
        if h.contains(":") && !h.hasPrefix("[") {
            // IPv6 literal: a zone id (fe80::1%en0) must be percent-encoded as %25 inside a URL.
            if let r = h.range(of: "%"), !h.hasSuffix("%25"), !h[r.lowerBound...].hasPrefix("%25") { h.replaceSubrange(r, with: "%25") }
            h = "[\(h)]"
        }
        guard let u = URL(string: "https://\(h):\(endpoint.port)/sync/v1\(path)") else { throw SyncError.badPayload }
        return u
    }

    private func orderedHosts() -> [String] {
        var hs = endpoint.hosts
        if let p = preferred {
            hs.removeAll { $0 == p }
            hs.insert(p, at: 0)
        }
        return hs
    }

    private func send(host: String, method: String, path: String, body: Data?, headers: [String: String],
                      timeout: TimeInterval, auth: Bool) async throws -> (Int, Data, [String: String]) {
        var req = URLRequest(url: try url(host, path), timeoutInterval: timeout)
        req.httpMethod = method
        req.httpBody = body ?? (method == "POST" || method == "PUT" ? Data() : nil)
        for (k, v) in headers { req.setValue(v, forHTTPHeaderField: k) }
        if auth, let t = tokens.load() { req.setValue("Bearer \(t)", forHTTPHeaderField: "Authorization") }
        let pin = PinningDelegate(fp: endpoint.fp)
        do {
            let (data, resp) = try await session.data(for: req, delegate: pin)
            guard let http = resp as? HTTPURLResponse else { throw SyncError.noHost }
            var h: [String: String] = [:]
            for (k, v) in http.allHeaderFields { h["\(k)"] = "\(v)" }
            return (http.statusCode, data, h)
        } catch let e as URLError {
            if pin.takePinFailure() { throw SyncError.fingerprintMismatch }
            throw e
        }
    }

    public func hello(host: String, timeout: TimeInterval = 3) async throws -> Hello {
        let (st, data, _) = try await send(host: host, method: "GET", path: "/hello", body: nil, headers: [:], timeout: timeout, auth: false)
        guard st == 200 else { throw SyncError.http(st, String(decoding: data.prefix(200), as: UTF8.self)) }
        let h = try JSONDecoder().decode(Hello.self, from: data)
        guard fingerprintsMatch(h.fp, endpoint.fp) else { throw SyncError.fingerprintMismatch }
        return h
    }

    /// Short hello probe: true when the host answers with a matching fingerprint; fingerprint mismatch propagates.
    private func probe(_ h: String) async throws -> Bool {
        do { _ = try await hello(host: h); return true }
        catch SyncError.fingerprintMismatch { throw SyncError.fingerprintMismatch }
        catch let e as URLError where e.code == .cancelled { throw e }
        catch is CancellationError { throw CancellationError() }
        catch { return false }
    }

    /// First host answering /hello with the pinned fingerprint. A host with a different fingerprint is skipped
    /// (nothing is sent to it); `fingerprintMismatch` is thrown only if no host succeeds. Round 2 retries with a longer
    /// timeout (Tailscale DERP first connect can take several seconds).
    public func selectHost() async throws -> String {
        var mismatch = false
        for timeout in [3.0, 8.0] {
            for h in orderedHosts() {
                do {
                    _ = try await hello(host: h, timeout: timeout)
                    preferred = h
                    endpoint.host = h
                    return h
                } catch SyncError.fingerprintMismatch { mismatch = true
                } catch let e as URLError { if e.code == .cancelled { throw e }
                } catch is DecodingError { continue
                } catch SyncError.http { continue }
            }
        }
        throw mismatch ? SyncError.fingerprintMismatch : SyncError.noHost
    }

    public func request(_ method: String, _ path: String, body: Data? = nil, headers: [String: String] = [:],
                        timeout: TimeInterval = 60) async throws -> (Int, Data, [String: String]) {
        var last: Error = SyncError.noHost
        var mismatch = false
        for h in orderedHosts() {
            // Probing (short hello) is separate from the real request, which keeps its own full timeout
            // (long-polls legitimately take wait+15 s). Only a host not yet known healthy gets probed first.
            do { if !(verified && h == preferred), try await !probe(h) { continue } }
            catch SyncError.fingerprintMismatch { mismatch = true; continue }   // not our Mac: token never sent
            do {
                let r = try await send(host: h, method: method, path: path, body: body, headers: headers, timeout: timeout, auth: true)
                preferred = h; endpoint.host = h; verified = true
                return r
            } catch let e as URLError {
                if e.code == .cancelled { throw e }
                verified = false
                // A timeout only kills the host if a fresh hello also fails (long-poll timeouts are not failures).
                if e.code == .timedOut, try await probe(h) { verified = true; throw e }
                last = e
            } catch SyncError.badPayload {
                last = SyncError.badPayload
            } catch SyncError.fingerprintMismatch {
                mismatch = true
            }
        }
        if mismatch { throw SyncError.fingerprintMismatch }
        if last is URLError { throw SyncError.noHost }
        throw last
    }

    /// Streams a GET to a temp file and atomically moves it to `dest` (pinned, host failover).
    public func download(path: String, to dest: URL) async throws {
        var last: Error = SyncError.noHost
        var mismatch = false
        for h in orderedHosts() {
            var req = URLRequest(url: try url(h, path), timeoutInterval: 60)
            if let t = tokens.load() { req.setValue("Bearer \(t)", forHTTPHeaderField: "Authorization") }
            let pin = PinningDelegate(fp: endpoint.fp)
            do {
                let (tmp, resp) = try await session.download(for: req, delegate: pin)
                defer { try? FileManager.default.removeItem(at: tmp) }
                guard let http = resp as? HTTPURLResponse else { throw SyncError.noHost }
                if http.statusCode == 401 { throw SyncError.unauthorized }
                guard http.statusCode == 200 else { throw SyncError.http(http.statusCode, "") }
                try FileManager.default.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
                if FileManager.default.fileExists(atPath: dest.path) {
                    _ = try FileManager.default.replaceItemAt(dest, withItemAt: tmp)
                } else {
                    try FileManager.default.moveItem(at: tmp, to: dest)
                }
                preferred = h; endpoint.host = h
                return
            } catch let e as URLError {
                if pin.takePinFailure() { mismatch = true; continue }
                if e.code == .cancelled { throw e }
                last = e
            }
        }
        if mismatch { throw SyncError.fingerprintMismatch }
        if last is URLError { throw SyncError.noHost }
        throw last
    }

    public func json(_ method: String, _ path: String, _ obj: sending Any? = nil) async throws -> sending Any {
        var body: Data?
        var headers: [String: String] = [:]
        if let obj { body = try JSONSerialization.data(withJSONObject: obj); headers["Content-Type"] = "application/json" }
        let (st, data, _) = try await request(method, path, body: body, headers: headers)
        if st == 401 { throw SyncError.unauthorized }
        guard (200..<300).contains(st) else { throw SyncError.http(st, String(decoding: data.prefix(200), as: UTF8.self)) }
        return data.isEmpty ? NSNull() : try JSONSerialization.jsonObject(with: data)
    }

    public static func pair(payload: PairingPayload, deviceName: String, deviceId: String,
                            tokens: TokenStore) async throws -> Endpoint {
        for host in payload.hosts {
            let ep = Endpoint(hosts: payload.hosts, host: host, port: payload.port, fp: payload.fp)
            let t = Transport(endpoint: ep, tokens: tokens)
            defer { Task { await t.close() } }
            do {
                _ = try await t.hello(host: host)
                let body = try JSONSerialization.data(withJSONObject: ["code": payload.code, "device_name": deviceName, "device_id": deviceId])
                let (st, data, _) = try await t.send(host: host, method: "POST", path: "/pair", body: body,
                                                     headers: ["Content-Type": "application/json"], timeout: 10, auth: false)
                guard st == 200 else {
                    if st == 401 { throw SyncError.unauthorized }
                    throw SyncError.http(st, String(decoding: data.prefix(200), as: UTF8.self))
                }
                guard let o = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                      let tok = o["token"] as? String else { throw SyncError.badPayload }
                try tokens.save(tok)
                return ep
            } catch let e as URLError where e.code != .cancelled { continue }
        }
        throw SyncError.noHost
    }
}
