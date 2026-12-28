import Foundation

/// `keryx integrations --json`: the accounts Keryx connects to, and whether each is.
public struct IntegrationsReport: Codable, Sendable, Equatable {
    public var integrations: [Integration]

    public func integration(_ id: String) -> Integration? { integrations.first { $0.id == id } }
}

/// One account: `google`, `slack`, `github`, `openai-admin`, `anthropic-admin`.
public struct Integration: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var title: String
    public var description: String
    public var connected: Bool
    /// Why it is not connected (or what being off means), in a sentence.
    public var why: String?
    /// The secrets it needs, each set or not — never a value. Not in the contract by path
    /// (several cards have none): `{key, title, set}`.
    public var secrets: [IntegrationSecret]
    /// The plain settings that turn it on (unset to disconnect).
    public var settings: [String]
    /// How it is connected when not by a secret: `google` or `slack` (a sign-in, see
    /// `SignInProvider`), `gh` (GitHub's own CLI); `nil` for a secret alone.
    public var signin: String?
    /// Who it is connected as: Google's account, or each Slack workspace.
    public var accounts: [IntegrationAccount]
    /// The plugins that read it.
    public var usedBy: [String]
    /// For Google's card, whether its OAuth client is saved; `nil` for the others, and from
    /// a CLI older than the field.
    public var clientSaved: Bool?

    /// The sign-in that connects it, when the app can run one.
    public var signInProvider: SignInProvider? { signin.flatMap(SignInProvider.init(rawValue:)) }
}

public struct IntegrationAccount: Codable, Sendable, Equatable, Identifiable {
    public var name: String
    public var title: String
    /// What Keryx may use there, each allowed or not.
    public var grants: [Grant]

    public var id: String { name }

    public init(name: String, title: String, grants: [Grant]) {
        self.name = name
        self.title = title
        self.grants = grants
    }

    public struct Grant: Codable, Sendable, Equatable, Identifiable {
        public var id: String
        public var title: String
        public var granted: Bool
    }
}

public struct IntegrationSecret: Codable, Sendable, Equatable, Identifiable {
    public var key: String
    public var title: String
    public var set: Bool

    public var id: String { key }
}

/// What `keryx auth login NAME --json` signs in to.
public enum SignInProvider: String, Sendable, CaseIterable, Identifiable {
    /// Google is one sign-in, for all its services; GitHub's is `gh`'s own.
    case claude, codex, google, slack, github

    public var id: String { rawValue }

    /// The one that `keryx auth logout` can sign out of.
    public var canSignOut: Bool { self == .google || self == .slack }

    /// It asks for the code its page showed, on stdin while it runs. The others read
    /// nothing, or only what they are started with.
    public var asksForCode: Bool { self == .claude }
}

/// What a sign-in is started with, beside its name.
public struct SignInOptions: Sendable, Equatable {
    /// Google's client, as the JSON file it was downloaded as, or as its Client ID with the
    /// Client Secret in `secrets`.
    public var clientFile: String?
    public var clientID: String?
    /// The Google account meant, when it is not the saved one.
    public var account: String?
    /// What Slack may be used for (`SlackSetup.Permission.id`s).
    public var allow: [String]?
    /// Written to stdin, one to a line, and never on a command line.
    public var secrets: [String]

    public init(clientFile: String? = nil, clientID: String? = nil, account: String? = nil,
                allow: [String]? = nil, secrets: [String] = []) {
        self.clientFile = clientFile
        self.clientID = clientID
        self.account = account
        self.allow = allow
        self.secrets = secrets
    }
}

/// `keryx auth login google --describe --json`: what the sign-in shows before it starts.
public struct GoogleSetup: Codable, Sendable, Equatable {
    public var clientSaved: Bool
    public var account: String?
    public var client: Client

    /// The client the owner makes once: which account it is for, and each answer's steps.
    public struct Client: Codable, Sendable, Equatable {
        public var question: String
        public var answers: [Answer]
    }

    public struct Answer: Codable, Sendable, Equatable, Identifiable {
        public var id: String
        public var title: String
        public var recommended: Bool
        public var steps: [Step]
    }

    public struct Step: Codable, Sendable, Equatable {
        /// The step in a few words; `nil` for one the app's own form is.
        public var title: String?
        /// The step in full.
        public var text: String
        public var url: String?
    }
}

/// `keryx auth login slack --describe --json`: what the sign-in shows before it starts.
public struct SlackSetup: Codable, Sendable, Equatable {
    public var connected: Bool
    public var account: String?
    public var question: String
    public var permissions: [Permission]
    /// The permissions the tokens and the address below are for.
    public var allow: [String]
    public var tokens: [Token]
    /// The page that makes the app; once connected, the owner's apps.
    public var url: String
    /// What to paste into the app there is, to change what it may do; `nil` for a new one.
    public var manifest: String?

    public struct Permission: Codable, Sendable, Equatable, Identifiable {
        public var id: String
        public var title: String
        public var description: String
        public var ticked: Bool
    }

    public struct Token: Codable, Sendable, Equatable, Identifiable {
        public var id: String
        public var title: String
        /// Where Slack shows it: "Basic Information > App-Level Tokens".
        public var place: String
        public var prefix: String
        public var saved: Bool
    }
}

/// `keryx auth logout google|slack --json`. `signedIn` is always false: a sign-in
/// that was not there is said in `message`, not refused.
public struct SignOutResult: Codable, Sendable, Equatable {
    public var name: String
    public var signedIn: Bool
    public var message: String
    /// Where the owner ends what Keryx could not; `nil` with nothing left to end.
    public var url: String?

    public init(name: String, signedIn: Bool, message: String, url: String? = nil) {
        self.name = name
        self.signedIn = signedIn
        self.message = message
        self.url = url
    }
}
