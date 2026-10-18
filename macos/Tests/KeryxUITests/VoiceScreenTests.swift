import AppKit
import Foundation
import Testing
@testable import KeryxKit
import KeryxPreview
@testable import KeryxUI

/// The option menus (Configuration, Voice, Local Models) and the Voice screen's wording.
@MainActor @Suite struct VoiceScreenTests {
    // MARK: - Option menus

    static func list(_ options: [ConfigOption], live: Bool = true, freeForm: Bool = true,
                     error: String? = nil) -> ConfigOptions {
        ConfigOptions(key: "K", current: nil, options: options, source: live ? "openai" : "builtin", live: live,
                      freeForm: freeForm, error: error)
    }

    @Test func aServerWithNoAddressSaysSoRatherThanNotAnswering() {
        #expect(VoiceWording.serverState(nil, address: nil)?.text == "No address set")
        #expect(VoiceWording.serverState(nil, address: " ")?.text == "No address set")
        #expect(VoiceWording.serverState(true, address: "http://studio.local:8000/v1")?.text == "Answering")
        #expect(VoiceWording.serverState(false, address: "http://studio.local:8000/v1")?.text == "Not answering")
        #expect(VoiceWording.serverState(nil, address: "http://studio.local:8000/v1") == nil, "not asked")
    }

    @Test func theMenuShowsLabelsAndTheValueChosenEvenWhenTheListLacksIt() {
        let options = [ConfigOption(value: "a", label: "Alpha"), ConfigOption(value: "b", label: "Beta")]
        #expect(OptionWording.items(Self.list(options), current: "a").map(\.label) == ["Alpha", "Beta"])
        #expect(OptionWording.items(Self.list(options), current: "z").map(\.value) == ["z", "a", "b"])
        #expect(OptionWording.items(Self.list(options), current: "").first?.label == "Not set")
        // Before the list is read: the value chosen alone.
        #expect(OptionWording.items(nil, current: "a") == [.init(value: "a", label: "a")])
    }

    @Test func anEmptyOptionIsItsOwnItemNotDefault() {
        let codex = PreviewData.options["CODEX_MODEL"]
        let items = OptionWording.items(codex, current: "")
        #expect(items.first == .init(value: "", label: "Codex's default"))
        #expect(items.filter { $0.value.isEmpty }.count == 1)
    }

