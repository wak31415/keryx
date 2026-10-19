import KeryxKit
import SwiftUI

/// Models: where Lyra's voice runs (OpenAI, this Mac, a server elsewhere), and who does the
/// work (Claude, Codex, a model on this Mac, a model server elsewhere). The choices are radio
/// cards, defaulted to what is set up now (OpenAI, Claude); only the chosen branch's controls
/// show. Continue needs each section answered — a key saved, a sign-in done, a model chosen —
/// not finished: a download started here is waited for on Checking.
package struct ModelsFrame: View {
    @Environment(AppModel.self) private var model
    @Environment(SetupWizard.self) private var wizard
    @State private var voicePlace: VoicePlace?
    @State private var workPlace: WorkPlace?
    /// The work's model on this Mac, and the voice's words model, as picked.
    @State private var workModel: String?
    @State private var wordsModel: String?
    /// This Mac's speech models, as picked; `nil` keeps what is set.
    @State private var hears: String?
    @State private var speaks: String?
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
        WizardPage(symbol: .system("cpu"), title: WizardWording.modelsTitle,
                   sentence: WizardWording.modelsSentence(who), position: wizard.position(facts)) {
            VStack(spacing: 10) {
                voiceSection(state, facts: facts, assistant: who)
                workSection(state, facts: facts)
                if let failure {
                    ErrorText(failure.said("The models weren't saved."))
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        } leading: {
            if !uncheckedAddresses.isEmpty {
                WaitingCaption(text: Self.checkTheAddress)
            } else if !state.voiceAnswered || !state.workAnswered {
                WaitingCaption(text: Self.waiting(state))
            }
        } trailing: {
            if saving { ProgressView().controlSize(.small) }
            Button("Back") { wizard.back() }
                .keyboardShortcut(.cancelAction)
                .disabled(saving)
            Button("Continue") { save(state, facts: facts) }
                .buttonStyle(.borderedProminent)
                .keyboardShortcut(.defaultAction)
                .disabled(!state.voiceAnswered || !state.workAnswered || !uncheckedAddresses.isEmpty || saving)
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

    /// Why Continue is not on yet, for the button row's leading edge.
    static func waiting(_ state: FrameState) -> String {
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
            let tight = ModelsRules.tight(model.models.value)
            WizardSection(title: title, state: state.voiceAnswered ? .done : .open) {
                VStack(alignment: .leading, spacing: 10) {
                    RadioCards(choices: VoicePlace.allCases,
                               selection: Binding { state.voice } set: { voicePlace = $0 },
                               title: WizardWording.voicePlace,
                               caption: { WizardWording.voiceCaption($0, tight: tight) })
                        .fixedSize(horizontal: false, vertical: true)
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
        case .openai: "OpenAI, key saved"
        case .thisMac: "On this Mac"
        case .elsewhere: "A voice server at \(model.voice.value?.baseUrl.map(VoiceWording.address) ?? "its address")"
        }
    }

    private func openAIBranch(_ facts: WizardFacts) -> some View {
        let row = facts.row("OPENAI_API_KEY")
        let saved = row?.set == true || model.voice.value?.openaiKeySet == true
        return VStack(alignment: .leading, spacing: 6) {
            HStack {
                StatusLine(tone: saved ? .ok : .none, text: saved ? "OpenAI API key saved" : "No OpenAI API key yet")
                Spacer()
                if !saved, let page = WizardWording.keyPage("OPENAI_API_KEY") {
                    Link("Get a Key", destination: page)
                        .font(.callout)
                        .foregroundStyle(.tint)
                }
                Button(saved ? "Change Key…" : "Add Key…") {
                    secret = SecretRequest(key: "OPENAI_API_KEY", title: row?.shownTitle ?? "OpenAI API key",
                                           replacing: saved)
                }
                .controlSize(.regular)
            }
            Text(pipelineCaption(.openai, fallback: WizardWording.speechToSpeech))
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }

    /// The way a mode speaks, as the CLI lists it (`pipelines`), else — until the voice is
    /// read — `fallback`.
    private func pipelineCaption(_ mode: VoiceMode, fallback: String) -> String {
        switch model.voice.value?.pipelines(for: mode)?.first {
        case "three-model"?: WizardWording.threeModels
        case "speech-to-speech"?: WizardWording.speechToSpeech
        default: fallback
        }
    }

    @ViewBuilder private func thisMacVoice(_ state: FrameState, facts: WizardFacts, assistant: String) -> some View {
        let here = model.voice.value?.here
        let report = model.models.value
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .top, spacing: 10) {
                column("Speech to Text") {
                    OptionMenu(key: "VOICE_SERVER_STT", title: "Speech to Text", current: hears ?? here?.stt ?? "") { hears = $0 }
                }
                .fixedSize()
                // The widest: a model's title is the longest of the three.
                column("Language Model") { thinks(state, facts: facts) }
                    .layoutPriority(1)
                // The voice under the model that speaks it, so Thinks has the room for a
                // model's whole title.
                column("Text to Speech") {
                    VStack(alignment: .leading, spacing: 4) {
                        OptionMenu(key: "VOICE_SERVER_TTS", title: "Text to Speech", current: speaks ?? here?.tts ?? "") {
                            speaks = $0
                        }
                        OptionMenu(key: "VOICE_SERVER_VOICE", title: "Voice", current: speaksIn ?? here?.voice ?? "") {
                            speaksIn = $0
                        }
                    }
                }
                .fixedSize()
            }
            Text(voiceCaption(state, facts: facts, report: report, assistant: assistant))
                .font(.caption)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    /// Under the voice's three models: this Mac, what the words model downloads (said here
    /// only when the work's section does not say it), and how the words are shared.
    private func voiceCaption(_ state: FrameState, facts: WizardFacts, report: ModelsReport?, assistant: String) -> String {
        var parts: [String] = []
        if let hardware = report?.hardware { parts.append(WizardWording.machine(hardware) + ".") }
        let ownModel = ModelsRules.voiceWordsIsAControl(facts: facts)
        if state.work != .thisMac || ownModel,
           let words = state.wordsModel.flatMap({ name in report?.models.first { $0.name == name } }) {
            parts.append(WizardWording.download(words))
        }
        if state.work == .thisMac, !ownModel || state.wordsModel == ModelsRules.sameAsWork {
            parts.append(WizardWording.sharedWords(tight: ModelsRules.tight(report) || report?.voiceLlmSeparate == false,
                                                   assistant: assistant))
        } else if state.wordsModel == ModelsRules.keep {
            parts.append(WizardWording.keptWords)
        }
        return parts.joined(separator: " ")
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
                if state.work == .thisMac { Text(WizardWording.sameAsWork).tag(ModelsRules.sameAsWork) }
                ForEach(ModelsRules.voiceChoices(report)) { entry in
                    Text(VoiceLLMWording.menuTitle(entry, recommended: report?.voiceLlmRecommended)).tag(entry.name)
                }
            }
            .labelsHidden()
            .disabled(model.voice.value == nil)
        } else if state.work == .thisMac {
            // Today's shared behaviour: the work's model, said as a menu that cannot change.
            Picker("Language Model", selection: .constant("")) {
                Text(WizardWording.sameAsWork).tag("")
            }
            .labelsHidden()
            .disabled(true)
        } else {
            Picker("Language Model", selection: Binding { state.wordsModel ?? "" } set: { wordsModel = $0 }) {
                ForEach(fitting) { Text($0.title).tag($0.name) }
            }
            .labelsHidden()
        }
    }

    private func column<Content: View>(_ title: String, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            content()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    // MARK: - The work

    @ViewBuilder private func workSection(_ state: FrameState, facts: WizardFacts) -> some View {
        if state.workFolded {
            FoldedSection(title: "Coding Agent", summary: workSummary(state.work)) { changing.insert("work") }
        } else {
            WizardSection(title: "Coding Agent", state: state.workAnswered ? .done : .open) {
                VStack(alignment: .leading, spacing: 10) {
                    RadioCards(choices: WorkPlace.allCases,
                               selection: Binding { state.work } set: { workPlace = $0 },
                               title: WizardWording.workPlace, caption: WizardWording.workCaption,
                               unavailable: unavailable)
                        .fixedSize(horizontal: false, vertical: true)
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
        case .claude, .codex: "\(WizardWording.workPlace(place)), signed in"
        case .thisMac: "\(model.models.value?.servers.llm.model.map(modelTitle) ?? "A model") on this Mac"
        case .elsewhere: "A model server at \(model.models.value?.servers.localAgent.baseUrl ?? "its address")"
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
                StatusLine(tone: .ok, text: WizardWording.signedIn(how, agent: name))
                Spacer()
                Button("Sign In Again…") { signingIn = provider }
                    .controlSize(.regular)
            }
        } else if keyRow?.set == true {
            HStack {
                StatusLine(tone: .ok, text: "\(keyRow?.shownTitle ?? "API key") saved")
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
                } else {
                    StatusLine(tone: .none, text: "Not signed in")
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
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Picker("Model", selection: Binding { state.workModel ?? "" } set: { workModel = $0 }) {
                    ForEach(fitting) { entry in
                        Text(entry.title).tag(entry.name)
                    }
                }
                .labelsHidden()
                .fixedSize()
                if let chosen {
                    ForEach(Self.badges(chosen), id: \.self) { badge in
                        Text(badge)
                            .font(.caption.weight(.medium))
                            .foregroundStyle(.secondary)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(.quaternary, in: Capsule())
                    }
                }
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

    /// The catalog's badges for a model: Recommended, Tested.
    static func badges(_ entry: CatalogModel) -> [String] {
        [entry.recommended ? "Recommended" : nil, entry.tested ? "Tested" : nil].compactMap { $0 }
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
                           text: "Downloading — \(RunSteps.sizes(done: done, total: total) ?? "")",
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
            StatusLine(tone: entry.downloaded ? .ok : .none,
                       text: entry.downloaded ? "Downloaded" : "\(Formatting.gigabytes(entry.sizeGb)) to download")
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
            let choice = ModelsChoice(voice: state.voice, work: state.work, hears: hears, speaks: speaks,
                                      speaksIn: speaksIn, wordsModel: state.wordsModel, serverModel: serverModel,
                                      harness: harness)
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
                HStack(spacing: 12) {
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
                .font(.callout)
            }
            if saving {
                StatusLine(tone: .working, text: "Asking \(VoiceWording.address(trimmed)) for its models…")
            } else if let failure {
                ErrorText(failure.said("The address wasn't saved."))
            } else if let note = OptionWording.note(list) {
                StatusLine(tone: .warning, text: note)
            } else if let saved, list?.value?.live == true {
                StatusLine(tone: .ok, text: "\(VoiceWording.address(saved)) answered")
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
                StatusLine(tone: .working, text: "Opening a Realtime session…")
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
            } else if voice?.kind == .server {
                StatusLine(tone: .ok, text: "In use at \(voice?.baseUrl.map(VoiceWording.address) ?? "")")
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
                        footnote: VoiceWording.keyFootnote, keep: { typed in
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
