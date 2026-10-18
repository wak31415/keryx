import Foundation
import KeryxKit

/// How the Voice screen names the ways the assistant can speak, and what each is doing.
@MainActor enum VoiceWording {
    /// The server elsewhere's line, once it is the voice: answering or not — or, with no
    /// address saved (`VOICE_MODE=server` alone), that none is set, never "not answering";
    /// nothing when it was not asked.
    static func serverState(_ reachable: Bool?, address: String?) -> (tone: StatusDot.Tone, text: String)? {
        if (address ?? "").trimmingCharacters(in: .whitespaces).isEmpty { return (.warning, "No address set") }
        guard let reachable else { return nil }
        return reachable ? (.ok, "Answering") : (.error, "Not answering")
    }

    /// The header over Cloud | Local.
    static let sectionTitle = "Voice"

    static func title(_ mode: VoiceMode) -> String {
        switch mode {
        case .openai: "OpenAI Realtime"
        case .here: "This Mac"
        case .server: "Another Computer"
        }
    }

    /// A sentence on what the mode is.
    static func detail(_ mode: VoiceMode) -> String {
        switch mode {
        case .openai: "Calls use OpenAI's Realtime API. Requires an OpenAI API key."
        case .here: "Calls use a voice server and a language model on this Mac."
        case .server: "Calls use a voice server on another computer."
        }
    }

    /// The Cloud | Local control's segment: a name only.
    static func branch(local: Bool) -> String { local ? "Local" : "Cloud" }

    // MARK: - Apply

    /// What Apply on This Mac does, as `herePlan` reads it from what is picked.
    struct HereApply: Equatable {
        /// The voice server is not running on this Mac yet: it starts, rather than restarts.
        var starts: Bool
        var stt: String
        /// The language model the replies come from, by its title.
        var words: String
        var tts: String
        /// Kokoro's voice, while the voice speaks with Kokoro.
        var voice: String?
        /// A language model server started first, by the model it loads.
        var serverFirst: String?
        /// A language model elsewhere, checked first: its address.
        var remote: String?
        /// What is downloaded first, each with its size when it is known.
        var downloads: [String] = []
    }

    /// "Starts the voice server on this Mac with Parakeet TDT, Qwen3-Coder 30B-A3B and Kokoro
    /// (Heart). Downloads the speech models first."
    static func applyHere(_ plan: HereApply) -> String {
        let models = Wording.list([plan.stt, plan.words, plan.tts + (plan.voice.map { " (\($0))" } ?? "")])
        let verb = plan.starts ? "starts" : "restarts"
        let sentence: String
        if let first = plan.serverFirst {
            sentence = "Starts a language model server on this Mac with \(first), then \(verb) the voice server with \(models)."
        } else if let remote = plan.remote {
            sentence = "Checks that the language model at \(remote) answers, then \(verb) the voice server on this Mac "
                + "with \(models)."
        } else {
            sentence = Wording.capitalised(verb) + " the voice server on this Mac with \(models)."
        }
        guard !plan.downloads.isEmpty else { return sentence }
        return sentence + " Downloads \(Wording.list(plan.downloads)) first."
    }

