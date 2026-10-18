import KeryxKit
import SwiftUI

/// This Mac's choices — the speech models, Kokoro's voice, the voice LLM — held by Settings ›
/// Voice until Apply, which writes, changes and starts them (`AppModel.applyVoiceHere`).
/// While an Apply runs, and after it failed, what it applies is the model's
/// (`AppModel.voiceApply`), so each value shown is the one picked, else the one being
/// applied, else the one set: leaving the screen loses nothing an Apply is doing.
@Observable @MainActor final class HereDraft {
    var stt: String?
    var tts: String?
    var kokoro: String?
    /// The voice LLM as picked in its rows.
    var llm = VoiceLLMPending()
    /// Bumped by Revert and a finished Apply: the voice LLM's rows show the one in use again.
    var revision = 0
    /// Restart Voice Server is reading the models before it decides what to start.
    var reading = false

    init(kokoro: String? = nil) {
        self.kokoro = kokoro
    }

    /// This Mac's Apply, while it runs or once it failed.
    static func applying(_ model: AppModel) -> VoiceApply? {
        model.voiceApply?.mode == .here ? model.voiceApply : nil
    }

    static let keys = ["VOICE_SERVER_STT", "VOICE_SERVER_TTS", "VOICE_SERVER_VOICE"]

    /// The value shown for one of `keys`: the one picked, else the one being applied, else
    /// `set`.
    func value(_ key: String, set: String, model: AppModel) -> String {
        let picked = switch key {
        case "VOICE_SERVER_STT": stt
        case "VOICE_SERVER_TTS": tts
        default: kokoro
        }
        return picked ?? Self.applying(model)?.settings[key] ?? set
    }

    /// The speech models and the voice shown that are not the ones set.
    func changes(_ here: HereVoice, model: AppModel) -> [String: String] {
        var changed: [String: String] = [:]
        for (key, set) in zip(Self.keys, [here.stt, here.tts, here.voice]) {
            let shown = value(key, set: set, model: model)
            if shown != set { changed[key] = shown }
        }
        return changed
    }

    /// Something other than what is in use is shown: Apply has something to do.
    func pending(_ voice: VoiceStatus, model: AppModel) -> Bool {
        voice.kind != .here || !changes(voice.here, model: model).isEmpty || llm.changed
    }

    func plan(_ voice: VoiceStatus, model: AppModel) -> VoiceWording.HereApply {
        let here = voice.here
        return VoiceWording.herePlan(voice: voice, report: model.models.value,
                                     stt: value("VOICE_SERVER_STT", set: here.stt, model: model),
                                     tts: value("VOICE_SERVER_TTS", set: here.tts, model: model),
                                     kokoro: value("VOICE_SERVER_VOICE", set: here.voice, model: model),
                                     llm: llm.changed ? llm.choice : nil,
                                     options: model.options.compactMapValues(\.value))
    }

    /// Why Apply can't run yet, as a sentence; `nil` when it can.
    func blocked(_ voice: VoiceStatus, model: AppModel) -> String? {
        if let reason = llm.blocked { return reason }
        // A model of its own, or one elsewhere, is words enough without the agent's.
        let ownWords: Bool = switch llm.choice {
        case .here?, .remote?: llm.changed
        default: false
        }
        if voice.needsLocalModel, !ownWords { return VoiceWording.needsModelTitle + "." }
        if voice.needsVoiceLLM, !llm.changed { return VoiceLLMWording.needsVoiceLLMTitle + "." }
        if model.voiceDownloadRun.isBusy { return VoiceWording.speechDownloading + "." }
        if model.voiceLLMBusy { return VoiceWording.voiceLLMChanging + "." }
        return nil
    }

    /// Apply: what is shown written, changed and started, in that order. `setUp` sets up the
    /// voice server even when nothing else asks it to (Restart Voice Server, Try Again).
    func apply(_ model: AppModel, voice: VoiceStatus, startServer: Bool? = nil, runtime: String? = nil,
               setUp: Bool = false) {
        guard Self.applying(model)?.running != true else { return }
        let here = voice.here
        let settings = changes(here, model: model)
        let previous = Dictionary(uniqueKeysWithValues: zip(Self.keys, [here.stt, here.tts, here.voice]))
        let choice = llm.changed ? llm.choice : nil
        let starts = setUp || voice.kind != .here || !here.reachable
        Task {
            let outcome = await model.applyVoiceHere(settings: settings, previous: previous, llm: choice,
                                                     setUp: starts, startServer: startServer, runtime: runtime)
            if case .success(true) = outcome { clear() }
        }
    }

    /// Restart Voice Server: the models read again first, so whether the model server
    /// starts first is decided on what is so now.
    func restart(_ model: AppModel, voice: VoiceStatus) {
        reading = true
        Task {
            await model.refresh(.models)
            reading = false
            apply(model, voice: model.voice.value ?? voice, setUp: true)
        }
    }

    /// Revert: every row back to what is in use, and an Apply or a run that failed put away.
    func revert(_ model: AppModel) {
        clear()
        model.dismissVoiceApply()
        if ThisMacProgress.failed(model) { model.dismissThisMacSetup() }
        if model.voiceLLMRun.failure != nil { model.voiceLLMRun.dismiss() }
    }

    private func clear() {
        stt = nil
        tts = nil
        kokoro = nil
        revision += 1
    }

