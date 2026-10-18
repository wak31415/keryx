import AppKit
import KeryxKit

/// One step of a long-running command (`models start`, `voice download`, `voice use here`),
/// in the order the CLI takes them: done, under way, where it failed, or still to come.
struct RunStep: Identifiable, Equatable {
    typealias State = StepState

    let id: String
    let title: String
    var state: State
}

/// A run's steps under a heading, when a list holds more than one run's ("Model Server",
/// "Voice Server").
struct RunStepGroup: Identifiable, Equatable {
    var title: String?
    var steps: [RunStep]

    var id: String { title ?? steps.first?.id ?? "" }
}

/// Where one run (of the steps in a list) has got to.
enum RunStage: Equatable {
    case notStarted
    /// Running or stopping, at the step it has reached.
    case running
    case failed
    case finished
}

/// The steps each command takes, as the list says them, and how far a run has got.
@MainActor enum RunSteps {
    typealias Order = [(id: String, title: String)]

    /// `keryx models start`, with llama.cpp: `runtime`, `unit`, `start`, `check`.
    static let modelServer: Order = [
        ("runtime", "Set up llama.cpp"),
        ("unit", "Set it to start in the background"),
        ("start", "Load the model"),
        ("check", "Check the model it serves"),
    ]

    /// `keryx models start --runtime ollama`: `runtime`, `start`, `check`, then `unit` when a
    /// llama.cpp server is left to retire.
    static let ollama: Order = [
        ("runtime", "Find Ollama"),
        ("start", "Pull the model into Ollama"),
        ("check", "Check Ollama lists it"),
        ("unit", "Retire the old llama.cpp server"),
    ]

    /// `keryx voice use here`: `install`, `download`, `configure`, `unit`, `start`.
    static let voice: Order = [
        ("install", "Install the voice server"),
        ("download", "Download the speech models"),
        ("configure", "Save the voice settings"),
        ("unit", "Set it to start in the background"),
        ("start", "Start the voice server"),
    ]

    /// `keryx voice use here`, with the steps a run announced (`seen`): a first set-up's
    /// voice LLM (`voice_llm`) comes before the rest, and only when it came.
    static func voice(seen: [String]) -> Order {
        seen.contains("voice_llm") ? [("voice_llm", "Set up the voice's own model")] + voice : voice
    }

    /// `keryx voice llm here NAME`: `download`, `runtime`, `unit`, `start`, `check`,
    /// `configure`.
    static let voiceLLMHere: Order = [
        ("download", "Download the model"),
        ("runtime", "Set up llama.cpp"),
        ("unit", "Set it to start in the background"),
        ("start", "Load the model"),
        ("check", "Check the model it serves"),
        ("configure", "Save the voice LLM"),
    ]

    /// `keryx voice llm remote URL`: `check`, `configure`.
    static let voiceLLMRemote: Order = [
        ("check", "Ask the server for its models"),
        ("configure", "Save the voice LLM"),
    ]

    /// `keryx voice llm shared`: `configure`.
    static let voiceLLMShared: Order = [("configure", "Save the voice LLM")]

    /// The steps `voice llm` takes only sometimes: a voice server running here moved onto
    /// the new words, the voice LLM it replaced brought back after a failure, its own server
    /// retired once nothing uses it.
    static let voiceLLMSometimes: [String: String] = [
        "voice": "Restart the voice server onto it",
        "restore": "Bring back the voice LLM it replaced",
        "unit": "Retire the voice LLM's own server",
    ]

    /// `keryx voice llm` for `source`, with the steps it takes only sometimes where they came.
    static func voiceLLM(_ source: VoiceLLMSource, seen: [String]) -> Order {
        let base = switch source {
        case .shared: voiceLLMShared
        case .here: voiceLLMHere
        case .remote: voiceLLMRemote
        }
        return order(base, sometimes: voiceLLMSometimes, seen: seen)
    }

    /// `base`, with each step of `sometimes` a run announced (`seen`) put after the step it
    /// came after — at the end, when that is none of them.
    static func order(_ base: Order, sometimes: [String: String], seen: [String]) -> Order {
        var order = base
        for (index, id) in seen.enumerated() where !order.contains(where: { $0.id == id }) {
            guard let title = sometimes[id] else { continue }
            let after = index > 0 ? order.firstIndex { $0.id == seen[index - 1] } : nil
            order.insert((id, title), at: after.map { $0 + 1 } ?? order.endIndex)
        }
        return order
    }

    /// `keryx voice download`: `install`, `download`.
    static let voiceDownload: Order = [
        ("install", "Install the voice server"),
        ("download", "Download the speech models"),
    ]

    /// The steps of `order` for a run at `stage` that has reached `reached` (the CLI's name
    /// for its step; empty before the first). Those before it are done — a step the CLI
    /// skipped (speech models already downloaded) is done by being passed — the one it is
    /// on is under way or failed, and the rest are still to come. A step this build does
    /// not know leaves the first step under way.
    static func steps(_ order: Order, reached: String, stage: RunStage) -> [RunStep] {
        let at = order.firstIndex { $0.id == reached } ?? 0
        return order.enumerated().map { index, step in
            let state: RunStep.State
            switch stage {
            case .notStarted: state = .pending
            case .finished: state = .done
            case .running: state = index < at ? .done : index == at ? .current : .pending
            case .failed: state = index < at ? .done : index == at ? .failed : .pending
            }
            return RunStep(id: step.id, title: step.title, state: state)
        }
    }

    /// The stage of a `StreamRun`'s phase.
    static func stage<Done>(_ phase: StreamRun<Done>.Phase?) -> RunStage {
        switch phase {
        case nil: .notStarted
        case .running, .cancelling: .running
        case .failed: .failed
        case .finished: .finished
        }
    }

    /// The stage of a voice setup's phase.
    static func stage(_ phase: VoiceSetup.Phase?) -> RunStage {
        switch phase {
        case nil: .notStarted
        case .running, .cancelling: .running
        case .failed: .failed
        case .finished: .finished
        }
    }

    /// The size line beside a download's bar: "1.4 of 2.7 GB" with a total, "9.4 MB so far"
    /// without one, nothing before the first byte.
    static func sizes(done: Int64, total: Int64?) -> String? {
        if let total, total > 0 { return ModelRow.progress(done: done, total: total) }
        return done > 0 ? "\(Formatting.bytes(done)) so far" : nil
    }
}

/// The log a failure's detail names ("…; its log: /Users/you/…/keryx-llm.err.log", or an
/// older CLI's "(its log: …)" in the message): the text without it, and the file, so the
/// row can offer Show Log rather than print a path.
enum RunLog {
    static func split(_ message: String) -> (text: String, log: String?) {
        guard let match = message.range(of: #"(;\s*|\s*\()?its log: [^)\s;]+\)?"#, options: .regularExpression) else {
            return (message, nil)
        }
        let said = message[match]
        let path = said.range(of: "its log: ").map { said[$0.upperBound...] }?
            .trimmingCharacters(in: CharacterSet(charactersIn: ") ;")) ?? ""
        var text = message
        text.removeSubrange(match)
        return (text.trimmingCharacters(in: .whitespaces), path.isEmpty ? nil : path)
    }

    /// The log, when it is one Show Log may reveal: a `.log` file in Keryx's logs folder
    /// (`FileReveal`), never any path the message happened to name.
    static func file(_ path: String, paths: Paths?) -> URL? {
        FileReveal.log(path, paths: paths)
    }

    /// Selects the log in a Finder window; it is never opened from here.
    static func show(_ url: URL) {
        NSWorkspace.shared.activateFileViewerSelecting([url])
    }
}