    @Test func otherIsOfferedWhenTheListAllowsItOrCouldNotBeRead() {
        #expect(OptionWording.offersOther(Loadable(value: Self.list([], freeForm: true))))
        #expect(!OptionWording.offersOther(Loadable(value: Self.list([], freeForm: false))))
        #expect(OptionWording.offersOther(Loadable(error: .timedOut(command: "keryx config options"))))
        #expect(!OptionWording.offersOther(nil))
        #expect(!OptionWording.offersOther(.idle))
        #expect(!OptionWording.other.isEmpty && !PreviewData.options.values.contains {
            $0.options.contains { $0.value == OptionWording.other }
        })
    }

    @Test func aFallbackListSaysSoAndALiveOneSaysNothing() {
        #expect(OptionWording.note(Loadable(value: Self.list([]))) == nil)
        #expect(OptionWording.note(Loadable(value: Self.list([], live: false))) == nil, "a built-in list by design")
        #expect(OptionWording.note(Loadable(value: Self.list([], live: false, error: "OpenAI didn't answer")))
            == "Showing the built-in list — OpenAI didn't answer")
        let failure = KeryxError.failed(command: "keryx config options", exitCode: 2, message: "No such command 'options'.")
        #expect(OptionWording.note(Loadable(error: failure)) == "Couldn't list the choices.")
        #expect(OptionWording.noteHelp(Loadable(error: failure)) == "No such command 'options'.", "why, in its tooltip")
        #expect(OptionWording.note(nil) == nil)
        #expect(OptionWording.note(Loadable(value: PreviewData.realtimeFallback), titles: Wording.titles(PreviewData.config))
            == "Showing the built-in list — there's no OpenAI API key, so Keryx can't ask which models exist.")
        let naming = Self.list([], live: false, error: "LOCAL_AGENT_BASE_URL isn't set.")
        #expect(OptionWording.note(Loadable(value: naming), titles: Wording.titles(PreviewData.config))
            == "Showing the built-in list — “Local agent server URL” isn't set.")
        #expect(OptionWording.continuing("OpenAI didn't answer.") == "OpenAI didn't answer.")
    }

    @Test func aDetailIsShownWhenItSaysSomethingTheLabelDoesNot() {
        let kokoro = PreviewData.options["VOICE_SERVER_VOICE"]
        #expect(OptionWording.detail(of: "af_heart", in: kokoro) == "Warm, American, female")
        let claude = PreviewData.options["CLAUDE_MODEL"]
        #expect(OptionWording.detail(of: "claude-opus-5-5", in: claude) == nil, "“opus” under “Claude Opus”")
        let current = Self.list([ConfigOption(value: "x", label: "x", detail: "current")])
        #expect(OptionWording.detail(of: "x", in: current) == nil)
        #expect(OptionWording.detail(of: "missing", in: kokoro) == nil)
    }

    @Test func onlyAPlainSettingWithOptionsIsAMenu() {
        let rows = PreviewData.config
        let menus = rows.filter(ConfigWording.hasMenu).map(\.key)
        #expect(Set(menus) == Set(rows.filter(\.hasOptions).map(\.key)))
        #expect(!menus.contains("OPENAI_API_KEY"))
        var secret = rows.first { $0.key == "OPENAI_API_KEY" }!
        secret.hasOptions = true
        #expect(!ConfigWording.hasMenu(secret))
    }

    // MARK: - Voice

    @Test func theModesHaveTheirNames() {
        #expect(VoiceMode.allCases.map(VoiceWording.title) == ["OpenAI Realtime", "This Mac", "Another Computer"])
        #expect(VoiceWording.sectionTitle == "Voice")
    }

    // MARK: - Apply

    /// This Mac's Apply as the bar says it, from the cloud voice in use: the voice server
    /// started on the speech models, the local agent's model and Kokoro's voice, by name.
    @Test func thisMacsApplyNamesWhatStartsAndWhatDownloads() {
        let plan = VoiceWording.herePlan(voice: PreviewData.voice, report: PreviewData.models, stt: "parakeet-tdt",
                                         tts: "kokoro", kokoro: "af_heart", llm: nil, options: PreviewData.options)
        #expect(plan == .init(starts: true, stt: "Parakeet TDT", words: "Qwen3-Coder 30B-A3B", tts: "Kokoro",
                              voice: "Heart", downloads: ["the speech models"]))
        #expect(VoiceWording.applyHere(plan) == "Starts the voice server on this Mac with Parakeet TDT, "
            + "Qwen3-Coder 30B-A3B and Kokoro (Heart). Downloads the speech models first.")
    }

    @Test func thisMacsApplyStartsTheModelServerFirstWhenTheWordsNeedIt() {
        var report = PreviewData.models
        report.servers.llm.reachable = false
        let plan = VoiceWording.herePlan(voice: PreviewData.voice, report: report, stt: "parakeet-tdt",
                                         tts: "kokoro", kokoro: "af_heart", llm: nil, options: PreviewData.options)
        #expect(VoiceWording.applyHere(plan) == "Starts a language model server on this Mac with Qwen3-Coder 30B-A3B, "
            + "then starts the voice server with Parakeet TDT, Qwen3-Coder 30B-A3B and Kokoro (Heart). "
            + "Downloads the speech models first.")
    }

    /// A change to the voice in use restarts it; the speech models on disk download nothing.
    @Test func aChangeToTheVoiceInUseRestartsIt() {
        let plan = VoiceWording.herePlan(voice: PreviewData.voiceHere, report: PreviewData.models, stt: "whisper",
                                         tts: "kokoro", kokoro: "af_bella", llm: nil, options: PreviewData.options)
        #expect(VoiceWording.applyHere(plan)
            == "Restarts the voice server on this Mac with Distil-Whisper, Qwen3-Coder 30B-A3B and Kokoro (Bella).")
        let qwen = VoiceWording.herePlan(voice: PreviewData.voiceHere, report: PreviewData.models, stt: "parakeet-tdt",
                                         tts: "qwen3", kokoro: "af_heart", llm: nil, options: PreviewData.options)
        #expect(VoiceWording.applyHere(qwen).hasSuffix("Qwen3-Coder 30B-A3B and Qwen3 TTS."), "Kokoro's voice only with Kokoro")
    }

    @Test func aVoiceLLMOfItsOwnStartsItsServerAndDownloadsItsModel() {
        let own = VoiceWording.herePlan(voice: PreviewData.voiceHere, report: PreviewData.models, stt: "parakeet-tdt",
                                        tts: "kokoro", kokoro: "af_heart", llm: .here(model: "qwen3.5-4b"),
                                        options: PreviewData.options)
        #expect(VoiceWording.applyHere(own) == "Starts a language model server on this Mac with Qwen3.5 4B, then "
            + "restarts the voice server with Parakeet TDT, Qwen3.5 4B and Kokoro (Heart). "
            + "Downloads Qwen3.5 4B (\(Formatting.gigabytes(2.7))) first.")
        let remote = VoiceWording.herePlan(voice: PreviewData.voiceHere, report: PreviewData.models,
                                           stt: "parakeet-tdt", tts: "kokoro", kokoro: "af_heart",
                                           llm: .remote(url: "https://api.openai.com/v1", model: "gpt-5-mini", key: .stored),
                                           options: PreviewData.options)
        #expect(VoiceWording.applyHere(remote) == "Checks that the language model at https://api.openai.com/v1 answers, "
            + "then restarts the voice server on this Mac with Parakeet TDT, gpt-5-mini and Kokoro (Heart).")
    }

    /// A first set-up the owner's rule gives a model of its own says so: it is what starts.
    @Test func aFirstSetUpNamesTheVoicesOwnModelWhenTheRuleGivesIt() {
        var report = PreviewData.models
        report.voiceLlmRecommended = "qwen3.5-4b"
        let plan = VoiceWording.herePlan(voice: PreviewData.voice, report: report, stt: "parakeet-tdt",
                                         tts: "kokoro", kokoro: "af_heart", llm: nil, options: PreviewData.options)
        #expect(plan.serverFirst == "Qwen3.5 4B" && plan.words == "Qwen3.5 4B")
        #expect(plan.downloads == ["Qwen3.5 4B (\(Formatting.gigabytes(2.7)))", "the speech models"])
        #expect(VoiceWording.applyHere(plan).hasSuffix("Downloads Qwen3.5 4B (\(Formatting.gigabytes(2.7))) "
            + "and the speech models first."))
    }

    @Test func anotherComputersApplyChecksTheAddressAndCloudsNeedsAKey() {
        let url = "http://studio.local:8000/v1"
        #expect(VoiceWording.applyServer(address: url, key: .stored)
            == "Checks that the voice server at http://studio.local:8000/v1 answers, then uses it.")
        #expect(VoiceWording.applyServer(address: url, key: .typed("k")).hasSuffix("then uses it. Sends the key you set."))
        #expect(VoiceWording.applyServer(address: url, key: .clear).hasSuffix("then uses it. Removes the stored key."))
        #expect(VoiceWording.applyCloud(keySet: true) == "Uses OpenAI Realtime for calls.")
        #expect(VoiceWording.applyCloud(keySet: false) == "Set an OpenAI API key first.")
    }

    /// Cloud is OpenAI; Local is This Mac or another computer, each by its name alone.
    @Test func cloudOrLocalIsReadFromTheMode() {
        #expect(!VoiceMode.openai.isLocal && VoiceMode.here.isLocal && VoiceMode.server.isLocal)
        #expect(VoiceWording.branch(local: false) == "Cloud")
        #expect(VoiceWording.branch(local: true) == "Local")
        // Switching to Local opens on the local way in use, else This Mac.
        #expect(VoiceView.local(inUse: .server) == .server)
        #expect(VoiceView.local(inUse: .openai) == .here)
        #expect(VoiceView.local(inUse: nil) == .here)
    }

    /// Every key setting of the Voice tab has its editor on this view.
    @Test func theVoiceTabShowsEveryKeySettingOfItsOwn() {
        let shown = PreviewData.config.filter { $0.tab == SettingsTab.voice.rawValue && !$0.advanced }.map(\.key)
        #expect(!shown.isEmpty)
        #expect(Set(shown).subtracting(VoiceView.keys).sorted() == [])
    }

    @Test func theVoicesLocalPlacesOpenOnVoiceAndTheRestOnAgents() {
        let model = AppModel.preview()
        model.show(inModels: ModelsAnchor.voiceModels)
        #expect((model.settingsTab, model.requested) == (.voice, .local(.voice)))
        model.show(inModels: ModelsAnchor.voiceLLMServer)
        #expect(model.settingsTab == .voice)
        model.show(inModels: ModelsAnchor.modelServer)
        #expect((model.settingsTab, model.requested) == (.agents, .local(.agents)))
    }

    @Test func thisMacSaysWhatItsServerIsDoing() {
        var here = PreviewData.voiceHere.here
        #expect(VoiceWording.hereState(here) == "Running at 127.0.0.1:8765")
        here.reachable = false
        #expect(VoiceWording.hereState(here) == "Not running")
        #expect(VoiceWording.hereCaption(here) == "Starts at login")
        here.installed = false
        #expect(VoiceWording.hereState(here) == "Not running")
        #expect(VoiceWording.hereCaption(here) == "Not installed")
        #expect(VoiceWording.wordsModel(nil, models: nil) == "None yet")
        #expect(VoiceWording.wordsModel("qwen3-coder-30b-a3b", models: PreviewData.models.models) == "Qwen3-Coder 30B-A3B")
        #expect(VoiceWording.wordsModel("unknown", models: PreviewData.models.models) == "unknown")
    }

    @Test func aStepReadsAsARunningSentence() {
        #expect(VoiceWording.running("downloading the speech models") == "Downloading the speech models…")
        #expect(VoiceWording.running("Starting the voice server.") == "Starting the voice server…")
        #expect(VoiceWording.running("") == VoiceSetup.starting)
    }

    @Test func anAddressReadsAsHostAndPort() {
        #expect(VoiceWording.address("http://studio.local:8000/v1") == "studio.local:8000")
        #expect(VoiceWording.address("https://voice.example.com/v1") == "voice.example.com")
        #expect(VoiceWording.address("not a url") == "not a url")
    }

    @Test func catalogHasEveryVoiceAndOptionsState() {
        let ids = Set(ScreenCatalog.entries().map(\.id))
        for id in ["voice-openai", "voice-openai-no-key", "voice-here", "voice-here-picked", "voice-here-setting-up",
                   "voice-here-setting-up-step", "voice-here-downloading", "voice-here-server-down", "voice-here-chain-server",
                   "voice-here-chain-voice", "voice-here-chain-failed", "voice-here-server-refused", "voice-here-ollama-down",
                   "voice-here-elsewhere-down", "voice-here-server-starting-in-models", "voice-here-stopping", "voice-here-failed", "voice-here-refused", "voice-here-finished",
                   "voice-here-needs-model", "voice-server", "voice-server-picked", "voice-server-stored-key", "voice-server-removing-key", "voice-server-saved-warning",
                   "voice-server-problem", "voice-error", "window-settings-voice",
                   "settings-model-menus", "settings-options-unavailable", "settings-other-sheet",
                   "agents-local-agent-menu-fallback"] {
            #expect(ids.contains(id), "missing \(id)")
        }
    }
}

