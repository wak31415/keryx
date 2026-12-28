import KeryxKit
import KeryxUI
import SwiftUI

extension ScreenCatalog {
    /// The Integrations section and the sign-in sheets: the accounts as a sandbox has them
    /// (Slack connected, the rest not), all connected, two half done, a change that failed, a
    /// list that failed to load, and the window; then each sign-in sheet in each of its stages.
    @MainActor static var integrationsEntries: [Entry] {
        let screen = CGSize(width: 720, height: 460)
        let switchedOn: [String: JSONValue] = ["ISSUE_REPORTING": .bool(true), "GOOGLE_WORKSPACE_MCP": .bool(true)]
        return [
            Entry("integrations-populated", size: screen) {
                IntegrationsView().environment(AppModel.preview())
            },
            Entry("integrations-connected", size: screen) {
                IntegrationsView().environment(AppModel.preview(client: PreviewClient(
                    config: .success(storing(switchedOn)), integrations: .success(allConnected))))
            },
            Entry("integrations-partial", size: screen) {
                IntegrationsView().environment(AppModel.preview(client: PreviewClient(
                    config: .success(storing(switchedOn)), integrations: .success(halfConnected))))
            },
            Entry("integrations-failure", size: CGSize(width: 720, height: 560)) {
                IntegrationsView(failures: ["google": StreamFailure("Google wasn't disconnected.",
                                                                     detail: "could not write config.toml (Permission denied)")])
                    .environment(AppModel.preview())
            },
            Entry("integrations-error", size: CGSize(width: 720, height: 420)) {
                IntegrationsView().environment(AppModel.preview(client: PreviewClient(
                    integrations: .failure(.timedOut(command: "keryx integrations --json")))))
            },
            Entry("window-integrations", size: windowSize) {
                RootView().environment(windowModel(on: .integrations))
            },
        ] + signInEntries
    }

    /// Each sign-in sheet in each stage, its run already where the stage is.
    @MainActor static var signInEntries: [Entry] {
        let short = CGSize(width: 480, height: 230)
        let tall = CGSize(width: 480, height: 300)
        let codex = StreamEvent<SignedIn>.open(url: "https://auth.openai.com/codex/device", code: "K7QF-2MXRA")
        return [
            Entry("signin-claude-browser", size: short) {
                sheet(SignInSheet(kind: .claude, startedHere: true), signingIn(.claude, .holding([claudeOpen])))
            },
            Entry("signin-claude-code", size: tall) {
                sheet(SignInSheet(kind: .claude, startedHere: true),
                      signingIn(.claude, .holding([claudeOpen, .code])))
            },
            Entry("signin-claude-checking", size: short) {
                sheet(SignInSheet(kind: .claude, startedHere: true, sent: true),
                      signingIn(.claude, .holding([claudeOpen])))
            },
            Entry("signin-codex-code", size: tall) {
                sheet(SignInSheet(kind: .codex, startedHere: true), signingIn(.codex, .holding([codex])))
            },
            Entry("signin-github-code", size: tall) {
                sheet(SignInSheet(kind: .github, startedHere: true), signingIn(.github, .holding([
                    .open(url: "https://github.com/login/device", code: "7D2F-91AC")])))
            },
            Entry("signin-github-not-installed", size: short) {
                sheet(SignInSheet(kind: .github, startedHere: true), signingIn(.github, .events([
                    .error(StreamFailure("The GitHub command-line tool is not installed.", reason: "not_installed"))])))
            },
            Entry("signin-google-question", size: tall) {
                sheet(SignInSheet(kind: .google, startedHere: false, google: GoogleForm(PreviewData.googleSetup)),
                      AppModel.preview())
            },
            Entry("signin-google-steps", size: CGSize(width: 480, height: 520)) {
                sheet(SignInSheet(kind: .google, startedHere: false, google: answered(nil)), AppModel.preview())
            },
            Entry("signin-google-steps-work", size: CGSize(width: 480, height: 620)) {
                sheet(SignInSheet(kind: .google, startedHere: false,
                                  google: answered(PreviewData.googleSetup.client.answers.last?.id)), AppModel.preview())
            },
            Entry("signin-google-file-chosen", size: CGSize(width: 480, height: 460)) {
                sheet(SignInSheet(kind: .google, startedHere: false,
                                  google: answered(nil, file: "/Users/you/Downloads/client_secret_example.json")),
                      AppModel.preview())
            },
            Entry("signin-google-browser", size: short) {
                sheet(SignInSheet(kind: .google, startedHere: true), signingIn(.google, .holding([googleOpen])))
            },
            Entry("signin-google-wrong-account", size: short) {
                sheet(SignInSheet(kind: .google, startedHere: true), signingIn(.google, .events([
                    googleOpen, .error(StreamFailure(
                        "You signed in as you@example.org, but Keryx uses you@example.com. Nothing was saved.",
                        reason: "wrong_account", account: "you@example.org"))])))
            },
            Entry("signin-google-missing", size: short) {
                sheet(SignInSheet(kind: .google, startedHere: true), signingIn(.google, .events([
                    googleOpen, .done(SignedIn(name: "google", message: "Signed in to Google as you@example.com.",
                                               account: "you@example.com", missing: ["gmail"]))])))
            },
            Entry("signin-slack-question", size: tall) {
                sheet(SignInSheet(kind: .slack, startedHere: false, slack: SlackForm(PreviewData.slackSetup)),
                      AppModel.preview())
            },
            Entry("signin-slack-tokens", size: CGSize(width: 480, height: 560)) {
                sheet(SignInSheet(kind: .slack, startedHere: false, slack: slackTokens), AppModel.preview())
            },
            Entry("signin-slack-bad-token", size: CGSize(width: 480, height: 600)) {
                sheet(SignInSheet(kind: .slack, startedHere: true, slack: slackTokens),
                      signingIn(.slack, .events([.error(StreamFailure(
                          "Slack refused the bot token. Nothing was saved.", reason: "bad_token", token: "bot"))])))
            },
            Entry("signin-slack-manifest", size: short) {
                sheet(SignInSheet(kind: .slack, startedHere: true), signingIn(.slack, .events([
                    .done(SignedIn(name: "slack", message: "Slack is connected to Acme.", account: "Acme",
                                   manifest: "{}", url: "https://api.slack.com/apps"))])))
            },
            Entry("signin-refused-link", size: tall) {
                sheet(SignInSheet(kind: .codex, startedHere: true), signingIn(.codex, .holding([
                    .open(url: "https://auth.openai.com.example.net/codex/device", code: "K7QF-2MXRA")])))
            },
            Entry("signin-failed", size: short) {
                sheet(SignInSheet(kind: .claude, startedHere: true),
                      signingIn(.claude, .events([claudeOpen, .code,
                                                  .error("Claude did not accept that code; start the sign-in again.")])))
            },
            Entry("signin-cancelling", size: short) {
                sheet(SignInSheet(kind: .google, startedHere: true),
                      signingIn(.google, .slowToStop([googleOpen]), cancel: true))
            },
            Entry("signin-busy", size: CGSize(width: 480, height: 180)) {
                sheet(SignInSheet(kind: .claude), signingIn(.codex, .holding([codex])))
            },
        ]
    }

