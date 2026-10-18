import KeryxKit
import SwiftUI

/// Settings › Agents: who does the work Keryx is asked for — a cloud agent (Claude or
/// Codex: its sign-in, its model, and a key to pay per use instead) or the local agent (a
/// model on this Mac, with its model server and the catalog; or a server on another
/// computer) — then the other agents that can be asked for by name, the projects, and the
/// tab's advanced settings. What is picked is what is in use: a cloud agent is given the work
/// the moment it is picked (`AppModel.useAgent`); the local agent, whose model server may
/// have to start first, ends its section with an Apply bar saying what Apply does, and until
/// it has worked the agent in use stays so.
public struct AgentsView: View {
    /// The settings this view edits in place: every key setting of the Agents tab.
    static let keys: Set<String> = [
        "AGENT_BACKEND", "AGENTS_ENABLED", "CLAUDE_MODEL", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN",
        "CODEX_MODEL", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "LOCAL_AGENT_MODEL", "AGENT_SERVER_MODEL",
        "PROJECTS", "PROJECTS_ROOT",
    ]
    /// Advanced settings shown in place, on Another Computer, and so not under Advanced.
    static let inlineAdvanced: Set<String> = ["LOCAL_AGENT_BASE_URL", "LOCAL_AGENT_API_KEY", "LOCAL_AGENT_API"]
    /// Another computer's rows, in order.
    static let anotherComputer = ["LOCAL_AGENT_BASE_URL", "LOCAL_AGENT_API_KEY", "LOCAL_AGENT_MODEL", "LOCAL_AGENT_API"]

    /// This screen answers `request` (`RequestAnswer`): Local, at what is left to do there.
    static func answers(_ request: AppRequest) -> Bool {
        RequestAnswer.of(request) == .local(.agents)
    }

    /// The branch a setting is edited on, as shown: Local, and where; or Cloud, and which.
    struct Branch: Equatable {
        var local: Bool
        var place: LocalPlace?
        var cloud: String?
    }

    /// The branch a setting asked for by its key is on; nil for one every branch shows.
    static func branch(focusing key: String) -> Branch? {
        switch key {
        case _ where anotherComputer.contains(key): Branch(local: true, place: .anotherComputer)
        case "AGENT_SERVER_MODEL": Branch(local: true, place: .thisMac)
        case "CLAUDE_MODEL", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN": Branch(local: false, cloud: "claude")
        case "CODEX_MODEL", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN": Branch(local: false, cloud: "codex")
        default: nil
        }
    }

    let signIn: (SignInProvider) -> Void

    @Environment(AppModel.self) private var model
    /// The branch shown; nil until one is picked, which shows the one in use.
    @State private var local: Bool?
    @State private var place: LocalPlace?
    @State private var cloud: String?
    /// The model picked for the local agent on this Mac; nil: the one set.
    @State private var agentModel: String?
    /// What was asked to be shown (`AppModel.modelsSpotlight`): a model marked a moment.
    @State private var marked: String?
    /// A pick or an Apply is being saved.
    @State private var switching = false
    /// The project briefing sheet (the setup's project context).
    @State private var briefing = false
    /// Cloud's "Use a Key Instead of Signing In" disclosure.
    @State private var keysOpen = false
    /// A cloud agent picked that could not be saved.
    @State private var failure: KeryxError?
    /// Apply that did not work.
    @State private var applyFailure: KeryxError?

    public init() {
        self.init(signIn: { _ in })
    }

    /// `local`, `place`, `model`: the branch and the model shown when it appears (the catalog's).
    package init(local: Bool? = nil, place: LocalPlace? = nil, model: String? = nil,
                 signIn: @escaping (SignInProvider) -> Void = { _ in }) {
        _local = State(initialValue: local)
        _place = State(initialValue: place)
        _agentModel = State(initialValue: model)
        self.signIn = signIn
    }

