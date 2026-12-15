import SwiftUI

@main
struct LectureSumApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @State private var model = AppModel()
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            Group {
                if model.isPaired {
                    RootSplitView()
                } else {
                    PairingView()
                }
            }
            .environment(model)
            .safeAreaInset(edge: .top, spacing: 0) { RecordingBar().environment(model) }
            .sheet(isPresented: $model.showRecorder) { RecorderView().environment(model) }
            .alert("พบไฟล์ที่อัดค้างไว้", isPresented: Binding(get: { !model.recovery.isEmpty }, set: { if !$0 { model.recovery = [] } })) {
                if let c = model.recovery.first {
                    Button("กู้คืน") { Task { await model.recover(c, keep: true) } }
                    Button("ลบ", role: .destructive) { Task { await model.recover(c, keep: false) } }
                }
            } message: {
                if let c = model.recovery.first {
                    Text("\(c.meta.title) (\(Recorder.clock(c.durationSec))) — กู้คืนและส่งให้ Mac?")
                }
            }
            .task { await model.checkRecovery() }
        }
        .onChange(of: phase, initial: true) { _, new in model.setActive(new == .active) }
    }
}