    /// The footer under This Mac: its Apply's steps while it runs, why it failed, or a run of
    /// its own on the sections (the voice LLM's change or its server's start, the speech
    /// models' download); else what Apply would do, while something is to apply.
    func footer(_ model: AppModel, voice: VoiceStatus, revert: @escaping () -> Void) -> FooterContent? {
        let again = { (startServer: Bool?, runtime: String?) in
            self.apply(model, voice: model.voice.value ?? voice, startServer: startServer, runtime: runtime, setUp: true)
        }
        if let run = ThisMacProgress.footer(model, revert: revert, again: again) { return run }
        let assistant = Wording.assistant(model.status.value)
        let choosing = RunSteps.voiceLLM(model.voiceLLMChoice.map(VoiceLLMWording.source) ?? voice.llmSource,
                                         seen: model.voiceLLMRun.seenSteps)
        if let run = Footers.run(model.voiceLLMRun, order: choosing, failureTitle: VoiceLLMWording.failed, retry: nil,
                                 guidance: { failure in
                                     LocalRefusal.of(failure).map {
                                         Guidance(title: VoiceLLMWording.guidanceTitle($0, assistant: assistant),
                                                  message: VoiceLLMWording.guidanceDetail($0))
                                     }
                                 }) {
            return run
        }
        let server = model.voiceLLMServerRun
        if let run = Footers.run(server, order: RunSteps.modelServer, failureTitle: VoiceLLMServerWording.failed,
                                 retry: {
                                     server.dismiss()
                                     model.runVoiceLLMServer()
                                 }, guidance: { failure in
                                     guard LocalRefusal.of(failure) == .needsVoiceLLM else { return nil }
                                     let named = model.voice.value?.llm?.model
                                     // Named but not on disk: `voice llm here` downloads it, then starts it.
                                     return Guidance(title: VoiceLLMWording.needsVoiceLLMTitle,
                                                     message: named == nil ? VoiceLLMServerWording.chooseOnVoice
                                                         : VoiceLLMServerWording.notDownloaded,
                                                     primary: named.map { name in
                                                         FooterButton(title: "Download and Start",
                                                                      enabled: model.canChangeVoiceLLM) {
                                                             server.dismiss()
                                                             model.chooseVoiceLLM(.here(model: name))
                                                         }
                                                     })
                                 }) {
            return run
        }
        if let run = Footers.run(model.voiceDownloadRun, order: RunSteps.voiceDownload,
                                 failureTitle: ModelsWording.downloadFailed, retry: { model.downloadVoiceModels() }) {
            return run
        }
        guard pending(voice, model: model) else { return nil }
        let blocked = blocked(voice, model: model)
        return Footers.pending(blocked ?? VoiceWording.applyHere(plan(voice, model: model)),
                               canApply: blocked == nil && !model.modelServerRun.isBusy, revert: revert,
                               apply: { self.apply(model, voice: model.voice.value ?? voice) })
    }
}

/// A voice server elsewhere: its address, key and last answer, held by Settings › Voice until
/// Apply checks it (`AppModel.useVoiceServer`). The typed key is kept only until Apply sends
/// it on stdin, and never shown.
@Observable @MainActor final class ServerDraft {
    /// The address typed; `nil` until one is, which shows the one being checked, else the
    /// one in use.
    var address: String?
    var key: String?
    /// Remove Key was chosen: Apply removes the stored key.
    var clearing = false
    /// The last answer: what was saved, the handshake's problem, the warnings.
    var answer: VoiceServerResult?
    var failure: KeryxError?

    init(_ start: ServerSection.Start = .init()) {
        address = start.address
        key = start.keyTyped ? "preview-key" : nil
        clearing = start.clearing
        answer = start.answer
    }

    /// The check is under way.
    static func checking(_ model: AppModel) -> Bool {
        model.voiceApply?.mode == .server
    }

    /// The address shown: typed, else the one being checked, else a server elsewhere's in use.
    func shownAddress(_ voice: VoiceStatus, model: AppModel) -> String {
        address ?? (Self.checking(model) ? model.voiceApply?.address : nil)
            ?? ServerSection.initialAddress(voice.baseUrl) ?? ""
    }

    func check(_ model: AppModel, voice: VoiceStatus, keepAnyway: Bool) {
        let url = shownAddress(voice, model: model).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !url.isEmpty, !Self.checking(model) else { return }
        failure = nil
        let choice = VoiceWording.serverKey(typed: key, clearing: clearing)
        Task {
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
        }
    }

    /// Revert: the address in use, no key typed or removed.
    func revert() {
        address = nil
        key = nil
        clearing = false
        answer = nil
        failure = nil
    }

    func footer(_ model: AppModel, voice: VoiceStatus, revert: @escaping () -> Void) -> FooterContent? {
        if Self.checking(model) { return Footers.saving("Check the voice server") }
        let trimmed = shownAddress(voice, model: model).trimmingCharacters(in: .whitespacesAndNewlines)
        guard voice.kind != .server || trimmed != (voice.baseUrl ?? "") || key != nil || clearing else { return nil }
        let pending = Footers.pending(trimmed.isEmpty ? VoiceWording.enterAddress
                                          : VoiceWording.applyServer(address: trimmed,
                                                                     key: VoiceWording.serverKey(typed: key,
                                                                                                 clearing: clearing)),
                                      canApply: !trimmed.isEmpty, revert: revert,
                                      apply: { self.check(model, voice: voice, keepAnyway: false) })
        guard let failure else { return pending }
        return Footers.failed(VoiceWording.errorText(failure, operation: "The voice server wasn't checked.",
                                                     titles: Wording.titles(model.config.value)), from: pending)
    }
}
