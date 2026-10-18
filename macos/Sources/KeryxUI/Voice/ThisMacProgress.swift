import KeryxKit
import SwiftUI

/// What This Mac's Apply is doing, as the footer says it: every step of its runs as one bar —
/// the voice LLM's change, the model server's start (when it began there), the voice setup —
/// with Cancel; then, when it went wrong, why, where a refusal that is a step to take first
/// (a local model to choose, the model server to start) is said as guidance with the
/// button that takes it. It is the model's (`AppModel.voiceApply`, and the runs), so it is
/// the same whichever screen was shown meanwhile.
@MainActor enum ThisMacProgress {
    /// Whether a voice setup (or the model server's start before one) has anything to show.
    static func showing(_ model: AppModel) -> Bool {
        model.voiceSetup.phase != nil
            || (model.thisMacSetup?.startsServer == true && model.modelServerRun.phase != nil)
    }

    /// It ended in a failure.
    static func failed(_ model: AppModel) -> Bool {
        guard showing(model) else { return false }
        if case .failed = model.voiceSetup.phase { return true }
        return model.voiceSetup.phase == nil && model.modelServerRun.failure != nil
    }

    /// It worked.
    static func finished(_ model: AppModel) -> Bool {
        if case .finished = model.voiceSetup.phase { return true }
        return false
    }

    /// It ended on a refusal that is a step to take first.
    static func refused(_ ending: State.Ending) -> Bool {
        if case let .failed(failure) = ending { return LocalRefusal.of(failure) != nil }
        return false
    }

    /// The footer while This Mac's Apply runs, or once it failed — or a setup started some
    /// other way — and `nil` when there is neither. `revert` puts the choice back; `again`
    /// applies it once more: `startServer` true to start the model server first whatever
    /// the models last said, with `runtime` (`ollama`) when it is not llama.cpp.
    static func footer(_ model: AppModel, revert: @escaping () -> Void,
                       again: @escaping (_ startServer: Bool?, _ runtime: String?) -> Void) -> FooterContent? {
        let record = model.voiceApply?.mode == .here ? model.voiceApply : nil
        guard record != nil || (showing(model) && !finished(model)) else { return nil }
        let llm = model.voiceLLMRun
        let server = model.modelServerRun
        let setup = model.voiceSetup
        var steps: [RunStep] = []
        if let choice = record?.llm {
            let order = RunSteps.voiceLLM(VoiceLLMWording.source(choice), seen: llm.seenSteps)
            steps += RunSteps.steps(order, reached: llm.lastStep, stage: RunSteps.stage(llm.phase))
        }
        let state = state(withServer: model.thisMacSetup?.startsServer == true, runtime: model.thisMacSetup?.runtime,
                          server: server.phase, serverStep: server.lastStep, setup: setup.phase,
                          setupStep: setup.lastStep, setupSeen: setup.seenSteps)
        if record?.setsUp ?? true { steps += state.groups.flatMap(\.steps) }
        let back = record != nil ? FooterButton(title: "Revert", action: revert)
            : FooterButton(title: "Dismiss") { model.dismissThisMacSetup() }

        if record?.failed ?? (state.ending != .running) {
            let titles = Wording.titles(model.config.value)
            if let error = record?.error {
                return FooterContent(phase: .failed(title: nil, failure: VoiceWording.errorText(
                    error, operation: VoiceWording.setupFailed + ".", titles: titles), guidance: false),
                                     back: back, primary: FooterButton(title: "Try Again") { again(nil, nil) })
            }
            var failure: (title: String, said: StreamFailure)?
            if record?.llm != nil, let failed = llm.failure {
                if let refusal = LocalRefusal.of(failed) {
                    return FooterContent(phase: .failed(
                        title: VoiceLLMWording.guidanceTitle(refusal, assistant: Wording.assistant(model.status.value)),
                        failure: StreamFailure(VoiceLLMWording.guidanceDetail(refusal)), guidance: true),
                                         back: back, primary: FooterButton(title: "Try Again") { again(nil, nil) })
                }
                failure = (VoiceLLMWording.failed, failed)
            } else if case let .failed(failed) = state.ending {
                if let refusal = LocalRefusal.of(failed) {
                    let said = guidance(refusal, model: model, again: again)
                    return FooterContent(phase: .failed(title: said.title, failure: StreamFailure(said.message),
                                                        guidance: true), back: back, primary: said.primary)
                }
                failure = (VoiceWording.setupFailed, failed)
            }
            if let failure {
                return FooterContent(phase: .failed(title: failure.title, failure: failure.said, guidance: false),
                                     back: back, primary: FooterButton(title: "Try Again") { again(nil, nil) })
            }
            // Failed, and what said why has been put away: the choice is pending again.
            if record != nil { return nil }
        }

        let cancel: (() -> Void)? = if llm.isRunning {
            { llm.cancel() }
        } else if server.isRunning || setup.isRunning {
            { model.cancelThisMacSetup() }
        } else { nil }
        let progress = llm.isBusy ? llm.activity?.progress.map { (done: $0.done, total: $0.total) } : state.progress
        return FooterContent(phase: .running(steps: steps, progress: progress,
                                             stopping: llm.phase == .cancelling || state.stopping),
                             cancel: cancel)
    }

