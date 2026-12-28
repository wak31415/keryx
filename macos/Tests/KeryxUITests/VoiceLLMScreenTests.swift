import Foundation
import Testing
@testable import KeryxKit
import KeryxPreview
import KeryxTestSupport
@testable import KeryxUI

/// The voice's language model on the screens that show it: Settings › Voice's pop-up and
/// Apply, and the refusals said as guidance.
@MainActor @Suite struct VoiceLLMScreenTests {
    @Test func catalogHasEveryVoiceLLMState() {
        let ids = Set(ScreenCatalog.entries().map(\.id))
        for id in ["voice-here-own-llm", "voice-here-llm-own-picked", "voice-here-llm-remote-picked",
                   "voice-here-llm-choosing", "voice-here-llm-chosen", "voice-here-llm-live-call",
                   "voice-here-llm-failed", "voice-here-needs-voice-llm", "voice-here-live-call",
                   "voice-local-llm-starting", "voice-local-llm-refused"] {
            #expect(ids.contains(id), "missing \(id)")
        }
    }

    // MARK: - The picker

    /// The pop-up shows the words in use — or, before the voice is here, the model a first
    /// set-up brings up by itself.
    @Test func thePopUpShowsTheWordsInUseOrThoseOfAFirstSetUp() {
        var report = PreviewData.models
        report.voiceLlmRecommended = nil
        #expect(VoiceLLMWording.inUse(PreviewData.voice, report: report) == .shared)
        #expect(VoiceLLMWording.inUse(PreviewData.voiceOwnLLM, report: report) == .here("qwen3.5-4b"))
        report.voiceLlmRecommended = "qwen3.5-4b"
        #expect(VoiceLLMWording.firstSetUp(PreviewData.voice, report: report) == "qwen3.5-4b")
        #expect(VoiceLLMWording.inUse(PreviewData.voice, report: report) == .here("qwen3.5-4b"))
        #expect(!VoiceLLMWording.isInUse(.shared, voice: PreviewData.voice, report: report),
                "the agent's model picked over it is a change")
        #expect(VoiceLLMWording.firstSetUp(PreviewData.voiceHere, report: report) == nil, "the voice is here already")
    }

    @Test func aVoiceModelIsMarkedOnlyByItsOwnFitAsTheVoicesLLM() throws {
        let models = PreviewData.models.models
        let choices = VoiceLLMWording.choices(models)
        #expect(choices.count == models.count)
        #expect(choices.map(\.needsGb) == choices.map(\.needsGb).sorted())
        // `fits` and `fits_with_voice_llm` are the agent's: neither marks a voice model.
        // `fits_as_voice_llm` now comes from the fixture too (the CLI prints it for real);
        // an older CLI that never sent it is nil, which still marks nothing.
        var small = try #require(models.first { $0.name == "qwen3.5-4b" })
        #expect(small.fits && small.fitsWithVoiceLlm == true)
        small.fitsAsVoiceLlm = nil
        let download = "\(Formatting.gigabytes(2.7)) download"
        #expect(VoiceLLMWording.menuTitle(small, recommended: "qwen3.5-4b") == "Qwen3.5 4B (recommended, \(download))")
        small.fitsAsVoiceLlm = true
        #expect(VoiceLLMWording.menuTitle(small, recommended: nil) == "Qwen3.5 4B (\(download))")
        small.fitsAsVoiceLlm = false
        #expect(VoiceLLMWording.menuTitle(small, recommended: nil) == "Qwen3.5 4B (too big, \(download))")
        #expect(VoiceLLMWording.menuTitle(small, recommended: nil, tooBig: false) == "Qwen3.5 4B (\(download))",
                "the agent's own fit, where the menu is the agent's")
        small.downloaded = true
        #expect(VoiceLLMWording.menuTitle(small, recommended: nil, tooBig: false) == "Qwen3.5 4B")
    }

    @Test func remoteDraftsAreKeptInTheAppsOwnPreferencesNeverKeryxsSettings() async {
        let fake = FakeRunner()
        let defaults = TestDefaults.fresh()
        let model = AppModel(locator: PreviewLocator(), makeClient: { CLIClient(location: $0, runner: fake) },
                             preferences: Preferences(defaults: defaults), timing: AppModel.Timing(poll: nil))
        await model.start()
        let mark = fake.requests.count
        model.keepVoiceLLMDraft(address: " https://api.openai.com/v1 ", model: "gpt-5-mini")
        #expect(model.voiceLLMDraft.address == "https://api.openai.com/v1")
        #expect(model.voiceLLMDraft.model == "gpt-5-mini")
        #expect(fake.requests.count == mark, "nothing is asked of Keryx: no VOICE_LLM_BASE_URL, no VOICE_LLM_MODEL")
        // Each field on its own; a blank one is forgotten.
        model.keepVoiceLLMDraft(address: "", model: "gpt-5-mini")
        #expect(model.voiceLLMDraft.address == nil && model.voiceLLMDraft.model == "gpt-5-mini")
        #expect(Preferences(defaults: defaults).voiceLLMDraftModel == "gpt-5-mini", "kept across launches")
    }

    @Test func aStoppedVoiceLLMChoiceSaysStoppingUntilItEnds() async {
        let model = AppModel.preview(client: PreviewClient(voiceLLM: .slowToStop([
            .step(step: "download", message: "Downloading Qwen3.5 4B for the voice LLM (2.7 GB)")])))
        #expect(model.chooseVoiceLLM(.here(model: "qwen3.5-4b")))
        #expect(await Waiting.until { model.voiceLLMRun.lastStep == "download" })
        model.voiceLLMRun.cancel()
        #expect(model.voiceLLMRun.phase == .cancelling)
        guard case let .running(_, _, stopping)? = Footers.run(model.voiceLLMRun, order: RunSteps.voiceLLMHere,
                                                                 failureTitle: "", retry: nil)?.phase else {
            Issue.record("not shown as running")
            return
        }
        #expect(stopping, "Stopping…, its Cancel disabled")
        #expect(model.voiceLLMBusy && !model.canChangeVoiceLLM, "nothing else starts meanwhile")
        #expect(VoiceLLMWording.stopping.hasPrefix("Stopping…"))
    }

    @Test func theWorkBesideAVoiceOfItsOwnIsOfferedWhatLeavesRoomForIt() {
        let report = PreviewData.models
        #expect(ModelsRules.fitting(report).map(\.name).contains("qwen3.8-27b"))
        let beside = ModelsRules.fitting(report, ownVoice: true).map(\.name)
        #expect(!beside.contains("qwen3.8-27b") && !beside.contains("qwen3-coder-30b-a3b"))
        #expect(beside.contains("gpt-oss-20b"))
        #expect(ModelsRules.voiceChoices(report).count == report.models.count)
    }

    @Test func whatIsInUseIsTheSameSourceModelAndAWorkingServer() {
        let own = PreviewData.voiceOwnLLM
        #expect(VoiceLLMWording.isInUse(.here(model: "qwen3.5-4b"), voice: own))
        #expect(!VoiceLLMWording.isInUse(.here(model: "qwen3.5-9b"), voice: own))
        var down = own
        down.llm?.reachable = false
        #expect(!VoiceLLMWording.isInUse(.here(model: "qwen3.5-4b"), voice: down), "Apply starts it")
        #expect(VoiceLLMWording.isInUse(.shared, voice: PreviewData.voice))
        #expect(!VoiceLLMWording.isInUse(.shared, voice: own))
        var remote = PreviewData.voiceHere
        remote.llm = VoiceLLMStatus(source: "remote", model: "gpt-5-mini", url: "https://api.openai.com/v1",
                                    reachable: true, unitInstalled: false)
        #expect(VoiceLLMWording.isInUse(.remote(url: "https://api.openai.com", model: "gpt-5-mini", key: .stored),
                                      voice: remote))
        #expect(!VoiceLLMWording.isInUse(.remote(url: "https://api.openai.com", model: "gpt-5-mini", key: .typed("k")),
                                       voice: remote), "a new key is a change")
        #expect(!VoiceLLMWording.isInUse(.remote(url: "https://api.openai.com", model: "gpt-5-mini", key: .clear),
                                       voice: remote))
    }

    @Test func anAddressIsTheSameButForASlashOrItsVersion() {
        #expect(VoiceLLMWording.sameAddress("https://api.openai.com/v1/", "https://API.openai.com"))
        #expect(!VoiceLLMWording.sameAddress("http://a:1", "http://b:1"))
    }

    // MARK: - Refusals as guidance

    @Test func aLiveCallIsAWaitNotAFailure() {
        let llm = StreamFailure("A call is going on, and switching the voice's words restarts the voice server, "
            + "which would cut it off: try again once the line is clear.", detail: "1 live call(s)")
        #expect(LocalRefusal.of(llm) == .liveCall)
        // By the count alone, whatever a later CLI's sentence.
        #expect(LocalRefusal.of(StreamFailure("Busy.", detail: "3 live call(s)")) == .liveCall)
        #expect(LocalRefusal.of(StreamFailure("Busy.", detail: "no answer")) == nil)
        #expect(VoiceLLMWording.guidanceTitle(.liveCall, assistant: "Lyra") == "A call is in progress")
        #expect(VoiceLLMWording.onACall("Lyra") == "A call is in progress. Try again when it ends.")
        let setUp = StreamFailure("A call is going on, and setting up the voice here restarts its server, which would "
            + "cut it off: try again once the line is clear.", detail: "2 live call(s)")
        #expect(LocalRefusal.of(setUp) == .liveCall, "Checking's voice row says it as a wait")
        #expect(VoiceLLMWording.guidanceDetail(.liveCall).hasSuffix("Try again when the call ends."))
    }

    @Test func theVoiceLLMsRefusalsAreStepsToTakeFirst() {
        #expect(LocalRefusal.of("Choose the voice LLM first: the voice server takes its words from it.")
            == .needsVoiceLLM)
        #expect(LocalRefusal.of("Choose and download the voice LLM's model first.") == .needsVoiceLLM)
        #expect(LocalRefusal.of("The voice LLM's own server isn't serving its model: start it first.")
            == .needsVoiceLLMServer)
        #expect(LocalRefusal.of("The local model server isn't running: start it first.") == .needsServer)
        #expect(LocalRefusal.of("The voice LLM's server isn't answering: check its address.") == nil, "a failure")
    }

    // MARK: - Steps

    @Test func theVoiceLLMsStepsShowWhatItTakesOnlyOnceItCame() {
        #expect(RunSteps.voiceLLM(.here, seen: []).map(\.id)
            == ["download", "runtime", "unit", "start", "check", "configure"])
        #expect(RunSteps.voiceLLM(.here, seen: ["download", "configure", "voice"]).map(\.id)
            == ["download", "runtime", "unit", "start", "check", "configure", "voice"])
        // Restored after a failed start: just after it.
        #expect(RunSteps.voiceLLM(.here, seen: ["runtime", "unit", "start", "restore"]).map(\.id)
            == ["download", "runtime", "unit", "start", "restore", "check", "configure"])
        #expect(RunSteps.voiceLLM(.shared, seen: ["configure", "unit"]).map(\.id) == ["configure", "unit"])
        #expect(RunSteps.voiceLLM(.remote, seen: ["check"]).map(\.id) == ["check", "configure"])
        #expect(RunSteps.voice(seen: ["voice_llm", "install"]).first?.id == "voice_llm")
        #expect(RunSteps.voice(seen: ["install"]).map(\.id) == RunSteps.voice.map(\.id))
    }

    // MARK: - Agents, fixes, quitting

    @Test func theLocalAgentsRowsAreDescribedInPlainWords() {
        for key in ["LOCAL_AGENT_BASE_URL", "LOCAL_AGENT_MODEL", "LOCAL_AGENT_API_KEY", "LOCAL_AGENT_API",
                    "VOICE_PIPELINE"] {
            let text = ConfigDescriptions.overrides[key] ?? ""
            #expect(!text.isEmpty && !text.contains("`"), "\(key)")
        }
    }

    @Test func theVoiceLLMsFixStartsItsServerOrAsksForAModelFirst() {
        let fix = FixAction("voice:llm")
        #expect(fix == .voiceLLM)
        var downloaded = PreviewData.models
        downloaded.models = downloaded.models.map { entry in
            var entry = entry
            if entry.name == "qwen3.5-4b" { entry.downloaded = true }
            return entry
        }
        let running = fix?.action(SetupContext(config: PreviewData.config, voice: PreviewData.voiceOwnLLM,
                                               models: downloaded))
        #expect(running == SetupAction(title: "Start Language Model", effect: .startVoiceLLMServer))
        // Named, not on disk: the server can't start it, `voice llm here` fetches it first.
        let missing = fix?.action(SetupContext(config: PreviewData.config, voice: PreviewData.voiceOwnLLM,
                                               models: PreviewData.models))
        #expect(missing == SetupAction(title: "Download Language Model", effect: .setUpVoiceLLM("qwen3.5-4b")))
        var unnamed = PreviewData.voiceOwnLLM
        unnamed.llm?.model = nil
        let choose = fix?.action(SetupContext(config: PreviewData.config, voice: unnamed))
        #expect(choose == SetupAction(title: "Choose a Language Model…", effect: .request(.local(.voice))))
        #expect(FixAction("models:choose")?.action(SetupContext()).effect == .request(.local(.agents)))
    }

    @Test func settingsUnderOldNamesAreSaidByTheirTitlesAndWhereTheyAre() {
        let titles = ["CLAUDE_MODEL": "Claude model", "DEMO_MODE": "Demo mode"]
        let store = "`keryx config set CLAUDE_MODEL …` saves it under its new name"
        let env = "rename it where Keryx's environment sets it"
        let said = CheckWording.detail("SUBAGENT_MODEL is CLAUDE_MODEL now", titles: titles, hint: store)
        #expect(said.text == "“Claude model” is saved under its old name: changing it saves it under the new one")
        #expect(said.raw == "SUBAGENT_MODEL is CLAUDE_MODEL now")
        let two = CheckWording.detail("SUBAGENT_MODEL is CLAUDE_MODEL now; FAKE_AGENTS is DEMO_MODE now",
                                      titles: titles, hint: store)
        #expect(two.text == "“Claude model” and “Demo mode” are saved under their old names: changing each saves it "
            + "under the new one")
        #expect(!two.text.contains("_"))
        let inEnv = CheckWording.detail("FAKE_AGENTS is DEMO_MODE now", titles: titles, hint: env)
        #expect(inEnv.text == "“Demo mode” is set under its old name in the environment Keryx runs in: rename it there")
        let both = CheckWording.detail("SUBAGENT_MODEL is CLAUDE_MODEL now; FAKE_AGENTS is DEMO_MODE now",
                                       titles: titles, hint: store + "; " + env)
        #expect(both.text.hasSuffix("in Keryx's settings and in the environment Keryx runs in"))
        let voice = CheckWording.detail("the voice server elsewhere is sent OPENAI_VOICE, which a later release stops "
            + "sending to it: set VOICE_SERVER_VOICE instead",
            titles: Wording.titles(PreviewData.config))
        #expect(!voice.text.contains("OPENAI_VOICE") && !voice.text.contains("VOICE_SERVER_VOICE"))
    }

    @Test func quittingNamesAVoiceLLMBeingChangedAndItsServerStarting() {
        let question = Quitting.question(downloading: false, settingUpVoice: false, changingVoiceLLM: true,
                                         assistant: "Lyra")
        #expect(question?.message == "Lyra's language model is being changed. Quit anyway?")
        #expect(question?.detail == "It stops, and the voice keeps the one it had. Settings › Voice changes it again.")
        let server = Quitting.question(downloading: false, settingUpVoice: false, startingVoiceLLMServer: true,
                                       assistant: "Lyra")
        #expect(server?.message == "The voice's language model is starting. Quit anyway?")
        #expect(server?.detail == "It stops, and won't start again by itself. Settings › Voice starts it again.")
    }
}
