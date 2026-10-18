import KeryxKit
import SwiftUI

/// Settings › Agents: who does the work Keryx is asked for — a cloud agent (Claude or
/// Codex: its sign-in, its model, and a key to pay per use instead) or the local agent (a
/// model on this Mac, with its model server and the catalog; or a server on another
/// computer) — then the other agents that can be asked for by name, the projects, and the
/// tab's advanced settings. The Cloud | Local control, and the choices under it, only change
/// what is shown; the branch's own Use button is what gives it the work
/// (`AppModel.useAgent`), and the one in use says so.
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
    /// What was asked to be shown (`AppModel.modelsSpotlight`): a model marked a moment.
    @State private var marked: String?
    @State private var switching = false
    /// The project briefing sheet (the setup's project context).
    @State private var briefing = false
    /// Cloud's "Use a Key Instead of Signing In" disclosure.
    @State private var keysOpen = false
    @State private var failure: KeryxError?

    public init() {
        self.init(signIn: { _ in })
    }

    /// `local`, `place`: the branch shown when it appears (the catalog's).
    package init(local: Bool? = nil, place: LocalPlace? = nil, signIn: @escaping (SignInProvider) -> Void = { _ in }) {
        _local = State(initialValue: local)
        _place = State(initialValue: place)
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
            ScrollViewReader { proxy in
                Form {
                    if model.configNeedsRestart {
                        RestartBanner()
                    }
                    Section {
                        Picker(selection: Binding { showsLocal } set: { local = $0 }) {
                            Text(AgentsWording.branch(local: false, backend: backend)).tag(false)
                            Text(AgentsWording.branch(local: true, backend: backend)).tag(true)
                        } label: {
                            Text("Runs in")
                        }
                        .pickerStyle(.segmented)
                        if showsLocal {
                            Picker(selection: Binding { shownPlace } set: { place = $0 }) {
                                ForEach(LocalPlace.allCases) {
                                    Text(AgentsWording.place($0, backend: backend, inUse: configured)).tag($0)
                                }
                            } label: {
                                Text("Runs on")
                            }
                            .pickerStyle(.radioGroup)
                        }
                    } header: {
                        Text("Who Does the Work")
                    } footer: {
                        footer(AgentsWording.footer(local: showsLocal, backend: backend))
                    }
                    if !showsLocal {
                        cloudSections(shownCloud, backend: backend, rows: rows, titles: titles)
                    } else if shownPlace == .thisMac {
                        if let report = model.models.value {
                            ThisMacAgentSections(report: report, marked: marked)
                        }
                        useRow("local", inUse: backend == "local" && configured == .thisMac,
                               blocked: AgentsWording.thisMacReady(baseURL: Self.text(rows, "LOCAL_AGENT_BASE_URL"),
                                                                   model: Self.text(rows, "LOCAL_AGENT_MODEL"))
                                   ? nil : AgentsWording.chooseAModel)
                    } else {
                        Section("Another Computer") {
                            ConfigRows(rows: Self.rows(rows, Self.anotherComputer), titles: titles,
                                       focus: model.settingsFocus)
                        }
                        useRow("local", inUse: backend == "local" && configured == .anotherComputer,
                               blocked: configured == .anotherComputer ? nil : AgentsWording.addAnAddress)
                    }
                    Section {
                        ConfigRows(rows: Self.rows(rows, ["AGENTS_ENABLED"]), titles: titles,
                                   focus: model.settingsFocus)
                    } header: {
                        Text("Agents You Can Ask For by Name")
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
        Section("Cloud Agent") {
            Picker(selection: Binding { shown } set: { cloud = $0 }) {
                ForEach(AgentChoice.cloud, id: \.self) { Text(AgentsWording.agent($0, backend: backend)).tag($0) }
            } label: {
                Text("Agent")
            }
            .pickerStyle(.radioGroup)
            ConfigRows(rows: Self.rows(rows, [claude ? "CLAUDE_MODEL" : "CODEX_MODEL"]), titles: titles,
                       focus: model.settingsFocus)
            let keys = claude ? ["ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"] : ["CODEX_API_KEY", "CODEX_ACCESS_TOKEN"]
            DisclosureGroup(AgentsWording.keysInstead, isExpanded: Binding {
                keysOpen || model.settingsFocus.map(keys.contains) == true
            } set: { keysOpen = $0 }) {
                ConfigRows(rows: Self.rows(rows, keys), titles: titles, focus: model.settingsFocus, separated: true)
            }
        }
        let provider: SignInProvider = claude ? .claude : .codex
        AgentSignInSection(providers: [provider], open: signIn)
        useRow(shown, inUse: backend == shown,
               blocked: AgentsWording.blocked(AgentSignInWording.state(provider, doctor: model.doctor.value)))
    }

    // MARK: - Use

    /// The branch's one write: Use Claude, Use Codex, Use Local Agent — nothing while it is
    /// the one in use; `blocked` says what it waits for.
    @ViewBuilder private func useRow(_ agent: String, inUse: Bool, blocked: String?) -> some View {
        if !inUse {
            Section {
                HStack(spacing: 8) {
                    if switching {
                        ProgressView().controlSize(.small)
                    } else if let blocked {
                        Text(blocked).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button(AgentsWording.use(agent)) { use(agent) }
                        .disabled(switching || blocked != nil)
                }
            }
        }
    }

    private func use(_ agent: String) {
        switching = true
        Task {
            failure = await model.useAgent(agent)
            switching = false
            if failure == nil { local = nil; place = nil; cloud = nil }
        }
    }

    // MARK: - Shared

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

    /// The Cloud | Local control's segment, marked when its branch is in use.
    static func branch(local: Bool, backend: String) -> String {
        let title = local ? "Local" : "Cloud"
        return (backend == "local") == local ? title + " · In Use" : title
    }

    /// This Mac | Another Computer, marked when the local agent is in use there.
    static func place(_ place: LocalPlace, backend: String, inUse: LocalPlace) -> String {
        let title = place == .thisMac ? "This Mac" : "Another Computer"
        return backend == "local" && place == inUse ? title + " · In Use" : title
    }

    /// Claude | Codex, marked when it is in use.
    static func agent(_ agent: String, backend: String) -> String {
        name(agent) + (agent == backend ? " · In Use" : "")
    }

    static func name(_ agent: String) -> String {
        switch agent {
        case "claude": "Claude"
        case "codex": "Codex"
        default: "Local Agent"
        }
    }

    /// The button that gives an agent the work.
    static func use(_ agent: String) -> String { "Use \(name(agent))" }

    static func footer(local: Bool, backend: String) -> String {
        let shown = local ? "A model you run does the work: on this Mac, or on another computer you have."
            : "Claude or Codex does the work, on your subscription or a key."
        guard (backend == "local") != local else { return shown }
        return shown + " Nothing changes until you choose its Use button: \(name(backend)) stays in use."
    }

    /// This Mac's Use is ready: a model chosen for a model server on this Mac's own address.
    /// A blank address is no server at all, which Keryx refuses to start with.
    static func thisMacReady(baseURL: String?, model: String?) -> Bool {
        baseURL != nil && place(baseURL: baseURL) == .thisMac && model != nil
    }

    /// Why a cloud agent's Use waits: one that isn't installed would stop Keryx starting.
    static func blocked(_ state: AgentSignInWording.State) -> String? {
        state == .notInstalled ? "Not installed on this Mac" : nil
    }

    static let keysInstead = "Use a Key Instead of Signing In"
    static let chooseAModel = "Choose a model below first"
    static let addAnAddress = "Add the server's address first"
}
