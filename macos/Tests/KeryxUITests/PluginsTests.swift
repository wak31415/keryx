import Foundation
import Testing
@testable import KeryxKit
import KeryxPreview
@testable import KeryxUI

/// The Tools screen: what is wrong with a plugin, what it needs first, its fields as typed,
/// and the owner's own tools apart from the plugins'.
@MainActor @Suite struct PluginsTests {
    func plugin(_ name: String) -> Plugin { PreviewData.plugins.plugin(name)! }

    @Test func catalogHasEveryState() {
        let ids = Set(ScreenCatalog.entries().map(\.id))
        for id in ["tools-populated", "tools-all-on", "tools-failure", "tools-own-tools",
                   "tools-no-own-tools", "tools-error", "window-tools"] {
            #expect(ids.contains(id), "missing \(id)")
        }
    }

    /// Minor 4: a plugin field hands on what was typed once — Return, then the blur and the
    /// section switch after it, send nothing more — and a refused value is not sent again on
    /// every blur until it is edited, as a Configuration row's `shouldCommit` holds it.
    @Test func aPluginFieldSendsWhatWasTypedOnce() {
        #expect(PluginsWording.shouldCommit("40", stored: "30", sent: nil))
        #expect(!PluginsWording.shouldCommit("40", stored: "30", sent: "40"), "in flight, or refused")
        #expect(PluginsWording.shouldCommit("45", stored: "30", sent: "40"), "edited since")
        #expect(!PluginsWording.shouldCommit("30", stored: "30", sent: nil), "unchanged")
    }

    /// A row says something only when something is wrong.
    @Test func onlyAProblemIsSaid() {
        #expect(PluginsWording.problem(plugin("slack_report")) == nil)
        #expect(PluginsWording.problem(plugin("check_email")) == "Connect Google in Integrations first.")
        #expect(PluginsWording.problem(plugin("cluster_stats")) == "Needs a cluster host.")
    }

    @Test func whatAPluginNeedsIsOfferedInPlaceOfItsSwitch() {
        let integrations = PreviewData.integrations
        func first(_ name: String, _ report: IntegrationsReport?) -> (title: String, request: AppRequest)? {
            PluginsWording.first(plugin(name), integrations: report)
        }
        let email = first("check_email", integrations)
        #expect(email?.title == "Connect Google…" && email?.request == .connect(integration: "google"))
        // Either admin key will do, so the owner chooses.
        let billing = first("check_billing", integrations)
        #expect(billing?.title == "Connect…" && billing?.request == .show(.integrations))
        var one = integrations
        one.integrations[one.integrations.firstIndex { $0.id == "anthropic-admin" }!].connected = true
        #expect(first("check_billing", one) == nil)
        #expect(first("slack_report", integrations) == nil, "Slack is connected")
        #expect(first("cluster_stats", integrations) == nil)
        #expect(first("check_email", nil) == nil, "not before the accounts are read")
        // Reading Slack as the owner is a box in Slack's own sign-in.
        let read = first("slack_read", integrations)
        #expect(read?.title == "Allow…" && read?.request == .signIn(.slack))
    }

    /// An account four tools read is offered once, over them.
    @Test func toolsThatReadOneAccountAreOneSection() {
        let groups = PluginsWording.groups(PreviewData.plugins, integrations: PreviewData.integrations)
        #expect(groups.map(\.title) == ["Slack", "Google", nil, nil])
        #expect(groups.map(\.connect) == [nil, .connect(integration: "google"), nil, nil])
        #expect(groups.flatMap(\.plugins).map(\.name) == PreviewData.plugins.plugins.map(\.name))
        // Alone, its own row offers the account.
        var without = PreviewData.integrations
        without.integrations[without.integrations.firstIndex { $0.id == "slack" }!].connected = false
        let first = PluginsWording.groups(PreviewData.plugins, integrations: without)[0]
        #expect(first.plugins.map(\.name) == ["slack_report"] && first.title == nil && first.connect == nil)
    }

    /// Without Slack there is one row that offers it, not three.
    @Test func slacksOwnTwoAreListedOnceSlackIsConnected() {
        var without = PreviewData.integrations
        without.integrations[without.integrations.firstIndex { $0.id == "slack" }!].connected = false
        func listed(_ report: IntegrationsReport) -> [String] {
            PreviewData.plugins.plugins.filter { PluginsWording.isListed($0, integrations: report) }.map(\.name)
        }
        #expect(listed(PreviewData.integrations).contains("slack_read"))
        #expect(!listed(without).contains("slack_read") && !listed(without).contains("slack_message"))
        #expect(listed(without).contains("slack_report"))
    }

    /// The built-in web search's model is edited on Tools, its one home.
    @Test func toolsShowsEverySettingOfItsOwn() {
        let owned = PreviewData.config.filter { $0.screen == SidebarItem.tools.rawValue }.map(\.key)
        #expect(owned == ["OPENAI_WEB_SEARCH_MODEL"])
        #expect(Set(owned).subtracting(ToolsView.keys).sorted() == [])
    }

