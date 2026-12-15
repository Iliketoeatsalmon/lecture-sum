import AVFoundation
import LectureSumKit
import Observation

@MainActor @Observable
final class Recorder {
    enum State { case idle, starting, recording, paused, stopping }

    private(set) var state: State = .idle
    private(set) var elapsed: Double = 0
    private(set) var level: Float = 0
    private(set) var pins: [Pin] = []
    private(set) var title = ""
    private(set) var error: String?
    var isActive: Bool { state != .idle && state != .starting }

    private var dir: URL?
    private var store: LocalStore?
    private var enqueue: (@MainActor (OutboxItem) async throws -> Void)?
    private var meta: RecordingMeta?
    private var writer: RecordingWriter?
    private var engine = AVAudioEngine()
    private var watchdog: Task<Void, Never>?
    private var autoPaused = false
    private var observers: [NSObjectProtocol] = []

    func configure(dir: URL, store: LocalStore?, enqueue: @escaping @MainActor (OutboxItem) async throws -> Void) {
        self.dir = dir; self.store = store; self.enqueue = enqueue
    }

    func clearError() { error = nil }

    // MARK: Start

    func start(courseId: String, title: String) async {
        guard state == .idle, let dir else { return }
        guard store != nil else {
            error = "ฐานข้อมูลในเครื่องยังไม่พร้อม — เริ่มอัดไม่ได้ (ปิดแอปแล้วเปิดใหม่)"
            return
        }
        state = .starting
        guard await AVAudioApplication.requestRecordPermission() else {
            state = .idle
            error = "ไม่ได้รับอนุญาตให้ใช้ไมโครโฟน — เปิดที่ ตั้งค่า > Lecture Sum > ไมโครโฟน"
            return
        }
        let id = IDs.new()
        do {
            let s = AVAudioSession.sharedInstance()
            try s.setCategory(.playAndRecord, mode: .default, options: [.allowBluetoothHFP, .defaultToSpeaker])
            try s.setActive(true)
            Self.preferBuiltInMic()
            let w = try RecordingWriter(url: RecordingMeta.audioURL(dir, id), onMeter: { [weak self] lv, secs in
                Task { @MainActor in self?.level = lv; self?.elapsed = secs }
            }, onError: { [weak self] msg in
                NSLog("Recorder writer failed: %@", msg)
                Task { @MainActor in self?.writerFailed() }
            })
            writer = w
            let m = RecordingMeta(jobId: id, courseId: courseId, title: title, startedAt: RecordingMeta.iso(), pins: [], state: "recording")
            try m.write(to: dir)
            meta = m
            Self.installTap(engine.inputNode, writer: w)
            engine.prepare()
            try engine.start()
        } catch {
            self.error = "เริ่มอัดเสียงไม่ได้: \(error.localizedDescription)"
            // Nothing usable was recorded: mark the sidecar discarded and drop the stray file.
            if var m = meta { m.state = "discarded"; try? m.write(to: dir) }
            try? FileManager.default.removeItem(at: RecordingMeta.audioURL(dir, id))
            teardown(); return
        }
        self.title = title; pins = []; elapsed = 0; level = 0; autoPaused = false
        state = .recording
        observe()
    }

    /// AirPods/Bluetooth HFP would record at 16 kHz: keep the built-in mic as the input.
    nonisolated private static func preferBuiltInMic() {
        let s = AVAudioSession.sharedInstance()
        if let mic = s.availableInputs?.first(where: { $0.portType == .builtInMic }) { try? s.setPreferredInput(mic) }
    }

    nonisolated private static func installTap(_ node: AVAudioInputNode, writer: RecordingWriter) {
        node.removeTap(onBus: 0)
        node.installTap(onBus: 0, bufferSize: 4096, format: nil) { buf, _ in
            if let c = RecordingWriter.copy(buf) { writer.append(BufferBox(buffer: c)) }
        }
    }

