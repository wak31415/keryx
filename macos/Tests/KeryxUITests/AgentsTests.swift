import Foundation
import Testing
@testable import KeryxKit
import KeryxPreview
@testable import KeryxUI

/// Settings › Agents: Claude, Codex, a model on this Mac or one on a server of the owner's,
/// read from the settings already there, and an editor for every key setting of the tab.
@MainActor @Suite struct AgentsTests {
    @Test func theAgentsTabShowsEveryKeySettingOfItsOwn() {
        let shown = PreviewData.config.filter { $0.tab == SettingsTab.agents.rawValue && !ConfigWording.isAdvanced($0) }
            .map(\.key)
        #expect(!shown.isEmpty)
        #expect(Set(shown).subtracting(AgentsView.keys).sorted() == [])
    }

    /// A model whose server then fails stays chosen, and the failure says so after its cause.
    @Test func aFailedServerStartWarnsTheModelStaysChosen() {
        #expect(AgentsWording.modelKept("gpt-oss 20B", failure: "The model server didn't start.")
            == "The model server didn't start. gpt-oss 20B stays chosen, so sessions on it fail until it starts.")
    }

    /// Apply Changes shows whenever a saved change waits for a restart.
    @Test func applyChangesShowsWhileARestartIsNeeded() {
        let model = AppModel.preview()
        model.configNeedsRestart = true
        #expect(ApplyChangesButton.needed(model))
    }

    @Test func aLoopbackAddressIsThisMacAndAnyOtherIsAServer() {
        #expect(!AgentsWording.isElsewhere(nil))
        #expect(!AgentsWording.isElsewhere("http://127.0.0.1:8090/v1"))
        #expect(!AgentsWording.isElsewhere("http://localhost:11434/v1"))
        #expect(!AgentsWording.isElsewhere("http://[::1]:8090/v1"))
        #expect(AgentsWording.isElsewhere("http://studio.local:8000/v1"))
    }

    /// The pop-up shows the agent the settings say is in use.
    @Test func theAgentInUseIsReadFromTheSettings() throws {
        func inUse(_ agent: String, _ address: String? = nil) -> WorkPlace {
            var rows = PreviewData.config
            for index in rows.indices {
                if rows[index].key == "AGENT_BACKEND" { rows[index].value = .string(agent) }
                if rows[index].key == "LOCAL_AGENT_BASE_URL" { rows[index].value = address.map(JSONValue.string) ?? .null }
            }
            return AgentsView.inUse(rows)
        }
        #expect(inUse("claude") == .claude)
        #expect(inUse("codex") == .codex)
        #expect(inUse("local") == .thisMac)
        #expect(inUse("local", "http://127.0.0.1:8090/v1") == .thisMac)
        #expect(inUse("local", "http://studio.local:8000/v1") == .elsewhere)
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
            == "Uses Qwen3-Coder 30B-A3B.")
        #expect(AgentsWording.applyThisMac(model: coder, server: .restarts)
            == "Restarts the model server with Qwen3-Coder 30B-A3B.")
        #expect(AgentsWording.applyThisMac(model: coder, server: .starts(installsLlama: false))
            == "Starts Qwen3-Coder 30B-A3B on this Mac.")
        #expect(AgentsWording.applyThisMac(model: coder, server: .starts(installsLlama: true))
            == "Installs llama.cpp, then starts Qwen3-Coder 30B-A3B on this Mac.")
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

    @Test func applyOnAServerOrACloudAgentSaysWhatItUses() {
        #expect(AgentsWording.applyElsewhere(address: nil, model: nil) == "Enter the server's address first.")
        #expect(AgentsWording.applyElsewhere(address: "http://127.0.0.1:8090/v1", model: "m")
            == "Enter the server's address first.", "this Mac's own address is not a server elsewhere")
        #expect(AgentsWording.applyElsewhere(address: "http://studio.local:8000/v1", model: "qwen3-coder")
            == "Uses qwen3-coder at http://studio.local:8000/v1.")
        #expect(AgentsWording.applyCloud(.codex, installed: true) == "Uses Codex.")
        #expect(AgentsWording.applyCloud(.claude, installed: false) == "Claude isn't installed on this Mac.",
                "an agent that isn't installed would stop Keryx starting")
    }

    /// A server's address and key are its own rows, not Advanced's as well.
    @Test func nothingInlineIsInAdvancedToo() {
        let advanced = ConfigWording.advancedRows(PreviewData.config, on: .agents)
            .filter { !AgentsView.inlineAdvanced.contains($0.key) }.map(\.key)
        #expect(!advanced.contains("LOCAL_AGENT_BASE_URL"))
        #expect(advanced.contains("SUBAGENT_MAX_TURNS") && advanced.contains("AGENT_SERVER_PORT"))
    }

    /// A setting asked for by its key shows the agent it is under.
    @Test func aSettingShowsItsAgent() {
        #expect(AgentsView.place(focusing: "LOCAL_AGENT_BASE_URL") == .elsewhere)
        #expect(AgentsView.place(focusing: "AGENT_SERVER_MODEL") == .thisMac)
        #expect(AgentsView.place(focusing: "AGENT_SERVER_PORT") == nil, "Advanced is there for every agent")
        #expect(AgentsView.place(focusing: "CODEX_MODEL") == .codex)
        #expect(AgentsView.place(focusing: "ANTHROPIC_API_KEY") == .claude)
    }
}
