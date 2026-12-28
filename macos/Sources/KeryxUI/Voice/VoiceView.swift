import KeryxKit
import SwiftUI

/// Settings › Voice: where the assistant's voice runs — OpenAI Realtime, a voice server on
/// this Mac, or one of the owner's own elsewhere — with what each needs, the language a call
/// is in, and the tab's advanced settings, this Mac's speech models among them. What is
/// picked is what is in use: OpenAI is saved the moment it is picked; another way, which has
/// a server to start or check first, waits for the footer's Apply, which says what it does
/// and then shows its steps, and until it has worked the one in use stays so. What it applies
/// is the model's (`AppModel.voiceApply`), so leaving the tab and coming back shows it still.
public struct VoiceView: View {
    /// The settings this view edits in place: every key setting of the Voice tab.
    static let keys: Set<String> = [
        "TRANSCRIPTION_LANGUAGE", "VOICE_MODE", "OPENAI_API_KEY", "OPENAI_REALTIME_MODEL", "OPENAI_VOICE",
        "VOICE_SERVER_STT", "VOICE_SERVER_TTS", "VOICE_SERVER_VOICE", "VOICE_LLM", "VOICE_LLM_MODEL",
        "VOICE_LLM_BASE_URL", "VOICE_LLM_API_KEY", "VOICE_BASE_URL", "VOICE_API_KEY",
    ]

    /// The way a request shows: This Mac for the wizard's Set Up Voice on This Mac, else the
    /// way in use when it is one of the owner's own, else This Mac.
    static func picked(for request: AppRequest, inUse: VoiceMode?) -> VoiceMode {
        guard RequestAnswer.of(request) != .voiceHere, let inUse, inUse != .openai else { return .here }
        return inUse
    }

    /// The way a setting asked for by its key is edited on; nil for one every way shows.
    static func mode(focusing key: String) -> VoiceMode? {
        switch key {
        case "OPENAI_API_KEY", "OPENAI_REALTIME_MODEL", "OPENAI_VOICE", "OPENAI_TRANSCRIPTION_MODEL": .openai
        case "VOICE_BASE_URL", "VOICE_API_KEY": .server
        case _ where key.hasPrefix("VOICE_SERVER_") || key.hasPrefix("VOICE_LLM"): .here
        default: nil
        }
    }

    /// The settings only another way than `mode` uses, which Advanced leaves out.
    static func others(_ rows: [ConfigRow], than mode: VoiceMode) -> Set<String> {
        Set(rows.map(\.key).filter { key in Self.mode(focusing: key).map { $0 != mode } ?? false })
    }

    /// This screen answers `request` (`RequestAnswer`): This Mac's Apply, and a voice of the
    /// owner's own.
    static func answers(_ request: AppRequest?) -> Bool {
        let answer = request.map(RequestAnswer.of)
        return answer == .voiceHere || answer == .local(.voice)
    }

    @Environment(AppModel.self) private var model
    /// The way picked on screen; `nil` until the owner picks one, which shows the one being
    /// applied, else the one in use.
    @State private var picked: VoiceMode?
    @State private var openAIFailure: KeryxError?
    /// This Mac's choices and a server elsewhere's, held here until Apply.
    @State private var here: HereDraft
    @State private var server: ServerDraft
    /// Whether the Advanced disclosure starts open (the catalog's).
    private let advancedOpen: Bool
    /// The voice's language model picked when the screen appears (the catalog's).
    private let llm: VoiceLLMSource?

    public init() {
        self.init(mode: nil)
    }

