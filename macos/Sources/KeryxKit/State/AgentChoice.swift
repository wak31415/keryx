import Foundation

/// Which coding agents there are, as far as switching between them goes.
public enum AgentChoice {
    /// The agents that run in the cloud, in the order Cloud offers them.
    public static let cloud = ["claude", "codex"]

    /// `AGENTS_ENABLED` with `agent` added, or nil when it is already there. A blank list
    /// means the default agent alone (`default`), which stays.
    public static func enabled(_ listed: [String], adding agent: String, default current: String) -> [String]? {
        let now = listed.isEmpty ? [current] : listed
        return now.contains(agent) ? nil : now + [agent]
    }
}
