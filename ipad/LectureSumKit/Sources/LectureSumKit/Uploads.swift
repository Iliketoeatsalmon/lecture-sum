import Foundation

/// Transport surface the push code needs; `Transport` conforms, tests fake it.
protocol PushAPI: Sendable {
    func request(_ method: String, _ path: String, body: Data?, headers: [String: String],
                 timeout: TimeInterval) async throws -> (Int, Data, [String: String])
}

extension Transport: PushAPI {}

public enum UploadError: Error, Equatable {
    case offsetMismatch(Int)   // server reports a different offset
    case busy(Int)             // another PUT/finish is running for this upload
    case http(Int)
    /// A background transfer for this upload was started (or is still running); the push lane moves on and the
    /// uploader reports completion through `SyncEngine.uploadCompleted(uploadId:)`.
    case inFlight

    /// Maps a 409 body to an error; a missing "offset" defaults to the requested one.
    public static func conflict(body: Data, requested: Int) -> UploadError {
        let o = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
        let off = o?["offset"] as? Int ?? requested
        return o?["detail"] as? String == "busy" ? .busy(off) : .offsetMismatch(off)
    }
}

/// Sends bytes [offset...] of `file` to `/uploads/{uploadId}?offset=`. The app may supply a background-URLSession
/// implementation; the Kit default is `ForegroundUploader`.
public protocol BackgroundUploader: Sendable {
    func upload(file: URL, uploadId: String, offset: Int) async throws
}

extension Transport {
    /// Pinned PUT streaming `file` from disk (host failover like `request`).
    func put(path: String, file: URL, headers: [String: String]) async throws -> (Int, Data, [String: String]) {
        var last: Error = SyncError.noHost
        var mismatch = false
        for h in hostsInOrder() {
            do {
                return try await sendFile(host: h, path: path, file: file, headers: headers)
            } catch SyncError.fingerprintMismatch {
                mismatch = true   // another device on this address: skip it, token never sent
            } catch let e as URLError {
                if e.code == .cancelled { throw e }
                last = e
            }
        }
        if mismatch { throw SyncError.fingerprintMismatch }
        if last is URLError { throw SyncError.noHost }
        throw last
    }
}

public struct ForegroundUploader: BackgroundUploader {
    let transport: Transport
    public init(transport: Transport) { self.transport = transport }

    public func upload(file: URL, uploadId: String, offset: Int) async throws {
        var src = file
        var temp: URL?
        defer { if let temp { try? FileManager.default.removeItem(at: temp) } }
        if offset > 0 {
            let t = FileManager.default.temporaryDirectory.appendingPathComponent("slice-\(UUID().uuidString)")
            try Self.writeSlice(from: file, offset: offset, to: t)
            src = t; temp = t
        }
        let (st, data, _) = try await transport.put(path: "/uploads/\(uploadId)?offset=\(offset)", file: src,
                                                    headers: ["Content-Type": "application/octet-stream"])
        switch st {
        case 200..<300: return
        case 409:
            throw UploadError.conflict(body: data, requested: offset)
        case 401: throw SyncError.unauthorized
        default: throw UploadError.http(st)
        }
    }

    public static func writeSlice(from file: URL, offset: Int, to dest: URL) throws {
        let inp = try FileHandle(forReadingFrom: file)
        defer { try? inp.close() }
        FileManager.default.createFile(atPath: dest.path, contents: nil)
        let out = try FileHandle(forWritingTo: dest)
        defer { try? out.close() }
        try inp.seek(toOffset: UInt64(offset))
        while let chunk = try inp.read(upToCount: 1 << 20), !chunk.isEmpty { try out.write(contentsOf: chunk) }
    }
}