    public var body: some View {
        StateView(model.config, section: "Agents", retry: { Task { await model.refresh(.config) } }) { rows in
            let backend = Self.text(rows, "AGENT_BACKEND") ?? "claude"
            let configured = AgentsWording.place(baseURL: Self.text(rows, "LOCAL_AGENT_BASE_URL"))
            let showsLocal = local ?? (backend == "local")
            let shownPlace = place ?? configured
            let shownCloud = cloud ?? model.cloudAgent(signedIn: signedIn)
            let titles = Wording.titles(rows)
            let report = model.models.value
            ScrollViewReader { proxy in
                Form {
                    if model.configNeedsRestart {
                        RestartBanner()
                    }
                    Section {
                        Picker(selection: Binding { showsLocal } set: { pick(local: $0, cloud: shownCloud, backend: backend) }) {
                            Text(AgentsWording.branch(local: false)).tag(false)
                            Text(AgentsWording.branch(local: true)).tag(true)
                        } label: {
                            Text("Runs in")
                        }
                        .pickerStyle(.segmented)
                        .disabled(switching)
                        if showsLocal {
                            Picker(selection: Binding { shownPlace } set: { place = $0 }) {
                                ForEach(LocalPlace.allCases) {
                                    Text(AgentsWording.place($0)).tag($0)
                                }
                            } label: {
                                Text("Runs on")
                            }
                            .pickerStyle(.radioGroup)
                            .disabled(switching)
                            if shownPlace == .thisMac, let report {
                                modelRow(report)
                                if backend != "local" || configured != .thisMac || picked(report) != report.servers.localAgent.model {
                                    thisMacBar(report)
                                }
                            }
                        }
                    } header: {
                        Text("Agent")
                    } footer: {
                        footer(AgentsWording.footer(local: showsLocal))
                    }
                    if !showsLocal {
                        cloudSections(shownCloud, backend: backend, rows: rows, titles: titles)
                    } else if shownPlace == .thisMac {
                        if let report {
                            ThisMacAgentSections(report: report, marked: marked)
                        }
                    } else {
                        Section("Another Computer") {
                            ConfigRows(rows: Self.rows(rows, Self.anotherComputer), titles: titles,
                                       focus: model.settingsFocus)
                            if backend != "local" || configured != .anotherComputer {
                                let address = Self.text(rows, "LOCAL_AGENT_BASE_URL")
                                bar(AgentsWording.applyAnotherComputer(address: address,
                                                                       model: Self.text(rows, "LOCAL_AGENT_MODEL")),
                                    canApply: configured == .anotherComputer) { applyLocal(model: nil, start: false) }
                            }
                        }
                    }
                    Section {
                        ConfigRows(rows: Self.rows(rows, ["AGENTS_ENABLED"]), titles: titles,
                                   focus: model.settingsFocus)
                    } header: {
                        Text("Available Agents")
                    }
                    Section("Projects") {
                        ConfigRows(rows: Self.rows(rows, ["PROJECTS", "PROJECTS_ROOT"]), titles: titles,
                                   focus: model.settingsFocus)
                        HStack {
                            Spacer()
                            Button("Brief \(Wording.assistant(model.status.value) ?? "the Assistant") on Your Projects…") {
                                briefing = true
                            }
                        }
                    }
                    ScreenAdvancedSection(tab: .agents, except: Self.inlineAdvanced)
                }
                .formStyle(.grouped)
                .scrollsToFocus(proxy)
                // A setting asked for by its key: the branch it is on.
                .onChange(of: model.settingsFocus, initial: true) { _, key in
                    guard let key, let branch = Self.branch(focusing: key) else { return }
                    local = branch.local
                    if let shown = branch.place { place = shown }
                    if let shown = branch.cloud { cloud = shown }
                }
                // Asked for a model or the model server: This Mac, scrolled to it.
                .onChange(of: model.modelsSpotlight, initial: true) { _, anchor in
                    guard let anchor, !ModelsAnchor.voice.contains(anchor) else { return }
                    spotlight(anchor, proxy: proxy)
                }
                // The setup wizard's "Choose a Model": Local, at what is left to do there.
                .onChange(of: model.requested, initial: true) { answerRequest(proxy) }
                // Asked before the models were read: answered once they are.
                .onChange(of: model.models.value == nil) { answerRequest(proxy) }
            }
        }
        // Read here: the status poll does not read the models.
        .task {
            await model.refresh(.models)
            if model.doctor.value == nil { await model.refresh(.doctor) }
        }
        .errorAlert($failure)
        .sheet(isPresented: $briefing) { ProjectContextSheet() }
    }

