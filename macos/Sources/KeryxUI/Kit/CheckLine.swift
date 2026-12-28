import KeryxKit
import SwiftUI

/// A check's detail as the app says it.
enum CheckWording {
    static let serviceNotInstalled = "Keryx isn't answering calls yet"

    /// The doctor's "old setting names" detail ("A is B now; C is D now") as a sentence: the
    /// settings by their titles, and where they are — in Keryx's settings, where a change
    /// saves them under the new name, or in the environment Keryx runs in, which only whoever
    /// set it can change. Which is which the hint says (`config set` for a stored one, "where
    /// Keryx's environment sets it" for one in the environment). `nil` for any other detail.
    static func oldNames(_ text: String, titles: [String: String], hint: String?) -> String? {
        let parts = text.components(separatedBy: "; ")
        var names: [String] = []
        for part in parts {
            guard let match = part.firstMatch(of: #/^([A-Z][A-Z0-9_]*) is ([A-Z][A-Z0-9_]*) now$/#) else { return nil }
            names.append(titles[String(match.2)].map { "“\($0)”" } ?? FixAction.humanised(String(match.2)))
        }
        guard !names.isEmpty else { return nil }
        let inEnvironment = hint?.contains("environment") == true
        let inStore = hint?.contains("config set") == true || !inEnvironment
        let one = names.count == 1
        let list = Wording.list(names)
        switch (inStore, inEnvironment) {
        case (true, false):
            return one ? "\(list) is saved under its old name: changing it saves it under the new one"
                : "\(list) are saved under their old names: changing each saves it under the new one"
        case (false, true):
            return one ? "\(list) is set under its old name in the environment Keryx runs in: rename it there"
                : "\(list) are set under their old names in the environment Keryx runs in: rename them there"
        default:
            return "\(list) are set under their old names, in Keryx's settings and in the environment Keryx runs in"
        }
    }

    /// The sentence to show, and what is held back for Show Details: a detail written for a
    /// terminal (a command, a path, a traceback — an older CLI's, before `hint` existed) is
    /// never the line; a phrase for what kind of trouble it is stands in. Code formatting
    /// and a trailing exception name ("(ConnectError)") go, and a setting's key is said by
    /// its title.
    static func detail(_ raw: String, titles: [String: String] = [:], hint: String? = nil) -> (text: String, raw: String?) {
        var text = raw.trimmingCharacters(in: .whitespaces)
        if let range = text.range(of: #"\s*\([A-Z][A-Za-z]*(Error|Exception|Timeout)\)$"#, options: .regularExpression) {
            text.removeSubrange(range)
        }
        // A service's label ("dev.keryx.agent is not installed — …") is said as what it is;
        // the label is for Show Details.
        if let range = text.range(of: #"^[a-z][a-z0-9-]*(\.[a-z0-9-]+)+ is not installed"#, options: .regularExpression) {
            let rest = text[range.upperBound...]
            return (serviceNotInstalled + rest.replacingOccurrences(of: "`", with: ""), raw)
        }
        // A stopped unit's own label ("dev.keryx.agent is installed, not running — …",
        // fixed by `service:start`) is dropped the same way — but the rest already says
        // plainly that Keryx is stopped, so nothing stands in for the label here; the
        // label itself is still for Show Details alone.
        if let range = text.range(of: #"^[a-z][a-z0-9-]*(\.[a-z0-9-]+)+ is installed, not running — "#,
                                  options: .regularExpression) {
            return (String(text[range.upperBound...]).replacingOccurrences(of: "`", with: ""), raw)
        }
        // Settings kept under their old names ("SUBAGENT_MODEL is CLAUDE_MODEL now; …"), said
        // by the titles they have now; the names are for Show Details.
        if let said = oldNames(text, titles: titles, hint: hint) { return (said, raw) }
        guard AppFacing.isFit(text) else {
            // The clause before the terminal's part, when that much is fit to show.
            let clause = text.components(separatedBy: " — ").first ?? ""
            let lead = AppFacing.isFit(clause) && clause != text ? clause : ""
            return (Wording.capitalised(Wording.named(lead, titles: titles)), raw)
        }
        return (Wording.capitalised(Wording.named(text.replacingOccurrences(of: "`", with: ""), titles: titles)), nil)
    }
}

/// The secret sheet's subject.
struct SecretRequest: Identifiable {
    let key: String
    let title: String
    let replacing: Bool

    var id: String { key }
}
