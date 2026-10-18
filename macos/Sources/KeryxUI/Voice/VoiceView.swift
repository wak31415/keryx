import KeryxKit
import SwiftUI

/// Settings › Voice: the language a call is in, then how the assistant speaks — Cloud
/// (OpenAI Realtime) or Local (a voice server on this Mac, or on another computer) — and
/// everything each needs, this Mac's speech models and voice LLM server included; then the
/// tab's advanced settings. What is picked is what is in use: Cloud is saved the moment it is
/// picked; a local way, which has a server to start or check first, waits for the footer's
/// Apply, which says what it does and then shows its steps, and until it has worked the one
/// in use stays so. What it applies is the model's (`AppModel.voiceApply`), so leaving the
/// tab and coming back shows it still.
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
    /// The way picked on screen; `nil` until the owner picks one, which shows the one being
    /// applied, else the one in use.
    @State private var picked: VoiceMode?
    @State private var cloudFailure: KeryxError?
    /// This Mac's choices and a server elsewhere's, held here until Apply.
    @State private var here: HereDraft
    @State private var server: ServerDraft
    /// Whether the Advanced disclosure starts open (the catalog's).
    private let advancedOpen: Bool
    /// The voice LLM's source picked when the screen appears (the catalog's).
    private let llm: VoiceLLMSource?

    public init() {
        self.init(mode: nil)
    }

    /// `mode`: the way picked when the screen appears; `server`: the server section's state
    /// then; `advancedOpen`: the Advanced disclosure open; `llm`, `kokoro`: the voice LLM's
    /// source and the Kokoro voice picked (the catalog's).
    package init(mode: VoiceMode? = nil, server: ServerSection.Start = .init(), advancedOpen: Bool = false,
                 llm: VoiceLLMSource? = nil, kokoro: String? = nil) {
        _picked = State(initialValue: mode)
        _here = State(initialValue: HereDraft(kokoro: kokoro))
        _server = State(initialValue: ServerDraft(server))
        self.advancedOpen = advancedOpen
        self.llm = llm
    }

    public var body: some View {
        StateView(model.voice, section: "Voice", retry: { Task { await model.refresh(.voice) } }) { voice in
            let inUse = voice.kind ?? .openai
            let chosen = picked ?? model.voiceApply?.mode ?? inUse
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
                        OpenAISection(voice: voice)
                    case .here:
                        HereSection(voice: voice, draft: here, llmPicked: llm)
                        VoiceModelsSection()
                        if let report = model.models.value {
                            VoiceLLMServerSection(report: report)
                        }
                    case .server:
                        ServerSection(voice: voice, draft: server)
                    }
                    ScreenAdvancedSection(tab: .voice, open: advancedOpen)
                }
                .formStyle(.grouped)
                .scrollsToFocus(proxy)
                .safeAreaInset(edge: .bottom, spacing: 0) {
                    if let footer = footer(voice, chosen: chosen, inUse: inUse) {
                        ApplyFooter(content: footer, paths: model.status.value?.paths)
                    }
                }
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
    /// way waits for Apply.
    private func pick(_ mode: VoiceMode, voice: VoiceStatus) {
        picked = mode
        cloudFailure = nil
        if mode == .openai, voice.kind != .openai, voice.openaiKeySet { useCloud() }
    }

    private func useCloud() {
        guard model.voiceApply?.running != true else { return }
        cloudFailure = nil
        Task { cloudFailure = await model.useVoiceOpenAI() }
    }

    /// Revert: the way in use, shown again, with what it holds.
    private func revert() {
        picked = nil
        cloudFailure = nil
        here.revert(model)
        server.revert()
    }

    /// The footer for the way shown: what Apply would do, the steps while it applies, or
    /// why it didn't work; `nil` when nothing is to apply.
    private func footer(_ voice: VoiceStatus, chosen: VoiceMode, inUse: VoiceMode) -> FooterContent? {
        switch chosen {
        case .openai:
            if model.voiceApply?.mode == .openai { return Footers.saving("Switch to OpenAI Realtime") }
            guard inUse != .openai else { return nil }
            let pending = Footers.pending(VoiceWording.applyCloud(keySet: voice.openaiKeySet),
                                          canApply: voice.openaiKeySet, revert: revert, apply: useCloud)
            guard let cloudFailure else { return pending }
            return Footers.failed(VoiceWording.errorText(cloudFailure, operation: "OpenAI Realtime wasn't chosen.",
                                                         titles: Wording.titles(model.config.value)), from: pending)
        case .here:
            return here.footer(model, voice: voice, revert: revert)
        case .server:
            return server.footer(model, voice: voice, revert: revert)
        }
    }
}

// MARK: - The modes

private struct ModeSection: View {
    let voice: VoiceStatus
    @Binding var chosen: VoiceMode

    @Environment(AppModel.self) private var model

