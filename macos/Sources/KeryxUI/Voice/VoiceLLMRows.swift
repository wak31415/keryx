import KeryxKit
import SwiftUI

/// The language model as picked, against the one in use: what This Mac's Apply asks for.
struct VoiceLLMPending: Equatable {
    /// Something other than what is in use is picked.
    var changed = false
    /// What Apply asks for; `nil` until what is picked is enough.
    var choice: VoiceLLMChoice?
    /// Why it can't be applied yet, when it can't.
    var blocked: String?
}

/// Where the voice on this Mac takes its words from (`VOICE_LLM`), as one menu — the local
/// agent's model, a model of its own on a server of its own here, or a server elsewhere, with
/// that one's rows — among This Mac's rows. What is picked is said in `pending`; the footer's
/// Apply (`keryx voice llm …`) downloads, starts and checks what it needs, and moves a voice
/// server running here onto it. A change of `revision` puts back what is in use.
struct VoiceLLMRows: View {
    /// One item of the menu.
    enum Pick: Hashable {
        case shared
        /// A model of its own here, by name; empty while none is chosen.
        case here(String)
        case remote
    }

    let voice: VoiceStatus
    let report: ModelsReport?
    @Binding var pending: VoiceLLMPending
    var revision = 0

    @Environment(AppModel.self) private var model
    /// The item picked on screen; `nil` until one is, which shows the one in use.
    @State private var picked: Pick?
    @State private var address: String
    @State private var remoteModel: String
    /// The key typed in the sheet, until Apply sends it on stdin. Never shown.
    @State private var key: String?
    /// Remove was chosen for the key: Apply removes the stored one.
    @State private var clearing = false
    @State private var editingKey = false
    /// The fields hold the drafts kept before (or the words in use): read once, from the
    /// app's own preferences, as the rows appear.
    @State private var draftsRead = false

    /// `applying`: the choice an Apply under way (or failed) is making, which the rows show;
    /// `source`: the one picked as they appear (the catalog's).
    init(voice: VoiceStatus, report: ModelsReport?, source: VoiceLLMSource? = nil, applying: VoiceLLMChoice? = nil,
         pending: Binding<VoiceLLMPending> = .constant(.init()), revision: Int = 0) {
        self.voice = voice
        self.report = report
        _pending = pending
        self.revision = revision
        let remote = voice.llmSource == .remote ? voice.llm : nil
        var picked: Pick? = switch source {
        case .shared?: .shared
        case .here?: .here(report?.voiceLlmRecommended ?? "")
        case .remote?: .remote
        case nil: nil
        }
        var fields = (url: remote?.url ?? "", model: remote?.model ?? "")
        switch applying {
        case .shared?: picked = .shared
        case let .here(name)?: picked = .here(name)
        case let .remote(url, name, _)?:
            picked = .remote
            fields = (url, name)
            _draftsRead = State(initialValue: true)
        case nil: break
        }
        _picked = State(initialValue: picked)
        _address = State(initialValue: fields.url)
        _remoteModel = State(initialValue: fields.model)
    }