    /// The setup wizard's "Choose a Model": Local, at what is left to do there — once the
    /// models are read, which says what that is.
    private func answerRequest(_ proxy: ScrollViewProxy) {
        guard let requested = model.requested, Self.answers(requested) else { return }
        local = true
        guard let report = model.models.value else { return }
        model.didHandle(requested)
        if let anchor = ModelsWording.nextStep(report) { spotlight(anchor, proxy: proxy) }
    }

    // MARK: - Cloud

    @ViewBuilder
    private func cloudSections(_ shown: String, backend: String, rows: [ConfigRow],
                               titles: [String: String]) -> some View {
        let claude = shown == "claude"
        let provider: SignInProvider = claude ? .claude : .codex
        let blocked = AgentsWording.blocked(AgentSignInWording.state(provider, doctor: model.doctor.value))
        Section("Cloud Agent") {
            Picker(selection: Binding { shown } set: { pick(cloud: $0, backend: backend) }) {
                ForEach(AgentChoice.cloud, id: \.self) { Text(AgentsWording.name($0)).tag($0) }
            } label: {
                Text("Agent")
            }
            .pickerStyle(.radioGroup)
            .disabled(switching)
            ConfigRows(rows: Self.rows(rows, [claude ? "CLAUDE_MODEL" : "CODEX_MODEL"]), titles: titles,
                       focus: model.settingsFocus)
            let keys = claude ? ["ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"] : ["CODEX_API_KEY", "CODEX_ACCESS_TOKEN"]
            DisclosureGroup(AgentsWording.keysInstead, isExpanded: Binding {
                keysOpen || model.settingsFocus.map(keys.contains) == true
            } set: { keysOpen = $0 }) {
                ConfigRows(rows: Self.rows(rows, keys), titles: titles, focus: model.settingsFocus, separated: true)
            }
            // Shown for a setting of its own, or not installed: not given the work by itself.
            if backend != shown {
                bar(AgentsWording.applyCloud(shown, blocked: blocked), canApply: blocked == nil) { use(shown) }
            }
        }
        AgentSignInSection(providers: [provider], open: signIn)
    }

    // MARK: - Choosing

    /// Cloud or Local picked: a cloud agent is given the work at once; Local waits for Apply.
    private func pick(local: Bool, cloud: String, backend: String) {
        self.local = local
        applyFailure = nil
        if !local { pick(cloud: cloud, backend: backend) }
    }

    /// A cloud agent picked: given the work at once, unless it isn't installed.
    private func pick(cloud agent: String, backend: String) {
        cloud = agent
        let provider: SignInProvider = agent == "claude" ? .claude : .codex
        guard backend != agent, AgentsWording.blocked(AgentSignInWording.state(provider, doctor: model.doctor.value)) == nil
        else { return }
        use(agent)
    }

    private func use(_ agent: String) {
        guard !switching else { return }
        switching = true
        Task {
            failure = await model.useAgent(agent)
            switching = false
            // Saved or not, the controls show what is in use.
            revert()
        }
    }