    /// Writer died (disk full ...): stop gracefully, keep and queue whatever was written.
    private func writerFailed() {
        guard state == .recording || state == .paused else { return }
        Task {
            if RecordingMeta.shouldDiscard(duration: writer?.seconds ?? 0) {
                await discardShort()
                error = "บันทึกเสียงไม่ได้ (พื้นที่เต็ม?)"
                return
            }
            await stop()
            error = "บันทึกเสียงไม่ได้ (พื้นที่เต็ม?) — เก็บส่วนที่อัดได้แล้ว"
        }
    }

    // MARK: Pause / resume / pins

    func pause() { guard state == .recording else { return }; autoPaused = false; setPaused(true) }

    func resume() {
        guard state == .paused else { return }
        autoPaused = false
        try? AVAudioSession.sharedInstance().setActive(true)
        if !engine.isRunning, !restartEngine() { return }
        setPaused(false)
    }

    private func setPaused(_ p: Bool) {
        writer?.setPaused(p)
        state = p ? .paused : .recording
        if p { level = 0 }
        saveMeta()
    }

    func addPin(label: String) {
        guard state == .recording || state == .paused, let writer else { return }
        guard pins.count < 500 else { error = "ปักหมุดได้สูงสุด 500 จุดต่อคลาส"; return }
        let raw = label.trimmingCharacters(in: .whitespacesAndNewlines)
        let l = String(String.UnicodeScalarView(raw.unicodeScalars.prefix(200)))   // server rejects > 200 code points
        pins.append(Pin(t: (writer.seconds * 10).rounded() / 10, label: l.isEmpty ? "ช่วงสำคัญ" : l))
        meta?.pins = pins
        saveMeta()
    }

    private func saveMeta() {
        guard let dir, let meta else { return }
        do { try meta.write(to: dir) } catch { self.error = "บันทึกข้อมูลการอัดไม่ได้: \(error.localizedDescription)" }
    }

    // MARK: Stop

    /// Finalizes the file, creates the pending Job and queues the upload. Returns false on failure.
    @discardableResult
    func stop() async -> Bool {
        guard state == .recording || state == .paused, let dir, var m = meta, let writer, let store, let enqueue else { return false }
        state = .stopping
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        removeObservers()
        await writer.finish()
        let dur = writer.seconds
        let dropped = writer.droppedBuffers
        if dropped > 0 { NSLog("Recorder: dropped %d buffers (encoder not ready)", dropped) }
        m.pins = pins; m.state = "stopped"
        var ok = true
        do {
            try m.write(to: dir)
            try await m.queueUpload(dir: dir, durationSec: dur, store: store, enqueue: enqueue)
        } catch {
            self.error = "ส่งเข้าคิวอัปโหลดไม่ได้: \(error.localizedDescription) (ไฟล์ยังอยู่ในเครื่อง)"
            ok = false
        }
        teardown()
        return ok
    }

    /// Writer failed with < 1 s recorded: nothing worth uploading.
    private func discardShort() async {
        guard let dir, var m = meta, let writer else { teardown(); return }
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        await writer.finish()
        m.state = "discarded"; try? m.write(to: dir)
        try? FileManager.default.removeItem(at: RecordingMeta.audioURL(dir, m.jobId))
        teardown()
    }

    private func teardown() {
        removeObservers()
        if engine.isRunning { engine.stop() }
        engine.inputNode.removeTap(onBus: 0)
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        writer = nil; meta = nil; state = .idle; level = 0; autoPaused = false
    }

    // MARK: Interruptions / route changes

    @discardableResult
    private func restartEngine() -> Bool {
        guard let writer else { return false }
        engine.inputNode.removeTap(onBus: 0)
        Self.installTap(engine.inputNode, writer: writer)
        engine.prepare()
        do { try engine.start(); return true } catch {
            self.error = "เริ่มไมโครโฟนใหม่ไม่ได้: \(error.localizedDescription) — หยุดชั่วคราว กดอัดต่อเพื่อลองใหม่"
            if state == .recording { setPaused(true) }
            return false
        }
    }

