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
        let rows = [row("LIMIT", group: "limits", tab: "advanced", order: 5, advanced: true),
                    row("CAP", group: "limits", tab: "advanced", order: 5),
                    row("DATA", group: "service", tab: "advanced", order: 5, advanced: true),
                    row("DEMO", group: "debug", tab: "advanced", order: 5, advanced: true)]
        let tab = ConfigWording.tabs(rows)[0]
        #expect(tab.keyRows.map(\.key) == ["CAP"])
        #expect(tab.groups.map(\.group) == ["limits"])
        #expect(tab.advanced.map(\.group) == ["limits", "service", "debug"])
        #expect(tab.advancedRows.map(\.key) == ["LIMIT", "DATA", "DEMO"])
        #expect(ConfigWording.advancedCount(tab) == "3 settings")
        #expect(ConfigWording.advancedSectionTitle(tab.advanced[1], on: tab) == "Background Process, Storage and Logging",
                "several groups on the tab: each advanced one is named")
    }

    @Test func aTabOfOneGroupDoesNotRepeatItsName() {
        let rows = [row("A", tab: "voice", title: "Voice", order: 1, groupTitle: "Voice"),
                    row("B", tab: "voice", title: "Voice", order: 1, advanced: true, groupTitle: "Voice")]
        let tab = ConfigWording.tabs(rows)[0]
        #expect(ConfigWording.sectionTitle(tab.groups[0], on: tab) == nil)
        #expect(ConfigWording.advancedSectionTitle(tab.advanced[0], on: tab) == nil)
        #expect(ConfigWording.advancedCount(tab) == "1 setting")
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

    @Test func aSearchLooksThroughEveryTabAdvancedSettingsIncluded() {
        let found = ConfigWording.results(PreviewData.config, for: "api key")
        #expect(found.map(\.id) == ["voice", "agents"])
        let agents = found.first { $0.id == "agents" }
        #expect(agents?.advancedRows.map(\.key) == ["LOCAL_AGENT_API_KEY"])
        #expect(ConfigWording.resultTitle(found[0], advanced: false) == "Voice")
        #expect(ConfigWording.resultTitle(agents!, advanced: true) == "Agents › Advanced")
        #expect(ConfigWording.results(PreviewData.config, for: "nothing like it").isEmpty)
        #expect(ConfigWording.results(PreviewData.config, for: " ").count == 6, "a blank search is every tab")
    }

    @Test func aSearchFindsARowAScreenOwnsAsTheWayThere() {
        let found = ConfigWording.screenResults(PreviewData.config, for: "admin key")
        #expect(found.map(\.screen) == [.integrations])
        #expect(found[0].rows.map(\.key) == ["OPENAI_ADMIN_KEY", "ANTHROPIC_ADMIN_KEY"])
        #expect(found[0].title == "Integrations")
        #expect(found[0].link == "Change in Integrations ›")
        let search = ConfigWording.screenResults(PreviewData.config, for: "web search")
        #expect(search.map(\.screen) == [.tools])
        #expect(search[0].link == "Change in Tools ›")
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
        #expect(ScreenAdvancedSection.rows(rows, on: .voice).map(\.key).contains("VOICE_SERVER_ARGS"))
        #expect(ScreenAdvancedSection.rows(rows, on: .voice).map(\.key).contains("VAD_THRESHOLD"))
        #expect(ScreenAdvancedSection.rows(rows, on: .agents).map(\.key).contains("AGENT_SERVER_PORT"))
        #expect(ScreenAdvancedSection.rows(rows, on: .phone).map(\.key).contains("PORT"))
        #expect(ScreenAdvancedSection.rows(rows, on: .phone).allSatisfy { $0.advanced })
    }

    @Test func thePINIsAKeySettingOnPhone() {
        let phone = ConfigWording.tabs(PreviewData.config).first { $0.id == "phone" }
        #expect(phone?.keyRows.contains { ConfigWording.isPIN($0) } == true)
    }

    /// A search only finds: every result is the way to its one editor, never a second one.
    @Test func aSearchResultOpensItsTabOrScreen() throws {
        let rows = PreviewData.config
        let backend = try #require(rows.first { $0.key == "AGENT_BACKEND" })
        #expect(SettingsView.request(for: backend) == .setting(key: "AGENT_BACKEND"))
        let slack = try #require(rows.first { $0.key == "SLACK_BOT_TOKEN" })
        #expect(SettingsView.request(for: slack) == .show(.integrations))
    }
}
