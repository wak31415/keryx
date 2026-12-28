import KeryxKit
import SwiftUI

/// Settings › Agents: what runs the sessions Keryx is asked for — Claude, Codex, a model on
/// this Mac, or a server of the owner's own — with what each needs, then the agents that can
/// be asked for by name, the projects, and the tab's advanced settings. What is picked is
/// what is in use: Claude and Codex are used the moment they are picked (`AppModel.useAgent`);
/// a local agent, whose model server may have to start first, waits for the footer's Apply,
/// which says what it does and then shows its steps, and until it has worked the agent in use
/// stays so. What it applies is the model's (`AppModel.agentApply`), so leaving the tab and
/// coming back shows it still.
public struct AgentsView: View {
    /// The settings this view edits in place: every key setting of the Agents tab.
    static let keys: Set<String> = [
        "AGENT_BACKEND", "AGENTS_ENABLED", "CLAUDE_MODEL", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN",
        "CODEX_MODEL", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "LOCAL_AGENT_MODEL", "AGENT_SERVER_MODEL",
        "PROJECTS_ROOT",
    ]
    /// Advanced settings shown in place, on Your Own Server, and so not under Advanced.
    static let inlineAdvanced: Set<String> = ["LOCAL_AGENT_BASE_URL", "LOCAL_AGENT_API_KEY", "LOCAL_AGENT_API"]
    /// Your Own Server's rows, in order.
    static let elsewhere = ["LOCAL_AGENT_BASE_URL", "LOCAL_AGENT_API_KEY", "LOCAL_AGENT_MODEL", "LOCAL_AGENT_API"]

    /// This screen answers `request` (`RequestAnswer`): the local agent, at what is left to
    /// do there.
    static func answers(_ request: AppRequest) -> Bool {
        RequestAnswer.of(request) == .local(.agents)
    }

    /// The agent a setting asked for by its key is shown under; nil for one shown whichever is.
    static func place(focusing key: String) -> WorkPlace? {
        switch key {
        case _ where elsewhere.contains(key): .elsewhere
        case "AGENT_SERVER_MODEL": .thisMac
        case "CLAUDE_MODEL", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN": .claude
        case "CODEX_MODEL", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN": .codex
        default: nil
        }
    }

    /// The agent in use, as the settings say it.
    static func inUse(_ rows: [ConfigRow]) -> WorkPlace {
        switch text(rows, "AGENT_BACKEND") {
        case "codex"?: .codex
        case "local"?: AgentsWording.isElsewhere(text(rows, "LOCAL_AGENT_BASE_URL")) ? .elsewhere : .thisMac
        default: .claude
        }
    }

    let signIn: (SignInProvider) -> Void

    @Environment(AppModel.self) private var model
    /// The agent picked; nil until one is, which shows the one in use.
    @State private var picked: WorkPlace?
    /// The model picked for the local agent on this Mac; nil: the one set.
    @State private var agentModel: String?
    /// What was asked to be shown (`AppModel.modelsSpotlight`): a model marked a moment.
    @State private var marked: String?
    /// The agent a pick or an Apply is switching to, while it is saved.
    @State private var switching: WorkPlace?
    /// The project briefing sheet (the setup's project context).
    @State private var briefing = false
    /// The "Use an API Key Instead" disclosure.
    @State private var keysOpen = false
    /// A cloud agent picked that could not be saved, or a model server that didn't stop.
    @State private var failure: KeryxError?
    /// Apply that did not work.
    @State private var applyFailure: KeryxError?

    public init() {
        self.init(signIn: { _ in })
    }

    private let advancedOpen: Bool

    /// `place`, `model`: the agent and the model picked when it appears; `advancedOpen`: the
    /// Advanced disclosure open (the catalog's).
    package init(place: WorkPlace? = nil, model: String? = nil, advancedOpen: Bool = false,
                 signIn: @escaping (SignInProvider) -> Void = { _ in }) {
        _picked = State(initialValue: place)
        _agentModel = State(initialValue: model)
        self.advancedOpen = advancedOpen
        self.signIn = signIn
    }