    private func observe() {
        removeObservers()
        let nc = NotificationCenter.default
        observers.append(nc.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) { [weak self] n in
            let type = (n.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt).flatMap(AVAudioSession.InterruptionType.init)
            let opts = AVAudioSession.InterruptionOptions(rawValue: (n.userInfo?[AVAudioSessionInterruptionOptionKey] as? UInt) ?? 0)
            MainActor.assumeIsolated { self?.interruption(type, opts) }
        })
        observers.append(nc.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.configChanged() }
        })
        observers.append(nc.addObserver(forName: AVAudioSession.mediaServicesWereResetNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.mediaServicesReset() }
        })
        startWatchdog()
    }

    private func removeObservers() {
        observers.forEach(NotificationCenter.default.removeObserver)
        observers = []
        watchdog?.cancel(); watchdog = nil
    }

    /// The audio daemon restarted: the old engine is dead while `state` still says recording. Rebuild it.
    private func mediaServicesReset() {
        guard state == .recording || state == .paused, writer != nil else { return }
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        engine = AVAudioEngine()
        let s = AVAudioSession.sharedInstance()
        try? s.setCategory(.playAndRecord, mode: .default, options: [.allowBluetoothHFP, .defaultToSpeaker])
        try? s.setActive(true)
        Self.preferBuiltInMic()
        observe()   // re-registers against the new engine (and restarts the watchdog)
        if state == .recording {
            if restartEngine() { error = "ระบบเสียงรีสตาร์ท — เริ่มอัดต่อให้แล้ว" }
            else if state == .recording { setPaused(true) }
        }
    }

    /// Every 2 s: if the recorded timeline has not advanced for > 3 s while .recording, the engine silently died.
    private func startWatchdog() {
        watchdog?.cancel()
        var last = writer?.seconds ?? 0
        var lastAdvance = Date()
        watchdog = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(2))
                guard let self, !Task.isCancelled, self.state == .recording, let w = self.writer else { last = self?.writer?.seconds ?? last; lastAdvance = Date(); continue }
                let now = w.seconds
                if now > last + 0.01 { last = now; lastAdvance = Date(); continue }
                if Date().timeIntervalSince(lastAdvance) > 3 {
                    lastAdvance = Date()
                    Self.preferBuiltInMic()
                    if self.restartEngine() { self.error = "เสียงหยุดไหลชั่วคราว — เริ่มไมโครโฟนใหม่ให้แล้ว" }
                    else {
                        self.error = "ไมโครโฟนไม่ตอบสนองและเริ่มใหม่ไม่ได้ — พักการอัดไว้ให้แล้ว กดอัดต่อเพื่อลองใหม่"
                        if self.state == .recording { self.setPaused(true) }
                    }
                }
            }
        }
    }

    private func interruption(_ type: AVAudioSession.InterruptionType?, _ opts: AVAudioSession.InterruptionOptions) {
        switch type {
        case .began:
            if state == .recording { autoPaused = true; setPaused(true) }
        case .ended:
            // Try to resume even without .shouldResume; if that fails we stay paused and say so (red bar).
            if autoPaused {
                resume()
                if state == .paused, error == nil { error = "การอัดหยุดชั่วคราวอยู่ — กด 'อัดต่อ' เพื่อเริ่มใหม่" }
            }
        default: break
        }
    }

    /// Headphones unplugged etc.: keep recording with whatever input is current.
    private func configChanged() {
        Self.preferBuiltInMic()
        if state == .recording { restartEngine() }
    }

    // MARK: Format

    static func clock(_ s: Double) -> String {
        let t = Int(s)
        return String(format: "%d:%02d:%02d", t / 3600, (t % 3600) / 60, t % 60)
    }
}
