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

    @Test func onlyAMenuWithNoListSaysSo() {
        #expect(OptionWording.note(Loadable(value: Self.list([]))) == nil)
        #expect(OptionWording.note(Loadable(value: Self.list([], live: false))) == nil, "a built-in list by design")
        #expect(OptionWording.note(Loadable(value: Self.list([], live: false, error: "OpenAI didn't answer")))
            == nil, "Keryx's own list needs no word")
        let failure = KeryxError.failed(command: "keryx config options", exitCode: 2, message: "No such command 'options'.")
        #expect(OptionWording.note(Loadable(error: failure)) == "Couldn't list the choices.")
        #expect(OptionWording.noteHelp(Loadable(error: failure)) == "No such command 'options'.", "why, in its tooltip")
        #expect(OptionWording.note(nil) == nil)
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
        #expect(VoiceMode.allCases.map(VoiceWording.title) == ["OpenAI", "This Mac", "Your Own Server"])
    }

    // MARK: - Apply

    /// This Mac's Apply says only what the owner waits for: what downloads, and that the voice
    /// starts.
    @Test func thisMacsApplySaysWhatDownloadsAndStarts() {
        let plan = VoiceWording.herePlan(voice: PreviewData.voice, report: PreviewData.models, llm: nil)
        #expect(plan == .init(starts: true, downloads: ["the speech models"]))
        #expect(VoiceWording.applyHere(plan) == "Downloads the speech models, then starts the voice on this Mac.")
    }

    /// A change to the voice in use restarts it; the speech models on disk download nothing.
    @Test func aChangeToTheVoiceInUseRestartsIt() {
        let plan = VoiceWording.herePlan(voice: PreviewData.voiceHere, report: PreviewData.models, llm: nil)
        #expect(VoiceWording.applyHere(plan) == "Restarts the voice.")
    }

    @Test func aModelOfItsOwnIsDownloadedAndOneElsewhereIsCheckedFirst() {
        let own = VoiceWording.herePlan(voice: PreviewData.voiceHere, report: PreviewData.models,
                                        llm: .here(model: "qwen3.5-4b"))
        #expect(VoiceWording.applyHere(own)
            == "Downloads Qwen3.5 4B (\(Formatting.gigabytes(2.7))), then restarts the voice.")
        let remote = VoiceWording.herePlan(voice: PreviewData.voiceHere, report: PreviewData.models,
                                           llm: .remote(url: "https://api.openai.com/v1", model: "gpt-5-mini", key: .stored))
        #expect(VoiceWording.applyHere(remote)
            == "Checks that https://api.openai.com/v1 answers, then restarts the voice.")
    }

    /// A first set-up the owner's rule gives a model of its own says so: it downloads too.
    @Test func aFirstSetUpNamesTheVoicesOwnModelWhenTheRuleGivesIt() {
        var report = PreviewData.models
        report.voiceLlmRecommended = "qwen3.5-4b"
        let plan = VoiceWording.herePlan(voice: PreviewData.voice, report: report, llm: nil)
        #expect(VoiceWording.applyHere(plan) == "Downloads Qwen3.5 4B (\(Formatting.gigabytes(2.7))) "
            + "and the speech models, then starts the voice on this Mac.")
    }

    @Test func aServersApplyChecksTheAddressAndOpenAINeedsAKey() {
        #expect(VoiceWording.applyServer(address: "http://studio.local:8000/v1")
            == "Checks that http://studio.local:8000/v1 answers, then uses it.")
        #expect(VoiceWording.applyOpenAI(keySet: true) == "Uses OpenAI for calls.")
        #expect(VoiceWording.applyOpenAI(keySet: false) == "Add an OpenAI API key first.")
    }

    /// Every key setting of the Voice tab has its editor on this view.
    @Test func theVoiceTabShowsEveryKeySettingOfItsOwn() {
        let shown = PreviewData.config.filter { $0.tab == SettingsTab.voice.rawValue && !$0.advanced }.map(\.key)
        #expect(!shown.isEmpty)
        #expect(Set(shown).subtracting(VoiceView.keys).sorted() == [])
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
                   "settings-model-menus", "settings-options-unavailable", "settings-other-sheet"] {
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

    /// The wizard's Set Up Voice on This Mac always opens This Mac; a voice of the owner's own
    /// opens the one in use.
    @Test func setUpOnThisMacIsThisMacAndAnyOtherIsTheWayInUse() {
        #expect(VoiceView.picked(for: .setUpVoiceHere, inUse: .server) == .here)
        #expect(VoiceView.picked(for: .local(.voice), inUse: .server) == .server)
        #expect(VoiceView.picked(for: .local(.voice), inUse: .openai) == .here)
    }

    /// A setting asked for by its key opens the way it belongs to.
    @Test func aSettingOpensItsWay() {
        #expect(VoiceView.mode(focusing: "OPENAI_REALTIME_MODEL") == .openai)
        #expect(VoiceView.mode(focusing: "VOICE_SERVER_STT") == .here)
        #expect(VoiceView.mode(focusing: "VOICE_LLM_API_KEY") == .here)
        #expect(VoiceView.mode(focusing: "VOICE_BASE_URL") == .server)
        #expect(VoiceView.mode(focusing: "VAD_THRESHOLD") == nil, "every way has it")
    }

    /// Advanced shows a way's own settings only while it is the way shown.
    @Test func advancedLeavesOutWhatTheWayDoesNotUse() {
        func shown(_ mode: VoiceMode) -> [String] {
            let others = VoiceView.others(PreviewData.config, than: mode)
            return ConfigWording.advancedRows(PreviewData.config, on: .voice).map(\.key).filter { !others.contains($0) }
        }
        #expect(shown(.openai).contains("OPENAI_TRANSCRIPTION_MODEL") && !shown(.openai).contains("VOICE_SERVER_PORT"))
        #expect(shown(.here).contains("VOICE_SERVER_PORT") && !shown(.here).contains("OPENAI_TRANSCRIPTION_MODEL"))
        for mode in [VoiceMode.openai, .here, .server] { #expect(shown(mode).contains("VAD_THRESHOLD")) }
    }

    /// Back on OpenAI, a server elsewhere keeps its address: Your Own Server offers it again.
    @Test func yourOwnServerOffersTheAddressKept() {
        #expect(ServerRows.initialAddress("http://gpu-box:8765/v1") == "http://gpu-box:8765/v1")
        #expect(ServerRows.initialAddress("http://127.0.0.1:8765/v1") == nil, "this Mac's own")
        #expect(ServerRows.initialAddress(nil) == nil)
    }
}
