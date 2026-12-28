import Foundation

/// Something one window asks the main window to do: show a section and, for most, open the
/// sheet or start the setup that settles it there. The setup wizard asks; the screen at
/// `destination` answers.
///
/// `AppModel.request(_:)` selects the destination and holds the request in
/// `AppModel.requested`. The screen that can answer it watches `requested`, does it, and
/// calls `AppModel.didHandle(_:)`. A request nobody answers has still shown its section,
/// which is the whole of `.show`.
public enum AppRequest: Equatable, Sendable {
    /// Show a section; nothing more.
    case show(SidebarItem)
    /// Settings, on this tab.
    case settings(SettingsTab)
    /// Settings, on this tab's Local branch (Voice's or Agents'): the models on this Mac.
    case local(SettingsTab)
    /// The sign-in sheet for `provider`.
    case signIn(SignInProvider)
    /// Connect the integration with this id in `keryx integrations` (`google`, `github`, …):
    /// its card's Connect.
    case connect(integration: String)
    /// The PIN sheet, on Settings › Phone: set the phone PIN.
    case setPin
    /// Settings › Voice's setup on this Mac (`keryx voice use here`), under Local.
    case setUpVoiceHere
    /// Settings, at the setting with this key (`config list`'s spelling): its tab, its
    /// Advanced disclosure open when it is there, scrolled to it. A setting Tools or
    /// Integrations owns shows that screen instead.
    case setting(key: String)
    /// The add-on with this name on Tools, scrolled to.
    case plugin(name: String)
    /// Settings › Phone's Twilio account sheet.
    case phoneAccount
    /// Settings › Phone's Point Here question: the Twilio number's calls sent to this Mac.
    case pointHere

    /// The section the main window shows for it.
    public var destination: SidebarItem {
        switch self {
        case let .show(item): item
        case .settings, .local, .setPin, .setting, .setUpVoiceHere, .phoneAccount, .pointHere: .settings
        case let .signIn(provider):
            switch provider {
            case .claude, .codex: .settings
            case .google, .slack, .github: .integrations
            }
        case .connect: .integrations
        case .plugin: .tools
        }
    }

    /// The Settings tab it opens, when it names one; a `.setting`'s tab is the one its row
    /// is on, which only the settings say (`AppModel.request(_:)`).
    public var settingsTab: SettingsTab? {
        switch self {
        case let .settings(tab), let .local(tab): tab
        case .setPin, .phoneAccount, .pointHere: .phone
        case .setUpVoiceHere: .voice
        case .signIn(.claude), .signIn(.codex): .agents
        case .show, .signIn, .connect, .setting, .plugin: nil
        }
    }
}
