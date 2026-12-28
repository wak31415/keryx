import AppKit
import KeryxKit
import SwiftUI
import UniformTypeIdentifiers

/// Signs in to an account without a terminal: `keryx auth login NAME --json`, run in
/// `AppModel.signInRun`.
///
/// Claude, Codex and GitHub start as the sheet opens. Google first asks which account it is
/// for and takes the client the owner makes once, unless one is saved; Slack asks what Keryx
/// may do there and takes the tokens that needs. Both questions, and what each step says,
/// are the CLI's own (`--describe`).
///
/// A page the CLI hands over is opened once, when it arrives. One sign-in runs at a time
/// whichever it is; closing the sheet stops it, since nothing else could finish it. A sheet
/// with nothing left to say closes itself once the sign-in is done.
public struct SignInSheet: View {
    let kind: SignInProvider

    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @State private var startedHere: Bool
    @State private var sent: Bool
    @State private var code = ""
    @State private var opened: String?
    /// The code could not be handed to the CLI.
    @State private var notSent = false
    @State private var google: GoogleForm?
    @State private var slack: SlackForm?
    /// The CLI is being asked what to show.
    @State private var reading = false
    @State private var unread: StreamFailure?

    public init(kind: SignInProvider) {
        self.init(kind: kind, startedHere: false)
    }

    /// The catalog's: a sheet attached to the run its model holds (`startedHere`), or with
    /// its questions already read and partly answered.
    package init(kind: SignInProvider, startedHere: Bool, sent: Bool = false,
                 google: GoogleForm? = nil, slack: SlackForm? = nil) {
        self.kind = kind
        _startedHere = State(initialValue: startedHere)
        _sent = State(initialValue: sent)
        _google = State(initialValue: google)
        _slack = State(initialValue: slack)
    }

    private var stage: SignInStage {
        SignInStage.of(kind, phase: model.signInRun.phase, signingIn: model.signingIn,
                       startedHere: startedHere, sent: sent)
    }