    @Test func fieldsAreParsedAsTheirTypes() {
        #expect(PluginsWording.parse(" 60 ", as: .float) == .success("60"))
        #expect(PluginsWording.parse("12.5", as: .float) == .success("12.5"))
        #expect(PluginsWording.parse("60.0", as: .float) == .success("60"))
        #expect((try? PluginsWording.parse("sixty", as: .float).get()) == nil)
        #expect((try? PluginsWording.parse("-1", as: .float).get()) == nil)
        #expect((try? PluginsWording.parse("inf", as: .float).get()) == nil)
        #expect(PluginsWording.parse("3", as: .int) == .success("3"))
        #expect((try? PluginsWording.parse("3.5", as: .int).get()) == nil)
        #expect(PluginsWording.parse("true", as: .bool) == .success("true"))
        #expect(PluginsWording.parse("off", as: .bool) == .success("false"))
        #expect(PluginsWording.parse("  D0ABC ", as: .string) == .success("D0ABC"))
        #expect(PluginsWording.parse("", as: .string) == .success(""), "a word may be cleared")
        #expect((try? PluginsWording.parse("a\nb", as: .string).get()) == nil)
    }

    @Test func valuesReadAsTheEditorHoldsThem() {
        // Numbers decode as Double; a whole one reads without ".0".
        let budget = plugin("check_billing").fields.first { $0.key == "monthly_budget" }!
        #expect(budget.value == .number(60))
        #expect(PluginsWording.text(budget.value) == "60")
        #expect(PluginsWording.text(.number(20.0)) == "20")
        #expect(PluginsWording.text(.number(12.5)) == "12.5")
        #expect(PluginsWording.text(.bool(true)) == "true")
        #expect(PluginsWording.table(.object(["cluster": .string("gpu")])) == ["cluster": "gpu"])
        #expect(PluginsWording.table(.object([:])).isEmpty)
        #expect(PluginsWording.choiceTitle("openai") == "OpenAI")
        #expect(PluginsWording.choiceTitle("low") == "Low")
    }

    @Test func anOffPluginShowsOnlyWhatTurningItOnNeeds() {
        let billing = PluginsWording.shown(plugin("check_billing"), first: nil)
        #expect(billing.important.map(\.key) == ["provider", "monthly_budget"])
        #expect(billing.more.map(\.key) == ["openai_project_id", "openai_api_key_id", "anthropic_workspace_id"])
        let cluster = PluginsWording.shown(plugin("cluster_stats"), first: nil)
        #expect(cluster.important.map(\.key) == ["clusters"] && cluster.more.isEmpty)
        let calendar = PluginsWording.shown(plugin("check_calendar"), first: ("Connect Google…", .show(.integrations)))
        #expect(calendar.important.isEmpty && calendar.more.isEmpty)
    }

    @Test func aDraftGoesWithTheInstall() {
        var draft = PluginDraft()
        #expect(draft.isEmpty)
        #expect(draft.values.isEmpty)
        draft.settings["channel_id"] = "D0ABC"
        draft.clusters = ["cluster": "gpu"]
        #expect(draft.values == PluginValues(settings: ["channel_id": "D0ABC"], clusters: ["cluster": "gpu"]))
    }

    @Test func onlyHostsWithAControlMasterAreOffered() {
        let hosts = PreviewData.sshHosts
        #expect(PluginsWording.clusterHosts(hosts, taken: []).map(\.alias) == ["cluster"])
        #expect(PluginsWording.clusterHosts(hosts, taken: ["cluster"]).isEmpty)
        #expect(PluginsWording.clusterHosts(nil, taken: []).isEmpty)
        #expect(PluginsWording.isBareWord("gpu-a100"))
        #expect(!PluginsWording.isBareWord("gpu a100"))
        #expect(!PluginsWording.isBareWord(""))
        #expect(!PluginsWording.isBareWord("gpu;rm"))
    }

    @Test func theOwnersToolsLeaveThePluginsOut() {
        let own = PluginsWording.ownTools(PreviewData.tools, plugins: PreviewData.plugins)
        #expect(own.tools.map(\.name) == ["open_garage", "tides"])
        #expect(own.refused.map(\.file) == ["broken.py"])
        // Without the plugins read, nothing is left out.
        #expect(PluginsWording.ownTools(PreviewData.tools, plugins: nil).tools.count == 4)
    }

    @Test func aRefusalSaysWhatStopsItWithoutACommand() {
        #expect(PluginsWording.refusal("not signed in to Google: `keryx auth login google`") == "Not signed in to Google.")
        #expect(PluginsWording.refusal("ModuleNotFoundError: No module named 'x'") == "Couldn't load.")
    }

    @Test func aFailureIsTheAppsSentenceAndKeryxsWordsAreDetails() throws {
        let slack = try #require(PreviewData.plugins.plugin("slack_report"))
        let refusal = KeryxError.failed(command: "keryx plugins install", exitCode: 1,
                                        message: "slack_report was not turned on: channel_id is empty")
        #expect(PluginsWording.failure(refusal, .on, plugin: slack)
            == StreamFailure("Couldn't turn on Slack reports.", detail: "slack_report was not turned on: channel_id is empty"))
        #expect(PluginsWording.failure(refusal, .off, plugin: slack).message == "Couldn't turn off Slack reports.")
        #expect(PluginsWording.failure(refusal, .settings, plugin: slack).message == "Couldn't save the Slack reports settings.")
        let older = KeryxError.failed(command: "keryx plugins set", exitCode: 2, message: "No such command 'set'.")
        #expect(PluginsWording.failure(older, .settings, plugin: slack).message == KeryxError.olderKeryx)
    }
}
