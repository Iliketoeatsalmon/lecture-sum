import Foundation

enum PushFail: Error { case retry(String), fail(String), stop(String), inFlight }

extension SyncEngine {
    // MARK: Public outbox API
    public func enqueue(_ item: OutboxItem) async throws {
        try store.enqueueOutbox(item)
        hub.emit([.outboxChanged])
        if wakeOnEnqueue { Task { await self.pushPending() } }
    }

    public func pendingCount() async -> Int { (try? store.outboxQueuedCount()) ?? 0 }
    public func failedItems() async -> [OutboxRow] { (try? store.outboxRows(state: "failed")) ?? [] }
    public func retry(seq: Int) async { try? store.outboxRetry(seq: seq); hub.emit([.outboxChanged]) }
    public func discard(seq: Int) async { try? store.outboxDiscard(seq: seq); hub.emit([.outboxChanged]) }

    public func uploadOffset(uploadId: String) async throws -> Int {
        let (st, data, _) = try await call("GET", "/uploads/\(uploadId)")
        guard st == 200, let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let off = o["offset"] as? Int else { throw SyncError.http(st, String(decoding: data.prefix(200), as: UTF8.self)) }
        return off
    }

    // MARK: Push
    /// Processes queued items in seq order. Items whose prerequisite (course create / document upload) is still
    /// outstanding wait; transient failures back off per item; permanent ones become `failed`.
    public func pushPending() async {
        guard api != nil else { return }
        if pushing { rerun = true; return }   // something changed mid-pass: go around once more
        // A snapshot reconcile is rewriting local state; pushing now could race it.
        if (try? store.kv(FeedApply.snapKey)) == "1" { return }
        pushing = true
        defer { pushing = false }
        try? store.outboxPrune()
        repeat {
            rerun = false
            await pushPass()
        } while rerun && !Task.isCancelled
    }

    /// A background upload for `uploadId` finished: make its row eligible now and run a push pass (the caller keeps
    /// the app alive with a background task while this runs).
    public func uploadCompleted(uploadId: String) async {
        try? store.outboxWake(uploadId: uploadId)
        await pushPending()
    }

    /// Queued rows waiting on a permanently failed prerequisite (shown as "รอวิชา (ส่งไม่สำเร็จ)").
    public func blockedItems() async -> [OutboxRow] { (try? store.outboxBlockedByFailed()) ?? [] }

    private func pushPass() async {
        guard let seqs = try? store.outboxRows(state: "queued").map(\.seq) else { return }
        var events: [SyncEvent] = []
        for seq in seqs {
            guard !Task.isCancelled,
                  let row = try? store.outboxRows(state: "queued").first(where: { $0.seq == seq }),
                  row.nextAt <= Date().timeIntervalSince1970, !isBlocked(row.item.resolved(by: store)) else { continue }
            do {
                events += try await process(row.item)
                try? store.outboxMarkDone(seq: seq)
                // Ink edited while the PUT was in flight coalesced into this (now done) row: queue it again.
                if case let .putInk(d, p) = row.item, (try? store.ink(docId: d, page: p))?.dirty == true {
                    _ = try? store.enqueueOutbox(row.item)
                }
            } catch PushFail.retry(let m) {
                try? store.outboxFailed(seq: seq, error: m, permanent: false)
            } catch PushFail.fail(let m) {
                try? store.outboxFailed(seq: seq, error: m, permanent: true)
            } catch PushFail.inFlight {
                // Background transfer running: park the row (no failure penalty) so other items keep flowing.
                try? store.outboxDefer(seq: seq, seconds: 30, expectedNextAt: row.nextAt)
                continue
            } catch PushFail.stop(let m) {
                if m == "unauthorized" { setState(.unpaired) }
                break   // offline / unauthorized: leave everything queued, no penalty
            } catch {
                // Cancellation (app going to background, task torn down) is not a failure.
                if error is CancellationError || (error as? URLError)?.code == .cancelled { break }
                if error as? SyncError == .unauthorized { setState(.unpaired); break }
                if error is URLError || error as? SyncError == .noHost { break }
                try? store.outboxFailed(seq: seq, error: String(describing: error), permanent: false)
            }
            events.append(.outboxChanged)
        }
        if !events.isEmpty { hub.emit(events) }
    }

