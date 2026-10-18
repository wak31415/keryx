import KeryxKit
import SwiftUI

/// Settings › Voice: the language a call is in, then how the assistant speaks — Cloud
/// (OpenAI Realtime) or Local (a voice server on this Mac, or on another computer) — and
/// everything each needs, this Mac's speech models and voice LLM server included; then the
/// tab's advanced settings. What is picked is what is in use: Cloud is saved the moment it is
/// picked; a local way, which has a server to start or check first, ends its section with
/// an Apply bar saying what Apply does, and until it has worked the one in use stays so.
/// Once one is saved, the banner at the top offers the restart that loads it.
public struct VoiceView: View {
    /// The settings this view edits in place: every key setting of the Voice tab.
    static let keys: Set<String> = [
        "TRANSCRIPTION_LANGUAGE", "VOICE_MODE", "OPENAI_API_KEY", "OPENAI_REALTIME_MODEL", "OPENAI_VOICE",
        "VOICE_SERVER_STT", "VOICE_SERVER_TTS", "VOICE_SERVER_VOICE", "VOICE_LLM", "VOICE_LLM_MODEL",
        "VOICE_LLM_BASE_URL", "VOICE_LLM_API_KEY", "VOICE_BASE_URL", "VOICE_API_KEY",
    ]

    /// The local way Local opens on: the one in use, else This Mac.
    static func local(inUse: VoiceMode?) -> VoiceMode {
        inUse?.isLocal == true ? inUse! : .here
    }

    /// The way a request shows: This Mac for the wizard's Set Up Voice on This Mac, the
    /// local way in use for Local.
    static func picked(for request: AppRequest, inUse: VoiceMode?) -> VoiceMode {
        RequestAnswer.of(request) == .voiceHere ? .here : local(inUse: inUse)
    }

    /// Whether a request asks for This Mac's Apply: the wizard's, and Local's never.
    static func asksSetUp(_ request: AppRequest) -> Bool {
        RequestAnswer.of(request) == .voiceHere
    }

    /// The way a setting asked for by its key is edited on; nil for one every way shows.
    static func mode(focusing key: String) -> VoiceMode? {
        switch key {
        case "OPENAI_API_KEY", "OPENAI_REALTIME_MODEL", "OPENAI_VOICE": .openai
        case "VOICE_BASE_URL", "VOICE_API_KEY": .server
        // The ports and the extra flags are Advanced's, shown whichever way is.
        case "VOICE_SERVER_ARGS", "VOICE_SERVER_PORT", "VOICE_LLM_SERVER_PORT": nil
        case _ where key.hasPrefix("VOICE_SERVER_") || key.hasPrefix("VOICE_LLM"): .here
        default: nil
        }
    }

    /// This screen answers `request` (`RequestAnswer`): This Mac's Apply, and the Local
    /// branch.
    static func answers(_ request: AppRequest?) -> Bool {
        let answer = request.map(RequestAnswer.of)
        return answer == .voiceHere || answer == .local(.voice)
    }

    @Environment(AppModel.self) private var model
    /// The way picked on screen; `nil` until the owner picks one, which shows the one in use.
    @State private var picked: VoiceMode?
    /// Cloud, picked, is being saved.
    @State private var savingCloud = false
    @State private var cloudFailure: KeryxError?
    private let server: ServerSection.Start
    /// Whether the Advanced disclosure starts open (the catalog's).
    private let advancedOpen: Bool
    /// The voice LLM's source picked when the screen appears (the catalog's).
    private let llm: VoiceLLMSource?
    /// The Kokoro voice picked on This Mac when the screen appears (the catalog's).
    private let kokoro: String?

    public init() {
        self.init(mode: nil)
    }

    /// `mode`: the way picked when the screen appears; `server`: the server section's state
    /// then; `advancedOpen`: the Advanced disclosure open; `llm`, `kokoro`: the voice LLM's
    /// source and the Kokoro voice picked (the catalog's).
    package init(mode: VoiceMode? = nil, server: ServerSection.Start = .init(), advancedOpen: Bool = false,
                 llm: VoiceLLMSource? = nil, kokoro: String? = nil) {
        _picked = State(initialValue: mode)
        self.server = server
        self.advancedOpen = advancedOpen
        self.llm = llm
        self.kokoro = kokoro
    }