    /// The local agent's Apply: on this Mac, `model` chosen and the model server started when
    /// `start`; elsewhere, only the work given to it.
    private func applyLocal(model name: String?, start: Bool) {
        guard !switching else { return }
        switching = true
        applyFailure = nil
        Task {
            var outcome = Result<Bool, KeryxError>.success(true)
            if name != nil || start {
                outcome = await model.useLocalAgentHere(model: name, start: start)
            } else if let error = await model.useAgent("local") {
                outcome = .failure(error)
            }
            switching = false
            switch outcome {
            case .success(true): revert()
            case .success(false): break
            case let .failure(error): applyFailure = error
            }
        }
    }

    /// Revert: every control back to what is in use.
    private func revert() {
        local = nil
        place = nil
        cloud = nil
        agentModel = nil
        applyFailure = nil
    }

    // MARK: - This Mac

    /// The model picked for the local agent on this Mac: the one picked here, else the one
    /// set, else the first downloaded.
    private func picked(_ report: ModelsReport) -> String? {
        agentModel ?? report.servers.localAgent.model ?? AgentsWording.choices(report).first?.name
    }

    private func modelRow(_ report: ModelsReport) -> some View {
        let choices = AgentsWording.choices(report)
        let selected = picked(report)
        return LabeledContent {
            Picker("Model", selection: Binding { selected ?? "" } set: { agentModel = $0.isEmpty ? nil : $0 }) {
                if selected == nil { Text("None Downloaded").tag("") }
                ForEach(choices, id: \.name) { Text($0.title).tag($0.name) }
            }
            .labelsHidden()
            .fixedSize()
            .disabled(choices.isEmpty || switching)
        } label: {
            Text("Model")
            Text("Download others below")
        }
    }

    private func thisMacBar(_ report: ModelsReport) -> some View {
        let name = picked(report)
        let start = name.map { AgentsWording.serverStart(report, model: $0) } ?? .serves
        let title = name.map { name in report.models.first { $0.name == name }?.title ?? name }
        let chooses = name != report.servers.localAgent.model
            || AgentsWording.place(baseURL: report.servers.localAgent.baseUrl) != .thisMac
        return bar(AgentsWording.applyThisMac(model: title, server: start),
                   canApply: name != nil && (start == .serves || model.canStartModelServer)) {
            applyLocal(model: chooses ? name : nil, start: start != .serves)
        }
    }

    // MARK: - Shared

    private func bar(_ sentence: String, canApply: Bool, apply: @escaping () -> Void) -> some View {
        ApplyBar(sentence: sentence, canApply: canApply, working: switching ? "Applying…" : nil,
                 failure: applyFailure.map {
                     VoiceWording.errorText($0, operation: "The agent wasn't changed.",
                                            titles: Wording.titles(model.config.value))
                 },
                 revert: revert, apply: apply)
    }

    /// The agents the doctor says are signed in, Claude first.
    private var signedIn: [String] {
        AgentSignInWording.providers.filter {
            if case .signedIn = AgentSignInWording.state($0, doctor: model.doctor.value) { true } else { false }
        }.map(\.rawValue)
    }

    private func footer(_ text: String) -> some View {
        Text(text)
            .font(.callout)
            .foregroundStyle(.secondary)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// Scrolls to `anchor` on This Mac and marks it for a few seconds.
    private func spotlight(_ anchor: String, proxy: ScrollViewProxy) {
        model.modelsSpotlight = nil
        local = true
        place = .thisMac
        marked = anchor
        Task {
            // Once the rows are laid out.
            await Task.yield()
            withAnimation { proxy.scrollTo(anchor, anchor: .center) }
            try? await Task.sleep(for: .seconds(3))
            if marked == anchor { withAnimation(.easeOut(duration: 0.6)) { marked = nil } }
        }
    }

    static func rows(_ rows: [ConfigRow], _ keys: [String]) -> [ConfigRow] {
        keys.compactMap { key in rows.first { $0.key == key } }
    }

    static func text(_ rows: [ConfigRow], _ key: String) -> String? {
        let text = ConfigWording.editText(rows.first { $0.key == key }?.value)
        return text.isEmpty ? nil : text
    }
}

/// Where the local agent's model runs: this Mac's model server, or a server elsewhere.
package enum LocalPlace: String, CaseIterable, Identifiable, Sendable {
    case thisMac, anotherComputer
    package var id: String { rawValue }
}

/// How Settings › Agents says things.
enum AgentsWording {
    /// Where `LOCAL_AGENT_BASE_URL` points: this Mac when it is blank or a loopback address.
    static func place(baseURL: String?) -> LocalPlace {
        guard let baseURL, let host = URLComponents(string: baseURL)?.host?.lowercased() else { return .thisMac }
        return ["127.0.0.1", "localhost", "::1", "[::1]"].contains(host) ? .thisMac : .anotherComputer
    }