    /// While a choice is applied, it is the one shown.
    private var applying: Bool { model.voiceApply?.running == true }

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
            .disabled(applying)
            if chosen.isLocal {
                Picker(selection: $chosen) {
                    ForEach([VoiceMode.here, .server]) { mode in
                        Text(VoiceWording.title(mode)).tag(mode)
                    }
                } label: {
                    Text("Runs on")
                }
                .pickerStyle(.radioGroup)
                .disabled(applying)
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

/// OpenAI Realtime's rows; while it is shown and not in use (picked before it had a key, or
/// shown for one of its settings), the footer's Apply saves it.
private struct OpenAISection: View {
    let voice: VoiceStatus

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
/// Each is a choice held in `draft` until the footer's Apply, which writes the speech models
/// and the voice, changes the voice LLM and sets up (or restarts) the voice server on them
/// (`AppModel.applyVoiceHere`); until then the voice in use stays as it is.
private struct HereSection: View {
    let voice: VoiceStatus
    @Bindable var draft: HereDraft
    /// The voice LLM's source picked when it appears (the catalog's); `nil`: the one being
    /// applied, else the one in use.
    var llmPicked: VoiceLLMSource?

    @Environment(AppModel.self) private var model

    var body: some View {
        let here = voice.here
        let setup = model.voiceSetup
        let showing = ThisMacProgress.showing(model)
        let applying = HereDraft.applying(model)
        // The model server starting on its own (Agents › Local's), not as this setup's part.
        let serverElsewhere = model.modelServerRun.isBusy && !showing && applying == nil
        let downloading = model.voiceDownloadRun.isBusy
        let busy = setup.isBusy || model.modelServerRun.isBusy || applying?.running == true
        Section {
            if voice.needsLocalModel, !showing {
                needsModel(model.models.value)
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
                    value: draft.value("VOICE_SERVER_STT", set: here.stt, model: model)) { draft.stt = $0 }
                .disabled(busy || downloading)
            VoiceLLMRows(voice: voice, report: model.models.value,
                         picked: llmPicked ?? applying?.llm.map(VoiceLLMWording.source), applying: applying?.llm,
                         pending: $draft.llm, revision: draft.revision)
                .disabled(busy)
            menuRow("VOICE_SERVER_TTS", title: "Text to speech", subtitle: VoiceWording.speechState(here),
                    value: draft.value("VOICE_SERVER_TTS", set: here.tts, model: model)) { draft.tts = $0 }
                .disabled(busy || downloading)
            menuRow("VOICE_SERVER_VOICE", title: "Kokoro voice",
                    value: draft.value("VOICE_SERVER_VOICE", set: here.voice, model: model)) { draft.kokoro = $0 }
                .disabled(busy)
            if serverElsewhere {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text(VoiceWording.serverStartingElsewhere).foregroundStyle(.secondary)
                    Spacer()
                    Button("Show Model Server") { model.show(inModels: ModelsAnchor.modelServer) }
                }
            }
            if !draft.pending(voice, model: model), !busy, !ThisMacProgress.failed(model) {
                // In use as it is: the server can still be started again.
                HStack(spacing: 8) {
                    if draft.reading {
                        ProgressView().controlSize(.small)
                        Text("Checking the model server…").foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("Restart Voice Server") { draft.restart(model, voice: voice) }
                        .disabled(voice.needsLocalModel || voice.needsVoiceLLM || downloading || draft.reading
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

    /// A choice of one of a setting's options, held until Apply.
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
}

// MARK: - A server elsewhere

/// A voice server elsewhere's rows: its address, its key, and what the last check said. What
/// is typed is `draft`'s until the footer's Apply checks it.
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
    @Bindable var draft: ServerDraft

    @Environment(AppModel.self) private var model
    @State private var editingKey = false

    package var body: some View {
        let checking = ServerDraft.checking(model)
        Section(VoiceWording.title(.server)) {
            LabeledContent {
                TextField("Address", text: Binding { draft.shownAddress(voice, model: model) } set: { draft.address = $0 },
                          prompt: Text("http://studio.local:8000/v1"))
                    .labelsHidden()
                    .textFieldStyle(.roundedBorder)
                    .multilineTextAlignment(.leading)
                    .frame(width: 280)
                    .disabled(checking)
                    .onSubmit { draft.check(model, voice: voice, keepAnyway: false) }
            } label: {
                Text("Address")
                Text("The voice server's URL")
            }
            LabeledContent {
                HStack(spacing: 8) {
                    Text(VoiceWording.serverKeyState(typed: draft.key != nil, clearing: draft.clearing, stored: keySet))
                        .foregroundStyle(.secondary)
                    if draft.clearing {
                        Button("Keep Key") { draft.clearing = false }
                            .disabled(checking)
                    } else if keySet, draft.key == nil {
                        Button("Remove Key") { draft.clearing = true }
                            .disabled(checking)
                    }
                    Button(keySet || draft.key != nil ? "Change Key…" : "Set Key…") { editingKey = true }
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
            if let answer = draft.answer {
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
                            Button("Apply Anyway") { draft.check(model, voice: voice, keepAnyway: true) }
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
        }
        .onChange(of: draft.address) { draft.answer = nil }
        .sheet(isPresented: $editingKey) {
            SecretSheet(key: "VOICE_API_KEY", title: "Voice server API key", replacing: keySet, typed: "",
                        footnote: VoiceWording.keyFootnote, keep: { typed in
                            // Blank is no key: the stored one (if any) stays.
                            let trimmed = typed.trimmingCharacters(in: .whitespacesAndNewlines)
                            draft.key = trimmed.isEmpty ? nil : trimmed
                            if draft.key != nil { draft.clearing = false }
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
}