    public var body: some View {
        let stage = stage
        VStack(alignment: .leading, spacing: 0) {
            header
            Form {
                content(stage)
            }
            .formStyle(.grouped)
            .scrollContentBackground(.hidden)
            .scrollDisabled(true)
            .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 8) {
                Spacer()
                buttons(stage)
            }
            .padding([.horizontal, .bottom], 20)
        }
        .frame(width: 480)
        .task { await begin() }
        .onChange(of: stage) { _, stage in moved(to: stage) }
        .onDisappear {
            if self.stage.isRunning { model.signInRun.cancel() }
        }
    }

    private var header: some View {
        HStack(spacing: 12) {
            ServiceTile(id: kind.rawValue, symbol: Self.symbol(kind), tint: Self.tint(kind))
            Text(SignInWording.title(kind))
                .font(.headline)
        }
        .padding([.horizontal, .top], 20)
    }

    // MARK: - Content

    @ViewBuilder private func content(_ stage: SignInStage) -> some View {
        switch stage {
        case .ready:
            form(nil)
        case let .busyElsewhere(other):
            Section { Text(SignInWording.busyElsewhere(other)) }
        case .starting, .checking, .cancelling:
            Section { waiting(stage, link: nil) }
        case let .browser(link):
            Section {
                waiting(stage, link: link)
                if google?.needsClient == true, google?.warnsUnverified == true {
                    Text(SignInWording.unverified)
                }
            }
        case let .deviceCode(link):
            Section {
                if SignInWording.page(link) != nil, let code = link.code {
                    LabeledContent(SignInWording.deviceCodeLead) {
                        HStack(spacing: 12) {
                            Text(code)
                                .font(.system(.title2, design: .monospaced).weight(.semibold))
                                .foregroundStyle(.primary)
                                .textSelection(.enabled)
                            Button("Copy") { Self.copy(code) }
                                .accessibilityLabel("Copy Code")
                        }
                    }
                }
                waiting(stage, link: link)
            }
        case .wantsCode:
            Section {
                TextField("Code", text: $code, prompt: Text(SignInWording.codePrompt))
                    .onSubmit(sendCode)
                if notSent { problem(SignInWording.notSent) }
            }
        case let .failed(failure):
            if asksAgain(failure) {
                form(failure)
            } else {
                Section { ErrorText(SignInWording.failure(failure)) }
            }
        case let .finished(done):
            finished(done)
        }
    }

    /// What is asked before a sign-in starts, with why the last one failed.
    @ViewBuilder private func form(_ failure: StreamFailure?) -> some View {
        if let unread {
            Section { ErrorText(unread) }
        } else if let form = Binding($google), form.wrappedValue.needsClient {
            if let failure { Section { ErrorText(SignInWording.failure(failure)) } }
            GoogleQuestions(form: form)
        } else if let form = Binding($slack) {
            if let failure, failure.token == nil { Section { ErrorText(SignInWording.failure(failure)) } }
            SlackQuestions(form: form, refused: failure)
        } else {
            Section { waiting(.starting, link: nil) }
        }
    }

    @ViewBuilder private func finished(_ done: SignedIn) -> some View {
        Section {
            if let text = SignInWording.notAllowed(done) {
                Text(text)
            } else if let manifest = done.manifest {
                ManifestRow(manifest: manifest, url: done.url)
            } else {
                Text(done.message)
            }
        }
    }

    /// The spinner, and the page again for a browser that did not open it — or, for a page
    /// `TrustedLink` refuses, that it was not opened.
    @ViewBuilder private func waiting(_ stage: SignInStage, link: StreamRun<SignedIn>.Link?) -> some View {
        if let link, SignInWording.page(link) == nil {
            ErrorText(StreamFailure(TrustedLink.refusal))
        } else {
            LabeledContent {
                if let page = SignInWording.page(link) {
                    Button("Open Again") { openURL(page) }
                }
            } label: {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text(SignInWording.waiting(stage))
                }
            }
        }
    }

    private func problem(_ text: String) -> some View {
        Text(text)
            .font(.callout)
            .problemStyle()
            .fixedSize(horizontal: false, vertical: true)
    }

    // MARK: - Buttons

    @ViewBuilder private func buttons(_ stage: SignInStage) -> some View {
        switch stage {
        case .ready:
            formButtons
        case let .busyElsewhere(other):
            cancel
            Button(other.map { "Stop \(SignInWording.name($0)) Sign-In" } ?? "Stop Other Sign-In") {
                model.signInRun.cancel()
            }
            .disabled(!model.signInRun.isRunning)
        case .wantsCode:
            cancel
            Button("Sign In", action: sendCode)
                .keyboardShortcut(.defaultAction)
                .disabled(SignInWording.line(code).isEmpty || notSent)
        case .starting, .browser, .deviceCode, .checking, .cancelling:
            cancel
        case let .failed(failure):
            if asksAgain(failure) {
                formButtons
            } else {
                cancel
                if failure.reason == "not_installed" {
                    Button("Get GitHub CLI…") { openURL(SignInWording.getGitHub) }
                }
                if let account = failure.account {
                    Button("Use \(account)") { start(SignInOptions(account: account)) }
                }
                Button("Try Again") { start(google?.options ?? SignInOptions()) }
                    .keyboardShortcut(.defaultAction)
            }
        case let .finished(done):
            if SignInWording.notAllowed(done) != nil {
                Button("Close") { close() }
                    .keyboardShortcut(.cancelAction)
                Button("Sign In Again") { start(SignInOptions()) }
                    .keyboardShortcut(.defaultAction)
            } else {
                Button("Done") { close() }
                    .keyboardShortcut(.defaultAction)
            }
        }
    }

    private var cancel: some View {
        Button("Cancel", role: .cancel) { close() }
            .keyboardShortcut(.cancelAction)
    }

    @ViewBuilder private var formButtons: some View {
        if reading { ProgressView().controlSize(.small) }
        cancel
        if let google, google.needsClient {
            if google.answered {
                Button("Back") { self.google?.answered = false }
                Button("Sign In") { if let options = google.options { start(options) } }
                    .keyboardShortcut(.defaultAction)
                    .disabled(google.options == nil)
            } else {
                Button("Continue") { self.google?.answered = true }
                    .keyboardShortcut(.defaultAction)
            }
        } else if let slack {
            if slack.answered {
                Button("Back") { self.slack?.answered = false }
                Button("Connect") { if let options = slack.options { start(options) } }
                    .keyboardShortcut(.defaultAction)
                    .disabled(slack.options == nil)
            } else {
                Button("Continue") { Task { await allow(slack) } }
                    .keyboardShortcut(.defaultAction)
                    .disabled(reading)
            }
        } else if unread != nil {
            Button("Try Again") { Task { await begin() } }
                .keyboardShortcut(.defaultAction)
        }
    }

    // MARK: - Actions

    /// Starts the sign-in, or reads what is asked first; nothing while another one is going
    /// (`moved(to:)` comes back here once it has ended).
    private func begin() async {
        guard stage == .ready, !startedHere, !reading, google == nil, slack == nil else { return }
        unread = nil
        switch kind {
        case .claude, .codex, .github:
            start(SignInOptions())
        case .google:
            guard let setup = await read({ await model.googleSetup() }) else { return }
            google = GoogleForm(setup)
            if setup.clientSaved { start(SignInOptions()) }
        case .slack:
            guard let setup = await read({ await model.slackSetup() }) else { return }
            slack = SlackForm(setup)
        }
    }

    /// Slack's answer: the tokens it takes are asked for next, and with none to ask for it
    /// is saved at once.
    private func allow(_ form: SlackForm) async {
        guard let setup = await read({ await model.slackSetup(allow: form.allow) }) else { return }
        slack?.setup = setup
        guard let slack else { return }
        if slack.needsSlack {
            self.slack?.answered = true
        } else if slack.isUnchanged {
            close()
        } else if let options = slack.options {
            start(options)
        }
    }

    private func read<Setup>(_ ask: () async -> Result<Setup, KeryxError>) async -> Setup? {
        reading = true
        defer { reading = false }
        switch await ask() {
        case let .success(setup):
            return setup
        case let .failure(error):
            unread = StreamFailure(error)
            return nil
        }
    }

    private func start(_ options: SignInOptions) {
        guard !model.signInRun.isBusy else { return }
        sent = false
        notSent = false
        code = ""
        opened = nil
        model.signInRun.dismiss()
        if model.signIn(kind, options: options) { startedHere = true }
    }

    private func moved(to stage: SignInStage) {
        if let url = stage.link?.url, url != opened {
            opened = url
            if let page = SignInWording.page(stage.link) { openURL(page) }
        }
        switch stage {
        case .ready:
            Task { await begin() }
        case let .failed(failure) where failure.reason == "no_client" || failure.reason == "bad_client":
            google?.replacing = true
        case let .finished(done) where SignInWording.notAllowed(done) == nil && done.manifest == nil:
            close()
        default:
            break
        }
    }

    /// The failure is about what was typed or chosen here, so the questions stay up.
    private func asksAgain(_ failure: StreamFailure) -> Bool {
        kind == .slack || failure.reason == "no_client" || failure.reason == "bad_client"
    }

    /// Claude's code, as one line, to the CLI's stdin; the field is emptied as it goes.
    private func sendCode() {
        let line = SignInWording.line(code)
        guard !line.isEmpty, !notSent else { return }
        code = ""
        if model.signInRun.send(line) { sent = true } else { notSent = true }
    }

    /// Closing stops a run still going (`onDisappear`).
    private func close() {
        if startedHere, !model.signInRun.isBusy { model.signInRun.dismiss() }
        dismiss()
    }

    static func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }

    /// The tile's symbol for a coding agent: neither Anthropic nor OpenAI lets an app show its
    /// mark without asking first (`Logo`).
    static let agentSymbol = "chevron.left.forwardslash.chevron.right"

    static func symbol(_ kind: SignInProvider) -> String {
        kind == .slack ? IntegrationsWording.symbol("slack") : agentSymbol
    }

    static func tint(_ kind: SignInProvider) -> Color {
        kind == .slack ? IntegrationsWording.tint("slack") : .indigo
    }
}

