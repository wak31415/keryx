import KeryxKit
import SwiftUI

/// What an off plugin's fields hold until it is turned on: `plugins set` refuses a plugin
/// that is not installed, so its values go with `plugins install` instead.
struct PluginDraft: Equatable {
    /// `KEY=VALUE` for each field changed, as it will be written.
    var settings: [String: String] = [:]
    /// The whole `[clusters]` table, once it has been changed.
    var clusters: [String: String]?

    var isEmpty: Bool { settings.isEmpty && clusters == nil }

    /// What `plugins install` is handed.
    var values: PluginValues {
        PluginValues(settings: settings, clusters: clusters ?? [:])
    }
}

/// A value typed into a field that is not one: said under the field, never sent.
struct FieldProblem: Error, Equatable {
    var message: String
}

/// Plugins that read one account, in one section.
struct PluginGroup: Identifiable {
    var plugins: [Plugin]
    /// The account's name, over more than one plugin.
    var title: String?
    /// Connects that account, while it is not.
    var connect: AppRequest?

    var id: String { plugins[0].name }
}

/// What was asked of a plugin.
enum PluginChange { case on, off, settings }

/// The Plugins screen's words and decisions, kept apart from the views so they can be
/// tested.
enum PluginsWording {
    /// Whether a plugin field's text should be handed on: it differs from what the plugin
    /// holds, and from the text already sent (a save in flight, or one refused) until that
    /// is edited.
    static func shouldCommit(_ text: String, stored: String, sent: String?) -> Bool {
        text != stored && text != sent
    }

    // MARK: State

    /// What is wrong with a plugin that is on, or stops one from being turned on.
    static func problem(_ plugin: Plugin) -> String? {
        if let why = plugin.why { return why }
        return plugin.installed && !plugin.on ? plugin.refused.map(refusal) : nil
    }

    /// The button for what a plugin needs before its switch is any use: the account it reads
    /// (any one of them will do), or, for one of Slack's that act as the owner, the box in
    /// Slack's sign-in. `nil` with nothing to do first, or before the accounts are read.
    static func first(_ plugin: Plugin, integrations: IntegrationsReport?) -> (title: String, request: AppRequest)? {
        let missing = missingAccounts(plugin, integrations: integrations)
        if let account = missing.first {
            return missing.count == 1
                ? ("Connect \(Wording.titleCase(account.title))…", .connect(integration: account.id))
                : ("Connect…", .show(.integrations))
        }
        return integrations != nil && plugin.follows != nil && !plugin.ready ? ("Allow…", .signIn(.slack)) : nil
    }

    /// The accounts it needs, when none of them is connected (any one will do); empty when
    /// one is, when it needs none, or before the accounts are read.
    static func missingAccounts(_ plugin: Plugin, integrations: IntegrationsReport?) -> [Integration] {
        guard let integrations, !plugin.needs.isEmpty else { return [] }
        let needed = plugin.needs.compactMap(integrations.integration)
        return needed.contains(where: \.connected) ? [] : needed
    }

    /// Slack's two that act as the owner say nothing until Slack is connected: "Slack
    /// reports" offers that.
    static func isListed(_ plugin: Plugin, integrations: IntegrationsReport?) -> Bool {
        plugin.follows == nil || plugin.installed || missingAccounts(plugin, integrations: integrations).isEmpty
    }

    /// The plugins listed, those next to each other that read the same account together.
    static func groups(_ report: PluginsReport, integrations: IntegrationsReport?) -> [PluginGroup] {
        var groups: [PluginGroup] = []
        for plugin in report.plugins where isListed(plugin, integrations: integrations) {
            if plugin.needs.count == 1, groups.last?.plugins[0].needs == plugin.needs {
                groups[groups.count - 1].plugins.append(plugin)
            } else {
                groups.append(PluginGroup(plugins: [plugin]))
            }
        }
        for index in groups.indices where groups[index].plugins.count > 1 {
            let plugin = groups[index].plugins[0]
            groups[index].title = integrations?.integration(plugin.needs[0])?.title
            groups[index].connect = missingAccounts(plugin, integrations: integrations).first
                .map { .connect(integration: $0.id) }
        }
        return groups
    }

    /// What a card says when turning it on, off, or saving its settings was refused: the
    /// app's sentence for that, with what Keryx said under Show Details.
    static func failure(_ error: KeryxError, _ change: PluginChange, plugin: Plugin) -> StreamFailure {
        let sentence = switch change {
        case .on: "Couldn't turn on \(plugin.title)."
        case .off: "Couldn't turn off \(plugin.title)."
        case .settings: "Couldn't save the \(plugin.title) settings."
        }
        return error.said(sentence)
    }

    // MARK: Fields

    /// The settings a card shows, the rest under Advanced: all of them while it is on, only
    /// what it cannot be turned on without while it is off.
    static func shown(_ plugin: Plugin, first: (title: String, request: AppRequest)?)
        -> (important: [PluginField], more: [PluginField]) {
        guard plugin.installed else { return (first == nil && !plugin.ready ? plugin.fields.filter(\.important) : [], []) }
        return (plugin.fields.filter(\.important), plugin.fields.filter { !$0.important })
    }

