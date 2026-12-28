import KeryxKit
import SwiftUI

/// Models: where Lyra's voice runs (OpenAI, this Mac, a server of the owner's own), and what
/// runs the sessions (Claude, Codex, a model on this Mac, a server of the owner's own). Each is
/// a line to choose, defaulted to what is set up now (OpenAI, Claude); only the chosen one's
/// controls show. Continue needs each section answered — a key saved, a sign-in done, a model chosen —
/// not finished: a download started here is waited for on Checking.
package struct ModelsFrame: View {
    @Environment(AppModel.self) private var model
    @Environment(SetupWizard.self) private var wizard
    @State private var voicePlace: VoicePlace?
    @State private var workPlace: WorkPlace?
    /// The work's model on this Mac, and the voice's words model, as picked.
    @State private var workModel: String?
    @State private var wordsModel: String?
    /// This Mac's voice, as picked; `nil` keeps what is set.
    @State private var speaksIn: String?
    /// A model server elsewhere's model and harness, as picked.
    @State private var serverModel: String?
    @State private var harness: String?
    /// Pay with the plan's sign-in (true) or an API key, per cloud agent.
    @State private var usePlan: [WorkPlace: Bool] = [:]
    @State private var signingIn: SignInProvider?
    @State private var secret: SecretRequest?
    @State private var changing: Set<String> = []
    @State private var saving = false
    @State private var failure: KeryxError?
    /// A server address typed and not yet checked — the voice server's, the model server's.
    /// Continue saves neither (Check is what saves one), so it waits for the Check rather
    /// than go on with the address saved before.
    @State private var uncheckedAddresses: Set<String> = []

    /// The catalog's: the choices already made.
    package init(voice: VoicePlace? = nil, work: WorkPlace? = nil, changing: Set<String> = []) {
        _voicePlace = State(initialValue: voice)
        _workPlace = State(initialValue: work)
        _changing = State(initialValue: changing)
    }

    package var body: some View {
        let facts = WizardFacts(model)
        let who = WizardWording.assistant(facts, status: model.status.value)
        let state = state(facts)
        WizardPage(title: WizardWording.modelsTitle, position: wizard.position(facts)) {
            VStack(spacing: 10) {
                voiceSection(state, facts: facts, assistant: who)
                workSection(state, facts: facts)
                if let failure {
                    ErrorText(failure.said("The models weren't saved."))
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        } trailing: {
            Button("Back") { wizard.back() }
                .keyboardShortcut(.cancelAction)
                .disabled(saving)
            ContinueButton(waiting: uncheckedAddresses.isEmpty ? Self.waiting(state) : Self.checkTheAddress,
                           saving: saving) { save(state, facts: facts) }
        }
        .sheet(item: $secret) { request in
            SecretSheet(key: request.key, title: request.title, replacing: request.replacing)
        }
        .sheet(item: $signingIn, onDismiss: { Task { await model.refresh(.doctor, .config) } }) { provider in
            SignInSheet(kind: provider)
        }
        .task { await model.refresh(.voice, .models, .doctor, .config) }
    }

    /// Why Continue is off while a server's new address has not been checked.
    static let checkTheAddress = "Check the new address to continue"

    /// Why Continue is not on yet; `nil` once both are answered.
    static func waiting(_ state: FrameState) -> String? {
        var wanted: [String] = []
        if !state.voiceAnswered {
            let voice: String = switch state.voice {
            case .openai: "add a key"
            case .thisMac: "choose a model"
            case .elsewhere: "check the voice server"
            }
            wanted.append(voice)
        }
        if !state.workAnswered {
            let work: String = switch state.work {
            case .claude, .codex: "sign in"
            case .thisMac: "choose a model"
            case .elsewhere: "check the model server"
            }
            wanted.append(work)
        }
        guard !wanted.isEmpty else { return nil }
        var seen: Set<String> = []
        let said = wanted.filter { seen.insert($0).inserted }
        return Wording.capitalised(Wording.list(said)) + " to continue"
    }

    // MARK: - Where things stand

    /// The frame's choices, and whether each section is answered.
    struct FrameState {
        var voice: VoicePlace
        var work: WorkPlace
        var workModel: String?
        var wordsModel: String?
        var voiceAnswered: Bool
        var workAnswered: Bool
        var voiceFolded: Bool
        var workFolded: Bool
    }

    private func state(_ facts: WizardFacts) -> FrameState {
        let voice = voicePlace ?? wizard.voicePlace ?? VoicePlace.current(model.voice.value)
        let work = workPlace ?? wizard.workPlace ?? WorkPlace.current(facts, models: model.models.value)
        let report = model.models.value
        let chosenWork = workModel ?? wizard.workModel ?? ModelsRules.workModel(report, voiceHere: voice == .thisMac)
        // The voice's words: its own "Thinks" from a CLI with a voice LLM (the pick, what was
        // chosen this run, else the owner's rule on a first set-up and what is set otherwise),
        // else the work's when it runs here, else the one picked for it.
        let words: String? = if ModelsRules.voiceWordsIsAControl(facts: facts) {
            ModelsRules.thinks(
                (wordsModel == ModelsRules.unpicked ? nil : wordsModel) ?? wizard.voiceLLM?.thinks
                    ?? ModelsRules.voiceWords(report, voice: model.voice.value,
                                              firstSetUp: ModelsRules.firstSetUp(wizard.mode, voice: model.voice.value,
                                                                                 facts: facts),
                                              workHere: work == .thisMac),
                workHere: work == .thisMac)
        } else if work == .thisMac {
            chosenWork
        } else {
            wordsModel ?? wizard.voiceWordsModel ?? ModelsRules.workModel(report, voiceHere: true)
        }
        let keySaved = facts.row("OPENAI_API_KEY")?.set == true || model.voice.value?.openaiKeySet == true
        let voiceAnswered = ModelsRules.voiceAnswered(voice, voice: model.voice.value, keySaved: keySaved,
                                                      wordsModel: words)
        let workAnswered = ModelsRules.workAnswered(work, signedIn: signedIn(work),
                                                    keySaved: ModelsRules.keyFor(work).map { facts.row($0)?.set == true } ?? false,
                                                    model: work == .elsewhere ? (serverModel ?? facts.text("LOCAL_AGENT_MODEL"))
                                                        : chosenWork, facts: facts)
        let first = wizard.mode == .firstRun
        return FrameState(voice: voice, work: work, workModel: chosenWork, wordsModel: words,
                          voiceAnswered: voiceAnswered, workAnswered: workAnswered,
                          voiceFolded: first && facts.done("voice") && !changing.contains("voice"),
                          workFolded: first && facts.done("agents") && !changing.contains("work"))
    }

    /// The doctor says the agent is signed in, or this run's sign-in to it finished.
    private func signedIn(_ work: WorkPlace) -> Bool {
        guard let provider = work.provider else { return false }
        if model.signInRun.result?.name == provider.rawValue { return true }
        if case .signedIn = AgentSignInWording.state(provider, doctor: model.doctor.value) { return true }
        return false
    }

    // MARK: - The voice

    @ViewBuilder private func voiceSection(_ state: FrameState, facts: WizardFacts, assistant: String) -> some View {
        let title = "Voice"
        if state.voiceFolded {
            FoldedSection(title: title, summary: voiceSummary(state.voice)) { changing.insert("voice") }
        } else {
            WizardSection(title: title, state: state.voiceAnswered ? .done : .open) {
                VStack(alignment: .leading, spacing: 8) {
                    RadioRows(choices: VoicePlace.allCases,
                              selection: Binding { state.voice } set: { voicePlace = $0 },
                              title: WizardWording.voicePlace, caption: WizardWording.voiceCaption)
                    Divider()
                    switch state.voice {
                    case .openai: openAIBranch(facts)
                    case .thisMac: thisMacVoice(state, facts: facts, assistant: assistant)
                    case .elsewhere: VoiceServerBranch(voice: model.voice.value, unchecked: unchecked("voice"))
                    }
                }
            }
        }
    }

    private func voiceSummary(_ place: VoicePlace) -> String {
        switch place {
        case .openai, .thisMac: WizardWording.voicePlace(place)
        case .elsewhere: model.voice.value?.baseUrl.map(VoiceWording.address) ?? WizardWording.voicePlace(place)
        }
    }

    private func openAIBranch(_ facts: WizardFacts) -> some View {
        let row = facts.row("OPENAI_API_KEY")
        let saved = row?.set == true || model.voice.value?.openaiKeySet == true
        return HStack {
            Text("API key")
            Spacer()
            if !saved, let page = WizardWording.keyPage("OPENAI_API_KEY") {
                Link("Get a Key", destination: page)
                    .foregroundStyle(.tint)
            }
            Button(saved ? "Change Key…" : "Add Key…") {
                secret = SecretRequest(key: "OPENAI_API_KEY", title: row?.shownTitle ?? "OpenAI API key",
                                       replacing: saved)
            }
            .controlSize(.regular)
        }
    }

    private func row<Control: View>(_ title: String, @ViewBuilder _ control: () -> Control) -> some View {
        HStack {
            Text(title)
            Spacer()
            control()
        }
    }

    /// The voice's language model and — while Kokoro, which has several, speaks it — its voice.
    @ViewBuilder private func thisMacVoice(_ state: FrameState, facts: WizardFacts, assistant: String) -> some View {
        let here = model.voice.value?.here
        let report = model.models.value
        let shared = state.work == .thisMac
            && (!ModelsRules.voiceWordsIsAControl(facts: facts) || state.wordsModel == ModelsRules.sameAsWork)
        row("Language model") { thinks(state, facts: facts) }
            .help(shared ? WizardWording.sharedWords(tight: ModelsRules.tight(report) || report?.voiceLlmSeparate == false,
                                                     assistant: assistant) : "")
        if here?.tts == "kokoro" {
            row("Voice") {
                OptionMenu(key: "VOICE_SERVER_VOICE", title: "Voice", current: speaksIn ?? here?.voice ?? "") {
                    speaksIn = $0
                }
            }
        }
    }

    /// The voice's "Thinks" model: its own pop-up once the CLI has a voice LLM of its own
    /// (`VOICE_LLM_MODEL`) — the work's model when that runs here, a model of its own, or the
    /// words as set when they are elsewhere; else (an older CLI) the work's model when that
    /// runs here, else the model its words come from.
    @ViewBuilder private func thinks(_ state: FrameState, facts: WizardFacts) -> some View {
        let report = model.models.value
        let fitting = ModelsRules.fitting(report)
        if ModelsRules.voiceWordsIsAControl(facts: facts) {
            // Nothing yet: the voice still loading (never the recommendation in its place), or
            // nothing the CLI would pick.
            let none = model.voice.value == nil ? WizardWording.loading : WizardWording.chooseModel
            Picker("Language Model", selection: Binding { state.wordsModel ?? ModelsRules.unpicked } set: { wordsModel = $0 }) {
                if state.wordsModel == nil { Text(none).tag(ModelsRules.unpicked) }
                if state.wordsModel == ModelsRules.keep { Text(WizardWording.asSetNow).tag(ModelsRules.keep) }
                if state.work == .thisMac { Text(VoiceLLMWording.shared).tag(ModelsRules.sameAsWork) }
                ForEach(ModelsRules.voiceChoices(report)) { entry in
                    Text(VoiceLLMWording.menuTitle(entry, recommended: report?.voiceLlmRecommended)).tag(entry.name)
                }
            }
            .labelsHidden()
            .fixedSize()
            .disabled(model.voice.value == nil)
        } else if state.work == .thisMac {
            // Today's shared behaviour: the work's model, said as a menu that cannot change.
            Picker("Language Model", selection: .constant("")) {
                Text(VoiceLLMWording.shared).tag("")
            }
            .labelsHidden()
            .fixedSize()
            .disabled(true)
        } else {
            Picker("Language Model", selection: Binding { state.wordsModel ?? "" } set: { wordsModel = $0 }) {
                ForEach(fitting) { Text(VoiceLLMWording.menuTitle($0, recommended: nil)).tag($0.name) }
            }
            .labelsHidden()
            .fixedSize()
        }
    }

    // MARK: - The work

    @ViewBuilder private func workSection(_ state: FrameState, facts: WizardFacts) -> some View {
        if state.workFolded {
            FoldedSection(title: "Agent", summary: workSummary(state.work)) { changing.insert("work") }
        } else {
            WizardSection(title: "Agent", state: state.workAnswered ? .done : .open) {
                VStack(alignment: .leading, spacing: 8) {
                    RadioRows(choices: WorkPlace.allCases,
                              selection: Binding { state.work } set: { workPlace = $0 },
                              title: WizardWording.workPlace, caption: WizardWording.workCaption,
                              unavailable: unavailable)
                    Divider()
                    switch state.work {
                    case .claude, .codex: cloudAgent(state.work, facts: facts)
                    case .thisMac: localModel(state)
                    case .elsewhere: modelServer(facts)
                    }
                }
            }
        }
    }

    private func workSummary(_ place: WorkPlace) -> String {
        switch place {
        case .claude, .codex: WizardWording.workPlace(place)
        case .thisMac: model.models.value?.servers.llm.model.map(modelTitle) ?? WizardWording.workPlace(place)
        case .elsewhere: model.models.value?.servers.localAgent.baseUrl.map(VoiceWording.address)
            ?? WizardWording.workPlace(place)
        }
    }

    private func modelTitle(_ name: String) -> String {
        model.models.value?.models.first { $0.name == name }?.title ?? name
    }

    /// A cloud agent whose SDK isn't in this copy of Keryx.
    private func unavailable(_ place: WorkPlace) -> String? {
        guard let provider = place.provider,
              AgentSignInWording.state(provider, doctor: model.doctor.value) == .notInstalled else { return nil }
        return "Not installed"
    }

    @ViewBuilder private func cloudAgent(_ place: WorkPlace, facts: WizardFacts) -> some View {
        let provider = place.provider ?? .claude
        let name = SignInWording.name(provider)
        let keyRow = ModelsRules.keyFor(place).flatMap(facts.row)
        let plan = usePlan[place] ?? true
        if signedIn(place) {
            let how: String? = if case let .signedIn(how) = AgentSignInWording.state(provider, doctor: model.doctor.value) {
                how
            } else { nil }
            HStack {
                Text(WizardWording.signedIn(how, agent: name))
                    .foregroundStyle(.secondary)
                Spacer()
                Button("Sign In Again…") { signingIn = provider }
                    .controlSize(.regular)
            }
        } else if keyRow?.set == true {
            HStack {
                Text("API key")
                Spacer()
                Button("Change Key…") { askKey(place, row: keyRow) }
                    .controlSize(.regular)
            }
        } else {
            HStack(spacing: 10) {
                Picker("Pay with", selection: Binding { plan } set: { usePlan[place] = $0 }) {
                    Text("My Plan").tag(true)
                    Text("API Key").tag(false)
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .fixedSize()
                if model.signInRun.isRunning, model.signingIn == provider {
                    StatusLine(tone: .working, text: "Waiting for your browser…")
                }
                Spacer()
                if plan {
                    Button("Sign In…") { signingIn = provider }
                        .controlSize(.regular)
                } else {
                    if let key = ModelsRules.keyFor(place), let page = WizardWording.keyPage(key) {
                        Link("Get a Key", destination: page)
                            .font(.callout)
                            .foregroundStyle(.tint)
                    }
                    Button("Add Key…") { askKey(place, row: keyRow) }
                        .controlSize(.regular)
                }
            }
        }
    }

    private func askKey(_ place: WorkPlace, row: ConfigRow?) {
        guard let key = ModelsRules.keyFor(place) else { return }
        secret = SecretRequest(key: key, title: row?.shownTitle ?? FixAction.humanised(key),
                               replacing: row?.set == true)
    }

    @ViewBuilder private func localModel(_ state: FrameState) -> some View {
        let report = model.models.value
        // Beside a voice with a model of its own here, the models that leave room for it.
        let ownVoice = state.voice == .thisMac && VoiceLLMPick.of(state.wordsModel).map { $0 != .shared } == true
        let fitting = ModelsRules.fitting(report, ownVoice: ownVoice)
        let chosen = state.workModel.flatMap { name in report?.models.first { $0.name == name } }
        // The model chosen is in the menu whether or not it fits, or the menu would be blank.
        let offered = fitting + [chosen].compactMap { $0 }.filter { entry in !fitting.contains { $0.name == entry.name } }
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Picker("Model", selection: Binding { state.workModel ?? "" } set: { workModel = $0 }) {
                    ForEach(offered) { entry in
                        Text(VoiceLLMWording.menuTitle(entry, recommended: entry.recommended ? entry.name : nil,
                                                       tooBig: false))
                            .tag(entry.name)
                    }
                }
                .labelsHidden()
                .fixedSize()
                Spacer(minLength: 0)
                if let chosen, !chosen.downloaded, !downloading(chosen.name) {
                    Button("Download") {
                        wizard.stopped.remove(.download(chosen.name))
                        model.download(chosen.name)
                    }
                    .controlSize(.regular)
                    .fixedSize()
                    .disabled(model.downloads.isBusy)
                }
            }
            if let chosen { downloadLine(chosen) }
        }
    }

    private func downloading(_ name: String) -> Bool {
        if case .running? = model.downloads.active[name] { return true }
        return model.downloads.active[name] == .cancelling
    }

    @ViewBuilder private func downloadLine(_ entry: CatalogModel) -> some View {
        switch model.downloads.active[entry.name] {
        case let .running(done, total)?:
            HStack(spacing: 10) {
                StatusLine(tone: .working,
                           text: "Downloading \(RunSteps.sizes(done: done, total: total) ?? "")",
                           fraction: total > 0 ? Double(done) / Double(total) : nil)
                Button("Cancel") {
                    wizard.stopped.insert(.download(entry.name))
                    model.downloads.cancel(entry.name)
                }
                .controlSize(.regular)
            }
        case .cancelling?:
            StatusLine(tone: .working, text: "Stopping…")
        case let .failed(failure)?:
            ErrorText(failure)
        default:
            EmptyView()
        }
    }

    /// A model server elsewhere: its address (saved by Check, so its models can be asked of
    /// it), a key on stdin, the model from the server's own list, and the harness.
    private func modelServer(_ facts: WizardFacts) -> some View {
        ModelServerBranch(facts: facts, model: Binding { serverModel ?? facts.text("LOCAL_AGENT_MODEL") ?? "" }
                            set: { serverModel = $0 },
                          harness: Binding { harness ?? facts.text("LOCAL_AGENT_API") ?? "" } set: { harness = $0 },
                          unchecked: unchecked("work"))
    }

    /// Whether `branch`'s server address is typed and not checked, as the branch says it.
    private func unchecked(_ branch: String) -> Binding<Bool> {
        Binding { uncheckedAddresses.contains(branch) } set: { unchecked in
            if unchecked { uncheckedAddresses.insert(branch) } else { uncheckedAddresses.remove(branch) }
        }
    }

    // MARK: - Continue

    private func save(_ state: FrameState, facts: WizardFacts) {
        saving = true
        failure = nil
        let from = wizard.path
        Task {
            defer { saving = false }
            let choice = ModelsChoice(voice: state.voice, work: state.work, speaksIn: speaksIn,
                                      wordsModel: state.wordsModel, serverModel: serverModel, harness: harness)
            let writes = ModelsRules.writes(choice, facts: facts, voice: model.voice.value, models: model.models.value)
            if let error = await WizardWrite.apply(writes, with: model) {
                failure = error
                return
            }
            let own = ModelsRules.voiceWordsIsAControl(facts: facts)
            wizard.choose(voice: state.voice, work: state.work,
                          workModel: state.work == .thisMac ? state.workModel : nil,
                          voiceWordsModel: state.voice == .thisMac && state.work != .thisMac && !own ? state.wordsModel : nil,
                          voiceLLM: state.voice == .thisMac && own ? VoiceLLMPick.of(state.wordsModel) : nil)
            // A first run starts the downloads now, to run while the rest is asked; a review
            // starts nothing without a click.
            if wizard.mode == .firstRun { startDownloads(state) }
            await model.refresh(.voice, .models, .doctor)
            await wizard.moveOn(model, from: from)
        }
    }

    /// The downloads the choices need, started now so they run while the rest is asked:
    /// the model, and this Mac's speech models.
    private func startDownloads(_ state: FrameState) {
        let report = model.models.value
        let ownWords: String? = if case let .own(name)? = VoiceLLMPick.of(state.wordsModel) { name } else { nil }
        let voiceModel = ModelsRules.voiceWordsIsAControl(facts: WizardFacts(model)) ? ownWords : state.wordsModel
        let wanted = state.work == .thisMac ? state.workModel : state.voice == .thisMac ? voiceModel : nil
        if let wanted, let entry = report?.models.first(where: { $0.name == wanted }), !entry.downloaded,
           !model.downloads.isBusy, !wizard.stopped.contains(.download(wanted)) {
            model.download(wanted)
        }
        if state.voice == .thisMac, model.voice.value?.here.modelsReady == false, model.canDownloadVoiceModels {
            model.downloadVoiceModels()
        }
    }
}

/// A model server elsewhere, compactly: the address and Check, which saves it and asks the
/// server for its models (`config options LOCAL_AGENT_MODEL`, live); the key, saved on
/// stdin by the secret sheet; the model and the harness, saved on Continue.
private struct ModelServerBranch: View {
    let facts: WizardFacts
    @Binding var model: String
    @Binding var harness: String
    /// The address typed differs from the one saved: Check has not saved it yet.
    @Binding var unchecked: Bool

    @Environment(AppModel.self) private var app
    @State private var address = ""
    /// The address Check last saved, as typed: the CLI may store it in a form of its own.
    @State private var checked: String?
    @State private var saving = false
    @State private var failure: KeryxError?
    @State private var editingKey = false

    var body: some View {
        let saved = facts.text("LOCAL_AGENT_BASE_URL")
        let trimmed = address.trimmingCharacters(in: .whitespacesAndNewlines)
        let list = app.options["LOCAL_AGENT_MODEL"]
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                TextField("Address", text: $address, prompt: Text("http://gpu-box:11434/v1"))
                    .textFieldStyle(.roundedBorder)
                    .onSubmit(check)
                Button(facts.row("LOCAL_AGENT_API_KEY")?.set == true ? "Key Set" : "Key…") { editingKey = true }
                    .controlSize(.regular)
                Button("Check") { check() }
                    .controlSize(.regular)
                    .disabled(trimmed.isEmpty || saving)
            }
            if saved != nil {
                HStack(spacing: 16) {
                    LabeledContent("Model") {
                        OptionMenu(key: "LOCAL_AGENT_MODEL", title: "Model", current: model) { model = $0 }
                    }
                    .fixedSize()
                    LabeledContent("API") {
                        Picker("API", selection: $harness) {
                            if let row = facts.row("LOCAL_AGENT_API") {
                                ForEach(row.choices ?? [], id: \.self) { choice in
                                    Text(Self.harness(choice) ?? ConfigWording.choiceTitle(choice, for: row)).tag(choice)
                                }
                            }
                        }
                        .labelsHidden()
                        .fixedSize()
                    }
                    .fixedSize()
                    Spacer(minLength: 0)
                }
            }
            if saving {
                StatusLine(tone: .working, text: "Checking…")
            } else if let failure {
                ErrorText(failure.said("The address wasn't saved."))
            } else if let note = OptionWording.note(list) {
                StatusLine(tone: .warning, text: note)
            }
        }
        .onAppear { if address.isEmpty { address = saved ?? "" } }
        .onChange(of: !trimmed.isEmpty && trimmed != saved && trimmed != checked, initial: true) { _, differs in
            unchecked = differs
        }
        .onDisappear { unchecked = false }
        .sheet(isPresented: $editingKey) {
            SecretSheet(key: "LOCAL_AGENT_API_KEY", title: facts.row("LOCAL_AGENT_API_KEY")?.shownTitle ?? "API key",
                        replacing: facts.row("LOCAL_AGENT_API_KEY")?.set == true)
        }
    }

    /// How Keryx talks to the server, in the words of whose protocol it is.
    static func harness(_ choice: String) -> String? {
        switch choice {
        case "anthropic-messages": "Anthropic"
        case "openai-responses": "OpenAI"
        default: nil
        }
    }

    /// Saves the address, then reads the server's models afresh.
    private func check() {
        let url = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !url.isEmpty, !saving else { return }
        saving = true
        failure = nil
        Task {
            defer { saving = false }
            if url != facts.text("LOCAL_AGENT_BASE_URL"), let error = await app.set(key: "LOCAL_AGENT_BASE_URL", to: url) {
                failure = error
                return
            }
            checked = url
            await app.loadOptions("LOCAL_AGENT_MODEL", force: true)
        }
    }
}