    var body: some View {
        let inUse = VoiceLLMWording.inUse(voice, report: report)
        let chosen = picked ?? inUse
        let models = report?.models ?? []
        let run = model.voiceLLMRun
        LabeledContent("Language model") {
            Picker("Language model", selection: Binding { chosen } set: { picked = $0 }) {
                if chosen == .here("") { Text("Choose a Model").tag(chosen) }
                Text(VoiceLLMWording.shared).tag(Pick.shared)
                Divider()
                ForEach(VoiceLLMWording.choices(models)) { entry in
                    Text(VoiceLLMWording.menuTitle(entry, recommended: report?.voiceLlmRecommended))
                        .tag(Pick.here(entry.name))
                }
                // The one in use, when the catalog doesn't name it.
                if case let .here(name) = inUse, !name.isEmpty, !models.contains(where: { $0.name == name }) {
                    Text(name).tag(inUse)
                }
                Divider()
                Text(VoiceWording.title(.server)).tag(Pick.remote)
            }
            .labelsHidden()
            .fixedSize()
            .disabled(run.isBusy)
            .help(VoiceLLMWording.help(chosen, report: report) ?? "")
        }
        // Leaving with a server elsewhere typed in keeps the drafts, as a field does on losing
        // focus; the drafts kept before are read back.
        .onDisappear { commitRemote() }
        .onAppear { readDrafts() }
        .onChange(of: picking(chosen), initial: true) { _, now in pending = now }
        .onChange(of: revision) { revert() }
        // Saved: secrets.toml has the key now, and nothing need be held here — nor a draft
        // of what is now in use.
        .onChange(of: run.result) { _, done in
            if done != nil {
                key = nil
                clearing = false
                if done?.source == VoiceLLMSource.remote.rawValue { model.keepVoiceLLMDraft(address: "", model: "") }
            }
        }
        if chosen == .remote { remoteRows }
    }

    // MARK: - A server elsewhere

    @ViewBuilder private var remoteRows: some View {
        let busy = model.voiceLLMRun.isBusy
        field("Address", text: $address, prompt: "https://api.openai.com/v1")
        field("Model", text: $remoteModel, prompt: "gpt-5-mini")
        ServerKeyRow(name: "Language Model", stored: keySet, typed: key != nil, clearing: $clearing) { editingKey = true }
            .disabled(busy)
            .help(VoiceLLMWording.keyHelp)
            .sheet(isPresented: $editingKey) {
                SecretSheet(key: "VOICE_LLM_API_KEY", title: "Language model API key", replacing: keySet, typed: "",
                            keep: { typed in
                                let trimmed = typed.trimmingCharacters(in: .whitespacesAndNewlines)
                                key = trimmed.isEmpty ? nil : trimmed
                                if key != nil { clearing = false }
                            })
            }
        if voice.llmSource == .remote, voice.llm?.reachable == false {
            NotAnsweringRow()
        }
    }

    private func field(_ title: String, text: Binding<String>, prompt: String) -> some View {
        LabeledContent(title) {
            TextField(title, text: text, prompt: Text(prompt))
                .onSubmit { commitRemote() }
                .labelsHidden()
                .textFieldStyle(.roundedBorder)
                .multilineTextAlignment(.leading)
                .frame(width: 240)
                .disabled(model.voiceLLMRun.isBusy)
        }
    }

    private var keySet: Bool {
        model.config.value?.first { $0.key == "VOICE_LLM_API_KEY" }?.set ?? false
    }

    // MARK: - What Apply asks for

    /// The item picked against the one in use: whether it is a change, what Apply asks for,
    /// and why it can't be applied yet.
    private func picking(_ chosen: Pick) -> VoiceLLMPending {
        let choice = choice(chosen)
        // A first set-up brings up the model shown by itself.
        if picked == nil, VoiceLLMWording.firstSetUp(voice, report: report) != nil { return VoiceLLMPending() }
        if let choice, VoiceLLMWording.isInUse(choice, voice: voice, report: report) { return VoiceLLMPending() }
        let blocked: String? = switch chosen {
        case .shared where report?.servers.localAgent.model == nil: VoiceLLMWording.noAgentModel
        case .here where choice == nil: VoiceLLMWording.needsVoiceLLMTitle + "."
        case .remote where choice == nil: VoiceLLMWording.enterRemote
        default: nil
        }
        return VoiceLLMPending(changed: true, choice: blocked == nil ? choice : nil, blocked: blocked)
    }

    /// Revert: the model in use, and no key typed or removed. A server elsewhere's address
    /// typed and kept stays as a draft unless one is in use.
    private func revert() {
        picked = nil
        key = nil
        clearing = false
        if voice.llmSource == .remote, let llm = voice.llm {
            address = llm.url ?? ""
            remoteModel = llm.model ?? ""
        }
    }

