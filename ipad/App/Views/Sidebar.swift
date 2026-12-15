import LectureSumKit
import SwiftUI

struct RootSplitView: View {
    @Environment(AppModel.self) private var model
    @State private var showSettings = false
    @State private var showNew = false
    @State private var newName = ""

    var body: some View {
        NavigationSplitView {
            List(selection: Binding(get: { model.selectedCourseId }, set: { model.selectCourse($0) })) {
                Section("วิชา") {
                    ForEach(model.courses.filter { !$0.archived }) { c in
                        HStack {
                            Label(c.name, systemImage: "book.closed")
                            Spacer()
                            if c.pending { Text("รอส่ง").font(.caption2).padding(.horizontal, 6).padding(.vertical, 2)
                                .background(.orange.opacity(0.2), in: Capsule()) }
                        }.tag(c.id)
                    }
                    Button { newName = ""; showNew = true } label: { Label("วิชาใหม่", systemImage: "plus") }
                }
            }
            .navigationTitle("Lecture Sum")
            .safeAreaInset(edge: .top, spacing: 0) { expiryBanner }
            .safeAreaInset(edge: .bottom) { statusBar }
        } detail: {
            if let id = model.selectedCourseId, let c = model.courses.first(where: { $0.id == id }) {
                NavigationStack { CourseView(course: c) }.id(c.id)
            } else {
                ContentUnavailableView("เลือกวิชา", systemImage: "book", description: Text("เลือกวิชาจากรายการด้านซ้าย"))
            }
        }
        .alert("วิชาใหม่", isPresented: $showNew) {
            TextField("ชื่อวิชา", text: $newName)
            Button("สร้าง") { Task { await model.createCourse(name: newName) } }
            Button("ยกเลิก", role: .cancel) {}
        }
        .alert("ผิดพลาด", isPresented: Binding(get: { model.actionError != nil }, set: { if !$0 { model.actionError = nil } })) {
            Button("ตกลง", role: .cancel) {}
        } message: { Text(model.actionError ?? "") }
        .sheet(isPresented: $showSettings) { SettingsView() }
    }

    @ViewBuilder private var expiryBanner: some View {
        if model.expiryWarning, let exp = model.profileExpiry {
            Button { showSettings = true } label: {
                Label("แอปจะหมดอายุ — \(ProvisionInfo.remainingText(exp)) ต่อ iPad กับ Mac แล้วรัน ipad/install.sh ติดตั้งทับ (ห้ามลบแอป)",
                      systemImage: "exclamationmark.triangle.fill")
                    .font(.footnote).foregroundStyle(.white).multilineTextAlignment(.leading)
                    .frame(maxWidth: .infinity, alignment: .leading).padding(10)
                    .background(.red)
            }.buttonStyle(.plain)
        }
    }

    private var statusBar: some View {
        HStack(spacing: 8) {
            Circle().fill(color).frame(width: 9, height: 9)
            Text(statusText).font(.footnote)
            if model.pendingCount > 0 { Text("· รอส่ง \(model.pendingCount)").font(.footnote).foregroundStyle(.secondary) }
            Spacer()
            Button { showSettings = true } label: { Image(systemName: "gearshape") }
        }
        .padding(12)
        .background(.bar)
    }

    private var statusText: String {
        switch model.syncState {
        case .unpaired: "ต้องจับคู่ใหม่"
        case .connecting: "กำลังเชื่อมต่อ…"
        case .online: "เชื่อมต่อแล้ว"
        case .offline: "ออฟไลน์"
        }
    }
    private var color: Color {
        switch model.syncState {
        case .online: .green
        case .connecting: .yellow
        default: .red
        }
    }
}
