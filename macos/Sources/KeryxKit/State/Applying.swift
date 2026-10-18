import Foundation

/// Where one step of a long-running command stands.
public enum StepState: Sendable, Equatable {
    case done, current, failed, pending
}

/// A run's steps as the Apply footer's one bar: a segment per step, the steps before the
/// one under way done, that one filling by its own fraction when it reports one (a
/// download) and moving without, the rest still to come. The step under way is the first
/// not done, so between two parts of an apply the next part's first step is.
public struct StepBar: Equatable, Sendable {
    public enum Segment: Equatable, Sendable {
        case done
        /// Under way: done over total when the step says it, else `nil`.
        case current(Double?)
        case failed
        case pending
    }

    public let segments: [Segment]
    /// The step under way, or where the run stopped, from 0; `nil` once every step is done.
    public let current: Int?

    public init(_ states: [StepState], fraction: Double? = nil) {
        let at = states.firstIndex { $0 != .done }
        current = at
        segments = states.indices.map { index in
            guard let at, index >= at else { return .done }
            if index > at { return .pending }
            return states[index] == .failed ? .failed : .current(fraction.map { min(max($0, 0), 1) })
        }
    }

    /// "Step 2 of 5"; `nil` for a run of one step, or with none under way.
    public var position: String? {
        guard let current, segments.count > 1 else { return nil }
        return "Step \(current + 1) of \(segments.count)"
    }
}

/// A choice Settings › Voice is applying, held by the model rather than the screen: leaving
/// the screen and coming back shows the controls on it while it runs — and, once it failed,
/// still on it, to be tried again or put back.
public struct VoiceApply: Sendable, Equatable {
    public var mode: VoiceMode
    /// This Mac's speech models and Kokoro voice, as written (`VOICE_SERVER_*`).
    public var settings: [String: String]
    /// The voice LLM being chosen; a typed key is never kept here (`.stored`).
    public var llm: VoiceLLMChoice?
    /// The voice server is set up (or restarted) once the rest has worked.
    public var setsUp: Bool
    /// A server elsewhere's address, being checked.
    public var address: String?
    /// It ended without working; `error` when a write failed, else its run says why.
    public var failed = false
    public var error: KeryxError?

    public init(mode: VoiceMode, settings: [String: String] = [:], llm: VoiceLLMChoice? = nil, setsUp: Bool = false,
                address: String? = nil) {
        self.mode = mode
        self.settings = settings
        self.llm = llm
        self.setsUp = setsUp
        self.address = address
    }

    /// Running, not ended in a failure.
    public var running: Bool { !failed }
}

/// The local agent on this Mac being applied in Settings › Agents (`useLocalAgentHere`), held
/// by the model as `VoiceApply` is.
public struct AgentApply: Sendable, Equatable {
    /// The model being chosen; `nil` keeps the one set.
    public var model: String?
    /// The model server is started first.
    public var starts: Bool
    public var failed = false
    public var error: KeryxError?

    public init(model: String?, starts: Bool) {
        self.model = model
        self.starts = starts
    }

    public var running: Bool { !failed }
}