    /// What Apply asks for, from what is on screen; `nil` until it is enough.
    private func choice(_ chosen: Pick) -> VoiceLLMChoice? {
        switch chosen {
        case .shared:
            return .shared
        case let .here(name):
            return name.isEmpty ? nil : .here(model: name)
        case .remote:
            let url = address.trimmingCharacters(in: .whitespacesAndNewlines)
            let name = remoteModel.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !url.isEmpty, !name.isEmpty else { return nil }
            return .remote(url: url, model: name, key: VoiceWording.serverKey(typed: key, clearing: clearing))
        }
    }

    /// Return in a remote field, or leaving the screen with one typed in: the typed drafts
    /// kept, as a field is on Return or on losing focus — in the app's own preferences, never
    /// Keryx's settings, so nothing is asked of a server, no voice restarts, and nothing
    /// unchecked can ever be used. Apply stays a click, and is the only thing that writes the
    /// settings.
    private func commitRemote() {
        guard (picked ?? VoiceLLMWording.inUse(voice, report: report)) == .remote else { return }
        model.keepVoiceLLMDraft(address: address, model: remoteModel)
    }

    /// The fields from the drafts kept before: each draft there is, over the words in use.
    private func readDrafts() {
        guard !draftsRead else { return }
        draftsRead = true
        let draft = model.voiceLLMDraft
        if let kept = draft.address { address = kept }
        if let kept = draft.model { remoteModel = kept }
    }
}

/// How This Mac's rows say where the voice's words come from.
@MainActor enum VoiceLLMWording {
    static let shared = "Same as Local Agent"
    static let keyHelp = "OpenAI's own address uses your OpenAI key when there is none here"
    static let noAgentModel = "Choose a model in Settings › Agents first."
    static let enterRemote = "Enter the language model's address and model first."

    /// The model of its own that a first set-up of the voice here brings up by itself
    /// (`voice_llm_recommended`); `nil` once the voice is here, or when it shares the agent's.
    static func firstSetUp(_ voice: VoiceStatus, report: ModelsReport?) -> String? {
        voice.kind != .here && voice.llmSource == .shared ? report?.voiceLlmRecommended : nil
    }

    /// The menu's item for the words in use, or that a first set-up would use.
    static func inUse(_ voice: VoiceStatus, report: ModelsReport?) -> VoiceLLMRows.Pick {
        if let own = firstSetUp(voice, report: report) { return .here(own) }
        switch voice.llmSource {
        case .shared: return .shared
        case .here: return .here(voice.llm?.model ?? "")
        case .remote: return .remote
        }
    }

    /// The menu's tooltip: the agent's model, or the memory a model of its own takes.
    static func help(_ pick: VoiceLLMRows.Pick, report: ModelsReport?) -> String? {
        switch pick {
        case .shared:
            guard let agent = report?.servers.localAgent.model else { return nil }
            return report?.models.first { $0.name == agent }?.title ?? agent
        case let .here(name):
            return report?.models.first { $0.name == name }
                .map { "Needs \(Formatting.gigabytes($0.needsGb)) of memory" }
        case .remote:
            return nil
        }
    }

    /// The models a server of its own may run: the catalog, smallest first. Which fit is the
    /// CLI's to say (`fits_as_voice_llm`, marked in `menuTitle`); the agent's `fits` and
    /// `fits_with_voice_llm` answer another question and are never read here.
    static func choices(_ models: [CatalogModel]) -> [CatalogModel] {
        models.sorted { $0.needsGb < $1.needsGb }
    }

