import Foundation
import KeryxKit

/// Where Settings › Agents can be asked to scroll to and mark (`AppModel.modelsSpotlight`),
/// besides a catalog model by its name.
enum ModelsAnchor {
    static let modelServer = "model-server"
}

extension AppModel {
    /// Settings › Agents, This Mac, at the model recommended for it — or at the first model,
    /// when none is.
    func showRecommendedModel() {
        let models = self.models.value?.models ?? []
        let recommended = models.first { $0.recommended } ?? ModelsOrder.sorted(models).first
        modelsSpotlight = recommended?.name ?? ModelsAnchor.modelServer
        request(.local(.agents))
    }
}

/// A refusal from `keryx models start`, `keryx voice use here` or `keryx voice llm` that is a
/// step to take first, or a wait — said as guidance with the action that takes it, never as
/// an error.
enum LocalRefusal: Equatable {
    /// There is no local model to serve, or for the voice's words: choose (and download) one.
    case needsModel
    /// The model server the voice's words come from isn't answering: start it first.
    case needsServer
    /// The voice has an LLM of its own (or elsewhere) with no model named: choose one.
    case needsVoiceLLM
    /// The voice LLM's own server isn't serving its model: start it first.
    case needsVoiceLLMServer
    /// A call is live on the voice server it would restart: try again once it ends.
    case liveCall

    /// The refusal `failure` is, when it is one of these: a live call by the count the CLI
    /// gives as the detail ("1 live call(s)"), the rest by their sentences.
    static func of(_ failure: StreamFailure) -> LocalRefusal? {
        if let detail = failure.detail, detail.range(of: #"^\d+ live call\(s\)$"#, options: .regularExpression) != nil {
            return .liveCall
        }
        return of(failure.message)
    }

    /// The refusal `message` is, when it is one of these.
    static func of(_ message: String) -> LocalRefusal? {
        let text = message.lowercased()
        if text.contains("a call is going on") || text.contains("a call is in progress") { return .liveCall }
        if text.contains("set up a local model first") || text.contains("choose and download a model first") {
            return .needsModel
        }
        if text.contains("model server isn't running") || text.contains("model server is not running") {
            return .needsServer
        }
        if text.contains("choose the voice llm first") || text.contains("choose and download the voice llm's model") {
            return .needsVoiceLLM
        }
        if text.contains("voice llm's own server isn't serving") { return .needsVoiceLLMServer }
        return nil
    }
}

/// How Settings › Agents says what its model server is doing.
@MainActor enum ModelsWording {
    /// Where Local Models should be shown when asked to without saying where: the
    /// recommended model while no model is chosen and downloaded, the model server while it
    /// isn't running; `nil` when nothing is left to do here.
    static func nextStep(_ report: ModelsReport) -> String? {
        let recommended = (report.models.first { $0.recommended } ?? ModelsOrder.sorted(report.models).first)?.name
        switch report.wordsServer {
        case .noModel:
            return recommended
        case .modelServer:
            let chosen = report.servers.llm.model
            guard report.models.contains(where: { $0.name == chosen && $0.downloaded }) else { return recommended }
            return report.modelServerDown ? ModelsAnchor.modelServer : nil
        case .ollama, .elsewhere:
            return nil
        }
    }

    static let serverFailed = "The model server didn't start"
    static let downloadFailed = "The speech models didn't download"
    static let chooseModelFirst = "Choose a model first"
    static let chooseModelDetail = "Download one below, then choose it under Model."

    /// The question before Stop Model Server, while this Mac's voice takes its words from it.
    static func stopQuestion(assistant: String?) -> (title: String, message: String) {
        let voice = assistant.map { "\($0)'s voice" } ?? "The voice"
        return ("Stop the model server?",
                "\(voice) on this Mac uses it, and stops answering until it starts again.")
    }
}