    private static let claudeOpen = StreamEvent<SignedIn>.open(
        url: "https://claude.com/cai/oauth/authorize?code=true&client_id=example&code_challenge=example&state=example",
        code: nil)
    private static let googleOpen = StreamEvent<SignedIn>.open(
        url: "https://accounts.google.com/o/oauth2/auth?response_type=code&state=example", code: nil)

    /// A sheet as it is presented: its model, and a browser that opens nothing.
    @MainActor private static func sheet(_ view: SignInSheet, _ model: AppModel) -> some View {
        view
            .environment(model)
            .environment(\.openURL, OpenURLAction { _ in .handled })
            .frame(maxHeight: .infinity, alignment: .top)
    }

    /// A model whose sign-in to `kind` follows `script`, left where the script leaves it
    /// (and asked to stop, with `cancel`).
    @MainActor private static func signingIn(_ kind: SignInProvider, _ script: PreviewClient.Script<SignedIn>,
                                             cancel: Bool = false) -> AppModel {
        let model = AppModel.preview(client: PreviewClient(signIn: script))
        model.signIn(kind)
        // The events land on the next turns of the main actor.
        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.1))
        if cancel { model.signInRun.cancel() }
        return model
    }

    /// The preview's settings with `values` stored.
    private static func storing(_ values: [String: JSONValue]) -> [ConfigRow] {
        PreviewData.config.map { row in
            guard let value = values[row.key] else { return row }
            var row = row
            row.value = value
            row.set = true
            return row
        }
    }

    /// Every account connected.
    private static var allConnected: IntegrationsReport {
        var report = PreviewData.integrations
        report.integrations = report.integrations.map { integration in
            var integration = integration
            integration.connected = true
            integration.why = nil
            if integration.id == "google" {
                integration.accounts = [IntegrationAccount(name: "you@example.com", title: "you@example.com", grants: [])]
            }
            integration.secrets = integration.secrets.map { secret in
                var secret = secret
                secret.set = true
                return secret
            }
            return integration
        }
        return report
    }

    /// Google's question answered (`answer`, else the one recommended), its steps on screen.
    private static func answered(_ answer: String?, file: String? = nil) -> GoogleForm {
        var form = GoogleForm(PreviewData.googleSetup)
        if let answer { form.answer = answer }
        form.answered = true
        form.file = file
        return form
    }

    /// Every box ticked, and the tokens that takes asked for.
    private static var slackTokens: SlackForm {
        var form = SlackForm(PreviewData.slackSetupAll)
        form.answered = true
        return form
    }

    /// Google signed in for email alone, by an older Keryx; bug reports on, and GitHub signed out.
    private static var halfConnected: IntegrationsReport {
        var report = PreviewData.integrations
        report.integrations = report.integrations.map { integration in
            var integration = integration
            switch integration.id {
            case "google": integration.why = "Only email is connected. Sign in again to add Calendar and Drive."
            case "github": integration.why = "Not signed in to GitHub."
            default: break
            }
            return integration
        }
        return report
    }

    /// The whole window, on `item`.
    @MainActor private static func windowModel(on item: SidebarItem) -> AppModel {
        let model = AppModel.preview()
        model.selection = item
        return model
    }
}