    /// "Qwen3.5 4B (recommended, 2.7 GB download)": the CLI's recommendation, whether it is
    /// too big as the voice's (`fits_as_voice_llm`; no mark from a CLI without it), and what
    /// choosing it downloads. `tooBig` is the caller's for the agent's model, which another
    /// fit is said of.
    static func menuTitle(_ entry: CatalogModel, recommended: String?, tooBig: Bool? = nil) -> String {
        let marks = [entry.name == recommended ? "recommended" : nil,
                     tooBig ?? (entry.fitsAsVoiceLlm == false) ? "too big" : nil,
                     entry.downloaded ? nil : "\(Formatting.gigabytes(entry.sizeGb)) download"].compactMap { $0 }
        return marks.isEmpty ? entry.title : "\(entry.title) (\(marks.joined(separator: ", ")))"
    }

    /// `choice` is what the voice uses now, working: the same source, the same model, its
    /// own server serving it (else Apply is the way to download and start it), the
    /// same address with the key kept. A typed or removed key is a change, and so is the
    /// agent's model picked where a first set-up would bring up one of the voice's own.
    static func isInUse(_ choice: VoiceLLMChoice, voice: VoiceStatus, report: ModelsReport? = nil) -> Bool {
        guard source(choice) == voice.llmSource else { return false }
        switch choice {
        case .shared: return firstSetUp(voice, report: report) == nil
        case let .here(name): return name == voice.llm?.model && voice.llm?.reachable == true
        case let .remote(url, name, key):
            return sameAddress(url, voice.llm?.url) && name == voice.llm?.model && key == .stored
        }
    }

    /// Two addresses are the same one, but for a trailing slash or `/v1`.
    static func sameAddress(_ a: String, _ b: String?) -> Bool {
        func bare(_ url: String) -> String {
            var text = url.trimmingCharacters(in: .whitespaces).lowercased()
            while text.hasSuffix("/") { text.removeLast() }
            if text.hasSuffix("/v1") { text.removeLast(3) }
            return text
        }
        guard let b else { return false }
        return bare(a) == bare(b)
    }

    /// The source a choice asks for.
    static func source(_ choice: VoiceLLMChoice) -> VoiceLLMSource {
        switch choice {
        case .shared: .shared
        case .here: .here
        case .remote: .remote
        }
    }

    static let failed = "The language model wasn't changed"

    /// A refusal said as guidance: its title.
    static func guidanceTitle(_ refusal: LocalRefusal, assistant: String?) -> String {
        switch refusal {
        case .liveCall: "A call is in progress"
        case .needsModel: VoiceWording.needsModelTitle
        case .needsServer: VoiceWording.serverDownTitle
        case .needsVoiceLLM: needsVoiceLLMTitle
        case .needsVoiceLLMServer: voiceLLMServerDownTitle
        }
    }

    static func guidanceDetail(_ refusal: LocalRefusal) -> String {
        switch refusal {
        case .liveCall: liveCallDetail
        case .needsModel: "The voice uses the local agent's model. Choose one in Settings › Agents."
        case .needsServer: VoiceWording.serverDownDetail
        case .needsVoiceLLM: needsVoiceLLMDetail
        case .needsVoiceLLMServer: voiceLLMServerDownDetail
        }
    }

    /// "A call is in progress. Try again when it ends.": a live-call refusal in one line.
    static func onACall(_ assistant: String?) -> String {
        "A call is in progress. Try again when it ends."
    }

    /// A stopped `voice llm`, while the CLI puts back what it was replacing.
    static let stopping = "Stopping… restoring the previous language model"

    static let liveCallDetail = "Changing it restarts the voice server, which ends the call. "
        + "Try again when the call ends."
    static let needsVoiceLLMTitle = "Choose a language model first"
    static let needsVoiceLLMDetail = "Choose it under Language model, then apply again."
    static let voiceLLMServerDownTitle = "The voice's language model isn't running"
    static let voiceLLMServerDownDetail = "Start it, then apply again."
    static let serverFailed = "The language model didn't start"
    static let chooseAndApply = "Choose one under Language model. Apply downloads and starts it."
    static let notDownloaded = "It isn't on this Mac yet."
}