/// Which Google account it is for, then how its client is made and where it goes.
private struct GoogleQuestions: View {
    @Binding var form: GoogleForm

    @Environment(\.openURL) private var openURL

    var body: some View {
        if !form.answered {
            Section(form.setup.client.question) {
                Picker(form.setup.client.question, selection: $form.answer) {
                    ForEach(form.setup.client.answers) { Text($0.title).tag($0.id) }
                }
                .pickerStyle(.radioGroup)
                .labelsHidden()
            }
        } else {
            Section {
                ForEach(Array(form.steps.enumerated()), id: \.offset) { number, step in
                    LabeledContent {
                        if let page = SignInWording.setupPage(step.url) {
                            Button("Open") { openURL(page) }
                        }
                    } label: {
                        Text("\(number + 1). \(step.title ?? "")")
                    }
                    .help(step.text)
                }
            }
            Section {
                LabeledContent("JSON file") {
                    HStack(spacing: 8) {
                        if let file = form.file {
                            Text((file as NSString).lastPathComponent)
                                .lineLimit(1)
                                .truncationMode(.middle)
                            Button("Remove") { form.file = nil }
                        }
                        Button(form.file == nil ? "Choose File…" : "Change…", action: choose)
                    }
                }
                if form.file == nil {
                    TextField("Client ID", text: $form.clientID, prompt: Text("Or paste it"))
                    SecureField("Client Secret", text: $form.secret, prompt: Text("Or paste it"))
                }
            }
        }
    }