    /// The Cloud | Local control's segment: a name only.
    static func branch(local: Bool) -> String { local ? "Local" : "Cloud" }

    /// This Mac | Another Computer.
    static func place(_ place: LocalPlace) -> String { place == .thisMac ? "This Mac" : "Another Computer" }

    static func name(_ agent: String) -> String {
        switch agent {
        case "claude": "Claude"
        case "codex": "Codex"
        default: "Local Agent"
        }
    }

    /// Under Cloud | Local: what the branch shown is.
    static func footer(local: Bool) -> String {
        local ? "A model you run, on this Mac or another computer."
            : "Claude or Codex, on your subscription or with an API key."
    }

    /// Why a cloud agent can't be given the work: one that isn't installed would stop Keryx
    /// starting.
    static func blocked(_ state: AgentSignInWording.State) -> String? {
        state == .notInstalled ? "Not installed on this Mac" : nil
    }

    /// What Apply on a cloud agent does, or why it can't (`blocked`).
    static func applyCloud(_ agent: String, blocked: String?) -> String {
        blocked == nil ? "Gives the work to \(name(agent))." : "\(name(agent)) isn't installed on this Mac."
    }

    /// What the model server on this Mac has to do before it serves the model picked.
    enum ServerStart: Equatable {
        /// It already serves it.
        case serves
        /// It runs another model.
        case restarts
        /// It isn't running; `installsLlama` when llama.cpp isn't on this Mac yet.
        case starts(installsLlama: Bool)
    }

    /// What Apply on This Mac does with `model` (its title), or that there is none to apply.
    static func applyThisMac(model: String?, server: ServerStart) -> String {
        guard let model else { return "Download a model below first." }
        switch server {
        case .serves: return "Gives the work to \(model), already running on this Mac."
        case .restarts: return "Restarts the language model server on this Mac with \(model)."
        case .starts(false): return "Starts a language model server on this Mac with \(model)."
        case .starts(true): return "Installs llama.cpp, then starts a language model server on this Mac with \(model)."
        }
    }

    /// What Apply on Another Computer does, or what it waits for.
    static func applyAnotherComputer(address: String?, model: String?) -> String {
        guard let address, place(baseURL: address) == .anotherComputer else { return "Enter the server's address first." }
        return "Gives the work to \(model ?? "the model") at \(address)."
    }

    /// How the model server on this Mac stands to `model`: serving it, serving another, or
    /// not running (with or without llama.cpp).
    static func serverStart(_ report: ModelsReport, model: String) -> ServerStart {
        let llm = report.servers.llm
        if ServedModel.serves(llm, model, models: report.models) { return .serves }
        return llm.reachable ? .restarts : .starts(installsLlama: llm.binary == nil)
    }

    /// The models the local agent may run on this Mac: the downloaded ones, and the one set
    /// when the catalog doesn't name it.
    static func choices(_ report: ModelsReport) -> [(name: String, title: String)] {
        var shown = ModelsOrder.sorted(report.models).filter(\.downloaded).map { ($0.name, $0.title) }
        if let set = report.servers.localAgent.model, !shown.contains(where: { $0.0 == set }) {
            shown.insert((set, report.models.first { $0.name == set }?.title ?? set), at: 0)
        }
        return shown
    }

    static let keysInstead = "Use an API Key Instead"
}
