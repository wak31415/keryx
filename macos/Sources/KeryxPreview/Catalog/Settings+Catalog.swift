import KeryxKit
import KeryxUI
import SwiftUI

extension ScreenCatalog {
    /// The app's own settings, at the foot of Settings › General: Keryx found from its
    /// service, with the login item on; and the login item waiting to be allowed in System
    /// Settings.
    @MainActor static var settingsEntries: [Entry] {
        let size = CGSize(width: 760, height: 900)
        return [
            Entry("settings", size: size) {
                SettingsView(search: "", tab: .general).environment(AppModel.preview())
                    .environment(\.loginItem, loginItem(.on))
            },
            Entry("settings-login-needs-approval", size: size) {
                SettingsView(search: "", tab: .general).environment(AppModel.preview())
                    .environment(\.loginItem, loginItem(.needsApproval))
            },
        ]
    }

    /// A login item that stays as it is: nothing here registers the snapshot tool.
    private static func loginItem(_ state: LoginItemControl.State) -> LoginItemControl {
        LoginItemControl(state: { state }, set: { _ in }, openSystemSettings: {})
    }
}