    /// `mode`: the way picked when the screen appears; `server`: the server rows' state then;
    /// `advancedOpen`: the Advanced disclosure open; `llm`, `kokoro`: the language model's
    /// source and the Kokoro voice picked (the catalog's).
    package init(mode: VoiceMode? = nil, server: ServerRows.Start = .init(), advancedOpen: Bool = false,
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
                    Section {
                        Picker("Runs on", selection: Binding { chosen } set: { pick($0, voice: voice) }) {
                            ForEach([VoiceMode.openai, .here, .server]) { mode in
                                Text(VoiceWording.title(mode)).tag(mode)
                            }
                        }
                        // While a choice is applied, it is the one shown.
                        .disabled(model.voiceApply?.running == true)
                        switch chosen {
                        case .openai: OpenAIRows(voice: voice)
                        case .here: HereRows(voice: voice, draft: here, llmPicked: llm)
                        case .server: ServerRows(voice: voice, draft: server)
                        }
                        ConfigRows(rows: (model.config.value ?? []).filter { $0.key == "TRANSCRIPTION_LANGUAGE" },
                                   titles: Wording.titles(model.config.value), focus: model.settingsFocus)
                    }
                    ScreenAdvancedSection(tab: .voice, except: Self.others(model.config.value ?? [], than: chosen),
                                          extraKeys: HereAdvancedRows.keys, open: advancedOpen) {
                        if chosen == .here { HereAdvancedRows(voice: voice, draft: here) }
                    }
                }
                .formStyle(.grouped)
                .scrollsToFocus(proxy)
                .pinnedFooter {
                    if let footer = footer(voice, chosen: chosen, inUse: inUse) {
                        ApplyFooter(content: footer, paths: model.status.value?.paths)
                    }
                }
            }
        }
        // A refusal may be over a model server the last read thought was up.
        .onChange(of: model.voiceSetup.phase) { _, phase in
            if case .failed = phase { Task { await model.refresh(.models) } }
        }
        .task {
            await model.refresh(.voice)
            // The language models' titles, the API key rows and Advanced read these.
            if model.models.value == nil { await model.refresh(.models) }
            if model.config.value == nil { await model.refresh(.config) }
        }
        // The setup wizard's "Set Up Voice on This Mac": This Mac, shown with its Apply.
        .onChange(of: model.requested, initial: true) { _, requested in
            guard let requested, VoiceView.answers(requested) else { return }
            picked = Self.picked(for: requested, inUse: model.voice.value?.kind)
            model.didHandle(requested)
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

    /// A way picked in the control: OpenAI is saved at once, when it has a key to use;
    /// another way waits for Apply.
    private func pick(_ mode: VoiceMode, voice: VoiceStatus) {
        picked = mode
        openAIFailure = nil
        if mode == .openai, voice.kind != .openai, voice.openaiKeySet { useOpenAI() }
    }

    private func useOpenAI() {
        guard model.voiceApply?.running != true else { return }
        openAIFailure = nil
        Task { openAIFailure = await model.useVoiceOpenAI() }
    }

    /// Revert: the way in use, shown again, with what it holds.
    private func revert() {
        picked = nil
        openAIFailure = nil
        here.revert(model)
        server.revert()
    }

    /// The footer for the way shown: what Apply would do, the steps while it applies, or
    /// why it didn't work; `nil` when nothing is to apply.
    private func footer(_ voice: VoiceStatus, chosen: VoiceMode, inUse: VoiceMode) -> FooterContent? {
        switch chosen {
        case .openai:
            if model.voiceApply?.mode == .openai { return Footers.saving("Switch to OpenAI") }
            guard inUse != .openai else { return nil }
            let pending = Footers.pending(VoiceWording.applyOpenAI(keySet: voice.openaiKeySet),
                                          canApply: voice.openaiKeySet, revert: revert, apply: useOpenAI)
            guard let openAIFailure else { return pending }
            return Footers.failed(VoiceWording.errorText(openAIFailure, operation: "OpenAI wasn't chosen.",
                                                         titles: Wording.titles(model.config.value)), from: pending)
        case .here:
            return here.footer(model, voice: voice, revert: revert)
        case .server:
            return server.footer(model, voice: voice, revert: revert)
        }
    }
}

// MARK: - OpenAI

/// OpenAI Realtime's rows; while it is shown and not in use (picked before it had a key, or
/// shown for one of its settings), the footer's Apply saves it.
private struct OpenAIRows: View {
    let voice: VoiceStatus

    @Environment(AppModel.self) private var model
    @State private var editingKey = false

