import KeryxKit

/// What the main window does for each `AppRequest`, and on which screen: the one table every
/// screen answers from, so no request the setup wizard can make goes unanswered.
///
/// Each screen watches `AppModel.requested`, asks `of(_:)` what it means, does its part when
/// the answer is its own, and calls `AppModel.didHandle(_:)`. A section that is only shown
/// (`.shown`) is answered by the main window itself. `AppModel.request(_:)` has already
/// chosen the Settings tab a request names, so Settings' tabs answer only on their own tab.
enum RequestAnswer: Equatable {
    /// Settings, on `tab`, with the sheet to open there.
    case settings(tab: SettingsTab, sheet: SettingsSheet?)
    /// Settings › Voice or Agents, on its Local branch.
    case local(SettingsTab)
    /// Integrations: a Google sign-in's sheet, or a card's own Connect.
    case integrations(IntegrationsRequest)
    /// Settings › Voice: This Mac's Set Up… question.
    case voiceHere
    /// Settings, at one setting.
    case setting(String)
    /// Tools, at one add-on.
    case plugin(String)
    /// Settings › Phone: a sheet of its own.
    case phone(PhoneRequest)
    /// The section shown, and nothing more.
    case shown(SidebarItem)

    static func of(_ request: AppRequest) -> RequestAnswer {
        switch request {
        case let .show(item): .shown(item)
        case let .settings(tab): .settings(tab: tab, sheet: nil)
        case let .local(tab): .local(tab)
        case .setPin: .settings(tab: .phone, sheet: .pin)
        case let .signIn(provider):
            switch provider {
            case .claude, .codex: .settings(tab: .agents, sheet: .signIn(provider))
            case .gmail, .googleWorkspace: .integrations(.signIn(provider))
            }
        case let .connect(id): .integrations(.connect(id))
        case .setUpVoiceHere: .voiceHere
        case let .setting(key): .setting(key)
        case let .plugin(name): .plugin(name)
        case .phoneAccount: .phone(.account)
        case .pointHere: .phone(.pointHere)
        }
    }

    /// The section whose screen does it.
    var section: SidebarItem {
        switch self {
        case .settings, .local, .setting, .phone, .voiceHere: .settings
        case .integrations: .integrations
        case .plugin: .tools
        case let .shown(item): item
        }
    }
}

/// A sheet Settings opens for a request.
enum SettingsSheet: Equatable {
    /// The PIN sheet, through `PinFlow`.
    case pin
    /// A coding agent's sign-in (Claude's or Codex's), from the Agents tab.
    case signIn(SignInProvider)
}

/// What Integrations does for a request.
enum IntegrationsRequest: Equatable {
    /// Gmail's or Google for agents' sign-in sheet.
    case signIn(SignInProvider)
    /// The Connect of the card with this id (`google`, `github`, …).
    case connect(String)
}

/// What Phone does for a request.
enum PhoneRequest: Equatable {
    /// The Twilio account sheet.
    case account
    /// The Point Here question, once Twilio has said where the number points.
    case pointHere
}
