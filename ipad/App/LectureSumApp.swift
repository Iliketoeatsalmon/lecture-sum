import SwiftUI

@main
struct LectureSumApp: App {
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
        }
        .onChange(of: phase, initial: true) { _, new in model.setActive(new == .active) }
    }
}
