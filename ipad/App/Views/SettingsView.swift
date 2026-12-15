import LectureSumKit
import SwiftUI

struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var confirm = false
    @State private var testing = false
    @State private var discarding: OutboxRow?

    var body: some View {
        NavigationStack {
            Form {
                Section("Mac ที่จับคู่") {
                    LabeledContent("โฮสต์", value: host)
                    LabeledContent("ลายนิ้วมือ", value: String((model.pairedFp ?? "").prefix(8)))
                    Button { testing = true; Task { await model.retryConnect(); testing = false } } label: {
                        HStack { Text("ลองเชื่อมต่อ"); if testing { ProgressView() } }
                    }
                }
                if !model.failed.isEmpty {
                    Section("งานที่ส่งไม่สำเร็จ") {
                        ForEach(model.failed, id: \.seq) { r in
                            VStack(alignment: .leading, spacing: 6) {
                                Text(label(r.item)).font(.headline)
                                if let e = r.lastError { Text(e).font(.caption).foregroundStyle(.secondary) }
                                HStack {
                                    Button("ลองใหม่") { Task { await model.retryFailed(r.seq) } }
                                    Button("ทิ้ง", role: .destructive) { discarding = r }
                                }.buttonStyle(.bordered)
                            }
                        }
                    }
                }
                if !model.blocked.isEmpty {
                    Section("รอวิชา (ส่งไม่สำเร็จ)") {
                        ForEach(model.blocked, id: \.seq) { Text(label($0.item)) }
                    }
                }
                Section {
                    Button("เลิกจับคู่", role: .destructive) { confirm = true }
                } footer: { Text("ข้อมูลในเครื่องจะยังอยู่ แต่จะซิงก์กับ Mac ไม่ได้จนกว่าจะจับคู่ใหม่") }
                Section("เกี่ยวกับ") {
                    LabeledContent("เวอร์ชัน", value: version)
                    if let exp = model.profileExpiry {
                        LabeledContent("แอปหมดอายุ", value: "\(exp.formatted(date: .abbreviated, time: .shortened)) (\(ProvisionInfo.remainingText(exp)))")
                            .foregroundStyle(model.expiryWarning ? .red : .primary)
                    }
                    Text("แอปที่ติดตั้งด้วย Apple ID ฟรีจะหมดอายุทุก 7 วัน — ต่อ iPad เข้ากับ Mac แล้วรัน ipad/install.sh เพื่อติดตั้งทับ (ห้ามลบแอป ข้อมูลในแอปจะไม่หาย)")
                        .font(.footnote).foregroundStyle(.secondary)
                }
            }
            .navigationTitle("ตั้งค่า")
            .toolbar { Button("เสร็จ") { dismiss() } }
            .confirmationDialog("ทิ้งงานนี้?", isPresented: Binding(get: { discarding != nil }, set: { if !$0 { discarding = nil } }),
                                titleVisibility: .visible, presenting: discarding) { r in
                Button("ทิ้ง", role: .destructive) { Task { await model.discardFailed(r.seq) } }
                Button("ยกเลิก", role: .cancel) {}
            } message: { r in
                Text(isUpload(r.item) ? "ไฟล์จะถูกย้ายไปเก็บที่ ไฟล์ > Lecture Sum > Exports > unsent (ไม่ถูกลบ)" : "รายการนี้จะถูกลบออกจากคิว")
            }
            .confirmationDialog("เลิกจับคู่กับ Mac นี้?", isPresented: $confirm, titleVisibility: .visible) {
                Button("เลิกจับคู่", role: .destructive) { model.unpair(); dismiss() }
                Button("ยกเลิก", role: .cancel) {}
            }
        }
    }

    private var host: String {
        if case .online(let h) = model.syncState { return h }
        return model.preferredHost ?? "—"
    }
    private var version: String {
        let i = Bundle.main.infoDictionary
        return "\(i?["CFBundleShortVersionString"] as? String ?? "?") (\(i?["CFBundleVersion"] as? String ?? "?"))"
    }
    private func isUpload(_ i: OutboxItem) -> Bool {
        switch i { case .uploadDocument, .uploadRecording: true; default: false }
    }
    private func label(_ i: OutboxItem) -> String {
        switch i {
        case .createCourse(_, let n, _): "สร้างวิชา \(n)"
        case .uploadDocument(_, _, let t, _): "อัปโหลดสไลด์ \(t)"
        case .uploadRecording(_, _, let t, _, _, _, _, _): "อัปโหลดเสียง \(t)"
        case .putInk: "ส่งลายมือ"
        case .requestPack: "ขอสรุปสไลด์"
        }
    }
}
