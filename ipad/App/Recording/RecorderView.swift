import LectureSumKit
import SwiftUI

struct RecorderView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var title = "คลาส " + Date().formatted(.dateTime.day().month(.abbreviated).hour().minute())
    @State private var pinLabel = ""
    @State private var confirmStop = false

    var body: some View {
        let r = model.recorder
        NavigationStack {
            VStack(spacing: 20) {
                if r.isActive { Text(r.title).font(.title3) } else {
                    TextField("ชื่อคลาส", text: $title).textFieldStyle(.roundedBorder).font(.title3)
                }
                Text(Recorder.clock(r.elapsed)).font(.system(size: 64, weight: .light)).monospacedDigit()
                ProgressView(value: Double(r.level)).tint(.green).frame(maxWidth: 400)
                controls(r)
                if r.isActive {
                    HStack {
                        TextField("ชื่อช่วงสำคัญ (ไม่ใส่ก็ได้)", text: $pinLabel).textFieldStyle(.roundedBorder)
                        Button { r.addPin(label: pinLabel); pinLabel = "" } label: { Label("ปักหมุด", systemImage: "pin.fill") }
                            .buttonStyle(.borderedProminent)
                    }.frame(maxWidth: 500)
                    List(Array(r.pins.enumerated()), id: \.offset) { _, p in
                        HStack { Text(Recorder.clock(p.t)).monospacedDigit().foregroundStyle(.secondary); Text(p.label) }
                    }.listStyle(.plain)
                } else { Spacer() }
            }
            .padding()
            .navigationTitle("อัดเสียง")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("ปิด") { dismiss() } } }
            .confirmationDialog("หยุดอัดและส่งให้ Mac?", isPresented: $confirmStop, titleVisibility: .visible) {
                Button("หยุดและส่ง", role: .destructive) { Task { if await r.stop() { await model.refresh(); dismiss() } } }
                Button("อัดต่อ", role: .cancel) {}
            }
            .alert("อัดเสียงไม่ได้", isPresented: Binding(get: { r.error != nil }, set: { if !$0 { r.clearError() } })) {
                Button("ตกลง", role: .cancel) {}
            } message: { Text(r.error ?? "") }
        }
        .interactiveDismissDisabled(r.isActive)
    }

    @ViewBuilder private func controls(_ r: Recorder) -> some View {
        HStack(spacing: 40) {
            switch r.state {
            case .idle:
                big("record.circle.fill", .red, "เริ่มอัด") {
                    guard let c = model.selectedCourseId else { return }
                    Task { await r.start(courseId: c, title: title.isEmpty ? "คลาส" : title) }
                }.disabled(model.selectedCourseId == nil)
            case .recording, .paused:
                big(r.state == .paused ? "play.circle.fill" : "pause.circle.fill", .orange,
                    r.state == .paused ? "อัดต่อ" : "พัก") { r.state == .paused ? r.resume() : r.pause() }
                big("stop.circle.fill", .red, "หยุด") { confirmStop = true }
            case .starting, .stopping:
                ProgressView(r.state == .starting ? "กำลังเริ่ม…" : "กำลังบันทึก…")
            }
        }
    }

    private func big(_ icon: String, _ color: Color, _ label: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            VStack { Image(systemName: icon).font(.system(size: 64)).foregroundStyle(color); Text(label).font(.caption) }
        }.buttonStyle(.plain)
    }
}