    /// What Apply on This Mac does, from what is picked: the speech models (`stt`, `tts`), the
    /// Kokoro voice, and the voice LLM — `llm`, a choice not yet in use, or `nil` for the one
    /// in use, which a first set-up may replace by the voice's own model (`voiceLlmRecommended`).
    static func herePlan(voice: VoiceStatus, report: ModelsReport?, stt: String, tts: String, kokoro: String,
                         llm: VoiceLLMChoice?, options: [String: ConfigOptions] = [:]) -> HereApply {
        func label(_ value: String, _ key: String) -> String {
            options[key]?.options.first { $0.value == value }?.label ?? value
        }
        func title(_ name: String?) -> String {
            guard let name else { return "the local agent's model" }
            return report?.models.first { $0.name == name }?.title ?? name
        }
        func download(_ name: String) -> [String] {
            guard let entry = report?.models.first(where: { $0.name == name }), !entry.downloaded else { return [] }
            return ["\(entry.title) (\(Formatting.gigabytes(entry.sizeGb)))"]
        }
        var plan = HereApply(starts: voice.kind != .here || !voice.here.reachable, stt: label(stt, "VOICE_SERVER_STT"),
                             words: "", tts: label(tts, "VOICE_SERVER_TTS"),
                             voice: tts == "kokoro" ? label(kokoro, "VOICE_SERVER_VOICE") : nil)
        let agent = report?.servers.localAgent.model ?? voice.here.wordsModel
        let agentFirst = report?.modelServerDown == true ? title(agent) : nil
        switch llm {
        case nil where voice.llmSource == .shared:
            // A first set-up gives the voice a model of its own when one fits beside the agent's.
            if voice.kind != .here, let own = report?.voiceLlmRecommended {
                plan.words = title(own)
                plan.serverFirst = title(own)
                plan.downloads += download(own)
            } else {
                plan.words = title(agent)
                plan.serverFirst = agentFirst
            }
        case nil:
            plan.words = voice.llm?.model.map(title) ?? "the voice's model"
        case .shared?:
            plan.words = title(agent)
            plan.serverFirst = agentFirst
        case let .here(name)?:
            plan.words = title(name)
            plan.serverFirst = title(name)
            plan.downloads += download(name)
        case let .remote(url, name, _)?:
            plan.words = name
            plan.remote = url
        }
        if !voice.here.modelsReady { plan.downloads.append("the speech models") }
        return plan
    }

    /// What Apply on Another Computer does.
    static func applyServer(address: String, key: ServerKey) -> String {
        let check = "Checks that the voice server at \(address) answers, then uses it."
        switch key {
        case .typed: return check + " Sends the key you set."
        case .clear: return check + " Removes the stored key."
        case .stored: return check
        }
    }

    static let enterAddress = "Enter the voice server's address first."

    /// What Apply on Cloud does, or, with no key yet, what it waits for.
    static func applyCloud(keySet: Bool) -> String {
        keySet ? "Uses OpenAI Realtime for calls." : "Set an OpenAI API key first."
    }

    /// What the CLI said, as a sentence — but a first word that is a host or a program
    /// ("studio.local:8000 did not answer") keeps its case.
    static func sentence(_ text: String) -> String {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let last = trimmed.last else { return trimmed }
        let capitalised = Wording.capitalised(trimmed)
        return ".!?…".contains(last) ? capitalised : capitalised + "."
    }

    /// A refusal or failure: the app's sentence for `operation`, with what Keryx said —
    /// its settings named by their titles — under Show Details.
    static func errorText(_ error: KeryxError, operation: String, titles: [String: String]) -> StreamFailure {
        let said = error.said(operation)
        return StreamFailure(said.message, detail: said.detail.map { Wording.named($0, titles: titles) })
    }

