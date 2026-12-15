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
    private var waiting: [Int: CheckedContinuation<Void, Error>] = [:]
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

    func setEventsCompletion(_ h: @escaping () -> Void) { lock.lock(); eventsDone = h; lock.unlock(); start() }

    // MARK: BackgroundUploader

    func upload(file: URL, uploadId: String, offset: Int) async throws {
        let t = lock.withLock { transport }
        guard let t else { throw SyncError.noHost }
        guard let token = tokens.load() else { throw SyncError.unauthorized }
        let url = try await t.uploadURL(path: "/uploads/\(uploadId)?offset=\(offset)")
        // A background task for this upload id may already be running (e.g. before a relaunch): don't double-send.
        guard lock.withLock({ inFlight.insert(uploadId).inserted }) else { throw UploadError.busy(offset) }
        var started = false
        defer { if !started { lock.withLock { _ = inFlight.remove(uploadId) } } }
        let running = await session.allTasks.contains { $0.taskDescription == uploadId && $0.state == .running }
        if running { throw UploadError.busy(offset) }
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
        let tid = task.taskIdentifier
        started = true
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { (c: CheckedContinuation<Void, Error>) in
                lock.withLock {
                    waiting[tid] = c
                    requested[tid] = offset
                    if let temp { temps[tid] = temp }
                }
                if Task.isCancelled {
                    if let temp { try? FileManager.default.removeItem(at: temp) }
                    lock.withLock { temps[tid] = nil; _ = inFlight.remove(uploadId) }
                    cancelWaiter(tid); return
                }   // the background task is never started
                task.resume()
            }
        } onCancel: { [self] in cancelWaiter(tid) }
    }

    /// Caller was cancelled: release the awaiting caller only. A started background task keeps running; the next
    /// push pass re-reads the server offset.
    private func cancelWaiter(_ tid: Int) {
        let c = lock.withLock { waiting.removeValue(forKey: tid) }
        c?.resume(throwing: CancellationError())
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
        let c = waiting.removeValue(forKey: id), body = bodies.removeValue(forKey: id) ?? Data()
        if let d = task.taskDescription { _ = inFlight.remove(d) }
        let temp = temps.removeValue(forKey: id), req = requested.removeValue(forKey: id) ?? 0, pinFailed = pinning.takePinFailure()
        lock.unlock()
        if let temp { try? FileManager.default.removeItem(at: temp) }
        // No continuation = app was relaunched; the next push pass re-checks the server offset.
        guard let c else { return }
        if let error {
            c.resume(throwing: pinFailed ? SyncError.fingerprintMismatch : error)
            return
        }
        let st = (task.response as? HTTPURLResponse)?.statusCode ?? 0
        switch st {
        case 200..<300: c.resume()
        case 409:
            c.resume(throwing: UploadError.conflict(body: body, requested: req))
        case 401: c.resume(throwing: SyncError.unauthorized)
        default: c.resume(throwing: UploadError.http(st))
        }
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