    public var body: some View {
        StateView(model.config, section: "Agents", retry: { Task { await model.refresh(.config) } }) { rows in
            let inUse = Self.inUse(rows)
            // While the local agent on this Mac is applied, or failed to be, that is what shows.
            let shown = picked ?? (model.agentApply != nil ? .thisMac : inUse)
            let titles = Wording.titles(rows)
            let report = model.models.value
            let busy = switching != nil || model.agentApply?.running == true
            let pending = shown == .thisMac && report.map { changes($0, inUse: inUse) } == true
            ScrollViewReader { proxy in
                Form {
                    Section {
                        Picker("Agent", selection: Binding { shown } set: { pick($0, inUse: inUse) }) {
                            ForEach(WorkPlace.allCases) { Text(WizardWording.workPlace($0)).tag($0) }
                        }
                        .disabled(busy)
                        switch shown {
                        case .claude, .codex:
                            cloudRows(shown, rows: rows, titles: titles)
                        case .thisMac:
                            if let report {
                                modelRow(report, busy: busy)
                                if !pending { ModelServerRow(report: report) }
                            } else if let error = model.models.error {
                                HStack(alignment: .top) {
                                    ErrorText(error.said("The models couldn't be read."))
                                    Spacer()
                                    Button("Try Again") { Task { await model.refresh(.models) } }
                                }
                            } else {
                                LabeledContent("Model") { ProgressView().controlSize(.small) }
                            }
                        case .elsewhere:
                            ConfigRows(rows: Self.rows(rows, Self.elsewhere), titles: titles,
                                       focus: model.settingsFocus)
                        }
                    }
                    if shown == .thisMac, let report {
                        CatalogSection(report: report, marked: marked)
                    }
                    Section {
                        ConfigRows(rows: Self.rows(rows, ["AGENTS_ENABLED", "PROJECTS_ROOT"]), titles: titles,
                                   focus: model.settingsFocus)
                        HStack {
                            Spacer()
                            Button("Brief \(Wording.assistant(model.status.value) ?? "the Assistant") on Your Projects…") {
                                briefing = true
                            }
                        }
                    }
                    ScreenAdvancedSection(tab: .agents, except: Self.inlineAdvanced, open: advancedOpen) {
                        advancedRows(shown, report: report)
                    }
                }
                .formStyle(.grouped)
                .scrollsToFocus(proxy)
                .pinnedFooter {
                    if let footer = footer(rows, inUse: inUse, shown: shown) {
                        ApplyFooter(content: footer, paths: model.status.value?.paths)
                    }
                }
                // A setting asked for by its key: the agent it is shown under.
                .onChange(of: model.settingsFocus, initial: true) { _, key in
                    if let key, let place = Self.place(focusing: key) { picked = place }
                }
                // Asked for a model or the model server: This Mac, scrolled to it.
                .onChange(of: model.modelsSpotlight, initial: true) { _, anchor in
                    if let anchor { spotlight(anchor, proxy: proxy) }
                }
                // The setup wizard's "Choose a Model": the local agent, at what is left to do.
                .onChange(of: model.requested, initial: true) { answerRequest(proxy, inUse: inUse) }
                // Asked before the models were read: answered once they are.
                .onChange(of: model.models.value == nil) { answerRequest(proxy, inUse: inUse) }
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

    /// The setup wizard's "Choose a Model": the local agent, at what is left to do there —
    /// once the models are read, which says what that is.
    private func answerRequest(_ proxy: ScrollViewProxy, inUse: WorkPlace) {
        guard let requested = model.requested, Self.answers(requested) else { return }
        picked = inUse == .elsewhere ? .elsewhere : .thisMac
        guard let report = model.models.value else { return }
        model.didHandle(requested)
        if let anchor = ModelsWording.nextStep(report) { spotlight(anchor, proxy: proxy) }
    }

    // MARK: - Claude and Codex

    @ViewBuilder
    private func cloudRows(_ place: WorkPlace, rows: [ConfigRow], titles: [String: String]) -> some View {
        let claude = place == .claude
        if let provider = place.provider, state(place) == .notSignedIn {
            LabeledContent("Sign-in") {
                HStack(spacing: 8) {
                    StatusDot(.warning)
                    Text("Not signed in")
                    Button("Sign In…") { signIn(provider) }
                }
            }
        }
        ConfigRows(rows: Self.rows(rows, [claude ? "CLAUDE_MODEL" : "CODEX_MODEL"]), titles: titles,
                   focus: model.settingsFocus)
        let keys = claude ? ["ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"] : ["CODEX_API_KEY", "CODEX_ACCESS_TOKEN"]
        DisclosureGroup("Use an API Key Instead", isExpanded: Binding {
            keysOpen || model.settingsFocus.map(keys.contains) == true
        } set: { keysOpen = $0 }) {
            ConfigRows(rows: Self.rows(rows, keys), titles: titles, focus: model.settingsFocus, separated: true)
        }
    }

    private func state(_ place: WorkPlace) -> AgentSignInWording.State {
        place.provider.map { AgentSignInWording.state($0, doctor: model.doctor.value) } ?? .unknown
    }

    // MARK: - Advanced

    /// What the agent shown can also have done, over the tab's advanced settings.
    @ViewBuilder private func advancedRows(_ place: WorkPlace, report: ModelsReport?) -> some View {
        if let provider = place.provider {
            if case .signedIn = state(place) {
                LabeledContent("Sign-in") {
                    Button("Sign In Again…") { signIn(provider) }
                }
                .padding(.vertical, 4)
                Divider()
            }
        } else if place == .thisMac, let llm = report?.servers.llm, llm.unitInstalled || llm.reachable {
            LabeledContent("Model server") {
                ModelServerControls(llm: llm, failure: $failure)
            }
            .padding(.vertical, 4)
            Divider()
        }
    }

    // MARK: - Choosing

    /// An agent picked: Claude or Codex used at once, unless it isn't installed; a local one
    /// waits for Apply.
    private func pick(_ place: WorkPlace, inUse: WorkPlace) {
        picked = place
        applyFailure = nil
        if place.provider != nil, place != inUse, state(place) != .notInstalled { use(place) }
    }

    private func use(_ place: WorkPlace) {
        guard switching == nil, model.agentApply?.running != true else { return }
        switching = place
        Task {
            failure = await model.useAgent(place.backend)
            switching = nil
            // Saved or not, the controls show what is in use.
            revert()
            // Enabled only now, it had no sign-in to read before.
            await model.refresh(.doctor)
        }
    }

    /// The local agent's Apply: on this Mac, `model` chosen and the model server started when
    /// `start` (`AppModel.useLocalAgentHere`, which the model holds while it runs); elsewhere,
    /// only the switch to it.
    private func applyLocal(_ place: WorkPlace, model name: String?, start: Bool) {
        guard switching == nil, model.agentApply?.running != true else { return }
        applyFailure = nil
        guard name != nil || start else {
            switching = place
            Task {
                applyFailure = await model.useAgent("local")
                switching = nil
                if applyFailure == nil { revert() }
            }
            return
        }
        Task {
            if case .success(true) = await model.useLocalAgentHere(model: name, start: start) { revert() }
        }
    }

    /// Revert: every control back to what is in use, and an Apply that failed put away.
    private func revert() {
        picked = nil
        agentModel = nil
        applyFailure = nil
        model.dismissAgentApply()
    }

    // MARK: - This Mac

    /// The model picked for the local agent on this Mac: the one picked here, else the one
    /// being applied, else the one set, else the first downloaded.
    private func pickedModel(_ report: ModelsReport) -> String? {
        agentModel ?? model.agentApply?.model ?? report.servers.localAgent.model
            ?? AgentsWording.choices(report).first?.name
    }

    /// This Mac, as shown, is not what is in use.
    private func changes(_ report: ModelsReport, inUse: WorkPlace) -> Bool {
        inUse != .thisMac || pickedModel(report) != report.servers.localAgent.model
    }

    private func modelRow(_ report: ModelsReport, busy: Bool) -> some View {
        let choices = AgentsWording.choices(report)
        let selected = pickedModel(report)
        return Picker("Model", selection: Binding { selected ?? "" } set: { agentModel = $0.isEmpty ? nil : $0 }) {
            if selected == nil { Text("None Downloaded").tag("") }
            ForEach(choices, id: \.name) { Text($0.title).tag($0.name) }
        }
        .disabled(choices.isEmpty || busy)
    }

    /// This Mac's Apply, while the model picked is not the one in use: what it does, and
    /// what runs it.
    private func thisMacPending(_ report: ModelsReport) -> FooterContent {
        let name = pickedModel(report)
        let start = name.map { AgentsWording.serverStart(report, model: $0) } ?? .serves
        let title = name.map { name in report.models.first { $0.name == name }?.title ?? name }
        let chooses = name != report.servers.localAgent.model
            || AgentsWording.isElsewhere(report.servers.localAgent.baseUrl)
        return Footers.pending(AgentsWording.applyThisMac(model: title, server: start),
                               canApply: name != nil && (start == .serves || model.canStartModelServer),
                               revert: revert) {
            applyLocal(.thisMac, model: chooses ? name : nil, start: start != .serves)
        }
    }

    // MARK: - The footer

    /// The footer for the agent shown: This Mac's Apply while it runs or once it failed, a
    /// pick being saved, the model server's own start, or what Apply would do; `nil` when
    /// what is shown is what is in use.
    private func footer(_ rows: [ConfigRow], inUse: WorkPlace, shown: WorkPlace) -> FooterContent? {
        let report = model.models.value
        if let record = model.agentApply, let report {
            return thisMacApplying(record, report: report)
        }
        if let switching {
            return Footers.saving("Switch to " + WizardWording.workPlace(switching))
        }
        let pending: FooterContent?
        switch shown {
        case .claude, .codex:
            // Shown for a setting of its own, or not installed: not used by itself.
            let installed = state(shown) != .notInstalled
            pending = shown == inUse ? nil
                : Footers.pending(AgentsWording.applyCloud(shown, installed: installed), canApply: installed,
                                  revert: revert) { use(shown) }
        case .thisMac:
            guard let report else { return nil }
            if let run = Footers.run(model.modelServerRun, order: RunSteps.modelServer,
                                     failureTitle: ModelsWording.serverFailed, cancel: { model.cancelModelServer() },
                                     retry: { model.runModelServer() }, guidance: Self.chooseModelFirst) {
                return run
            }
            pending = changes(report, inUse: inUse) ? thisMacPending(report) : nil
        case .elsewhere:
            let address = Self.text(rows, "LOCAL_AGENT_BASE_URL")
            pending = shown == inUse ? nil
                : Footers.pending(AgentsWording.applyElsewhere(address: address,
                                                               model: Self.text(rows, "LOCAL_AGENT_MODEL")),
                                  canApply: AgentsWording.isElsewhere(address), revert: revert) {
                    applyLocal(.elsewhere, model: nil, start: false)
                }
        }
        guard let pending, let applyFailure else { return pending }
        return Footers.failed(VoiceWording.errorText(applyFailure, operation: "The agent wasn't changed.",
                                                     titles: Wording.titles(rows)), from: pending)
    }

    /// The local agent on this Mac being applied: the model server's steps when it starts,
    /// then the switch to it; once it failed, why, with Revert and Try Again.
    private func thisMacApplying(_ record: AgentApply, report: ModelsReport) -> FooterContent {
        let run = model.modelServerRun
        var steps = record.starts ? RunSteps.steps(RunSteps.modelServer, reached: run.lastStep,
                                                   stage: RunSteps.stage(run.phase)) : []
        // The model is chosen before its server starts.
        if record.model != nil, record.starts {
            steps.insert(RunStep(id: "choose", title: "Choose the model", state: run.phase == nil ? .current : .done),
                         at: 0)
        }
        let served = !record.starts || run.result != nil
        steps.append(RunStep(id: "use", title: "Switch to it", state: served ? .current : .pending))
        guard record.failed else {
            let progress = run.activity?.progress.map { (done: $0.done, total: $0.total) }
            return FooterContent(phase: .running(steps: steps, progress: progress, stopping: run.phase == .cancelling),
                                 cancel: run.isRunning ? { model.cancelModelServer() } : nil)
        }
        let retry = thisMacPending(report)
        let back = FooterButton(title: "Revert", action: revert)
        let again = retry.primary.map { FooterButton(title: "Try Again", action: $0.action) }
        if let error = record.error {
            return FooterContent(phase: .failed(title: nil, failure: VoiceWording.errorText(
                error, operation: "The agent wasn't changed.", titles: Wording.titles(model.config.value)),
                                                guidance: false), back: back, primary: again)
        }
        let failure = run.failure ?? StreamFailure("The model server didn't start.")
        if let said = Self.chooseModelFirst(failure) {
            return FooterContent(phase: .failed(title: said.title, failure: StreamFailure(said.message), guidance: true),
                                 back: back)
        }
        // The model chosen stays chosen (its server is what failed): said, never put back.
        let warned = record.model.map { name in
            StreamFailure(AgentsWording.modelKept(report.models.first { $0.name == name }?.title ?? name,
                                                  failure: failure.message), detail: failure.detail)
        } ?? failure
        return FooterContent(phase: .failed(title: ModelsWording.serverFailed, failure: warned, guidance: false),
                             back: back, primary: again)
    }

    /// A start refused for want of a model: choose one first.
    private static func chooseModelFirst(_ failure: StreamFailure) -> Guidance? {
        LocalRefusal.of(failure.message) == .needsModel
            ? Guidance(title: ModelsWording.chooseModelFirst, message: ModelsWording.chooseModelDetail) : nil
    }

    // MARK: - Shared

    /// Scrolls to `anchor` on This Mac and marks it for a few seconds.
    private func spotlight(_ anchor: String, proxy: ScrollViewProxy) {
        model.modelsSpotlight = nil
        picked = .thisMac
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

/// How Settings › Agents says things.
enum AgentsWording {
    /// A model chosen whose server then failed: why, then that the model stays chosen and
    /// local sessions fail until the server runs.
    static func modelKept(_ title: String, failure: String) -> String {
        "\(failure) \(title) stays chosen, so sessions on it fail until it starts."
    }

    /// Whether `LOCAL_AGENT_BASE_URL` points away from this Mac: not when it is blank or a
    /// loopback address.
    static func isElsewhere(_ baseURL: String?) -> Bool {
        guard let baseURL, let host = URLComponents(string: baseURL)?.host?.lowercased() else { return false }
        return !["127.0.0.1", "localhost", "::1", "[::1]"].contains(host)
    }

    /// What Apply on Claude or Codex does, or why it can't: one that isn't installed would
    /// stop Keryx starting.
    static func applyCloud(_ place: WorkPlace, installed: Bool) -> String {
        installed ? "Uses \(WizardWording.workPlace(place))."
            : "\(WizardWording.workPlace(place)) isn't installed on this Mac."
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
        case .serves: return "Uses \(model)."
        case .restarts: return "Restarts the model server with \(model)."
        case .starts(false): return "Starts \(model) on this Mac."
        case .starts(true): return "Installs llama.cpp, then starts \(model) on this Mac."
        }
    }

    /// What Apply on Your Own Server does, or what it waits for.
    static func applyElsewhere(address: String?, model: String?) -> String {
        guard let address, isElsewhere(address) else { return "Enter the server's address first." }
        return "Uses \(model ?? "the model") at \(address)."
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
}