    public var body: some View {
        StateView(model.voice, section: "Voice", retry: { Task { await model.refresh(.voice) } }) { voice in
            let inUse = voice.kind ?? .openai
            let chosen = picked ?? inUse
            ScrollViewReader { proxy in
                Form {
                    if model.configNeedsRestart {
                        RestartBanner()
                    }
                    if let language = model.config.value?.first(where: { $0.key == "TRANSCRIPTION_LANGUAGE" }) {
                        Section {
                            ConfigRows(rows: [language], titles: Wording.titles(model.config.value),
                                       focus: model.settingsFocus)
                        } footer: {
                            Text("Applies to Cloud and Local.")
                                .font(.callout)
                                .foregroundStyle(.secondary)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                    ModeSection(voice: voice, chosen: Binding { chosen } set: { pick($0, voice: voice) })
                    switch chosen {
                    case .openai:
                        OpenAISection(voice: voice, pending: inUse != .openai, saving: savingCloud,
                                      failure: cloudFailure, apply: useCloud, revert: revert)
                    case .here:
                        HereSection(voice: voice, llmPicked: llm, kokoroPicked: kokoro, revert: revert)
                        VoiceModelsSection()
                        if let report = model.models.value {
                            VoiceLLMServerSection(report: report)
                        }
                    case .server:
                        ServerSection(voice: voice, start: server, revert: revert)
                    }
                    ScreenAdvancedSection(tab: .voice, open: advancedOpen)
                }
                .formStyle(.grouped)
                .scrollsToFocus(proxy)
                // Asked for one of this Mac's voice sections: This Mac, scrolled to it.
                .onChange(of: model.modelsSpotlight, initial: true) { _, anchor in
                    guard let anchor, ModelsAnchor.voice.contains(anchor) else { return }
                    model.modelsSpotlight = nil
                    picked = .here
                    Task {
                        await Task.yield()
                        withAnimation { proxy.scrollTo(anchor, anchor: .top) }
                    }
                }
            }
        }
        .task {
            await model.refresh(.voice)
            // The words model's title, the API key rows and Advanced read these.
            if model.models.value == nil { await model.refresh(.models) }
            if model.config.value == nil { await model.refresh(.config) }
        }
        // The setup wizard's "Set Up Voice on This Mac" shows This Mac, whose section
        // asks the question (and says it has been answered).
        .onChange(of: model.requested, initial: true) { _, requested in
            guard let requested, VoiceView.answers(requested) else { return }
            picked = Self.picked(for: requested, inUse: model.voice.value?.kind)
            // The Set Up… question is This Mac's section's to answer.
            if !Self.asksSetUp(requested) { model.didHandle(requested) }
        }
        // A setting asked for by its key: the way it is edited on.
        .onChange(of: model.settingsFocus, initial: true) { _, key in
            if let key, let mode = Self.mode(focusing: key) { picked = mode }
        }
        // Applied: the control shows what is in use from now on, whatever changes it next.
        .onChange(of: model.voice.value?.kind) { _, kind in
            if picked == kind { picked = nil }
        }
    }

    /// A way picked in the control: Cloud is saved at once, when it has a key to use; a local
    /// way waits for its section's Apply.
    private func pick(_ mode: VoiceMode, voice: VoiceStatus) {
        picked = mode
        cloudFailure = nil
        if mode == .openai, voice.kind != .openai, voice.openaiKeySet { useCloud() }
    }

    private func useCloud() {
        guard !savingCloud else { return }
        savingCloud = true
        cloudFailure = nil
        Task {
            cloudFailure = await model.useVoiceOpenAI()
            savingCloud = false
        }
    }

    /// Revert: the way in use, shown again.
    private func revert() {
        picked = nil
        cloudFailure = nil
    }
}

// MARK: - The modes

private struct ModeSection: View {
    let voice: VoiceStatus
    @Binding var chosen: VoiceMode

    @Environment(AppModel.self) private var model

    var body: some View {
        Section {
            Picker(selection: Binding { chosen.isLocal } set: { local in
                chosen = local ? VoiceView.local(inUse: voice.kind) : .openai
            }) {
                Text(VoiceWording.branch(local: false)).tag(false)
                Text(VoiceWording.branch(local: true)).tag(true)
            } label: {
                Text("Runs in")
            }
            .pickerStyle(.segmented)
            if chosen.isLocal {
                Picker(selection: $chosen) {
                    ForEach([VoiceMode.here, .server]) { mode in
                        Text(VoiceWording.title(mode)).tag(mode)
                    }
                } label: {
                    Text("Runs on")
                }
                .pickerStyle(.radioGroup)
            }
            PipelineRow(voice: voice, mode: chosen)
        } header: {
            Text(VoiceWording.sectionTitle)
        } footer: {
            Text(VoiceWording.detail(chosen))
                .font(.callout)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

/// How the chosen way speaks (`voice --json` `pipelines`): a caption while it has one way, as
/// every way has today; the pipeline set, with the way to change it, once a way has several.
private struct PipelineRow: View {
    let voice: VoiceStatus
    let mode: VoiceMode

    @Environment(AppModel.self) private var model

    var body: some View {
        let ways = voice.pipelines(for: mode) ?? []
        if ways.count > 1 {
            let set = model.config.value?.first { $0.key == "VOICE_PIPELINE" }
            let current = set.flatMap { $0.value.map(ConfigWording.editText) }.flatMap { $0.isEmpty ? nil : $0 }
                ?? ways[0]
            LabeledContent("Pipeline") {
                Text(VoiceWording.pipeline(current) + ", changed under Advanced")
                    .foregroundStyle(.secondary)
            }
        } else if let only = ways.first {
            Text("Pipeline: " + VoiceWording.pipeline(only) + ".")
                .font(.callout)
                .foregroundStyle(.secondary)
        }
    }
}

// MARK: - OpenAI Realtime

/// OpenAI Realtime's rows; while it is shown and not in use (`pending`: picked before it had a
/// key, or shown for one of its settings), the Apply bar that saves it.
private struct OpenAISection: View {
    let voice: VoiceStatus
    let pending: Bool
    let saving: Bool
    let failure: KeryxError?
    let apply: () -> Void
    let revert: () -> Void

    @Environment(AppModel.self) private var model
    @State private var editingKey = false

    var body: some View {
        Section(VoiceWording.title(.openai)) {
            LabeledContent {
                HStack(spacing: 8) {
                    Text(voice.openaiKeySet ? "Set" : "Not set")
                        .foregroundStyle(.secondary)
                    Button(voice.openaiKeySet ? "Change Key…" : "Set Key…") { editingKey = true }
                        .accessibilityLabel(voice.openaiKeySet ? "Change OpenAI API Key" : "Set OpenAI API Key")
                }
            } label: {
                Text("API key")
            }
            SettingMenuRow(key: "OPENAI_REALTIME_MODEL", title: "Realtime model",
                           current: setting("OPENAI_REALTIME_MODEL") ?? voice.realtimeModel) {
                await model.refresh(.voice)
            }
            // Unset, the voice is the assistant name's own, and the menu names it as the voice
            // in use does.
            SettingMenuRow(key: "OPENAI_VOICE", title: "Voice",
                           current: setting("OPENAI_VOICE").flatMap { $0.isEmpty ? nil : $0 } ?? voice.voice) {
                await model.refresh(.voice)
            }
            if pending {
                ApplyBar(sentence: VoiceWording.applyCloud(keySet: voice.openaiKeySet), canApply: voice.openaiKeySet,
                         working: saving ? "Saving…" : nil,
                         failure: failure.map {
                             VoiceWording.errorText($0, operation: "OpenAI Realtime wasn't chosen.",
                                                    titles: Wording.titles(model.config.value))
                         },
                         revert: revert, apply: apply)
            }
        }
        .sheet(isPresented: $editingKey, onDismiss: { Task { await model.refresh(.voice) } }) {
            SecretSheet(key: "OPENAI_API_KEY", title: "OpenAI API key", replacing: voice.openaiKeySet)
        }
    }

    /// A setting's value as Configuration has it, when it has been read.
    private func setting(_ key: String) -> String? {
        model.config.value?.first { $0.key == key }.map { ConfigWording.editText($0.value) }
    }
}

// MARK: - This Mac

/// This Mac's rows: the voice server, the speech models, the voice LLM and Kokoro's voice.
/// Each is a choice held here until Apply, which writes the speech models and the voice,
/// changes the voice LLM and sets up (or restarts) the voice server on them
/// (`AppModel.applyVoiceHere`); until then the voice in use stays as it is.
private struct HereSection: View {
    let voice: VoiceStatus
    /// The voice LLM's source picked when it appears (the catalog's); `nil`: the one in use.
    var llmPicked: VoiceLLMSource?
    let revert: () -> Void

    @Environment(AppModel.self) private var model
    /// The speech models and Kokoro voice picked here; `nil`: the one set.
    @State private var stt: String?
    @State private var tts: String?
    @State private var kokoro: String?

    /// `kokoroPicked`: the Kokoro voice picked when it appears (the catalog's).
    init(voice: VoiceStatus, llmPicked: VoiceLLMSource?, kokoroPicked: String?, revert: @escaping () -> Void) {
        self.voice = voice
        self.llmPicked = llmPicked
        self.revert = revert
        _kokoro = State(initialValue: kokoroPicked)
    }
    /// The voice LLM as picked in its rows.
    @State private var llm = VoiceLLMPending()
    /// Bumped by Revert and a finished Apply: the voice LLM's rows show the one in use again.
    @State private var revision = 0
    @State private var applying = false
    @State private var failure: KeryxError?
    /// Restart Voice Server is reading the models before it decides what to start.
    @State private var reading = false

    var body: some View {
        let here = voice.here
        let setup = model.voiceSetup
        let report = model.models.value
        let showing = ThisMacProgress.showing(model)
        // The model server starting on its own (Agents › Local's), not as this setup's part.
        let serverElsewhere = model.modelServerRun.isBusy && !showing
        let downloading = model.voiceDownloadRun.isBusy
        let busy = setup.isBusy || model.modelServerRun.isBusy
        let running = busy || model.voiceLLMRun.isBusy
        let pending = voice.kind != .here || !changes(here).isEmpty || llm.changed
        Section {
            if voice.needsLocalModel, !showing {
                needsModel(report)
            }
            LabeledContent {
                HStack(spacing: 6) {
                    StatusDot(here.reachable ? .ok : .inactive)
                    Text(VoiceWording.hereState(here))
                        .textSelection(.enabled)
                }
                .help(here.program ?? "")
            } label: {
                Text("Voice server")
                Text(VoiceWording.hereCaption(here))
            }
            menuRow("VOICE_SERVER_STT", title: "Speech to text", subtitle: "Transcribes the caller",
                    value: stt ?? here.stt) { stt = $0 }
                .disabled(busy || downloading)
            VoiceLLMRows(voice: voice, report: report, picked: llmPicked, pending: $llm, revision: revision)
                .disabled(busy)
            menuRow("VOICE_SERVER_TTS", title: "Text to speech", subtitle: VoiceWording.speechState(here),
                    value: tts ?? here.tts) { tts = $0 }
                .disabled(busy || downloading)
            menuRow("VOICE_SERVER_VOICE", title: "Kokoro voice", value: kokoro ?? here.voice) { kokoro = $0 }
                .disabled(busy)
            if showing {
                ThisMacProgress(again: { startServer, runtime in
                    apply(startServer: startServer, runtime: runtime, setUp: true)
                })
            }
            if serverElsewhere {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text(VoiceWording.serverStartingElsewhere).foregroundStyle(.secondary)
                    Spacer()
                    Button("Show Model Server") { model.show(inModels: ModelsAnchor.modelServer) }
                }
            }
            if pending {
                // While a run shows its steps, they are what to watch; the bar comes back when it ends.
                if !running {
                    let blocked = blocked(downloading: downloading)
                    ApplyBar(sentence: blocked ?? VoiceWording.applyHere(plan(here, report: report)),
                             canApply: blocked == nil && !running && !serverElsewhere,
                             working: applying ? "Applying…" : nil,
                             failure: failure.map {
                                 VoiceWording.errorText($0, operation: VoiceWording.setupFailed + ".",
                                                        titles: Wording.titles(model.config.value))
                             },
                             revert: revertAll, apply: { apply() })
                }
            } else if !busy, !ThisMacProgress.failed(model), !ThisMacProgress.finished(model) {
                // In use as it is: the server can still be started again.
                HStack(spacing: 8) {
                    if reading {
                        ProgressView().controlSize(.small)
                        Text("Checking the model server…").foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("Restart Voice Server", action: restart)
                        .disabled(voice.needsLocalModel || voice.needsVoiceLLM || downloading || reading
                                  || model.voiceLLMBusy)
                }
            }
        } header: {
            Text(VoiceWording.title(.here))
        } footer: {
            Text("Its speech models and voice LLM server are below.")
                .foregroundStyle(.secondary)
                .font(.callout)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        // A refusal may be over a model server the last read thought was up.
        .onChange(of: setup.phase) { _, phase in
            if case .failed = phase { Task { await model.refresh(.models) } }
        }
        // The speech models' names, as their lists say them: held as a shown menu's are, so
        // a setup that changes the settings reads them again rather than dropping them.
        .task {
            await model.loadOptions("VOICE_SERVER_STT")
            await model.loadOptions("VOICE_SERVER_TTS")
            await model.loadOptions("VOICE_SERVER_VOICE")
        }
        .onAppear {
            model.optionsMenu("VOICE_SERVER_STT", shown: true)
            model.optionsMenu("VOICE_SERVER_TTS", shown: true)
        }
        .onDisappear {
            model.optionsMenu("VOICE_SERVER_STT", shown: false)
            model.optionsMenu("VOICE_SERVER_TTS", shown: false)
        }
        // The setup wizard's "Set Up Voice on This Mac": This Mac, shown with its Apply.
        .onChange(of: model.requested, initial: true) { _, requested in
            guard let requested, VoiceView.asksSetUp(requested) else { return }
            model.didHandle(requested)
        }
    }

    /// A choice of one of a setting's options, held here until Apply.
    private func menuRow(_ key: String, title: String, subtitle: String? = nil, value: String,
                         choose: @escaping (String) -> Void) -> some View {
        LabeledContent {
            OptionMenu(key: key, title: title, current: value, choose: choose)
        } label: {
            Text(title)
            if let subtitle { Text(subtitle) }
            if let detail = OptionWording.detail(of: value, in: model.options[key]?.value) { Text(detail) }
        }
    }

    /// The speech models and the voice picked that are not the ones set.
    private func changes(_ here: HereVoice) -> [String: String] {
        var changed: [String: String] = [:]
        if let stt, stt != here.stt { changed["VOICE_SERVER_STT"] = stt }
        if let tts, tts != here.tts { changed["VOICE_SERVER_TTS"] = tts }
        if let kokoro, kokoro != here.voice { changed["VOICE_SERVER_VOICE"] = kokoro }
        return changed
    }

    private func plan(_ here: HereVoice, report: ModelsReport?) -> VoiceWording.HereApply {
        VoiceWording.herePlan(voice: voice, report: report, stt: stt ?? here.stt, tts: tts ?? here.tts,
                              kokoro: kokoro ?? here.voice, llm: llm.changed ? llm.choice : nil,
                              options: model.options.compactMapValues(\.value))
    }

    /// Why Apply can't run yet, as a sentence; `nil` when it can.
    private func blocked(downloading: Bool) -> String? {
        if let reason = llm.blocked { return reason }
        // A model of its own, or one elsewhere, is words enough without the agent's.
        let ownWords: Bool = switch llm.choice {
        case .here?, .remote?: llm.changed
        default: false
        }
        if voice.needsLocalModel, !ownWords { return VoiceWording.needsModelTitle + "." }
        if voice.needsVoiceLLM, !llm.changed { return VoiceLLMWording.needsVoiceLLMTitle + "." }
        if downloading { return VoiceWording.speechDownloading + "." }
        if model.voiceLLMBusy, !applying { return VoiceWording.voiceLLMChanging + "." }
        return nil
    }

    /// No local model at all: what to do about it, and the way to the one to choose.
    private func needsModel(_ report: ModelsReport?) -> some View {
        let recommended = report?.models.first { $0.recommended }
        return LabeledContent {
            Button(VoiceWording.needsModelButton(recommended: recommended)) { model.showRecommendedModel() }
        } label: {
            Label {
                Text(VoiceWording.needsModelTitle)
                Text(VoiceWording.needsModelDetail(recommended: recommended))
            } icon: {
                Image(systemName: "info.circle.fill").foregroundStyle(.tint)
            }
        }
    }

    /// Restart Voice Server: the models read again first, so whether the model server
    /// starts first is decided on what is so now.
    private func restart() {
        reading = true
        Task {
            await model.refresh(.models)
            reading = false
            apply(setUp: true)
        }
    }

    /// Apply: what is picked written, changed and started, in that order. `setUp` sets up the
    /// voice server even when nothing else asks it to (Restart Voice Server, Try Again).
    private func apply(startServer: Bool? = nil, runtime: String? = nil, setUp: Bool = false) {
        guard !applying else { return }
        let here = voice.here
        let settings = changes(here)
        let previous = ["VOICE_SERVER_STT": here.stt, "VOICE_SERVER_TTS": here.tts, "VOICE_SERVER_VOICE": here.voice]
        let choice = llm.changed ? llm.choice : nil
        let starts = setUp || voice.kind != .here || !here.reachable
        applying = true
        failure = nil
        Task {
            let outcome = await model.applyVoiceHere(settings: settings, previous: previous, llm: choice,
                                                     setUp: starts, startServer: startServer, runtime: runtime)
            applying = false
            switch outcome {
            case .success(true):
                stt = nil
                tts = nil
                kokoro = nil
                revision += 1
            case .success(false): break
            case let .failure(error): failure = error
            }
        }
    }

    /// Revert: every row back to what is in use, and a run that failed put away.
    private func revertAll() {
        stt = nil
        tts = nil
        kokoro = nil
        failure = nil
        revision += 1
        if ThisMacProgress.failed(model) { model.dismissThisMacSetup() }
        if model.voiceLLMRun.failure != nil { model.voiceLLMRun.dismiss() }
        revert()
    }
}

// MARK: - A server elsewhere

package struct ServerSection: View {
    /// What the section holds when it first appears.
    package struct Start {
        var address: String?
        var keyTyped: Bool
        var clearing: Bool
        var answer: VoiceServerResult?

        package init(address: String? = nil, keyTyped: Bool = false, clearing: Bool = false,
                     answer: VoiceServerResult? = nil) {
            self.address = address
            self.keyTyped = keyTyped
            self.clearing = clearing
            self.answer = answer
        }
    }

    let voice: VoiceStatus
    var revert: () -> Void = {}

    @Environment(AppModel.self) private var model
    @State private var address: String
    /// The key typed in the sheet, until Apply sends it on stdin. Never shown.
    @State private var key: String?
    /// Remove Key was chosen: Apply removes the stored key.
    @State private var clearing = false
    @State private var editingKey = false
    @State private var checking = false
    /// The last answer: what was saved, the handshake's problem, the warnings.
    @State private var answer: VoiceServerResult?
    @State private var failure: KeryxError?

    init(voice: VoiceStatus, start: Start, revert: @escaping () -> Void = {}) {
        self.voice = voice
        self.revert = revert
        _address = State(initialValue: start.address ?? Self.initialAddress(voice.baseUrl) ?? "")
        _key = State(initialValue: start.keyTyped ? "preview-key" : nil)
        _answer = State(initialValue: start.answer)
        _clearing = State(initialValue: start.clearing)
    }

    package var body: some View {
        let trimmed = address.trimmingCharacters(in: .whitespacesAndNewlines)
        Section(VoiceWording.title(.server)) {
            LabeledContent {
                TextField("Address", text: $address, prompt: Text("http://studio.local:8000/v1"))
                    .labelsHidden()
                    .textFieldStyle(.roundedBorder)
                    .multilineTextAlignment(.leading)
                    .frame(width: 280)
                    .disabled(checking)
                    .onSubmit { check(keepAnyway: false) }
            } label: {
                Text("Address")
                Text("The voice server's URL")
            }
            LabeledContent {
                HStack(spacing: 8) {
                    Text(VoiceWording.serverKeyState(typed: key != nil, clearing: clearing, stored: keySet))
                        .foregroundStyle(.secondary)
                    if clearing {
                        Button("Keep Key") { clearing = false }
                            .disabled(checking)
                    } else if keySet, key == nil {
                        Button("Remove Key") { clearing = true }
                            .disabled(checking)
                    }
                    Button(keySet || key != nil ? "Change Key…" : "Set Key…") { editingKey = true }
                        .disabled(checking)
                        .accessibilityLabel("Set the Voice Server's API Key")
                }
            } label: {
                Text("API key")
                Text("Only if the server asks for one")
            }
            if voice.kind == .server,
               let state = VoiceWording.serverState(voice.server.reachable, address: voice.baseUrl) {
                LabeledContent("Server") {
                    HStack(spacing: 6) {
                        StatusDot(state.tone)
                        Text(state.text)
                    }
                }
            }
            if let answer {
                ForEach(answer.warnings, id: \.self) { warning in
                    Label {
                        Text(VoiceWording.sentence(Wording.named(warning, titles: Wording.titles(model.config.value))))
                            .foregroundStyle(.secondary)
                    } icon: {
                        Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                    }
                    .font(.callout)
                }
                // Kept anyway: saved, and what the handshake said is still worth knowing.
                if let problem = answer.problem, answer.saved != nil {
                    VStack(alignment: .leading, spacing: 4) {
                        Label {
                            Text("Saved without a response: " + problemText(problem))
                        } icon: {
                            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                        }
                        if let more = details(answer) { DetailsDisclosure(more).padding(.leading, 24) }
                    }
                    .font(.callout)
                }
                if let problem = answer.problem, answer.saved == nil {
                    VStack(alignment: .leading, spacing: 4) {
                        LabeledContent {
                            // Saving one that did not answer is a click, never the default.
                            Button("Apply Anyway") { check(keepAnyway: true) }
                                .disabled(checking)
                        } label: {
                            Label {
                                Text("The server didn't respond")
                                Text(problemText(problem))
                                    .textSelection(.enabled)
                            } icon: {
                                Image(systemName: "xmark.octagon.fill").foregroundStyle(.red)
                            }
                        }
                        if let more = details(answer) { DetailsDisclosure(more).padding(.leading, 28) }
                    }
                }
            }
            if voice.kind != .server || trimmed != (voice.baseUrl ?? "") || key != nil || clearing {
                ApplyBar(sentence: trimmed.isEmpty ? VoiceWording.enterAddress
                             : VoiceWording.applyServer(address: trimmed,
                                                        key: VoiceWording.serverKey(typed: key, clearing: clearing)),
                         canApply: !trimmed.isEmpty, working: checking ? "Checking…" : nil,
                         failure: failure.map {
                             VoiceWording.errorText($0, operation: "The voice server wasn't checked.",
                                                    titles: Wording.titles(model.config.value))
                         },
                         revert: revertAll, apply: { check(keepAnyway: false) })
            }
        }
        .onChange(of: address) { answer = nil }
        .sheet(isPresented: $editingKey) {
            SecretSheet(key: "VOICE_API_KEY", title: "Voice server API key", replacing: keySet, typed: "",
                        footnote: VoiceWording.keyFootnote, keep: { typed in
                            // Blank is no key: the stored one (if any) stays.
                            let trimmed = typed.trimmingCharacters(in: .whitespacesAndNewlines)
                            key = trimmed.isEmpty ? nil : trimmed
                            if key != nil { clearing = false }
                        })
        }
    }

    private var keySet: Bool {
        model.config.value?.first { $0.key == "VOICE_API_KEY" }?.set ?? false
    }

    /// The address the field opens with: a server elsewhere's, in use or kept from before
    /// OpenAI was chosen again — never this Mac's own.
    static func initialAddress(_ baseURL: String?) -> String? {
        AgentsWording.place(baseURL: baseURL) == .anotherComputer ? baseURL : nil
    }

    /// The CLI's sentence for what went wrong — or, from a CLI that put the server's own
    /// words there, a sentence standing in for them (they go under Show Details).
    private func problemText(_ problem: String) -> String {
        guard AppFacing.isFit(problem) else { return "It didn't open a Realtime session." }
        return VoiceWording.sentence(Wording.named(problem, titles: Wording.titles(model.config.value)))
    }

    /// What the server said, for Show Details: the CLI's `detail`, or an older CLI's
    /// `problem` when that was the server's own words.
    private func details(_ answer: VoiceServerResult) -> String? {
        answer.detail ?? answer.problem.flatMap { AppFacing.isFit($0) ? nil : $0 }
    }

    /// Revert: the address in use, no key typed or removed, and the way in use shown again.
    private func revertAll() {
        address = Self.initialAddress(voice.baseUrl) ?? ""
        key = nil
        clearing = false
        answer = nil
        failure = nil
        revert()
    }

    private func check(keepAnyway: Bool) {
        let url = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !url.isEmpty, !checking else { return }
        checking = true
        failure = nil
        Task {
            let choice = VoiceWording.serverKey(typed: key, clearing: clearing)
            switch await model.useVoiceServer(url: url, key: choice, keepAnyway: keepAnyway) {
            case let .success(result):
                answer = result
                // Sent (or removed): secrets.toml has it now, and nothing need be held here.
                if result.saved != nil {
                    key = nil
                    clearing = false
                }
            case let .failure(error):
                failure = error
            }
            checking = false
        }
    }
}
