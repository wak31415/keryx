import Foundation
import KeryxKit

/// How the Voice screen names the ways the assistant can speak, and what each is doing.
@MainActor enum VoiceWording {
    static func title(_ mode: VoiceMode) -> String {
        switch mode {
        case .openai: "OpenAI"
        case .here: "This Mac"
        case .server: "Your Own Server"
        }
    }

    // MARK: - Apply

    /// What Apply on This Mac does, as `herePlan` reads it from what is picked.
    struct HereApply: Equatable {
        /// The voice server is not running on this Mac yet: it starts, rather than restarts.
        var starts: Bool
        /// A language model elsewhere, checked first: its address.
        var remote: String?
        /// What is downloaded first, each with its size when it is known.
        var downloads: [String] = []
    }

    /// "Downloads Qwen3.5 4B (2.7 GB) and the speech models, then starts the voice on this Mac."
    static func applyHere(_ plan: HereApply) -> String {
        let steps = [plan.downloads.isEmpty ? nil : "downloads " + Wording.list(plan.downloads),
                     plan.remote.map { "checks that \($0) answers" },
                     plan.starts ? "starts the voice on this Mac" : "restarts the voice"].compactMap { $0 }
        return Wording.capitalised(steps.joined(separator: ", then ")) + "."
    }

    /// What Apply on This Mac does, from what is picked: `llm`, a language model not yet in
    /// use, or `nil` for the one in use, which a first set-up may replace by the voice's own
    /// (`voiceLlmRecommended`).
    static func herePlan(voice: VoiceStatus, report: ModelsReport?, llm: VoiceLLMChoice?) -> HereApply {
        func download(_ name: String) -> [String] {
            guard let entry = report?.models.first(where: { $0.name == name }), !entry.downloaded else { return [] }
            return ["\(entry.title) (\(Formatting.gigabytes(entry.sizeGb)))"]
        }
        var plan = HereApply(starts: voice.kind != .here || !voice.here.reachable)
        switch llm {
        case nil: plan.downloads = VoiceLLMWording.firstSetUp(voice, report: report).map(download) ?? []
        case .shared?: break
        case let .here(name)?: plan.downloads = download(name)
        case let .remote(url, _, _)?: plan.remote = url
        }
        if !voice.here.modelsReady { plan.downloads.append("the speech models") }
        return plan
    }

    /// What Apply on Your Own Server does.
    static func applyServer(address: String) -> String {
        "Checks that \(address) answers, then uses it."
    }

    static let enterAddress = "Enter the voice server's address first."

    /// What Apply on OpenAI does, or, with no key yet, what it waits for.
    static func applyOpenAI(keySet: Bool) -> String {
        keySet ? "Uses OpenAI for calls." : "Add an OpenAI API key first."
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

    /// A server's address as "host:port"; the address itself when it is not a URL.
    static func address(_ url: String) -> String {
        guard let parts = URLComponents(string: url), let host = parts.host else { return url }
        guard let port = parts.port else { return host }
        return "\(host):\(port)"
    }

    /// A step's message, as a sentence-cased line that ends in an ellipsis while it runs.
    static func running(_ message: String) -> String {
        let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: ".…"))
        guard !trimmed.isEmpty else { return VoiceSetup.starting }
        return Wording.capitalised(trimmed) + "…"
    }

    static let needsModelTitle = "Choose a local model first"

    /// The button that shows the model to choose.
    static func needsModelButton(recommended: CatalogModel?) -> String {
        recommended == nil ? "Choose a Local Model" : "Show Recommended Model"
    }

    static let voiceLLMChanging = "Wait for the language model to be changed"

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

    static let modelServerStarting = "Wait for the model server to start"
    static let speechDownloading = "Wait for the speech models to download"
}
