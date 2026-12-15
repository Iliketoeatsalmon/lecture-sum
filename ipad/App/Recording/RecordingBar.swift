import SwiftUI

struct RecordingBar: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        let r = model.recorder
        if r.isActive {
            Button { model.showRecorder = true } label: {
                HStack(spacing: 10) {
                    Circle().fill(r.state == .recording ? .red : .orange).frame(width: 10, height: 10)
                    Text(r.state == .paused ? "หยุดชั่วคราวอยู่ — ยังไม่ได้อัด" : "กำลังอัด").font(.subheadline.bold())
                        .foregroundStyle(r.state == .paused ? .red : .primary)
                    Text(Recorder.clock(r.elapsed)).monospacedDigit()
                    Text(r.title).lineLimit(1).foregroundStyle(.secondary)
                    Spacer()
                    Text("แตะเพื่อเปิด").font(.caption).foregroundStyle(.secondary)
                }
                .padding(.horizontal, 16).padding(.vertical, 6)
                .frame(maxWidth: .infinity)
                .background(r.state == .paused ? AnyShapeStyle(.red.opacity(0.15)) : AnyShapeStyle(.bar))
            }
            .buttonStyle(.plain)
        }
    }
}
