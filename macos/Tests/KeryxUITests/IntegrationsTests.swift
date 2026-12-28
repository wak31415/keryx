import AppKit
import Testing
@testable import KeryxKit
import KeryxPreview
@testable import KeryxUI

/// The Integrations screen and the sign-in sheets: what each card connects and
/// disconnects with, what it asks first, and which stage a sheet is in.
@MainActor @Suite struct IntegrationsTests {
    func card(_ id: String, _ report: IntegrationsReport = PreviewData.integrations) -> Integration {
        report.integration(id)!
    }

    func config(_ values: [String: JSONValue]) -> [ConfigRow] {
        PreviewData.config.map { row in
            guard let value = values[row.key] else { return row }
            var row = row
            row.value = value
            row.set = true
            return row
        }
    }

    /// Every account, plugin and sign-in the CLI can name (read from its own tables) has its
    /// service's mark, or a symbol chosen for it that this Mac can draw.
    @Test func everyServiceHasAMarkOrASymbolOfItsOwn() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
        func ids(_ file: String, _ pattern: Regex<(Substring, Substring)>) throws -> [String] {
            let source = try String(contentsOf: root.appendingPathComponent("src/keryx/\(file)"), encoding: .utf8)
            return source.matches(of: pattern).map { String($0.output.1) }
        }
        let accounts = try ids("integrations/accounts.py", #/\bIntegration\(\s*"([^"]+)"/#)
        let plugins = try ids("plugins/__init__.py", #/\bPlugin\(\s*name="([^"]+)"/#)
        #expect(accounts.contains("google") && plugins.contains("slack_report"), "the CLI's tables were read")

        func drawn(_ id: String, mark: String, symbol: String, unknown: String?) {
            if let image = Logo.image(mark) {
                #expect(image.isValid && image.size.width > 0, "\(id)")
            } else {
                #expect(symbol != unknown, "\(id) has only the symbol of an unknown one")
                #expect(NSImage(systemSymbolName: symbol, accessibilityDescription: nil) != nil, "\(id): \(symbol)")
            }
        }
        for id in accounts {
            drawn(id, mark: id, symbol: IntegrationsWording.symbol(id), unknown: IntegrationsWording.symbol(""))
        }
        for id in plugins {
            drawn(id, mark: PluginsWording.service(id), symbol: PluginsWording.symbol(id),
                  unknown: PluginsWording.symbol(""))
        }
        for provider in SignInProvider.allCases {
            drawn(provider.rawValue, mark: provider.rawValue, symbol: SignInSheet.symbol(provider), unknown: nil)
        }
        for id in ["github", "google", "google-drive"] { #expect(Logo.image(id) != nil, "\(id) decodes") }
    }

    @Test func catalogHasEveryState() {
        let ids = Set(ScreenCatalog.entries().map(\.id))
        for id in ["integrations-populated", "integrations-connected", "integrations-partial", "integrations-failure",
                   "integrations-error", "window-integrations", "signin-claude-browser", "signin-claude-code",
                   "signin-claude-checking", "signin-codex-code", "signin-github-code", "signin-github-not-installed",
                   "signin-google-question", "signin-google-steps", "signin-google-steps-work",
                   "signin-google-file-chosen", "signin-google-browser", "signin-google-wrong-account",
                   "signin-google-missing", "signin-slack-question", "signin-slack-tokens", "signin-slack-bad-token",
                   "signin-slack-manifest", "signin-refused-link", "signin-failed", "signin-cancelling", "signin-busy"] {
            #expect(ids.contains(id), "missing \(id)")
        }
    }

    // MARK: - Connecting and disconnecting

    @Test func eachCardConnectsItsOwnWay() {
        func connect(_ id: String, _ rows: [ConfigRow]? = PreviewData.config) -> IntegrationConnect? {
            IntegrationsWording.connect(card(id), config: rows)
        }
        #expect(connect("google") == .signIn(.google))
        #expect(connect("slack") == .signIn(.slack))
        #expect(connect("openai-admin") == .secret(card("openai-admin").secrets[0]))
        // Bug reports are published, so they are asked about first; GitHub's sign-in is what is left.
        #expect(connect("github") == .issueReports)
        #expect(connect("github", nil) == .issueReports, "asked until the settings say it was answered")
        #expect(connect("github", config(["ISSUE_REPORTING": .bool(true)])) == .signIn(.github))
        // Nowhere to file from: nothing the app can do.
        var none = card("github")
        none.signin = nil
        #expect(IntegrationsWording.connect(none, config: PreviewData.config) == nil)
    }

    @Test func disconnectUnsetsTheCardsSettingsAndSignsOut() {
        #expect(IntegrationsWording.disconnect(card("google"))
            == IntegrationDisconnect(unset: ["GOOGLE_WORKSPACE_MCP", "USER_GOOGLE_EMAIL"], signOut: .google))
        #expect(IntegrationsWording.disconnect(card("slack")) == IntegrationDisconnect(unset: [], signOut: .slack))
        #expect(IntegrationsWording.disconnect(card("openai-admin"))
            == IntegrationDisconnect(unset: ["OPENAI_ADMIN_KEY"], signOut: nil))
        // Turning reports off keeps a repository of the owner's choosing.
        #expect(IntegrationsWording.disconnect(card("github"))
            == IntegrationDisconnect(unset: ["ISSUE_REPORTING"], signOut: nil))
    }

    @Test func disconnectIsOfferedWhenSomethingIsStored() {
        #expect(IntegrationsWording.canDisconnect(card("slack"), config: nil), "it is connected")
        #expect(!IntegrationsWording.canDisconnect(card("openai-admin"), config: PreviewData.config))
        #expect(!IntegrationsWording.canDisconnect(card("google"), config: PreviewData.config))
        #expect(!IntegrationsWording.canDisconnect(card("google"), config: nil), "unknown until the settings are read")
        // Turned on, and not signed in: half there, so it can be undone.
        #expect(IntegrationsWording.canDisconnect(card("google"), config: config(["GOOGLE_WORKSPACE_MCP": .bool(true)])))
        // A stored false is off, however set the row is.
        let off = config(["ISSUE_REPORTING": .bool(false), "ISSUE_REPO": .string("ada/keryx")])
        #expect(!IntegrationsWording.canDisconnect(card("github"), config: off))
        #expect(IntegrationsWording.canDisconnect(card("github"), config: config(["ISSUE_REPORTING": .bool(true)])))
    }

    @Test func bugReportsAreReadFromTheSettings() {
        #expect(IntegrationsWording.issueReportsOn(nil) == nil)
        #expect(IntegrationsWording.issueReportsOn(PreviewData.config) == false)
        #expect(IntegrationsWording.issueReportsOn(config(["ISSUE_REPORTING": .bool(true)])) == true)
    }

    // MARK: - Words

    /// Every setting Integrations owns is edited there: a key, a row under its account, or
    /// what a sign-in fills in.
    @Test func integrationsShowsEverySettingOfItsOwn() {
        let owned = PreviewData.config.filter { $0.screen == SidebarItem.integrations.rawValue }.map(\.key)
        #expect(!owned.isEmpty)
        #expect(Set(owned).subtracting(IntegrationsView.keys).sorted() == [])
        let secrets = PreviewData.integrations.integrations.flatMap(\.secrets).map(\.key)
        #expect(Set(secrets).isSubset(of: IntegrationsView.keys))
    }

    @Test func anAccountShowsItsSettingOnceConnected() {
        for (id, key) in [("google", "GOOGLE_WORKSPACE_MCP"), ("github", "ISSUE_REPO")] {
            var integration = card(id)
            #expect(IntegrationsWording.settingKeys(integration).isEmpty, "\(id)")
            integration.connected = true
            #expect(IntegrationsWording.settingKeys(integration) == [key])
        }
        #expect(IntegrationsWording.settingKeys(card("slack")).isEmpty)
    }

    @Test func anAccountIsNamedByWhoItIs() {
        #expect(IntegrationsWording.account(card("slack")) == "Acme")
        #expect(IntegrationsWording.account(card("google")) == nil)
        #expect(IntegrationsWording.change(card("slack")) == "Change Permissions…")
        #expect(IntegrationsWording.change(card("google")) == "Sign In Again…")
        #expect(IntegrationsWording.change(card("openai-admin")) == "Change Key…")
        #expect(IntegrationsWording.removal(card("slack")) == "Disconnect…")
        #expect(IntegrationsWording.removal(card("github")) == "Turn Off…")
    }

    @Test func disconnectSaysWhatStops() {
        let slack = IntegrationsWording.disconnectQuestion(card("slack"), plugins: PreviewData.plugins)
        #expect(slack.title == "Disconnect Slack?" && slack.button == "Disconnect")
        #expect(slack.message.hasPrefix("Your app stays in Slack until you delete it there."))
        #expect(slack.message.contains("Slack reports") && slack.message.hasSuffix("until you connect it again."))
        let github = IntegrationsWording.disconnectQuestion(card("github"), plugins: PreviewData.plugins)
        #expect(github.title == "Turn Off Bug Reports?" && github.button == "Turn Off")
        // Never connected, it stops nothing.
        #expect(IntegrationsWording.disconnectQuestion(card("google"), plugins: PreviewData.plugins).message.isEmpty)
        #expect(IntegrationsWording.stopsWorking(["check_email"], plugins: PreviewData.plugins)
            == "The Email answers tool stops working until you connect it again.")
    }

    @Test func turningOnBugReportsSaysTheyArePublic() {
        #expect(IntegrationsWording.issueReportsQuestion.message.contains("where anyone can read them"))
    }

    // MARK: - What Google and Slack ask first

    @Test func googlesClientIsAFileOrAnIDWithItsSecret() throws {
        var form = GoogleForm(PreviewData.googleSetup)
        #expect(form.needsClient && form.options == nil)
        #expect(form.chosen?.recommended == true, "the recommended answer is chosen to begin with")
        #expect(!form.steps.isEmpty && !form.warnsUnverified)
        form.clientID = "123.apps.googleusercontent.com"
        #expect(form.options == nil, "an ID with no secret")
        form.secret = " s3cret\n"
        #expect(form.options == SignInOptions(clientID: "123.apps.googleusercontent.com", secrets: ["s3cret"]))
        form.file = "/Users/you/Downloads/client.json"
        #expect(form.options == SignInOptions(clientFile: "/Users/you/Downloads/client.json"))
        form.answer = try #require(PreviewData.googleSetup.client.answers.last).id
        #expect(form.warnsUnverified, "Google has not looked at a published app of the owner's")

        // One is saved: nothing is asked, until it is refused.
        var saved = PreviewData.googleSetup
        saved.clientSaved = true
        var again = GoogleForm(saved)
        #expect(!again.needsClient && again.options == SignInOptions())
        again.replacing = true
        #expect(again.needsClient && again.options == nil)
    }

    @Test func slackAsksOnlyForTheTokensItLacks() {
        var form = SlackForm(PreviewData.slackSetupAll)
        #expect(form.ticked.isEmpty && !form.adds && form.isUnchanged)
        form.ticked = ["send", "requests", "read"]
        #expect(form.allow == ["requests", "read", "send"], "in the order the boxes are shown")
        #expect(form.adds && form.needsSlack)
        #expect(form.pages.map(\.title) == ["Basic Information", "OAuth & Permissions"], "each of Slack's pages once")
        #expect(form.pages.map { $0.tokens.map(\.id) } == [["app"], ["user", "bot"]])
        #expect(form.options == nil)
        form.tokens = ["app": "xapp-1", "user": "xoxp-1", "bot": " xoxb-1 "]
        #expect(form.options == SignInOptions(allow: ["requests", "read", "send"], secrets: ["xapp-1", "xoxp-1", "xoxb-1"]))
    }

    @Test func takingAPermissionAwayNeedsNothingFromSlack() {
        var setup = PreviewData.slackSetupAll
        setup.connected = true
        for index in setup.permissions.indices { setup.permissions[index].ticked = true }
        for index in setup.tokens.indices { setup.tokens[index].saved = true }
        var form = SlackForm(setup)
        #expect(form.isUnchanged && !form.needsSlack)
        form.ticked = ["requests"]
        #expect(!form.isUnchanged && !form.adds && !form.needsSlack && form.manifest == nil)
        #expect(form.options == SignInOptions(allow: ["requests"], secrets: []))
    }

    // MARK: - Sign-in stages

    typealias Link = StreamRun<SignedIn>.Link

    func stage(_ kind: SignInProvider, _ phase: StreamRun<SignedIn>.Phase?, signingIn: SignInProvider? = nil,
               startedHere: Bool = true, sent: Bool = false) -> SignInStage {
        SignInStage.of(kind, phase: phase, signingIn: signingIn ?? kind, startedHere: startedHere, sent: sent)
    }

    @Test func aSheetIsReadyUntilItsRunStarts() {
        #expect(stage(.claude, nil) == .ready)
        #expect(stage(.claude, nil, startedHere: false) == .ready)
        // A run of its own kind that this sheet did not start and that has ended is not its.
        #expect(stage(.claude, .failed("old"), startedHere: false) == .ready)
        #expect(stage(.claude, .finished(SignedIn(name: "claude", message: "ok")), startedHere: false) == .ready)
    }

    @Test func anotherSignInHoldsTheRun() {
        let link = Link(url: "https://auth.openai.com/codex/device", code: "K7QF")
        #expect(stage(.claude, .running(.init(link: link)), signingIn: .codex, startedHere: false)
            == .busyElsewhere(.codex))
        #expect(stage(.claude, .cancelling, signingIn: .codex, startedHere: false) == .busyElsewhere(.codex))
        // The same kind, still running, is picked up again by a sheet opened later.
        #expect(stage(.codex, .running(.init(link: link)), startedHere: false) == .deviceCode(link))
    }

    @Test func claudeAsksForItsCodeOnlyOnceTheCLIDoes() {
        let link = Link(url: "https://claude.com/cai/oauth/authorize?state=x")
        #expect(stage(.claude, .running(.init(message: "Starting…"))) == .starting)
        #expect(stage(.claude, .running(.init(link: link))) == .browser(link))
        #expect(stage(.claude, .running(.init(link: link, wantsCode: true))) == .wantsCode(link))
        #expect(stage(.claude, .running(.init(link: link)), sent: true) == .checking)
    }

    @Test func aBrowserSignInWaitsForItsPage() {
        let link = Link(url: "https://accounts.google.com/o/oauth2/auth")
        #expect(stage(.google, .running(.init())) == .starting)
        #expect(stage(.google, .running(.init(link: link))) == .browser(link))
        let code = Link(url: "https://github.com/login/device", code: "7D2F-91AC")
        #expect(stage(.github, .running(.init(link: code))) == .deviceCode(code))
    }

    @Test func endingsAreTheirOwnStages() {
        let done = SignedIn(name: "codex", message: "Signed in to Codex with ChatGPT.")
        #expect(stage(.codex, .finished(done)) == .finished(done))
        #expect(stage(.codex, .failed("Codex's sign-in did not finish")) == .failed("Codex's sign-in did not finish"))
        #expect(stage(.codex, .cancelling) == .cancelling)
        #expect(!SignInStage.cancelling.isRunning)
        #expect(SignInStage.checking.isRunning)
        #expect(SignInWording.notAllowed(done) == nil)
        #expect(SignInWording.notAllowed(SignedIn(name: "google", message: "", missing: ["gmail"]))
            == "Gmail wasn't allowed. Sign in again and tick it.")
        #expect(SignInWording.notAllowed(SignedIn(name: "google", message: "", missing: ["gmail", "drive"]))
            == "Gmail and Drive weren't allowed. Sign in again and tick them.")
    }

    @Test func onlyATrustedPageIsOpened() {
        #expect(SignInWording.page(Link(url: "https://accounts.google.com/o/oauth2/auth"))?.host
            == "accounts.google.com")
        #expect(SignInWording.page(Link(url: "https://auth.openai.com/codex/device", code: "K7QF"))?.host
            == "auth.openai.com")
        #expect(SignInWording.page(Link(url: "https://auth.openai.com.example.net/codex/device")) == nil,
                "a lookalike host")
        #expect(SignInWording.page(Link(url: "https://example.com/oauth")) == nil)
        #expect(SignInWording.page(Link(url: "http://accounts.google.com/")) == nil)
        #expect(SignInWording.page(Link(url: "file:///etc/passwd")) == nil)
        #expect(SignInWording.page(Link(url: "javascript:alert(1)")) == nil)
        #expect(SignInWording.page(nil) == nil)
    }

    @Test func aStepOpensOnlyGooglesConsoleOrSlacksApps() throws {
        for answer in PreviewData.googleSetup.client.answers {
            for page in answer.steps.compactMap(\.url) {
                #expect(SignInWording.setupPage(page) != nil, "\(page)")
            }
        }
        #expect(SignInWording.setupPage(PreviewData.slackSetupAll.url)?.host == "api.slack.com")
        #expect(SignInWording.setupPage("https://api.slack.com.example.net/apps") == nil)
        #expect(SignInWording.setupPage("https://example.com/") == nil)
        #expect(SignInWording.setupPage(nil) == nil)
    }

    @Test func whatIsPastedGoesAsOneLine() {
        #expect(SignInWording.line("  abc#def \n") == "abc#def")
        #expect(SignInWording.line("http://localhost:1/?code=c&state=s") == "http://localhost:1/?code=c&state=s")
        #expect(SignInWording.line("one\ntwo") == "", "two lines are not one")
        #expect(SignInWording.line("   ") == "")
    }

    @Test func theSignInsHaveTheirNames() {
        #expect(SignInProvider.allCases.map(SignInWording.name) == ["Claude", "Codex", "Google", "Slack", "GitHub"])
        #expect(SignInWording.title(.google) == "Connect Google")
        #expect(SignInWording.busyElsewhere(.codex) == "A sign-in to Codex is still going. Finish or cancel it first.")
    }

    // MARK: - Quitting

    @Test func quittingDuringASignInAsksFirst() {
        func ask(_ name: String?, _ detail: String? = nil, downloading: Bool = false) -> Quitting.Question? {
            Quitting.question(downloading: downloading, settingUpVoice: false, signingIn: name, signInDetail: detail,
                              assistant: "Lyra")
        }
        #expect(ask(nil) == nil)
        let alone = ask("Claude", SignInWording.quitDetail(.claude))
        #expect(alone?.message == "A sign-in to Claude is still going. Quit anyway?")
        #expect(alone?.detail == "The sign-in stops, and nothing is saved. You can start it again later.")
        // Signing in to Google turns nothing on: a sign-in stopped half way keeps nothing.
        #expect(SignInWording.quitDetail(.google) == SignInWording.quitDetail(.claude))
        // With something else under way, one question names both.
        let both = ask("Google", downloading: true)
        #expect(both?.message == "A model is downloading and a sign-in to Google is still going. Quit anyway?")
        #expect(both?.detail == "Both stop. The download picks up where it left off, and the sign-in to Google "
            + "can be started again later.")
    }
}
