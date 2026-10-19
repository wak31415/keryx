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

    /// A model whose server then fails stays chosen, and the failure says so after its cause.
    @Test func aFailedServerStartWarnsTheModelStaysChosen() {
        #expect(AgentsWording.modelKept("gpt-oss 20B", failure: "The model server didn't start.")
            == "The model server didn't start. gpt-oss 20B is still the local agent's model, so local tasks fail until its server starts.")
    }

    /// Apply Changes shows whenever a saved change waits for a restart.
    @Test func applyChangesShowsWhileARestartIsNeeded() {
        let model = AppModel.preview()
        model.configNeedsRestart = true
        #expect(ApplyChangesButton.needed(model))
    }

    @Test func aLoopbackAddressIsThisMacAndAnyOtherIsAnotherComputer() {
        #expect(AgentsWording.place(baseURL: nil) == .thisMac)
        #expect(AgentsWording.place(baseURL: "http://127.0.0.1:8090/v1") == .thisMac)
        #expect(AgentsWording.place(baseURL: "http://localhost:11434/v1") == .thisMac)
        #expect(AgentsWording.place(baseURL: "http://[::1]:8090/v1") == .thisMac)
        #expect(AgentsWording.place(baseURL: "http://studio.local:8000/v1") == .anotherComputer)
    }

    /// A choice's label is its name alone: what is picked is what is in use.
    @Test func eachBranchIsNamedWithoutItsStatus() {
        #expect(AgentsWording.branch(local: false) == "Cloud")
        #expect(AgentsWording.branch(local: true) == "Local")
        #expect(AgentsWording.place(.anotherComputer) == "Another Computer")
        #expect(AgentsWording.place(.thisMac) == "This Mac")
        #expect(AgentsWording.name("codex") == "Codex")
        #expect(AgentsWording.footer(local: false) == "Claude or Codex, on your subscription or with an API key.")
        #expect(AgentsWording.footer(local: true) == "A model you run, on this Mac or another computer.")
    }

    /// Each state of choosing and applying has its photograph.
    @Test func catalogHasEveryApplyState() {
        let ids = Set(ScreenCatalog.entries().map(\.id))
        for id in ["voice-openai", "voice-here-pending", "voice-here-applying", "voice-here-apply-failed",
                   "voice-here-change-pending", "agents-cloud", "agents-local-pending", "agents-local-applying",
                   "agents-local-model-pending"] {
            #expect(ids.contains(id), "missing \(id)")
        }
    }

    /// This Mac's Apply names the model the server loads, and whether it starts or restarts.
    @Test func thisMacsApplyNamesTheModelTheServerLoads() {
        let coder = "Qwen3-Coder 30B-A3B"
        #expect(AgentsWording.applyThisMac(model: coder, server: .serves)
            == "Gives the work to Qwen3-Coder 30B-A3B, already running on this Mac.")
        #expect(AgentsWording.applyThisMac(model: coder, server: .restarts)
            == "Restarts the language model server on this Mac with Qwen3-Coder 30B-A3B.")
        #expect(AgentsWording.applyThisMac(model: coder, server: .starts(installsLlama: false))
            == "Starts a language model server on this Mac with Qwen3-Coder 30B-A3B.")
        #expect(AgentsWording.applyThisMac(model: coder, server: .starts(installsLlama: true))
            == "Installs llama.cpp, then starts a language model server on this Mac with Qwen3-Coder 30B-A3B.")
        #expect(AgentsWording.applyThisMac(model: nil, server: .serves) == "Download a model below first.")
    }

    @Test func theModelServerIsReadAgainstTheModelPicked() {
        var report = PreviewData.models
        #expect(AgentsWording.serverStart(report, model: "qwen3-coder-30b-a3b") == .serves)
        #expect(AgentsWording.serverStart(report, model: "gpt-oss-20b") == .restarts)
        report.servers.llm.reachable = false
        #expect(AgentsWording.serverStart(report, model: "qwen3-coder-30b-a3b") == .starts(installsLlama: false))
        report.servers.llm.binary = nil
        #expect(AgentsWording.serverStart(report, model: "qwen3-coder-30b-a3b") == .starts(installsLlama: true))
        // Only what is on this Mac can be picked, the recommended first.
        #expect(AgentsWording.choices(PreviewData.models).map(\.name) == ["qwen3-coder-30b-a3b", "gpt-oss-20b"])
    }

    @Test func anotherComputerAndACloudAgentSayWhoGetsTheWork() {
        #expect(AgentsWording.applyAnotherComputer(address: nil, model: nil) == "Enter the server's address first.")
        #expect(AgentsWording.applyAnotherComputer(address: "http://127.0.0.1:8090/v1", model: "m")
            == "Enter the server's address first.", "this Mac's own address is not another computer")
        #expect(AgentsWording.applyAnotherComputer(address: "http://studio.local:8000/v1", model: "qwen3-coder")
            == "Gives the work to qwen3-coder at http://studio.local:8000/v1.")
        #expect(AgentsWording.applyCloud("codex", blocked: nil) == "Gives the work to Codex.")
        #expect(AgentsWording.applyCloud("claude", blocked: "Not installed on this Mac")
            == "Claude isn't installed on this Mac.")
    }

    /// Another computer's address and key are its own rows, not Advanced's as well.
    @Test func nothingInlineIsInAdvancedToo() {
        let advanced = ScreenAdvancedSection.rows(PreviewData.config, on: .agents)
            .filter { !AgentsView.inlineAdvanced.contains($0.key) }.map(\.key)
        #expect(!advanced.contains("LOCAL_AGENT_BASE_URL"))
        #expect(advanced.contains("SUBAGENT_MAX_TURNS") && advanced.contains("AGENT_SERVER_PORT"))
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
