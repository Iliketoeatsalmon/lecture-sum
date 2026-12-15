import AVFoundation
import Observation
import SwiftUI

/// Minimal local playback of a recording still on the iPad (it is deleted 14 days after the job finishes).
@MainActor @Observable
final class RecordingPlayer {
    private(set) var playing = false
    private var player: AVAudioPlayer?

    func toggle(url: URL, isRecording: Bool = false) {
        if isRecording { return }
        if playing { player?.pause(); playing = false; return }
        if player == nil {
            try? AVAudioSession.sharedInstance().setCategory(.playback)
            try? AVAudioSession.sharedInstance().setActive(true)
            player = try? AVAudioPlayer(contentsOf: url)
        }
        playing = player?.play() ?? false
    }

    func stop() { player?.stop(); player = nil; playing = false }
}

struct LocalPlaybackButton: View {
    let url: URL
    var isRecording = false
    @State private var p = RecordingPlayer()
    var body: some View {
        if FileManager.default.fileExists(atPath: url.path) {
            Group {
            if isRecording {
                Label("หยุดอัดก่อนเล่น", systemImage: "play.slash").foregroundStyle(.secondary).padding(.horizontal)
            } else {
            Button { p.toggle(url: url) } label: {
                Label(p.playing ? "หยุดเล่น" : "เล่นเสียงที่อัดไว้ในเครื่อง", systemImage: p.playing ? "pause.circle.fill" : "play.circle.fill")
            }
            .buttonStyle(.bordered).padding(.horizontal)
            }
            }
            .onDisappear { p.stop() }
        }
    }
}
