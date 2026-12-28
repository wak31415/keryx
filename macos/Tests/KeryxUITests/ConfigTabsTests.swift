import Foundation
import Testing
@testable import KeryxKit
import KeryxPreview
@testable import KeryxUI

/// Settings' tabs: in `tab_order`, each split into its key settings by group and its
/// advanced ones, and a search across all of them grouped by tab.
@MainActor @Suite struct ConfigTabsTests {
    func row(_ key: String, group: String = "voice", tab: String? = nil, title: String? = nil, order: Int? = nil,
             advanced: Bool = false, groupTitle: String? = nil, description: String = "") -> ConfigRow {
        ConfigRow(key: key, group: group, title: nil, groupTitle: groupTitle, tab: tab, tabTitle: title, tabOrder: order,
                  advanced: advanced, description: description, source: "default", type: "string",
                  required: false, set: false, secret: false, serviceWritable: true, protected: false,
                  value: nil, choices: nil)
    }

    @Test func tabsComeInTabOrderNotTheOrderTheRowsDo() {
        let rows = [row("A", tab: "voice", title: "Voice", order: 1),
                    row("B", group: "profile", tab: "general", title: "General", order: 0),
                    row("C", tab: "voice", title: "Voice", order: 1)]
        let tabs = ConfigWording.tabs(rows)
        #expect(tabs.map(\.id) == ["general", "voice"])
        #expect(tabs[1].rows.map(\.key) == ["A", "C"])
    }

    @Test func tabsWithTheSameOrderKeepTheOrderConfigListNamesThem() {
        let rows = [row("A", tab: "b", title: "B", order: 5), row("B", tab: "a", title: "A", order: 5)]
        #expect(ConfigWording.tabs(rows).map(\.id) == ["b", "a"])
    }

