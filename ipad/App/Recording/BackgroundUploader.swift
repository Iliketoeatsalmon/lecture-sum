import Foundation
import LectureSumKit
import UIKit

/// Background-URLSession uploader (survives app suspension). Shared because a background session identifier may only
/// have one live session per process. State (continuations, response bodies, temp slices, pin fingerprint) is guarded by `lock`.
final class URLSessionUploader: NSObject, BackgroundUploader, URLSessionDataDelegate, URLSessionTaskDelegate, @unchecked Sendable {
    static let shared = URLSessionUploader()

    private let lock = NSLock()
    private var transport: Transport?
    private let tokens = KeychainTokenStore()
    private var pinning = PinningDelegate(fp: "")
    private var failures: [String: Error] = [:]
    private var unreported: [String] = []
    private var _onCompleted: (@Sendable (String) -> Void)?
    private var bodies: [Int: Data] = [:]
    private var temps: [Int: URL] = [:]
    private var requested: [Int: Int] = [:]
    private var inFlight: Set<String> = []
    private var eventsDone: (() -> Void)?
    private var _session: URLSession?

    private var session: URLSession {
        lock.lock(); defer { lock.unlock() }
        if let s = _session { return s }
        let cfg = URLSessionConfiguration.background(withIdentifier: "\(Bundle.main.bundleIdentifier ?? "lecturesum").upload")
        cfg.isDiscretionary = false
        cfg.sessionSendsLaunchEvents = true
        let s = URLSession(configuration: cfg, delegate: self, delegateQueue: nil)
        _session = s
        return s
    }

    /// Touch the session (so a relaunch for background events reconnects to running tasks).
    func start() { _ = session; sweepStaleSlices() }

    private func sweepStaleSlices() {
        let fm = FileManager.default, dir = fm.temporaryDirectory
        let cutoff = Date().addingTimeInterval(-24 * 3600)
        for u in (try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: [.contentModificationDateKey])) ?? []
        where u.lastPathComponent.hasPrefix("slice-") {
            let m = (try? u.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate
            if let m, m < cutoff { try? fm.removeItem(at: u) }
        }
    }

    func attach(transport: Transport?, fp: String?) {
        lock.lock(); self.transport = transport; pinning = PinningDelegate(fp: fp ?? ""); lock.unlock()
        start()
    }

    /// Called on the main queue when a background upload task ends (success or not); replays completions that
    /// happened before the handler existed (app relaunched for background events).
    func setOnCompleted(_ h: (@Sendable (String) -> Void)?) {
        let replay: [String] = lock.withLock { _onCompleted = h; defer { unreported = [] }; return h == nil ? [] : unreported }
        if let h { for id in replay { DispatchQueue.main.async { h(id) } } }
    }

    func setEventsCompletion(_ h: @escaping () -> Void) { lock.lock(); eventsDone = h; lock.unlock(); start() }

    // MARK: BackgroundUploader

    /// Starts the background transfer and returns immediately by throwing `UploadError.inFlight`, so the push lane keeps
    /// moving (ink, other items). Completion calls `onCompleted(uploadId)`; a failed transfer's error is replayed once
    /// from the next `upload()` for the same id (a 409 offset mismatch is not recorded: the next pass re-reads the offset).
    func upload(file: URL, uploadId: String, offset: Int) async throws {
        if let e = lock.withLock({ failures.removeValue(forKey: uploadId) }) { throw e }
        let t = lock.withLock { transport }
        guard let t else { throw SyncError.noHost }
        guard let token = tokens.load() else { throw SyncError.unauthorized }
        let url = try await t.uploadURL(path: "/uploads/\(uploadId)?offset=\(offset)")
        // A task for this upload id may already be running (e.g. started before a relaunch): don't double-send.
        guard lock.withLock({ inFlight.insert(uploadId).inserted }) else { throw UploadError.inFlight }
        var started = false
        defer { if !started { lock.withLock { _ = inFlight.remove(uploadId) } } }
        if await session.allTasks.contains(where: { $0.taskDescription == uploadId && $0.state == .running }) {
            started = true   // keep the id in `inFlight` until that task completes
            throw UploadError.inFlight
        }
        var src = file, temp: URL?
        if offset > 0 {
            let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("slice-\(UUID().uuidString)")
            try ForegroundUploader.writeSlice(from: file, offset: offset, to: tmp)
            src = tmp; temp = tmp
        }
        var req = URLRequest(url: url)
        req.httpMethod = "PUT"
        req.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        let task = session.uploadTask(with: req, fromFile: src)
        task.taskDescription = uploadId
        lock.withLock {
            requested[task.taskIdentifier] = offset
            if let temp { temps[task.taskIdentifier] = temp }
        }
        started = true
        task.resume()
        throw UploadError.inFlight
    }

    // MARK: Delegate

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        lock.lock(); let p = pinning; lock.unlock()
        p.urlSession(session, didReceive: challenge, completionHandler: completionHandler)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        urlSession(session, didReceive: challenge, completionHandler: completionHandler)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        lock.lock(); bodies[dataTask.taskIdentifier, default: Data()].append(data); lock.unlock()
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        let id = task.taskIdentifier
        lock.lock()
        let body = bodies.removeValue(forKey: id) ?? Data()
        let uploadId = task.taskDescription
        if let d = uploadId { _ = inFlight.remove(d) }
        let temp = temps.removeValue(forKey: id), req = requested.removeValue(forKey: id) ?? 0, pinFailed = pinning.takePinFailure()
        lock.unlock()
        if let temp { try? FileManager.default.removeItem(at: temp) }
        guard let uploadId else { return }
        var failure: Error?
        if let error {
            if (error as? URLError)?.code != .cancelled { failure = pinFailed ? SyncError.fingerprintMismatch : error }
        } else {
            switch (task.response as? HTTPURLResponse)?.statusCode ?? 0 {
            case 200..<300: break
            case 409: _ = UploadError.conflict(body: body, requested: req)   // next pass re-reads the offset
            case 401: failure = SyncError.unauthorized
            case let st: failure = UploadError.http(st)
            }
        }
        let h: (@Sendable (String) -> Void)? = lock.withLock {
            if let failure { failures[uploadId] = failure }
            if _onCompleted == nil { unreported.append(uploadId) }
            return _onCompleted
        }
        if let h { DispatchQueue.main.async { h(uploadId) } }
    }

    func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        lock.lock(); let h = eventsDone; eventsDone = nil; lock.unlock()
        if let h { DispatchQueue.main.async { h() } }
    }
}

final class AppDelegate: NSObject, UIApplicationDelegate {
    func application(_ application: UIApplication, handleEventsForBackgroundURLSession identifier: String,
                     completionHandler: @escaping () -> Void) {
        nonisolated(unsafe) let h = completionHandler   // invoked once, on main, by urlSessionDidFinishEvents
        URLSessionUploader.shared.setEventsCompletion { h() }
    }
}
