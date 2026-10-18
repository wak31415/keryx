import Foundation
import Testing
@testable import KeryxKit
import KeryxPreview

/// Which agent does the work: switching it writes `AGENT_BACKEND` and, when it has to,
/// adds it to `AGENTS_ENABLED` — and nothing else, so each side's sign-ins and models
/// survive the way there and back. The cloud agent last used is remembered for Cloud.
@MainActor @Suite struct AgentChoiceTests {
    static func rows(backend: String, enabled: [String]) -> [ConfigRow] {
        PreviewData.config.map { row in
            var row = row
            if row.key == "AGENT_BACKEND" { row.value = .string(backend) }
            if row.key == "AGENTS_ENABLED" { row.value = .array(enabled.map(JSONValue.string)) }
            return row
        }
    }

    func makeModel(_ client: StubClient, defaults: UserDefaults = freshDefaults()) async -> AppModel {
        let model = AppModel(locator: StubLocator(), makeClient: { _ in client },
                             preferences: Preferences(defaults: defaults), timing: AppModelTests.noPoll)
        await model.start()
        return model
    }

    @Test func enablingKeepsTheListAndAddsTheAgentOnlyWhenItIsMissing() {
        #expect(AgentChoice.enabled(["claude", "local"], adding: "local", default: "claude") == nil)
        #expect(AgentChoice.enabled(["claude"], adding: "codex", default: "claude") == ["claude", "codex"])
        #expect(AgentChoice.enabled([], adding: "local", default: "codex") == ["codex", "local"],
                "blank is the default alone, which stays nameable")
        #expect(AgentChoice.enabled([], adding: "codex", default: "codex") == nil)
    }

    @Test func codexThenLocalThenCloudBringsBackCodexWithNothingElseWritten() async {
        let client = StubClient { $0.config = .success(Self.rows(backend: "codex", enabled: ["codex"])) }
        let model = await makeModel(client)
        defer { model.stop() }
        await model.refresh(.config)
        #expect(model.lastCloudAgent == "codex")

        let mark = client.calls.count
        client.update { $0.config = .success(Self.rows(backend: "local", enabled: ["codex", "local"])) }
        #expect(await model.useAgent("local") == nil)
        #expect(Array(client.calls.dropFirst(mark)).filter { $0.hasPrefix("config set") || $0.hasPrefix("config unset") }
            == ["config set AGENTS_ENABLED codex,local", "config set AGENT_BACKEND local"])
        #expect(model.lastCloudAgent == "codex", "the local agent is not a cloud one")
        #expect(model.cloudAgent(signedIn: ["claude"]) == "codex")
    }

    @Test func withNothingRememberedCloudIsTheSignedInAgentElseClaude() async {
        let client = StubClient { $0.config = .success(Self.rows(backend: "local", enabled: ["local"])) }
        let model = await makeModel(client)
        defer { model.stop() }
        await model.refresh(.config)
        #expect(model.lastCloudAgent == nil)
        #expect(model.cloudAgent(signedIn: ["codex"]) == "codex")
        #expect(model.cloudAgent(signedIn: []) == "claude")
    }
}
