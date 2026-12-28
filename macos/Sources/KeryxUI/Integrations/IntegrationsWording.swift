import KeryxKit
import SwiftUI

/// How a card on the Integrations screen connects its account.
enum IntegrationConnect: Equatable {
    /// A secret typed into `SecretSheet` (`config set KEY --stdin`).
    case secret(IntegrationSecret)
    /// A sign-in sheet (`auth login NAME --json`).
    case signIn(SignInProvider)
    /// GitHub: `ISSUE_REPORTING`, turned on after a question.
    case issueReports
}

/// What Integrations does for a request from another window.
enum IntegrationsAnswer: Equatable {
    /// Opens this sheet.
    case open(IntegrationSheet)
    /// Does what the card's own Connect does.
    case connect(Integration)
    /// The cards are not read yet: answered once they are.
    case wait
    /// No card has that id: the section is shown, and nothing more.
    case unknown
}

/// What Disconnect does: the settings `config unset` removes, then the sign-in
/// `auth logout` removes.
struct IntegrationDisconnect: Equatable {
    var unset: [String]
    var signOut: SignInProvider?
}

/// A question asked before a change: its title, its sentence, and the button that agrees.
struct IntegrationQuestion: Equatable {
    var title: String
    var message: String
    var button: String
}

/// The Integrations screen's words and decisions, kept apart from the views so they can be
/// tested.
enum IntegrationsWording {
    static let issueReportsKey = "ISSUE_REPORTING"
    static let issueRepoKey = "ISSUE_REPO"
    static let agentsUseGoogleKey = "GOOGLE_WORKSPACE_MCP"
    /// Filled in by Google's and Slack's sign-in sheets, and shown nowhere else.
    static let signInKeys: Set<String> = [
        "GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "GOOGLE_CLIENT_SECRETS_FILE", "USER_GOOGLE_EMAIL",
        "SLACK_BOT_TOKEN", "SLACK_APP_TOKEN", "SLACK_USER_TOKEN", "SLACK_WORKSPACE_TOKENS",
    ]

    // MARK: Connecting

    /// How `integration` connects; `nil` for one with nothing the app can do. GitHub's
    /// reports are turned on first; once they are, what is left is its sign-in.
    static func connect(_ integration: Integration, config: [ConfigRow]?) -> IntegrationConnect? {
        if integration.signin == "gh" {
            return issueReportsOn(config) == true ? .signIn(.github) : .issueReports
        }
        if let provider = integration.signInProvider { return .signIn(provider) }
        return (integration.secrets.first { !$0.set } ?? integration.secrets.first).map { .secret($0) }
    }

    /// Everything Disconnect removes: its secrets and settings, and its stored sign-in.
    /// GitHub's unsets only `ISSUE_REPORTING`, which is what turns reports off, and keeps a
    /// repository of the owner's choosing.
    static func disconnect(_ integration: Integration) -> IntegrationDisconnect {
        if integration.id == "github" { return IntegrationDisconnect(unset: [issueReportsKey], signOut: nil) }
        return IntegrationDisconnect(unset: integration.secrets.map(\.key) + integration.settings,
                                     signOut: integration.signInProvider.flatMap { $0.canSignOut ? $0 : nil })
    }

    /// Something of it is stored for Disconnect to remove: it is connected, one of its
    /// secrets is set, or (once the settings are read) one of its settings is. For GitHub,
    /// only reports turned on: a stored `false`, or a repository chosen, is off.
    static func canDisconnect(_ integration: Integration, config: [ConfigRow]?) -> Bool {
        if integration.connected || integration.secrets.contains(where: \.set) { return true }
        if integration.id == "github" { return issueReportsOn(config) == true }
        guard let config else { return false }
        return integration.settings.contains { key in config.first { $0.key == key }?.set == true }
    }

    /// Bug reports are on (`ISSUE_REPORTING`); `nil` until the settings are read.
    static func issueReportsOn(_ config: [ConfigRow]?) -> Bool? {
        guard let row = config?.first(where: { $0.key == issueReportsKey }) else { return nil }
        if case let .bool(on) = row.value { return on }
        return row.value?.displayText.lowercased() == "true"
    }