    @Test func theFixtureMakesTheSixTabsInOrder() {
        let tabs = ConfigWording.tabs(PreviewData.config)
        #expect(tabs.map(\.id) == SettingsTab.allCases.map(\.rawValue))
        #expect(tabs.map(\.title) == SettingsTab.allCases.map(\.title))
        #expect(tabs.allSatisfy { !$0.keyRows.isEmpty })
        let onScreens = PreviewData.config.filter { $0.screen != nil }
        #expect(tabs.reduce(0) { $0 + $1.rows.count } + onScreens.count == PreviewData.config.count,
                "every row on one tab, or on a screen")
    }

    @Test func aRowAScreenOwnsIsOnNoTab() {
        let tabs = ConfigWording.tabs(PreviewData.config)
        let keys = Set(tabs.flatMap(\.rows).map(\.key))
        for key in ["OPENAI_WEB_SEARCH_MODEL", "SLACK_BOT_TOKEN", "OPENAI_ADMIN_KEY", "GOOGLE_OAUTH_CLIENT_ID",
                    "ISSUE_REPORTING"] {
            #expect(!keys.contains(key), "\(key) has its editor on a screen")
        }
        // The voice's models are the Voice tab's now, and the agent's server the Agents tab's.
        let voice = tabs.first { $0.id == "voice" }
        #expect(voice?.advanced.map(\.group).contains("realtime") == true)
        #expect(voice?.rows.contains { $0.key == "VOICE_SERVER_STT" } == true)
        #expect(tabs.first { $0.id == "agents" }?.rows.contains { $0.key == "AGENT_SERVER_MODEL" } == true)
    }

    @Test func aTabSplitsItsKeySettingsFromItsAdvancedOnesByGroup() {
        func rows(on tab: String) -> [ConfigRow] {
            [row("LIMIT", group: "limits", tab: tab, order: 5, advanced: true),
             row("CAP", group: "limits", tab: tab, order: 5),
             row("DATA", group: "service", tab: tab, order: 5, advanced: true),
             row("DEMO", group: "debug", tab: tab, order: 5, advanced: true)]
        }
        let tab = ConfigWording.tabs(rows(on: "phone"))[0]
        #expect(tab.keyRows.map(\.key) == ["CAP"])
        #expect(tab.groups.map(\.group) == ["limits"])
        #expect(tab.advanced.map(\.group) == ["limits", "service", "debug"])
        #expect(tab.advancedRows.map(\.key) == ["LIMIT", "DATA", "DEMO"])
        #expect(ConfigWording.advancedSectionTitle(tab.advanced[1], on: tab) == "Background Process, Storage and Logging",
                "several groups on the tab: each advanced one is named")
        let advanced = ConfigWording.tabs(rows(on: "advanced"))[0]
        #expect(advanced.keyRows.map(\.key) == ["LIMIT", "CAP", "DATA", "DEMO"] && advanced.advanced.isEmpty,
                "the Advanced tab hides nothing behind a second Advanced")
    }

    @Test func aTabOfOneGroupDoesNotRepeatItsName() {
        let rows = [row("A", tab: "voice", title: "Voice", order: 1, groupTitle: "Voice"),
                    row("B", tab: "voice", title: "Voice", order: 1, advanced: true, groupTitle: "Voice")]
        let tab = ConfigWording.tabs(rows)[0]
        #expect(ConfigWording.sectionTitle(tab.groups[0], on: tab) == nil)
        #expect(ConfigWording.advancedSectionTitle(tab.advanced[0], on: tab) == nil)
        let agents = ConfigWording.tabs([row("C", group: "agents", tab: "agents", title: "Agents", order: 2,
                                             groupTitle: "Coding agents")])[0]
        #expect(ConfigWording.sectionTitle(agents.groups[0], on: agents) == "Coding Agents")
    }

    @Test func anOlderCLIsRowsFallIntoTheTabsByGroupAsKeySettings() {
        let rows = [row("OWNER_NAME", group: "profile"), row("DEMO_MODE", group: "debug"),
                    row("SLACK_BOT_TOKEN", group: "accounts"), row("VAD_MODE", group: "voice")]
        let tabs = ConfigWording.tabs(rows)
        #expect(tabs.map(\.id) == ["general", "voice", "advanced"], "Slack's token is Integrations'")
        #expect(tabs.allSatisfy { $0.advanced.isEmpty })
    }

    @Test func aSearchShowsEachTabsMatchesByGroupInTabOrderAdvancedOnesIncluded() {
        let rows = [row("PORT", group: "phone", tab: "phone", title: "Phone", order: 3, advanced: true,
                        groupTitle: "Phone", description: "The port."),
                    row("VAD_MODE", group: "realtime", tab: "voice", title: "Voice", order: 1, advanced: true,
                        groupTitle: "OpenAI Realtime tuning", description: "The port a turn uses."),
                    row("LANGUAGE", group: "voice", tab: "voice", title: "Voice", order: 1,
                        groupTitle: "Voice", description: "Which port."),
                    row("PIPELINE", group: "voice", tab: "voice", title: "Voice", order: 1, advanced: true,
                        groupTitle: "Voice", description: "A port."),
                    row("OTHER", group: "voice", tab: "voice", title: "Voice", order: 1, groupTitle: "Voice")]
        let found = ConfigWording.searchSections(rows, for: "port")
        #expect(found.map(\.title) == ["Voice", "Voice › OpenAI Realtime Tuning", "Phone"],
                "a tab's key groups, then its advanced ones; a group named as its tab is says only the tab")
        #expect(found[0].rows.map(\.key) == ["LANGUAGE", "PIPELINE"], "a group's key and advanced settings together")
        #expect(found[1].rows.map(\.key) == ["VAD_MODE"])
        #expect(Set(found.map(\.id)).count == found.count)
        #expect(ConfigWording.searchSections(rows, for: "nothing like it").isEmpty)
    }

    @Test func aSearchOfTheFixtureFindsTabsThenScreens() {
        let found = ConfigWording.searchSections(PreviewData.config, for: "api key")
        #expect(found.map(\.title) == ["Voice", "Voice › Voice Models", "Agents › Coding Agents",
                                       "Agents › Local Agent"])
        #expect(found.last?.rows.map(\.key) == ["LOCAL_AGENT_API_KEY"], "an advanced setting is found too")
        let admin = ConfigWording.searchSections(PreviewData.config, for: "admin key")
        #expect(admin.map(\.title) == ["Integrations"])
        #expect(admin.first?.rows.map(\.key) == ["OPENAI_ADMIN_KEY", "ANTHROPIC_ADMIN_KEY"])
    }

    /// A search shows a setting as the row its tab has, to change in place, unless the tab's
    /// own view changes it with a control of its own, or a screen owns it: then it is the
    /// way there.
    @Test func aSearchChangesInPlaceWhatItsTabShowsAsASettingRow() throws {
        let rows = PreviewData.config
        func inPlace(_ key: String) throws -> Bool {
            try ConfigWording.editsInPlace(#require(rows.first { $0.key == key }))
        }
        for key in ["TRANSCRIPTION_LANGUAGE", "OPENAI_API_KEY", "VAD_SILENCE_MS", "VOICE_SERVER_PORT",
                    "AGENTS_ENABLED", "CLAUDE_MODEL", "ANTHROPIC_API_KEY", "LOCAL_AGENT_BASE_URL", "PROJECTS",
                    "ALLOWED_CALLERS", "KERYX_PIN", "SMS_ENABLED", "PUBLIC_HOST", "PORT",
                    "OWNER_NAME", "DATA_DIR"] {
            #expect(try inPlace(key), "\(key) is a setting row on its tab")
        }
        for key in ["VOICE_MODE", "OPENAI_REALTIME_MODEL", "OPENAI_VOICE", "VOICE_BASE_URL", "VOICE_LLM",
                    "VOICE_SERVER_STT", "AGENT_BACKEND", "AGENT_SERVER_MODEL", "TWILIO_ACCOUNT_SID",
                    "TWILIO_AUTH_TOKEN", "TWILIO_NUMBER", "APPROVALS_ENABLED", "SLACK_BOT_TOKEN", "OPENAI_WEB_SEARCH_MODEL"] {
            #expect(try !inPlace(key), "\(key) is changed where it is")
        }
    }

    @Test func whatIsChangedInContextIsOnTheTabsOwnViews() {
        #expect(ConfigWording.inContext.isSubset(of: VoiceView.keys.union(AgentsView.keys).union(PhoneView.keys)
            .union(["APPROVALS_ENABLED"])), "the last is the Approvals tab's switch")
    }

    @Test func aSearchFindsARowAScreenOwnsAsTheWayThere() {
        let found = ConfigWording.screenResults(PreviewData.config, for: "admin key")
        #expect(found.map(\.screen) == [.integrations])
        #expect(found[0].rows.map(\.key) == ["OPENAI_ADMIN_KEY", "ANTHROPIC_ADMIN_KEY"])
        #expect(found[0].title == "Integrations")
        let search = ConfigWording.screenResults(PreviewData.config, for: "web search")
        #expect(search.map(\.screen) == [.tools])
        #expect(search[0].rows.map(\.key) == ["OPENAI_WEB_SEARCH_MODEL"])
        #expect(ConfigWording.screenResults(PreviewData.config, for: "nothing like it").isEmpty)
        // A screen this build has no section for has nowhere to send its rows.
        let unknown = ConfigRow(key: "X_PORT", group: "x", screen: "elsewhere", description: "", source: "default",
                                type: "int", required: false, set: false, secret: false, serviceWritable: false,
                                protected: false, value: nil, choices: nil)
        #expect(ConfigWording.screenResults([unknown], for: "port").isEmpty)
    }

    @Test func aSettingAScreenOwnsIsAskedForOnThatScreen() throws {
        let rows = PreviewData.config
        #expect(ConfigWording.screen(of: "SLACK_BOT_TOKEN", in: rows) == .integrations)
        #expect(ConfigWording.screen(of: "OPENAI_WEB_SEARCH_MODEL", in: rows) == .tools)
        #expect(ConfigWording.screen(of: "ALLOWED_CALLERS", in: rows) == nil)
        #expect(ConfigWording.screen(of: "SLACK_BOT_TOKEN", in: nil) == nil, "before the settings are read")
        // Asked of Settings anyway, it focuses nothing.
        let answer = try #require(ConfigWording.answer(.setting(key: "SLACK_BOT_TOKEN"), config: rows))
        #expect(answer == (nil, nil))
    }

    @Test func aDrawnTabShowsItsOwnAdvancedSettings() {
        let rows = PreviewData.config
        #expect(ConfigWording.advancedRows(rows, on: .voice).map(\.key).contains("VOICE_SERVER_ARGS"))
        #expect(ConfigWording.advancedRows(rows, on: .voice).map(\.key).contains("VAD_THRESHOLD"))
        #expect(ConfigWording.advancedRows(rows, on: .agents).map(\.key).contains("AGENT_SERVER_PORT"))
        #expect(ConfigWording.advancedRows(rows, on: .phone).map(\.key).contains("PORT"))
        #expect(ConfigWording.advancedRows(rows, on: .phone).allSatisfy { $0.advanced })
    }

    @Test func thePINIsAKeySettingOnPhone() {
        let phone = ConfigWording.tabs(PreviewData.config).first { $0.id == "phone" }
        #expect(phone?.keyRows.contains { ConfigWording.isPIN($0) } == true)
    }

    /// A result changed where it is opens its tab, at it, or the screen that owns it.
    @Test func aSearchResultOpensItsTabOrScreen() throws {
        let rows = PreviewData.config
        let backend = try #require(rows.first { $0.key == "AGENT_BACKEND" })
        #expect(SettingsView.request(for: backend) == .setting(key: "AGENT_BACKEND"))
        let slack = try #require(rows.first { $0.key == "SLACK_BOT_TOKEN" })
        #expect(SettingsView.request(for: slack) == .show(.integrations))
    }
}