    private func choose() {
        let panel = NSOpenPanel()
        panel.title = "Choose the JSON File from Google"
        panel.prompt = "Choose"
        panel.allowedContentTypes = [.json]
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        guard panel.runModal() == .OK, let url = panel.url else { return }
        form.file = url.path
    }
}

/// What Keryx may do in Slack, then the app to make there and the tokens to copy from it.
private struct SlackQuestions: View {
    @Binding var form: SlackForm
    /// Why Slack refused, said under the token it is about.
    let refused: StreamFailure?

    @Environment(\.openURL) private var openURL

    var body: some View {
        if !form.answered {
            Section(form.setup.question) {
                ForEach(form.setup.permissions) { permission in
                    Toggle(isOn: ticked(permission.id)) {
                        Text(permission.title)
                        // The one thing Keryx does with no PIN, so never only a tooltip.
                        if permission.id == "requests" { Text("No PIN needed") }
                    }
                    .toggleStyle(.checkbox)
                    .help(Wording.sentence(Wording.capitalised(permission.description)))
                }
            }
        } else {
            Section {
                if let manifest = form.manifest {
                    ManifestRow(manifest: manifest, url: form.setup.url)
                } else if let page = SignInWording.setupPage(form.setup.url) {
                    LabeledContent(form.setup.connected ? "Your app in Slack" : "Create your app in Slack") {
                        Button("Open Slack") { openURL(page) }
                    }
                }
            }
            ForEach(form.pages, id: \.title) { page in
                Section(page.title) {
                    if page.tokens.contains(where: { $0.id != "app" }) { Text(SignInWording.copyTokens) }
                    ForEach(page.tokens) { token in
                        VStack(alignment: .leading, spacing: 4) {
                            SecureField(text: typed(token.id), prompt: Text(token.prefix + "…")) {
                                Text(token.title)
                                if token.id == "app" { Text(SignInWording.appTokenScope) }
                            }
                            if let refused, refused.token == token.id {
                                Text(SignInWording.failure(refused).message)
                                    .font(.callout)
                                    .problemStyle()
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                        .help(token.place)
                    }
                }
            }
        }
    }

    private func ticked(_ id: String) -> Binding<Bool> {
        Binding { form.ticked.contains(id) } set: { on in
            if on { form.ticked.insert(id) } else { form.ticked.remove(id) }
        }
    }

    private func typed(_ id: String) -> Binding<String> {
        Binding { form.tokens[id] ?? "" } set: { form.tokens[id] = $0 }
    }
}

/// What to paste into the owner's own Slack app, and the way to it.
private struct ManifestRow: View {
    let manifest: String
    let url: String?

    @Environment(\.openURL) private var openURL

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(SignInWording.pasteManifest)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 8) {
                Button("Copy App Manifest") { SignInSheet.copy(manifest) }
                if let page = SignInWording.setupPage(url) {
                    Button("Open Slack") { openURL(page) }
                }
            }
        }
    }
}