    private func isBlocked(_ item: OutboxItem) -> Bool {
        guard let rows = try? store.outboxRows() else { return true }
        func pending(_ f: (OutboxItem) -> Bool) -> Bool { rows.contains { f($0.item) } }
        switch item {
        case let .uploadDocument(_, c, _, _), let .uploadRecording(_, c, _, _, _, _, _, _):
            return pending { if case .createCourse(c, _, _) = $0 { true } else { false } }
        case let .putInk(d, _), let .requestPack(d):
            return pending { if case .uploadDocument(d, _, _, _) = $0 { true } else { false } }
        case .createCourse: return false
        }
    }

    // MARK: Helpers
    func call(_ method: String, _ path: String, body: Data? = nil, headers: [String: String] = [:]) async throws -> (Int, Data, [String: String]) {
        guard let api else { throw SyncError.noHost }
        return try await api.request(method, path, body: body, headers: headers, timeout: 60)
    }

    private func json(_ d: Data) -> [String: Any]? { (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] }

    /// Maps a non-success status to a PushFail.
    private func failure(_ st: Int, _ data: Data) -> PushFail {
        let msg = "HTTP \(st): " + String(decoding: data.prefix(200), as: UTF8.self)
        if st == 401 { return .stop("unauthorized") }
        if st == 408 || st == 409 || st == 429 || st >= 500 { return .retry(msg) }
        return .fail(msg)
    }

    private func jsonCall(_ method: String, _ path: String, _ obj: [String: Any]) async throws -> (Int, Data) {
        let body = try JSONSerialization.data(withJSONObject: obj)
        let (st, data, _) = try await call(method, path, body: body, headers: ["Content-Type": "application/json"])
        return (st, data)
    }

    private func process(_ raw: OutboxItem) async throws -> [SyncEvent] {
        let item = raw.resolved(by: store)   // ids remapped after this row was written
        do {
            switch item {
            case let .createCourse(id, name, color): return try await pushCourse(id, name, color)
            case let .uploadDocument(id, courseId, title, file): return try await pushDocument(id, courseId, title, file)
            case let .uploadRecording(jobId, courseId, title, type, lang, recordedAt, pins, file):
                return try await pushRecording(jobId, courseId, title, type, lang, recordedAt, pins, file)
            case let .putInk(docId, page): return try await pushInk(docId, page)
            case let .requestPack(docId): return try await pushPack(docId)
            }
        } catch UploadError.inFlight { throw PushFail.inFlight
        } catch UploadError.busy { throw PushFail.retry("upload busy")
        } catch UploadError.offsetMismatch { throw PushFail.retry("upload offset mismatch")
        } catch UploadError.http(let st) { throw failure(st, Data())
        }
    }

    // MARK: Per-kind
    private func pushCourse(_ id: String, _ name: String, _ color: String?) async throws -> [SyncEvent] {
        var body: [String: Any] = ["id": id, "name": name]
        if let color { body["color"] = color }
        let (st, data) = try await jsonCall("POST", "/courses", body)
        if (200..<300).contains(st) {
            let c = try JSONDecoder().decode(Course.self, from: data)
            try store.upsert(c)
            return [.coursesChanged]
        }
        if st == 409, let newId = json(data)?["id"] as? String, newId != id {
            try store.remapCourse(from: id, to: newId)
            try store.outboxRemapCourse(from: id, to: newId)
            if var c = try store.course(id: newId), c.pending { c.pending = false; try store.upsert(c) }
            return [.coursesChanged, .documentsChanged(courseId: newId), .jobsChanged(courseId: newId)]
        }
        if st == 409 { throw PushFail.fail("HTTP 409 without usable course id: " + String(decoding: data.prefix(200), as: UTF8.self)) }
        throw failure(st, data)
    }