    /// A field's value as its editor holds it: a whole number without `.0`, a bool as
    /// `true`/`false`.
    static func text(_ value: JSONValue) -> String {
        if case let .bool(on) = value { return on ? "true" : "false" }
        return value.displayText
    }

    /// What `text` typed into a field of `kind` is written as; a problem for a value that
    /// cannot be one. Every number the CLI has is a `float`, whole ones included.
    static func parse(_ text: String, as kind: PluginFieldType?) -> Result<String, FieldProblem> {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.contains(where: \.isNewline) { return .failure(FieldProblem(message: "Use one line.")) }
        switch kind {
        case .int:
            guard let number = Int(trimmed), number >= 0 else {
                return .failure(FieldProblem(message: "Enter a whole number, 0 or more."))
            }
            return .success(String(number))
        case .float:
            guard let number = Double(trimmed), number.isFinite, number >= 0 else {
                return .failure(FieldProblem(message: "Enter a number, 0 or more."))
            }
            return .success(JSONValue.number(number).displayText)
        case .bool:
            return .success(["true", "yes", "on", "1"].contains(trimmed.lowercased()) ? "true" : "false")
        case .string, .choice, .map, nil:
            return .success(trimmed)
        }
    }

    /// A choice as the menu shows it: the plugins' own words for each ("openai" is
    /// "OpenAI"), any other capitalised.
    static func choiceTitle(_ choice: String) -> String {
        let known = ["auto": "Automatic", "openai": "OpenAI", "anthropic": "Anthropic"]
        return known[choice] ?? Wording.capitalised(choice)
    }

    /// A `map` field's table, by alias.
    static func table(_ value: JSONValue) -> [String: String] {
        guard case let .object(entries) = value else { return [:] }
        return entries.mapValues(\.displayText)
    }

    /// The ssh hosts a cluster can be added from: only one with a ControlMaster (Cluster
    /// stats never opens a connection of its own), and not one already in the table.
    static func clusterHosts(_ report: SshHostsReport?, taken: Set<String>) -> [SshHost] {
        (report?.hosts ?? []).filter { $0.controlMaster && !taken.contains($0.alias.lowercased()) }
    }

    /// A partition is a bare word, as the CLI wants it.
    static func isBareWord(_ text: String) -> Bool {
        !text.isEmpty && text.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber || "_.-".contains($0)) }
    }

    // MARK: The owner's own tools

    /// The owner's own tools and refusals: those of the plugins' files are on the plugins'
    /// cards already.
    static func ownTools(_ tools: ToolsReport, plugins: PluginsReport?) -> (tools: [CustomTool], refused: [RefusedTool]) {
        let pluginFiles = Set((plugins?.plugins ?? []).map { ($0.toolFile as NSString).lastPathComponent })
        let builtIn = Set((plugins?.plugins ?? []).map(\.name))
        return (tools.tools.filter { !pluginFiles.contains($0.file) && !builtIn.contains($0.name) },
                tools.refused.filter { !pluginFiles.contains($0.file) })
    }

    /// Why the next call refuses a file, as the loader said it, less any command it quotes
    /// (the remedy is a button here, never a command).
    static func refusal(_ reason: String) -> String {
        let cause = reason.replacingOccurrences(of: #"\s*:?\s*`[^`]*`.*$"#, with: "", options: .regularExpression)
        let text = cause.isEmpty ? reason : cause
        // An exception's own words ("ModuleNotFoundError: …") are for Show Details.
        if text.range(of: #"^[A-Za-z_.]*(Error|Exception)\b"#, options: .regularExpression) != nil
            || !AppFacing.isFit(text) { return couldNotLoad }
        return Wording.sentence(Wording.capitalised(text))
    }

    static let couldNotLoad = "Couldn't load."

    // MARK: Looks

    /// The symbol on a plugin's tile, for one that wears no mark (`service`).
    static func symbol(_ name: String) -> String {
        switch name {
        case "slack_report": "paperplane.fill"
        case "slack_read": "text.bubble.fill"
        case "slack_message": "arrowshape.turn.up.right.fill"
        case "check_email": "envelope.open.fill"
        case "check_calendar": "calendar"
        case "add_calendar_event": "calendar.badge.plus"
        case "check_billing": "dollarsign"
        case "cluster_stats": "server.rack"
        default: "puzzlepiece.extension.fill"
        }
    }

    /// The service whose mark (`Logo`) a plugin wears. Google's G is not for email or the
    /// calendar: it stands for the company, not for Gmail or Google Calendar.
    static func service(_ name: String) -> String {
        name == "find_document" ? "google-drive" : ""
    }

    static func tint(_ name: String) -> Color {
        switch name {
        case "slack_report", "slack_read", "slack_message": IntegrationsWording.tint("slack")
        case "check_email": .blue
        case "check_calendar", "add_calendar_event": .orange
        case "check_billing": .green
        case "cluster_stats": .indigo
        default: .gray
        }
    }
}
