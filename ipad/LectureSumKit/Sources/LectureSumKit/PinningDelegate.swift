import CryptoKit
import Foundation
import Security

public func fingerprintHex(_ der: Data) -> String {
    SHA256.hash(data: der).map { String(format: "%02x", $0) }.joined()
}

public func fingerprintsMatch(_ a: String, _ b: String) -> Bool { a.lowercased() == b.lowercased() }

public final class PinningDelegate: NSObject, URLSessionDelegate, URLSessionTaskDelegate, @unchecked Sendable {
    private let fp: String
    private let lock = NSLock()
    private var failed = false

    public init(fp: String) { self.fp = fp.lowercased() }

    /// True if a pin check failed since the last `takePinFailure()`.
    public func takePinFailure() -> Bool {
        lock.lock(); defer { lock.unlock() }
        let f = failed; failed = false; return f
    }

    public func urlSession(_ session: URLSession, task: URLSessionTask, didReceive challenge: URLAuthenticationChallenge,
                           completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        urlSession(session, didReceive: challenge, completionHandler: completionHandler)
    }

    public func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                           completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        guard challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust else {
            completionHandler(.cancelAuthenticationChallenge, nil)
            return
        }
        guard let trust = challenge.protectionSpace.serverTrust,
              let leaf = (SecTrustCopyCertificateChain(trust) as? [SecCertificate])?.first,
              fingerprintsMatch(fingerprintHex(SecCertificateCopyData(leaf) as Data), fp)
        else {
            lock.lock(); failed = true; lock.unlock()
            completionHandler(.cancelAuthenticationChallenge, nil)
            return
        }
        completionHandler(.useCredential, URLCredential(trust: trust))
    }
}
