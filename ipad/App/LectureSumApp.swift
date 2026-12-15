import LectureSumKit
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
            .sheet(isPresented: Binding(get: { model.incomingPDF != nil }, set: { if !$0 { model.incomingPDF = nil } })) {
                if let u = model.incomingPDF { IncomingPDFSheet(url: u).environment(model) }
            }
            .alert("นำเข้าไม่สำเร็จ", isPresented: Binding(get: { model.actionError != nil }, set: { if !$0 { model.actionError = nil } })) {
                Button("ตกลง") { model.actionError = nil }
            } message: { Text(model.actionError ?? "") }
            .alert("ไฟล์ถูกรวมกับของบน Mac", isPresented: Binding(get: { model.remapNotice != nil }, set: { if !$0 { model.remapNotice = nil } })) {
                Button("ตกลง") { model.remapNotice = nil }
            } message: { Text(model.remapNotice ?? "") }
            .onOpenURL { url in
                guard url.isFileURL, url.pathExtension.lowercased() == "pdf" else { return }
                if model.isPaired { model.incomingPDF = url } else {
                    if ImportHelpers.isAppOwnedInboxCopy(url: url, documents: FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0], tmp: FileManager.default.temporaryDirectory) { try? FileManager.default.removeItem(at: url) }
                    model.actionError = "จับคู่กับ Mac ก่อน แล้วลองนำเข้าอีกครั้ง"
                }
            }
            .task { await model.checkRecovery() }
        }
        .onChange(of: phase, initial: true) { _, new in if new == .active { model.setActive(true) } else if new == .background { model.setActive(false) } }
    }
}
