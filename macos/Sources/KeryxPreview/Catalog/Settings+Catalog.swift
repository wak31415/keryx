import KeryxKit
import KeryxUI
import SwiftUI

extension ScreenCatalog {
    /// Settings: its first tab, each tab in turn, the Advanced disclosure open on a tab of
    /// one group and on one of several, a search filtering one tab's advanced settings, across
    /// several (rows changed in place beside the way to those changed in context) and finding
    /// only the settings Integrations owns, and finding none, a write the CLI refused, a change waiting on a
    /// restart, the secret sheet, the option menus, the app's own settings on General (the
    /// login item on, and waiting to be allowed), and the whole window around it.
    @MainActor static var settingsEntries: [Entry] {
        let screen = CGSize(width: 760, height: 900)
        return [
            Entry("settings", size: screen) {
                SettingsView().environment(AppModel.preview())
            },
        ] + tabEntries(size: screen) + [
            Entry("settings-voice-advanced", size: CGSize(width: 760, height: 1180)) {
                SettingsView(search: "", tab: .voice, advancedOpen: ["voice"]).environment(AppModel.preview())
            },
            Entry("settings-advanced-open", size: CGSize(width: 760, height: 1300)) {
                SettingsView(search: "", tab: .advanced, advancedOpen: ["advanced"]).environment(AppModel.preview())
            },
            Entry("settings-search", size: CGSize(width: 760, height: 560)) {
                SettingsView(search: "vad").environment(AppModel.preview())
            },
            Entry("settings-search-tabs", size: CGSize(width: 760, height: 1100)) {
                SettingsView(search: "key").environment(AppModel.preview())
            },
            Entry("settings-search-screens", size: CGSize(width: 760, height: 400)) {
                SettingsView(search: "admin key").environment(AppModel.preview())
            },
            Entry("settings-search-none", size: CGSize(width: 760, height: 460)) {
                SettingsView(search: "nothing like it").environment(AppModel.preview())
            },
            Entry("settings-write-error", size: CGSize(width: 760, height: 1180)) {
                SettingsView(search: "", tab: .voice, advancedOpen: ["voice"], errors: ["VAD_SILENCE_MS": refusal])
                    .environment(AppModel.preview(client: PreviewClient(writeError: refusal)))
            },
            Entry("settings-needs-restart", size: screen) {
                SettingsView().environment(needsRestartModel)
            },
            Entry("settings-secret-sheet", size: CGSize(width: 460, height: 212)) {
                SecretSheet(key: secretRow.key, title: secretRow.shownTitle, replacing: true,
                            typed: "preview-dots-only")
                    .environment(AppModel.preview())
            },
            Entry("settings-model-menus", size: CGSize(width: 760, height: 640)) {
                SettingsView(search: "model").environment(AppModel.preview())
            },
            Entry("settings-options-unavailable", size: CGSize(width: 760, height: 640)) {
                SettingsView(search: "model").environment(AppModel.preview(client: PreviewClient(
                    options: Dictionary(uniqueKeysWithValues: optionKeys.map { ($0, .failure(noOptions)) }))))
            },
            Entry("settings-other-sheet", size: CGSize(width: 420, height: 210)) {
                OtherValueSheet(title: "Realtime model", current: "gpt-realtime-2.1", choose: { _ in })
                    .environment(AppModel.preview())
            },
            Entry("settings-login", size: screen) {
                SettingsView(search: "", tab: .general).environment(AppModel.preview())
                    .environment(\.loginItem, loginItem(.on))
            },
            Entry("settings-login-needs-approval", size: screen) {
                SettingsView(search: "", tab: .general).environment(AppModel.preview())
                    .environment(\.loginItem, loginItem(.needsApproval))
            },
            Entry("window-settings", size: windowSize) {
                RootView().environment(windowModel)
            },
        ]
    }

    /// The settings `config options` can list.
    private static var optionKeys: [String] {
        PreviewData.config.filter(\.hasOptions).map(\.key)
    }

    /// What an older `keryx` says when asked for options it has no command for.
    private static let noOptions = KeryxError.failed(
        command: "keryx config options", exitCode: 2, message: "No such command 'options'.")

    /// The fixture's set secret, OPENAI_API_KEY.
    private static var secretRow: ConfigRow {
        PreviewData.config.first { $0.secret && $0.set } ?? PreviewData.config[0]
    }

    /// What `keryx config set VAD_SILENCE_MS 12oo` says.
    private static let refusal = KeryxError.failed(
        command: "keryx config set", exitCode: 1,
        message: "VAD_SILENCE_MS Input should be a valid integer, unable to parse string as an integer")

    /// One entry per tab, by its id: `configuration-general` … `configuration-advanced`.
    @MainActor private static func tabEntries(size: CGSize) -> [Entry] {
        SettingsTab.allCases.map { tab in
            Entry("settings-\(tab.rawValue)", size: size) {
                SettingsView(search: "", tab: tab).environment(AppModel.preview())
            }
        }
    }

    @MainActor private static var needsRestartModel: AppModel {
        let model = AppModel.preview()
        model.configNeedsRestart = true
        return model
    }

    @MainActor private static var windowModel: AppModel {
        let model = AppModel.preview()
        model.selection = .settings
        return model
    }

    /// A login item that stays as it is: nothing here registers the snapshot tool.
    private static func loginItem(_ state: LoginItemControl.State) -> LoginItemControl {
        LoginItemControl(state: { state }, set: { _ in }, openSystemSettings: {})
    }
}