    /// Resumable upload: GET offset -> PUT remainder (retrying with the server's offset) -> finish.
    /// `existing` is the GET path of the finished entity: offset 0 after a finish means the staging area was
    /// cleaned, not that nothing was sent, so ask the server before re-uploading the whole file.
    private func uploadAndFinish(file rel: String, id: String, existing: String, finish: [String: Any]) async throws -> (Int, Data) {
        guard let uploader else { throw SyncError.noHost }
        let url = containerDir.appendingPathComponent(rel)
        guard let size = (try? FileManager.default.attributesOfItem(atPath: url.path))?[.size] as? Int else {
            throw PushFail.fail("file missing: \(rel)")
        }
        var offset = try await uploadOffset(uploadId: id)
        if offset == 0, size > 0 {
            let (st, data, _) = try await call("GET", existing)
            if st == 200 { return (st, data) }
        }
        var tries = 0
        while offset < size {
            tries += 1
            if tries > 5 { throw PushFail.retry("upload did not converge") }
            do { try await uploader.upload(file: url, uploadId: id, offset: offset) } catch UploadError.offsetMismatch(let o) { offset = o; continue }
            offset = try await uploadOffset(uploadId: id)
        }
        if offset > size { throw PushFail.fail("server part larger than local file") }
        let (st, data) = try await jsonCall("POST", "/uploads/\(id)/finish", finish)
        guard (200..<300).contains(st) else { throw failure(st, data) }
        return (st, data)
    }

    private func pushDocument(_ id: String, _ courseId: String, _ title: String, _ file: String) async throws -> [SyncEvent] {
        if !FileManager.default.fileExists(atPath: containerDir.appendingPathComponent(file).path),
           let d = try store.document(id: store.resolveDocument(id)), !d.pending {
            return []   // finished earlier; the app died before the row was marked done
        }
        let (_, data) = try await uploadAndFinish(file: file, id: id, existing: "/documents/\(id)",
                                                  finish: ["kind": "document", "id": id, "course_id": courseId, "title": title])
        var d = try JSONDecoder().decode(Document.self, from: data)
        d.pending = false
        if d.id != id {   // server already had this PDF under another id
            try store.remapDocument(from: id, to: d.id)
            try store.outboxRemapDocument(from: id, to: d.id)
            let fm = FileManager.default
            let oldPDF = pdfDir.appendingPathComponent("\(id).pdf"), newPDF = pdfDir.appendingPathComponent("\(d.id).pdf")
            if fm.fileExists(atPath: oldPDF.path) {
                if fm.fileExists(atPath: newPDF.path) { try? fm.removeItem(at: oldPDF) } else { try? fm.moveItem(at: oldPDF, to: newPDF) }
            }
            // Staging file (if it is a different path than the notebook copy) is no longer needed.
            let staging = containerDir.appendingPathComponent(file)
            if staging.standardizedFileURL != oldPDF.standardizedFileURL { try? fm.removeItem(at: staging) }
        }
        try store.upsert(d)
        return [.documentsChanged(courseId: d.courseId)]
    }

    private func pushRecording(_ jobId: String, _ courseId: String, _ title: String, _ type: String, _ lang: String,
                               _ recordedAt: String, _ pins: [Pin], _ file: String) async throws -> [SyncEvent] {
        var ext = URL(fileURLWithPath: file).pathExtension.lowercased()
        if ext.isEmpty { ext = "m4a" }
        var body: [String: Any] = ["kind": "job", "id": jobId, "course_id": courseId, "title": title, "type": type,
                                   "ext": ext, "recorded_at": recordedAt,
                                   "pins": Self.finishPins(pins, base: ["kind": "job", "id": jobId, "course_id": courseId,
                                                                        "title": title, "type": type, "ext": ext,
                                                                        "recorded_at": recordedAt, "lang": lang])]
        if !lang.isEmpty { body["lang"] = lang }
        let (_, data) = try await uploadAndFinish(file: file, id: jobId, existing: "/jobs/\(jobId)", finish: body)
        let j = try JSONDecoder().decode(Job.self, from: data)
        try store.upsert(j)
        return [.jobsChanged(courseId: j.courseId)]
    }