    /// A refusal that is a step to take first, said as such, with the button that takes it.
    private static func guidance(_ refusal: LocalRefusal, model: AppModel,
                                 again: @escaping (Bool?, String?) -> Void) -> Guidance {
        switch refusal {
        case .needsServer:
            switch model.models.value?.wordsServer {
            case let .elsewhere(address):
                return Guidance(title: VoiceWording.serverDownTitle, message: VoiceWording.elsewhereDown(address),
                                primary: FooterButton(title: "Try Again") { again(false, nil) })
            case .ollama:
                return Guidance(title: VoiceWording.ollamaDownTitle, message: VoiceWording.ollamaDownDetail,
                                primary: FooterButton(title: "Start It and Set Up") { again(true, "ollama") })
            case .modelServer, .noModel, nil:
                return Guidance(title: VoiceWording.serverDownTitle, message: VoiceWording.serverDownDetail,
                                primary: FooterButton(title: "Start It and Set Up") { again(true, nil) })
            }
        case .liveCall:
            return Guidance(title: VoiceLLMWording.guidanceTitle(.liveCall, assistant: Wording.assistant(model.status.value)),
                            message: VoiceWording.liveCallDetail,
                            primary: FooterButton(title: "Try Again") { again(nil, nil) })
        case .needsVoiceLLM:
            return Guidance(title: VoiceLLMWording.needsVoiceLLMTitle, message: VoiceLLMWording.needsVoiceLLMDetail)
        case .needsVoiceLLMServer:
            return Guidance(title: VoiceLLMWording.voiceLLMServerDownTitle,
                            message: VoiceLLMWording.voiceLLMServerDownDetail,
                            primary: FooterButton(title: "Start Voice LLM Server", enabled: model.canChangeVoiceLLM) {
                                model.dismissThisMacSetup()
                                model.runVoiceLLMServer()
                            })
        case .needsModel:
            let recommended = model.models.value?.models.first { $0.recommended }
            return Guidance(title: VoiceWording.needsModelTitle,
                            message: VoiceWording.needsModelDetail(recommended: recommended),
                            primary: FooterButton(title: VoiceWording.needsModelButton(recommended: recommended)) {
                                model.showRecommendedModel()
                            })
        }
    }

    // MARK: - What the two runs come to

    struct State: Equatable {
        enum Ending: Equatable {
            case running
            case failed(StreamFailure)
            case finished(String)
        }

        var groups: [RunStepGroup]
        var message: String?
        var detail: String?
        var progress: (done: Int64, total: Int64?)?
        var stopping: Bool
        var ending: Ending

        static func == (a: State, b: State) -> Bool {
            a.groups == b.groups && a.message == b.message && a.detail == b.detail && a.stopping == b.stopping
                && a.ending == b.ending
                && a.progress?.done == b.progress?.done && a.progress?.total == b.progress?.total
        }
    }

    /// The two runs as one list. `withServer`: Set Up… began with the model server, whose
    /// run is `server` (at `serverStep`); the voice setup is `setup` (at `setupStep`), and
    /// its having begun means the model server's part is done.
    static func state(withServer: Bool, runtime: String? = nil, server: StreamRun<ModelServerStarted>.Phase?,
                      serverStep: String, setup: VoiceSetup.Phase?, setupStep: String, setupSeen: [String] = [],
                      setupDetail: String? = nil, serverDetail: String? = nil) -> State {
        let setupStage = RunSteps.stage(setup)
        let voice = RunSteps.steps(RunSteps.voice(seen: setupSeen), reached: setupStep, stage: setupStage)
        var groups = [RunStepGroup(title: withServer ? VoiceWording.voiceSteps : nil, steps: voice)]
        var message: String?
        var detail: String?
        var progress: (done: Int64, total: Int64?)?
        var stopping = setup == .cancelling
        var ending = State.Ending.running

        if withServer {
            let serverStage = setupStage == .notStarted ? RunSteps.stage(server) : .finished
            let order = runtime == "ollama" ? RunSteps.ollama : RunSteps.modelServer
            let steps = RunSteps.steps(order, reached: serverStep, stage: serverStage)
            groups.insert(RunStepGroup(title: VoiceWording.serverSteps, steps: steps), at: 0)
            // The voice's steps are not to come once the model server's part has failed.
            if serverStage == .failed { groups.removeLast() }
            if setupStage == .notStarted {
                switch server {
                case let .running(activity):
                    message = activity.message
                    detail = activity.detail ?? serverDetail
                    progress = activity.progress.map { ($0.done, $0.total) }
                case .cancelling: stopping = true
                case let .failed(failure): ending = .failed(failure)
                case .finished, nil: break
                }
            }
        }

        switch setup {
        case let .running(_, words, sizes):
            message = words
            detail = setupDetail
            // A total of 0 is a size the source did not say.
            progress = sizes.map { ($0.done, $0.total > 0 ? $0.total : nil) }
        case let .failed(failure): ending = .failed(failure)
        case let .finished(url): ending = .finished(url)
        case .cancelling, nil: break
        }
        return State(groups: groups, message: message, detail: detail, progress: progress, stopping: stopping,
                     ending: ending)
    }
}