    var body: some View {
        LabeledContent("API key") {
            Button(voice.openaiKeySet ? "Change…" : "Add…") { editingKey = true }
                .accessibilityLabel(voice.openaiKeySet ? "Change OpenAI API Key" : "Add OpenAI API Key")
        }
        .sheet(isPresented: $editingKey, onDismiss: { Task { await model.refresh(.voice) } }) {
            SecretSheet(key: "OPENAI_API_KEY", title: "OpenAI API key", replacing: voice.openaiKeySet)
        }
        SettingMenuRow(key: "OPENAI_REALTIME_MODEL", title: "Model",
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

    /// A setting's value as Configuration has it, when it has been read.
    private func setting(_ key: String) -> String? {
        model.config.value?.first { $0.key == key }.map { ConfigWording.editText($0.value) }
    }
}

// MARK: - This Mac

/// This Mac's rows: the language model and Kokoro's voice. Each is a choice held in `draft`
/// until the footer's Apply, which writes the speech models and the voice, changes the
/// language model and sets up (or restarts) the voice server on them
/// (`AppModel.applyVoiceHere`); until then the voice in use stays as it is.
private struct HereRows: View {
    let voice: VoiceStatus
    @Bindable var draft: HereDraft
    /// The language model's source picked when it appears (the catalog's); `nil`: the one
    /// being applied, else the one in use.
    var llmPicked: VoiceLLMSource?

    @Environment(AppModel.self) private var model

    var body: some View {
        let here = voice.here
        let applying = HereDraft.applying(model)
        let busy = HereDraft.busy(model)
        Group {
            if voice.needsLocalModel, !ThisMacProgress.showing(model) {
                needsModel(model.models.value)
            }
            // In use, and not answering: the one state worth a row.
            if voice.kind == .here, !here.reachable, !busy {
                LabeledContent("Voice server") {
                    HStack(spacing: 8) {
                        StatusDot(.error)
                        Text("Not running")
                        RestartVoiceServerButton(title: "Start", voice: voice, draft: draft)
                    }
                }
            }
            VoiceLLMRows(voice: voice, report: model.models.value,
                         source: llmPicked, applying: applying?.llm,
                         pending: $draft.llm, revision: draft.revision)
                .disabled(busy)
            // Only Kokoro has voices to choose from.
            if draft.value("VOICE_SERVER_TTS", set: here.tts, model: model) == "kokoro" {
                LabeledContent("Voice") {
                    OptionMenu(key: "VOICE_SERVER_VOICE", title: "Voice",
                               current: draft.value("VOICE_SERVER_VOICE", set: here.voice, model: model)) {
                        draft.kokoro = $0
                    }
                }
                .disabled(busy)
            }
        }
    }

    /// No local model at all: the way to the one to choose.
    private func needsModel(_ report: ModelsReport?) -> some View {
        LabeledContent {
            Button(VoiceWording.needsModelButton(recommended: report?.models.first { $0.recommended })) {
                model.showRecommendedModel()
            }
        } label: {
            Label {
                Text(VoiceWording.needsModelTitle)
            } icon: {
                Image(systemName: "info.circle.fill").foregroundStyle(.tint)
            }
        }
    }
}

/// This Mac's rows under Advanced: the two speech models, held until Apply as the rest are,
/// and the voice server's restart.
private struct HereAdvancedRows: View {
    static let keys: Set<String> = ["VOICE_SERVER_STT", "VOICE_SERVER_TTS"]

    let voice: VoiceStatus
    @Bindable var draft: HereDraft

    @Environment(AppModel.self) private var model

    var body: some View {
        let here = voice.here
        Group {
            row("VOICE_SERVER_STT", title: "Speech to text", set: here.stt) { draft.stt = $0 }
            row("VOICE_SERVER_TTS", title: "Text to speech", set: here.tts) { draft.tts = $0 }
            if voice.kind == .here, here.reachable {
                LabeledContent("Voice server") {
                    RestartVoiceServerButton(title: "Restart", voice: voice, draft: draft)
                }
                .padding(.vertical, 4)
                Divider()
            }
        }
    }

    @ViewBuilder private func row(_ key: String, title: String, set: String,
                                  choose: @escaping (String) -> Void) -> some View {
        LabeledContent(title) {
            OptionMenu(key: key, title: title, current: draft.value(key, set: set, model: model), choose: choose)
        }
        .disabled(HereDraft.busy(model) || model.voiceDownloadRun.isBusy)
        .id(key)
        .padding(.vertical, 4)
        Divider()
    }
}

/// Starts this Mac's voice server again as it is set, its model server first when that is
/// down; not while something is picked, which Apply does.
private struct RestartVoiceServerButton: View {
    let title: String
    let voice: VoiceStatus
    let draft: HereDraft

    @Environment(AppModel.self) private var model

    var body: some View {
        if draft.reading { ProgressView().controlSize(.small) }
        Button(title) { draft.restart(model, voice: voice) }
            .accessibilityLabel(title + " Voice Server")
            .disabled(HereDraft.busy(model) || draft.pending(voice, model: model) || draft.reading
                      || voice.needsLocalModel || voice.needsVoiceLLM || model.voiceDownloadRun.isBusy
                      || model.modelServerRun.isBusy || model.voiceLLMBusy)
    }
}

// MARK: - A server elsewhere

/// A voice server elsewhere's rows: its address, its key, and what the last check said. What
/// is typed is `draft`'s until the footer's Apply checks it.
package struct ServerRows: View {
    /// What the rows hold when they first appear.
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
        LabeledContent("Address") {
            TextField("Address", text: Binding { draft.shownAddress(voice, model: model) } set: { draft.address = $0 },
                      prompt: Text("http://studio.local:8000/v1"))
                .labelsHidden()
                .textFieldStyle(.roundedBorder)
                .multilineTextAlignment(.leading)
                .frame(width: 240)
                .disabled(checking)
                .onSubmit { draft.check(model, voice: voice, keepAnyway: false) }
        }
        .onChange(of: draft.address) { draft.answer = nil }
        ServerKeyRow(name: "Voice Server", stored: keySet, typed: draft.key != nil, clearing: $draft.clearing) {
            editingKey = true
        }
        .disabled(checking)
        .sheet(isPresented: $editingKey) {
            SecretSheet(key: "VOICE_API_KEY", title: "Voice server API key", replacing: keySet, typed: "",
                        keep: { typed in
                            // Blank is no key: the stored one (if any) stays.
                            let trimmed = typed.trimmingCharacters(in: .whitespacesAndNewlines)
                            draft.key = trimmed.isEmpty ? nil : trimmed
                            if draft.key != nil { draft.clearing = false }
                        })
        }
        if voice.kind == .server, voice.server.reachable == false {
            NotAnsweringRow()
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

    private var keySet: Bool {
        model.config.value?.first { $0.key == "VOICE_API_KEY" }?.set ?? false
    }

    /// The address the field opens with: a server elsewhere's, in use or kept from before
    /// OpenAI was chosen again — never this Mac's own.
    static func initialAddress(_ baseURL: String?) -> String? {
        AgentsWording.isElsewhere(baseURL) ? baseURL : nil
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

/// The API key of a server elsewhere, held until Apply: what Apply will do with it, when it
/// is more than keep the one stored.
struct ServerKeyRow: View {
    /// Whose key it is, for VoiceOver.
    let name: String
    let stored: Bool
    let typed: Bool
    @Binding var clearing: Bool
    let edit: () -> Void

    var body: some View {
        LabeledContent("API key") {
            HStack(spacing: 8) {
                if typed || clearing {
                    Text(typed ? "Sent on Apply" : "Removed on Apply")
                        .foregroundStyle(.secondary)
                }
                if clearing {
                    Button("Keep") { clearing = false }
                        .accessibilityLabel("Keep the \(name)'s API Key")
                } else if stored, !typed {
                    Button("Remove") { clearing = true }
                        .accessibilityLabel("Remove the \(name)'s API Key")
                }
                Button(stored || typed ? "Change…" : "Add…", action: edit)
                    .accessibilityLabel("\(stored || typed ? "Change" : "Add") the \(name)'s API Key")
            }
        }
    }
}

/// A server elsewhere, in use and not answering.
struct NotAnsweringRow: View {
    var body: some View {
        LabeledContent("Server") {
            HStack(spacing: 6) {
                StatusDot(.error)
                Text("Not answering")
            }
        }
    }
}
