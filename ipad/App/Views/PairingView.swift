import SwiftUI

struct PairingView: View {
    @Environment(AppModel.self) private var model
    @State private var pasted = ""

    var body: some View {
        VStack(spacing: 20) {
            Image(systemName: "waveform.circle.fill").font(.system(size: 64)).foregroundStyle(.tint)
            Text("จับคู่กับ Mac").font(.largeTitle.bold())
            Text("เปิดหน้าตั้งค่าบน Mac แล้วสแกน QR จับคู่ (หรือวางข้อความ payload ด้านล่าง)")
                .foregroundStyle(.secondary).multilineTextAlignment(.center)
            if QRScanner.available {
                QRScanner { code in Task { await model.pair(payloadText: code) } }
                    .frame(maxWidth: 420, maxHeight: 420)
                    .clipShape(RoundedRectangle(cornerRadius: 24))
            }
            if !QRScanner.available {
                Text("อนุญาตกล้องใน การตั้งค่า หรือวาง payload แทน").font(.footnote).foregroundStyle(.secondary)
            }
            VStack(alignment: .leading, spacing: 8) {
                Text("วาง payload").font(.headline)
                TextEditor(text: $pasted)
                    .font(.system(.footnote, design: .monospaced))
                    .frame(height: 110)
                    .scrollContentBackground(.hidden)
                    .padding(8)
                    .background(.thinMaterial, in: RoundedRectangle(cornerRadius: 14))
                Button("จับคู่") { Task { await model.pair(payloadText: pasted) } }
                    .buttonStyle(.borderedProminent)
                    .disabled(pasted.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || model.pairingBusy)
            }
            .frame(maxWidth: 520)
            if model.pairingBusy { ProgressView("กำลังจับคู่…") }
            if let e = model.pairingError { Text(e).foregroundStyle(.red).multilineTextAlignment(.center) }
            if let e = model.startupError { Text(e).foregroundStyle(.red) }
        }
        .padding(32)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(.background)
    }
}
