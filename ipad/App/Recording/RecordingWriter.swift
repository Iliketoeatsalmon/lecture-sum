@preconcurrency import AVFoundation
import CoreMedia

/// Wraps an AVAudioPCMBuffer so it can cross to the writer queue (buffer is a private copy, never mutated afterwards).
struct BufferBox: @unchecked Sendable { let buffer: AVAudioPCMBuffer }

/// Writes 48 kHz mono AAC into a fragmented .m4a. Thread-safety: every mutable property except `_secs`
/// (guarded by `lock`) is confined to the serial `queue`; public methods only hop onto it.
final class RecordingWriter: @unchecked Sendable {
    static let sampleRate = 48_000.0
    private let queue = DispatchQueue(label: "lecturesum.recording.writer")
    private let writer: AVAssetWriter
    private let input: AVAssetWriterInput
    private let outFmt = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 48_000, channels: 1, interleaved: false)!
    private var frames: Int64 = 0
    private var failed = false
    private var dropped = 0
    private var paused = false
    private var converter: AVAudioConverter?
    private var converterSrc: AVAudioFormat?
    private var lastMeter: Int64 = 0
    private var sumSq: Double = 0
    private var sumN: Int = 0
    private let onMeter: @Sendable (Float, Double) -> Void
    private let onError: @Sendable (String) -> Void
    private let lock = NSLock()
    private var _secs = 0.0

    init(url: URL, onMeter: @escaping @Sendable (Float, Double) -> Void, onError: @escaping @Sendable (String) -> Void) throws {
        try? FileManager.default.removeItem(at: url)
        writer = try AVAssetWriter(outputURL: url, fileType: .m4a)
        writer.movieFragmentInterval = CMTime(seconds: 1, preferredTimescale: 600)
        writer.shouldOptimizeForNetworkUse = false
        input = AVAssetWriterInput(mediaType: .audio, outputSettings: [
            AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 48_000,
            AVNumberOfChannelsKey: 1, AVEncoderBitRateKey: 64_000])
        input.expectsMediaDataInRealTime = true
        writer.add(input)
        guard writer.startWriting() else { throw writer.error ?? CocoaError(.fileWriteUnknown) }
        writer.startSession(atSourceTime: .zero)
        self.onMeter = onMeter; self.onError = onError
    }

    /// Recorded seconds (excludes pauses; the timeline is a running sample count so it stays continuous).
    var seconds: Double { lock.lock(); defer { lock.unlock() }; return _secs }

    func setPaused(_ p: Bool) { queue.async { self.paused = p } }

    func append(_ box: BufferBox) { queue.async { self.handle(box.buffer) } }

    func finish() async {
        await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            queue.async {
                self.input.markAsFinished()
                self.writer.finishWriting { c.resume() }
            }
        }
    }

    private func handle(_ src: AVAudioPCMBuffer) {
        guard !failed else { return }
        if writer.status == .failed { fail(); return }
        guard !paused, writer.status == .writing else { return }
        guard let out = convert(src), out.frameLength > 0 else { return }
        let pts = CMTime(value: frames, timescale: 48_000)
        guard input.isReadyForMoreMediaData else { dropped += 1; return }
        guard let sb = Self.sampleBuffer(out, pts: pts) else { return }
        if !input.append(sb) { fail(); return }
        frames += Int64(out.frameLength)
        let secs = Double(frames) / 48_000
        lock.lock(); _secs = secs; lock.unlock()
        if let ch = out.floatChannelData?[0] {
            for i in 0..<Int(out.frameLength) { sumSq += Double(ch[i] * ch[i]) }
            sumN += Int(out.frameLength)
        }
        if frames - lastMeter >= 4_800 {   // ~10 Hz
            let rms = sumN > 0 ? sqrt(sumSq / Double(sumN)) : 0
            let db = 20 * log10(max(rms, 1e-5))                     // -100 dB ... 0
            onMeter(Float(min(1, max(0, (db + 50) / 50))), secs)
            lastMeter = frames; sumSq = 0; sumN = 0
        }
    }

    /// Latches the first failure (queue-confined) and reports it exactly once.
    private func fail() {
        guard !failed else { return }
        failed = true
        onError(writer.error?.localizedDescription ?? "เขียนไฟล์ไม่สำเร็จ")
    }

    /// Buffers dropped because the encoder was not ready (read after `finish()`).
    var droppedBuffers: Int { queue.sync { dropped } }

    private func convert(_ src: AVAudioPCMBuffer) -> AVAudioPCMBuffer? {
        if src.format.sampleRate == 48_000, src.format.channelCount == 1,
           src.format.commonFormat == .pcmFormatFloat32, !src.format.isInterleaved { return src }
        if converter == nil || converterSrc != src.format {
            converter = AVAudioConverter(from: src.format, to: outFmt); converterSrc = src.format
        }
        guard let converter else { return nil }
        let cap = AVAudioFrameCount(Double(src.frameLength) * 48_000 / src.format.sampleRate) + 1024
        guard let out = AVAudioPCMBuffer(pcmFormat: outFmt, frameCapacity: cap) else { return nil }
        nonisolated(unsafe) var given = false
        var err: NSError?
        converter.convert(to: out, error: &err) { _, status in
            if given { status.pointee = .noDataNow; return nil }
            given = true; status.pointee = .haveData; return src
        }
        return err == nil ? out : nil
    }

    private static func sampleBuffer(_ buf: AVAudioPCMBuffer, pts: CMTime) -> CMSampleBuffer? {
        var sb: CMSampleBuffer?
        var timing = CMSampleTimingInfo(duration: CMTime(value: 1, timescale: 48_000),
                                        presentationTimeStamp: pts, decodeTimeStamp: .invalid)
        guard CMSampleBufferCreate(allocator: kCFAllocatorDefault, dataBuffer: nil, dataReady: false,
                                   makeDataReadyCallback: nil, refcon: nil, formatDescription: buf.format.formatDescription,
                                   sampleCount: CMItemCount(buf.frameLength), sampleTimingEntryCount: 1,
                                   sampleTimingArray: &timing, sampleSizeEntryCount: 0, sampleSizeArray: nil,
                                   sampleBufferOut: &sb) == noErr, let sb else { return nil }
        guard CMSampleBufferSetDataBufferFromAudioBufferList(sb, blockBufferAllocator: kCFAllocatorDefault,
                                                             blockBufferMemoryAllocator: kCFAllocatorDefault, flags: 0,
                                                             bufferList: buf.audioBufferList) == noErr else { return nil }
        return sb
    }

    /// Private copy of a tap buffer (tap buffers are reused by the engine).
    static func copy(_ b: AVAudioPCMBuffer) -> AVAudioPCMBuffer? {
        guard let c = AVAudioPCMBuffer(pcmFormat: b.format, frameCapacity: b.frameLength) else { return nil }
        c.frameLength = b.frameLength
        let s = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: b.audioBufferList))
        let d = UnsafeMutableAudioBufferListPointer(c.mutableAudioBufferList)
        for i in 0..<s.count { if let sp = s[i].mData, let dp = d[i].mData { memcpy(dp, sp, Int(s[i].mDataByteSize)) } }
        return c
    }
}