/// The server key's choices, refusals said by title, quitting, and pop-up menus.
@MainActor @Suite struct VoiceFixRoundTests {
    @Test func theServerKeyIsTypedClearedOrKept() {
        #expect(VoiceWording.serverKey(typed: "vk", clearing: false) == .typed("vk"))
        #expect(VoiceWording.serverKey(typed: "vk", clearing: true) == .typed("vk"), "a typed key wins over removal")
        #expect(VoiceWording.serverKey(typed: "  ", clearing: false) == .stored)
        #expect(VoiceWording.serverKey(typed: nil, clearing: true) == .clear)
        #expect(VoiceWording.serverKey(typed: nil, clearing: false) == .stored)
        #expect(VoiceWording.serverKeyState(typed: false, clearing: false, stored: true) == "Uses the stored key")
        #expect(VoiceWording.serverKeyState(typed: false, clearing: false, stored: false) == "Not set")
        #expect(VoiceWording.serverKeyState(typed: false, clearing: true, stored: true) == "Removed on Apply")
        #expect(VoiceWording.serverKeyState(typed: true, clearing: false, stored: true) == "Sent on Apply")
    }

    @Test func aRefusalNamesSettingsByTheirTitles() {
        let refusal = KeryxError.failed(command: "keryx voice use", exitCode: 2, message: "VOICE_BASE_URL must start with http")
        #expect(VoiceWording.errorText(refusal, operation: "The voice server wasn't checked.",
                                       titles: Wording.titles(PreviewData.config))
            == StreamFailure("The voice server wasn't checked.", detail: "“Voice server URL” must start with http"))
        #expect(VoiceWording.errorText(.timedOut(command: "keryx voice use"), operation: "x", titles: [:]).message
            == KeryxError.timedOut(command: "keryx voice use").message)
    }

    @Test func quittingAsksAboutWhatIsStillRunning() {
        #expect(Quitting.question(downloading: false, settingUpVoice: false, assistant: "Lyra") == nil)
        #expect(Quitting.question(downloading: true, settingUpVoice: false, assistant: "Lyra")?.message
            == "A model is downloading. Quit anyway?")
        #expect(Quitting.question(downloading: false, settingUpVoice: true, assistant: "Lyra")?.message
            == "Lyra's voice is being set up. Quit anyway?")
        #expect(Quitting.question(downloading: false, settingUpVoice: true, assistant: nil)?.message
            == "The assistant's voice is being set up. Quit anyway?")
        #expect(Quitting.question(downloading: true, settingUpVoice: true, assistant: "Lyra")?.message
            == "A model is downloading and Lyra's voice is being set up. Quit anyway?")
    }

    @Test func aPopUpButtonsMenuIsNotTheMenuBarMenu() {
        _ = NSApplication.shared
        let window = NSWindow(contentRect: .init(x: 0, y: 0, width: 200, height: 100), styleMask: [],
                              backing: .buffered, defer: true)
        let holder = NSView()
        let popUp = NSPopUpButton(frame: .zero, pullsDown: false)
        popUp.addItems(withTitles: ["Heart", "Emma"])
        holder.addSubview(popUp)
        window.contentView = holder
        #expect(MenuTracking.isPopUpMenu(popUp.menu!, in: [window]))
        #expect(!MenuTracking.isPopUpMenu(NSMenu(title: "Keryx"), in: [window]))
        #expect(!MenuTracking.isPopUpMenu(popUp.menu!, in: []))
    }

    /// The wizard's Set Up Voice on This Mac always opens This Mac; Local opens the local
    /// way in use. Only the first asks the Set Up question.
    @Test func setUpOnThisMacIsThisMacAndLocalIsTheWayInUse() {
        #expect(VoiceView.picked(for: .setUpVoiceHere, inUse: .server) == .here)
        #expect(VoiceView.picked(for: .local(.voice), inUse: .server) == .server)
        #expect(VoiceView.picked(for: .local(.voice), inUse: .openai) == .here)
        #expect(VoiceView.asksSetUp(.setUpVoiceHere))
        #expect(!VoiceView.asksSetUp(.local(.voice)))
    }

    /// A setting asked for by its key opens the way it belongs to.
    @Test func aSettingOpensItsWay() {
        #expect(VoiceView.mode(focusing: "OPENAI_REALTIME_MODEL") == .openai)
        #expect(VoiceView.mode(focusing: "VOICE_SERVER_STT") == .here)
        #expect(VoiceView.mode(focusing: "VOICE_LLM_API_KEY") == .here)
        #expect(VoiceView.mode(focusing: "VOICE_BASE_URL") == .server)
        #expect(VoiceView.mode(focusing: "VAD_THRESHOLD") == nil, "Advanced is on every way")
    }

    /// Back on OpenAI, a server elsewhere keeps its address: Another Computer offers it again.
    @Test func anotherComputerOffersTheAddressKept() {
        #expect(ServerSection.initialAddress("http://gpu-box:8765/v1") == "http://gpu-box:8765/v1")
        #expect(ServerSection.initialAddress("http://127.0.0.1:8765/v1") == nil, "this Mac's own")
        #expect(ServerSection.initialAddress(nil) == nil)
    }
}
