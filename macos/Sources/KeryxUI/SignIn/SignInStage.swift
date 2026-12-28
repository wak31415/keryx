import Foundation
import KeryxKit

/// Where a sign-in sheet is: what it shows and which buttons it offers, read from the one
/// `signInRun` every sign-in shares.
enum SignInStage: Equatable {
    /// Not started: Google's and Slack's questions, or a moment before the browser opens.
    case ready
    /// Another sign-in holds `signInRun`: this one waits for it.
    case busyElsewhere(SignInProvider?)
    /// Started, with nothing to open yet.
    case starting
    /// The page is open, and the sign-in waits for the browser.
    case browser(StreamRun<SignedIn>.Link)
    /// The page is open, with a code to type there (Codex, GitHub).
    case deviceCode(StreamRun<SignedIn>.Link)
    /// Claude showed a code, and the CLI waits for it.
    case wantsCode(StreamRun<SignedIn>.Link)
    /// The code went in; the CLI is checking it.
    case checking
    case cancelling
    case failed(StreamFailure)
    case finished(SignedIn)

    /// `kind`'s stage. `startedHere`: this sheet started the run `signInRun` holds;
    /// `signingIn`: whose run that is. `sent`: this sheet has handed the CLI its code.
    static func of(_ kind: SignInProvider, phase: StreamRun<SignedIn>.Phase?, signingIn: SignInProvider?,
                   startedHere: Bool, sent: Bool) -> SignInStage {
        let busy = phase == .cancelling || { if case .running = phase { true } else { false } }()
        let ours = signingIn == kind && (startedHere || busy)
        guard ours else { return busy ? .busyElsewhere(signingIn) : .ready }
        switch phase {
        case nil:
            return .ready
        case .cancelling:
            return .cancelling
        case let .failed(failure):
            return .failed(failure)
        case let .finished(done):
            return .finished(done)
        case let .running(activity):
            guard let link = activity.link else { return .starting }
            if activity.wantsCode { return .wantsCode(link) }
            if sent { return .checking }
            return link.code == nil ? .browser(link) : .deviceCode(link)
        }
    }

    /// The page the browser should show now; `nil` when there is none.
    var link: StreamRun<SignedIn>.Link? {
        switch self {
        case let .browser(link), let .deviceCode(link), let .wantsCode(link): link
        default: nil
        }
    }

    /// A run is going in it (Cancel stops the run rather than closing the sheet).
    var isRunning: Bool {
        switch self {
        case .starting, .browser, .deviceCode, .wantsCode, .checking: true
        default: false
        }
    }
}

/// Google's sign-in before it starts: which account it is for, and the client the owner
/// makes once. Nothing of it is asked while a client is saved.
package struct GoogleForm: Equatable {
    var setup: GoogleSetup
    /// `GoogleSetup.Answer.id`.
    package var answer: String
    /// The question is answered, and its steps are shown.
    package var answered = false
    package var file: String?
    var clientID = ""
    var secret = ""
    /// The saved client did not work, so another is asked for.
    var replacing = false

    package init(_ setup: GoogleSetup) {
        self.setup = setup
        answer = (setup.client.answers.first(where: \.recommended) ?? setup.client.answers.first)?.id ?? ""
    }

    var needsClient: Bool { !setup.clientSaved || replacing }
    var chosen: GoogleSetup.Answer? { setup.client.answers.first { $0.id == answer } }
    /// Those with a title: one without is what the app's own fields are for.
    var steps: [GoogleSetup.Step] { chosen?.steps.filter { $0.title != nil } ?? [] }
    /// Google warns about an app it has not looked at, which the recommended way never is.
    var warnsUnverified: Bool { chosen?.recommended == false }

    /// What Sign In starts with; `nil` until there is a client to give.
    var options: SignInOptions? {
        guard needsClient else { return SignInOptions() }
        if let file { return SignInOptions(clientFile: file) }
        let id = SignInWording.line(clientID), secret = SignInWording.line(secret)
        guard !id.isEmpty, !secret.isEmpty else { return nil }
        return SignInOptions(clientID: id, secrets: [secret])
    }
}