    static let maxPins = 500, maxLabel = 200, maxFinishBody = 60 * 1024

    /// Server limits: label <= 200 code points, <= 500 pins, JSON body <= 64 KB. Anything over is trimmed so
    /// finish can never be rejected permanently because of pins.
    static func finishPins(_ pins: [Pin], base: [String: Any]) -> [[String: Any]] {
        var out = pins.prefix(maxPins).map {
            ["t": $0.t, "label": String(String.UnicodeScalarView($0.label.unicodeScalars.prefix(maxLabel)))] as [String: Any]
        }
        func size() -> Int {
            var b = base; b["pins"] = out
            return (try? JSONSerialization.data(withJSONObject: b).count) ?? 0
        }
        while !out.isEmpty, size() > maxFinishBody { out.removeLast(max(1, out.count / 10)) }
        return out
    }

    private func pushPack(_ docId: String) async throws -> [SyncEvent] {
        let (st, data, _) = try await call("POST", "/documents/\(docId)/pack")
        if (200..<300).contains(st) {
            let d = try JSONDecoder().decode(Document.self, from: data)
            try store.upsert(d)
            return [.documentsChanged(courseId: d.courseId)]
        }
        if st == 409 { return [] }   // already queued/working
        throw failure(st, data)
    }

    private func pushInk(_ docId: String, _ page: Int) async throws -> [SyncEvent] {
        guard let local = try store.ink(docId: docId, page: page), local.dirty else { return [] }
        let path = "/documents/\(docId)/ink/\(page)"
        let (st, data, _) = try await call("PUT", path, body: local.data,
                                           headers: ["X-Updated-At": Self.withOffset(local.updatedAt),
                                                     "Content-Type": "application/octet-stream"])
        if (200..<300).contains(st) {
            try store.markInkClean(docId: docId, page: page, updatedAt: local.updatedAt)
            return []
        }
        guard st == 409 else { throw failure(st, data) }
        // Server has a newer version: keep ours as a conflict file, adopt the server's.
        let (gst, blob, h) = try await call("GET", path)
        guard gst == 200 else { throw failure(gst, blob) }
        let dir = conflictsDir ?? containerDir.appendingPathComponent("conflicts")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let ms = Int(Date().timeIntervalSince1970 * 1000)
        try local.data.write(to: dir.appendingPathComponent("\(docId)-\(page)-\(ms).drawing"))
        let ts = h.first { $0.key.lowercased() == "x-updated-at" }?.value ?? local.updatedAt
        if let cur = try store.ink(docId: docId, page: page), cur.updatedAt == local.updatedAt {
            try store.putInk(InkPage(docId: docId, page: page, data: blob, updatedAt: ts, dirty: false))
            return [.inkChanged(docId: docId, page: page)]
        }
        return []   // edited again meanwhile: stays dirty for the next push
    }

    /// X-Updated-At must carry a timezone offset; naive local stamps are converted using the local zone.
    static func withOffset(_ s: String) -> String {
        let t = s.split(separator: "T", maxSplits: 1).last.map(String.init) ?? s
        if t.hasSuffix("Z") || t.contains("+") || t.dropFirst().contains("-") { return s }
        guard let d = ISOTime.parse(s) else { return s }
        let f = ISO8601DateFormatter()
        f.timeZone = .current
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f.string(from: d)
    }
}