    // MARK: Requests

    /// What Integrations does for a request from another window (`RequestAnswer`): open a
    /// Google sign-in's sheet, or press a card's own Connect — `wait` while the cards are
    /// still being read (`cards` nil), `unknown` for a card there is none of. `nil` for a
    /// request that is not Integrations'.
    static func answer(_ request: AppRequest, cards: [Integration]?) -> IntegrationsAnswer? {
        guard case let .integrations(what) = RequestAnswer.of(request) else { return nil }
        switch what {
        case let .signIn(provider):
            return .open(.signIn(provider))
        case let .connect(id):
            guard let cards else { return .wait }
            return cards.first { $0.id == id }.map(IntegrationsAnswer.connect) ?? .unknown
        }
    }

    // MARK: Rows

    /// Who it is connected as: Google's address, or each Slack workspace.
    static func account(_ integration: Integration) -> String? {
        let names = integration.accounts.map(\.title)
        return integration.connected && !names.isEmpty ? names.formatted(.list(type: .and)) : nil
    }

    /// What Manage does beside disconnecting: a key is replaced, a sign-in done again.
    static func change(_ integration: Integration) -> String {
        switch integration.id {
        case "slack": "Change Permissions…"
        case "google": "Sign In Again…"
        default: integration.signin == nil ? "Change Key…" : "Sign In Again…"
        }
    }

    static func removal(_ integration: Integration) -> String {
        integration.id == "github" ? "Turn Off…" : "Disconnect…"
    }

    /// The setting an account shows under it while it is connected: whether agents use
    /// Google, and where bug reports go.
    static func settingKeys(_ integration: Integration) -> [String] {
        guard integration.connected else { return [] }
        return switch integration.id {
        case "google": [agentsUseGoogleKey]
        case "github": [issueRepoKey]
        default: []
        }
    }

    // MARK: Questions

    /// Asked before Disconnect (or, for GitHub, Turn Off).
    static func disconnectQuestion(_ integration: Integration, plugins: PluginsReport?) -> IntegrationQuestion {
        if integration.id == "github" {
            return IntegrationQuestion(title: "Turn Off Bug Reports?",
                                       message: "Bugs and ideas you mention are no longer filed.", button: "Turn Off")
        }
        var sentences: [String] = []
        if integration.id == "slack" { sentences.append("Your app stays in Slack until you delete it there.") }
        if integration.connected, let stops = stopsWorking(integration.usedBy, plugins: plugins) {
            sentences.append(stops)
        }
        return IntegrationQuestion(title: "Disconnect \(integration.title)?",
                                   message: sentences.joined(separator: " "), button: "Disconnect")
    }

    /// "Email answers stops working until you connect it again."
    static func stopsWorking(_ names: [String], plugins: PluginsReport?) -> String? {
        let titles = names.map { plugins?.plugin($0)?.title ?? $0 }
        guard let last = titles.last else { return nil }
        if titles.count == 1 { return "The \(last) tool stops working until you connect it again." }
        return "The \(titles.dropLast().joined(separator: ", ")) and \(last) tools stop working until you "
            + "connect it again."
    }

    /// Asked before bug reports are turned on: they are published.
    static let issueReportsQuestion = IntegrationQuestion(
        title: "Turn On Bug Reports?",
        message: "Bugs and ideas you mention on a call are filed on GitHub, where anyone can read them. Your "
            + "personal details are left out.",
        button: "Turn On")

    // MARK: Looks

    /// The symbol on the card's tile, for a service with no mark here (`Logo`).
    static func symbol(_ id: String) -> String {
        switch id {
        case "slack": "bubble.left.and.bubble.right.fill"
        case "openai-admin", "anthropic-admin": "key.fill"
        default: "link"
        }
    }

    /// The symbol tile's colour, none a brand's.
    static func tint(_ id: String) -> Color {
        id == "slack" ? .teal : .gray
    }
}