/// Slack's sign-in before it starts: what Keryx may do there, then the tokens that takes.
package struct SlackForm: Equatable {
    /// For what is ticked once `answered`, for what is allowed now before.
    var setup: SlackSetup
    package var ticked: Set<String>
    package var answered = false
    /// The tokens typed, by `SlackSetup.Token.id`.
    var tokens: [String: String] = [:]

    package init(_ setup: SlackSetup) {
        self.setup = setup
        ticked = Set(setup.permissions.filter(\.ticked).map(\.id))
    }

    /// `--allow`, in the order the boxes are shown.
    var allow: [String] { setup.permissions.map(\.id).filter(ticked.contains) }
    var missing: [SlackSetup.Token] { setup.tokens.filter { !$0.saved } }

    /// Something is ticked that Slack does not allow yet.
    var adds: Bool { setup.permissions.contains { ticked.contains($0.id) && !$0.ticked } }
    /// What is ticked is what is allowed already.
    var isUnchanged: Bool { ticked == Set(setup.permissions.filter(\.ticked).map(\.id)) }
    /// There is something to do in Slack before connecting: an app to make or change, or a
    /// token to copy. Taking a permission away needs neither.
    var needsSlack: Bool { !missing.isEmpty || adds }
    /// What the app in Slack becomes, while there is one to change.
    var manifest: String? { adds ? setup.manifest : nil }

    /// The missing tokens by the page of Slack's that shows them, in Slack's order.
    var pages: [(title: String, tokens: [SlackSetup.Token])] {
        missing.reduce(into: []) { pages, token in
            let page = String(token.place.prefix { $0 != ">" }).trimmingCharacters(in: .whitespaces)
            if pages.last?.title == page { pages[pages.count - 1].tokens.append(token) } else { pages.append((page, [token])) }
        }
    }

    /// What Connect starts with; `nil` until each missing token is typed.
    var options: SignInOptions? {
        let given = missing.map { SignInWording.line(tokens[$0.id] ?? "") }
        return given.contains("") ? nil : SignInOptions(allow: allow, secrets: given)
    }
}

/// The sign-in sheets' words.
public enum SignInWording {
    /// What the sign-in is called in a sentence.
    public static func name(_ provider: SignInProvider) -> String {
        switch provider {
        case .claude: "Claude"
        case .codex: "Codex"
        case .google: "Google"
        case .slack: "Slack"
        case .github: "GitHub"
        }
    }

    /// The sheet's title.
    static func title(_ provider: SignInProvider) -> String {
        provider.canSignOut ? "Connect \(name(provider))" : "Sign In to \(name(provider))"
    }

    /// The line beside the spinner while the run waits.
    static func waiting(_ stage: SignInStage) -> String {
        switch stage {
        case .browser, .deviceCode: "Waiting for your browser…"
        case .checking: "Checking…"
        case .cancelling: "Stopping…"
        default: "Connecting…"
        }
    }

    static let codePrompt = "Paste the code Claude showed"
    static let deviceCodeLead = "Enter this code in your browser"
    /// Google's page about an app it has not looked at, said while it is on screen.
    static let unverified = "If Google says the app isn't verified, choose Advanced, then continue."
    static let pasteManifest = "Paste this into your app's App Manifest page in Slack, then reinstall the app."
    static let copyTokens = "Install the app, then copy its tokens."
    /// The one scope Slack asks the owner to pick by hand, for the token that has to have it.
    static let appTokenScope = "With the connections:write scope"
    /// Said when the code could not be handed to the CLI (it had stopped reading).
    static let notSent = "The code didn't go through. Cancel and try again."

    /// The page to get `gh`, GitHub's own program, from.
    static let getGitHub = URL(string: "https://cli.github.com")!

    /// Why it failed: as the CLI said it.
    static func failure(_ failure: StreamFailure) -> StreamFailure {
        var said = failure
        said.message = Wording.sentence(Wording.capitalised(failure.message))
        return said
    }

    /// What Google was asked for and did not allow: "Gmail wasn't allowed. Sign in again and
    /// tick it." `nil` when it allowed everything.
    static func notAllowed(_ done: SignedIn) -> String? {
        let names = done.missing.map(Wording.capitalised)
        guard !names.isEmpty else { return nil }
        return names.count == 1 ? "\(names[0]) wasn't allowed. Sign in again and tick it."
            : "\(names.formatted(.list(type: .and).locale(Locale(identifier: "en_US")))) weren't allowed. "
                + "Sign in again and tick them."
    }

    static func busyElsewhere(_ other: SignInProvider?) -> String {
        let what = other.map { "A sign-in to \(name($0))" } ?? "Another sign-in"
        return "\(what) is still going. Finish or cancel it first."
    }

    /// The page to open for `link`: only one `TrustedLink` allows (https, on a vendor's own
    /// sign-in host), never anything else a CLI might print.
    static func page(_ link: StreamRun<SignedIn>.Link?) -> URL? {
        link.flatMap { try? TrustedLink.url($0.url) }
    }

    /// A step's own page: Google's console or Slack's apps, checked the same way.
    static func setupPage(_ url: String?) -> URL? {
        url.flatMap { TrustedLink.url($0, on: TrustedLink.setupHosts) }
    }

    /// What quitting during the sign-in to `provider` loses.
    public static func quitDetail(_ provider: SignInProvider) -> String {
        "The sign-in stops, and nothing is saved. You can start it again later."
    }

    /// What was pasted, as the one line the CLI reads: trimmed, and empty when it holds a
    /// line break inside (which the CLI could not take as one line).
    static func line(_ typed: String) -> String {
        let trimmed = typed.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.contains(where: \.isNewline) ? "" : trimmed
    }
}