    /// What the server section does with the key: send the one typed (when it is not
    /// blank), remove the stored one, or keep it. Never both a key and its removal.
    static func serverKey(typed: String?, clearing: Bool) -> ServerKey {
        if let typed, !typed.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return .typed(typed) }
        return clearing ? .clear : .stored
    }

    /// The key row's state, beside its buttons.
    static func serverKeyState(typed: Bool, clearing: Bool, stored: Bool) -> String {
        if typed { return "Sent on Apply" }
        if clearing { return "Removed on Apply" }
        return stored ? "Uses the stored key" : "Not set"
    }

    /// A server's address as "host:port"; the address itself when it is not a URL.
    static func address(_ url: String) -> String {
        guard let parts = URLComponents(string: url), let host = parts.host else { return url }
        guard let port = parts.port else { return host }
        return "\(host):\(port)"
    }

    /// What the voice server on this Mac is doing, in a few words.
    static func hereState(_ here: HereVoice) -> String {
        here.reachable ? "Running at 127.0.0.1:\(here.port)" : "Not running"
    }

    /// Under the voice server's title: whether it is installed, and whether it starts at
    /// login — the status beside it says only whether it runs.
    static func hereCaption(_ here: HereVoice) -> String {
        guard here.installed else { return "Not installed" }
        return here.unitInstalled ? "Starts at login" : "Installed"
    }

    /// A step's message, as a sentence-cased line that ends in an ellipsis while it runs.
    static func running(_ message: String) -> String {
        let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: ".…"))
        guard !trimmed.isEmpty else { return VoiceSetup.starting }
        return Wording.capitalised(trimmed) + "…"
    }

    /// The model the words come from, by its catalog title when the catalog knows it.
    static func wordsModel(_ name: String?, models: [CatalogModel]?) -> String {
        guard let name else { return "None yet" }
        return models?.first { $0.name == name }?.title ?? name
    }

    static let needsModelTitle = "Choose a local model first"

    /// Why This Mac needs a local model first, and where to get the one recommended for it.
    static func needsModelDetail(recommended: CatalogModel?) -> String {
        let why = "The voice on this Mac requires a local model."
        guard let recommended else { return why + " Download one in Settings › Agents › Local and choose it there." }
        if recommended.downloaded {
            return why + " \(recommended.title), recommended for this Mac, is downloaded: choose it in Settings › Agents › Local."
        }
        return why + " \(recommended.title) is recommended for this Mac: download it in Settings › Agents › Local, "
            + "then choose it."
    }

    /// The button that shows the model to choose.
    static func needsModelButton(recommended: CatalogModel?) -> String {
        recommended == nil ? "Choose a Local Model" : "Show Recommended Model"
    }

    /// The words model's server, under its name: whether it answers. `nil` when it is not
    /// this Mac's to start (Ollama, elsewhere).
    static func wordsServer(_ report: ModelsReport?) -> (running: Bool, text: String)? {
        guard let report, report.servers.llm.model != nil else { return nil }
        return report.modelServerDown ? (false, "Model server not running") : (true, "Model server running")
    }

    /// "Parakeet TDT and Kokoro" — each by its label in its list (`stt`, `tts`), once read —
    /// and whether they are on this Mac yet.
    static func speechModels(_ here: HereVoice, stt: ConfigOptions? = nil, tts: ConfigOptions? = nil)
        -> (names: String, state: String) {
        func label(_ value: String, _ list: ConfigOptions?) -> String {
            list?.options.first { $0.value == value }?.label ?? value
        }
        return ("\(label(here.stt, stt)) and \(label(here.tts, tts))",
                here.modelsReady ? "Downloaded" : "Not downloaded yet")
    }

    /// Under the text-to-speech model: whether the speech models are on this Mac yet.
    static func speechState(_ here: HereVoice) -> String {
        here.modelsReady ? "Both speech models downloaded" : "Speech models not downloaded yet"
    }

    /// A way of speaking (`voice --json` `pipelines`), in a phrase.
    static func pipeline(_ name: String) -> String {
        switch name {
        case "speech-to-speech": "one speech-to-speech model"
        case "three-model": "speech to text, a language model and text to speech"
        default: name.replacingOccurrences(of: "-", with: " ")
        }
    }

    static let voiceLLMChanging = "Wait for the voice LLM to be changed"

    /// The heading over each run's steps when Apply runs both.
    static let serverSteps = "Model Server"
    static let voiceSteps = "Voice Server"
    static let setupFailed = "Setup didn't finish"
    static let serverDownTitle = "The model server isn't running"
    static let serverDownDetail = "The voice uses its model. Start it to continue the setup."
    static let ollamaDownTitle = "Ollama isn't serving the model"
    static let ollamaDownDetail = "The voice uses the model through Ollama. Keryx pulls the model into Ollama, "
        + "which must be running, then continues the setup."

    /// The words come from a server Keryx does not start, and it isn't answering.
    static func elsewhereDown(_ address: String) -> String {
        "The voice uses the model server at \(VoiceWording.address(address)). "
            + "Start it there, then try again."
    }

    /// A call is live on the voice server a change would restart.
    static let liveCallDetail = "Setup restarts the voice server, which ends the call. Try again when the call ends."

    static let serverStartingElsewhere = "The model server is starting, in Settings › Agents › Local"
    static let speechDownloading = "The speech models are downloading, below"
    static let keyFootnote = "Sent to Keryx when you choose Apply, and stored privately on this Mac; "
        + "never shown again."
}

extension VoiceMode {
    /// Settings › Voice's Local branch: a voice server on this Mac or another computer.
    var isLocal: Bool { self != .openai }
}