/// A voice server elsewhere: its address, a key kept in memory until it is sent on stdin,
/// and Check, which opens a Realtime session before it saves (`voice use server`). One that
/// did not answer is said in red, with Use It Anyway.
private struct VoiceServerBranch: View {
    let voice: VoiceStatus?
    /// The address typed differs from the one in use: Check (or Use It Anyway) has not saved
    /// it yet — saved only once `voice use server` has checked it.
    @Binding var unchecked: Bool

    @Environment(AppModel.self) private var model
    @State private var address = ""
    /// The address Check (or Use It Anyway) last saved, as typed.
    @State private var checked: String?
    @State private var key: String?
    @State private var editingKey = false
    @State private var checking = false
    @State private var answer: VoiceServerResult?
    @State private var failure: KeryxError?

    var body: some View {
        let trimmed = address.trimmingCharacters(in: .whitespacesAndNewlines)
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                TextField("Address", text: $address, prompt: Text("http://gpu-box:8765"))
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { check(keepAnyway: false) }
                Button(key == nil ? "Key…" : "Key Set") { editingKey = true }
                    .controlSize(.regular)
                Button("Check") { check(keepAnyway: false) }
                    .controlSize(.regular)
                    .disabled(trimmed.isEmpty || checking)
            }
            .disabled(checking)
            if checking {
                StatusLine(tone: .working, text: "Checking…")
            } else if let answer {
                ForEach(answer.warnings, id: \.self) { StatusLine(tone: .warning, text: VoiceWording.sentence($0)) }
                if answer.saved != nil {
                    StatusLine(tone: .ok, text: "Saved")
                } else if let problem = answer.problem {
                    HStack {
                        StatusLine(tone: .problem, text: VoiceWording.sentence(problem))
                        Spacer()
                        Button("Use It Anyway") { check(keepAnyway: true) }
                            .controlSize(.regular)
                    }
                }
            } else if let failure {
                ErrorText(failure.said("The voice server wasn't checked."))
            }
        }
        .onAppear { if address.isEmpty, voice?.kind == .server { address = voice?.baseUrl ?? "" } }
        .onChange(of: address) { answer = nil }
        .onChange(of: !trimmed.isEmpty && trimmed != inUse && trimmed != checked, initial: true) { _, differs in
            unchecked = differs
        }
        .onDisappear { unchecked = false }
        .sheet(isPresented: $editingKey) {
            SecretSheet(key: "VOICE_API_KEY", title: "Voice server API key", replacing: false, typed: "",
                        keep: { typed in
                            let trimmed = typed.trimmingCharacters(in: .whitespacesAndNewlines)
                            key = trimmed.isEmpty ? nil : trimmed
                        })
        }
    }

    /// The voice server's address in use now, if the voice is on one.
    private var inUse: String? { voice?.kind == .server ? voice?.baseUrl : nil }

    private func check(keepAnyway: Bool) {
        let url = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !url.isEmpty, !checking else { return }
        checking = true
        failure = nil
        Task {
            defer { checking = false }
            switch await model.useVoiceServer(url: url, key: VoiceWording.serverKey(typed: key, clearing: false),
                                              keepAnyway: keepAnyway) {
            case let .success(result):
                answer = result
                if result.saved != nil {
                    key = nil
                    checked = url
                }
            case let .failure(error):
                failure = error
            }
        }
    }
}
