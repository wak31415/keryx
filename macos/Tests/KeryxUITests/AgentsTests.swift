import Foundation
import Testing
@testable import KeryxKit
import KeryxPreview
@testable import KeryxUI

/// Settings › Agents: Cloud (Claude or Codex) or Local (this Mac or another computer), read
/// from the settings already there, and an editor for every key setting of the tab.
@MainActor @Suite struct AgentsTests {
    @Test func theAgentsTabShowsEveryKeySettingOfItsOwn() {
        let shown = PreviewData.config.filter { $0.tab == SettingsTab.agents.rawValue && !$0.advanced }.map(\.key)
        #expect(!shown.isEmpty)
        #expect(Set(shown).subtracting(AgentsView.keys).sorted() == [])
    }

    @Test func aLoopbackAddressIsThisMacAndAnyOtherIsAnotherComputer() {
        #expect(AgentsWording.place(baseURL: nil) == .thisMac)
        #expect(AgentsWording.place(baseURL: "http://127.0.0.1:8090/v1") == .thisMac)
        #expect(AgentsWording.place(baseURL: "http://localhost:11434/v1") == .thisMac)
        #expect(AgentsWording.place(baseURL: "http://[::1]:8090/v1") == .thisMac)
        #expect(AgentsWording.place(baseURL: "http://studio.local:8000/v1") == .anotherComputer)
    }

    @Test func eachBranchSaysWhetherItIsInUse() {
        #expect(AgentsWording.branch(local: false, backend: "codex") == "Cloud · In Use")
        #expect(AgentsWording.branch(local: true, backend: "codex") == "Local")
        #expect(AgentsWording.branch(local: true, backend: "local") == "Local · In Use")
        #expect(AgentsWording.place(.anotherComputer, backend: "local", inUse: .anotherComputer)
            == "Another Computer · In Use")
        #expect(AgentsWording.place(.thisMac, backend: "claude", inUse: .thisMac) == "This Mac")
        #expect(AgentsWording.agent("codex", backend: "codex") == "Codex · In Use")
        #expect(AgentsWording.agent("claude", backend: "codex") == "Claude")
    }

    /// Another computer's address and key are its own rows, not Advanced's as well.
    @Test func nothingInlineIsInAdvancedToo() {
        let advanced = ScreenAdvancedSection.rows(PreviewData.config, on: .agents)
            .filter { !AgentsView.inlineAdvanced.contains($0.key) }.map(\.key)
        #expect(!advanced.contains("LOCAL_AGENT_BASE_URL"))
        #expect(advanced.contains("SUBAGENT_MAX_TURNS") && advanced.contains("AGENT_SERVER_PORT"))
    }

    /// This Mac's Use needs a model on a loopback address that is actually set: a blank one
    /// is no server, and Keryx would refuse to start.
    @Test func thisMacIsReadyOnlyWithItsAddressAndAModel() {
        #expect(!AgentsWording.thisMacReady(baseURL: nil, model: "m"))
        #expect(!AgentsWording.thisMacReady(baseURL: "http://127.0.0.1:8090/v1", model: nil))
        #expect(!AgentsWording.thisMacReady(baseURL: "http://studio.local:8000/v1", model: "m"))
        #expect(AgentsWording.thisMacReady(baseURL: "http://127.0.0.1:8090/v1", model: "m"))
    }

    /// An agent that isn't installed is never given the work: Keryx would refuse to start.
    @Test func aCloudAgentNotInstalledCannotBeUsed() {
        #expect(AgentsWording.blocked(.notInstalled) == "Not installed on this Mac")
        #expect(AgentsWording.blocked(.notSignedIn) == nil)
        #expect(AgentsWording.blocked(.signedIn(nil)) == nil)
    }

    /// A setting asked for by its key opens the branch it is on.
    @Test func aSettingOpensItsBranch() {
        #expect(AgentsView.branch(focusing: "LOCAL_AGENT_BASE_URL") == .init(local: true, place: .anotherComputer))
        #expect(AgentsView.branch(focusing: "AGENT_SERVER_PORT") == nil, "Advanced is on every branch")
        #expect(AgentsView.branch(focusing: "CODEX_MODEL") == .init(local: false, cloud: "codex"))
        #expect(AgentsView.branch(focusing: "ANTHROPIC_API_KEY") == .init(local: false, cloud: "claude"))
    }
}
