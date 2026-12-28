import Foundation
import KeryxKit

/// How Settings lays `keryx config list`'s rows out on tabs: each row's `tab`, the tabs in
/// `tab_order`, and each tab's key settings apart from its advanced ones. Nothing here keeps
/// a list of which setting is on which tab — the CLI says. A row a screen owns (`screen`:
/// Tools, Integrations) is on no tab: it has one editor, on that screen, and a search here
/// finds it as a way there, as it does a setting a tab's own view changes with a control of
/// its own (`inContext`).
extension ConfigWording {
    /// One tab: its key settings by group, and the rest by group under its Advanced
    /// disclosure.
    struct Tab: Identifiable {
        let id: String
        let title: String
        let order: Int
        /// The key settings (`advanced == false`), by group in `config list`'s order.
        let groups: [Group]
        /// The advanced settings, by group in `config list`'s order.
        let advanced: [Group]

        /// Every row on the tab, key settings first.
        var rows: [ConfigRow] { (groups + advanced).flatMap(\.rows) }
        var keyRows: [ConfigRow] { groups.flatMap(\.rows) }
        var advancedRows: [ConfigRow] { advanced.flatMap(\.rows) }
    }

    /// One screen's rows a search found, each shown as the way to that screen.
    struct ScreenResult: Identifiable {
        let screen: SidebarItem
        let rows: [ConfigRow]

        var id: String { screen.rawValue }
        /// "Tools", "Integrations": the section's title, as the sidebar names the screen.
        var title: String { screen.title }
    }

    /// One section of a search's results: a tab's group ("Voice › Voice Models"), or the
    /// rows a screen owns ("Integrations").
    struct SearchSection: Identifiable {
        let id: String
        let title: String
        let rows: [ConfigRow]
    }

    /// The settings a tab's own view changes with a control of its own, in context: Voice's
    /// way and what it applies, Agents' choice of agent and of a model on this Mac, Phone's
    /// Twilio account and number, Approvals' switch. Every other setting on a tab is a setting row there.
    static let inContext: Set<String> = [
        "VOICE_MODE", "OPENAI_REALTIME_MODEL", "OPENAI_VOICE", "VOICE_SERVER_STT", "VOICE_SERVER_TTS",
        "VOICE_SERVER_VOICE", "VOICE_LLM", "VOICE_LLM_MODEL", "VOICE_LLM_BASE_URL", "VOICE_LLM_API_KEY",
        "VOICE_BASE_URL", "VOICE_API_KEY",
        "AGENT_BACKEND", "AGENT_SERVER_MODEL",
        "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_NUMBER", "APPROVALS_ENABLED",
    ]

    /// Whether a search shows `row` as the row its tab has, to change there; else it is the
    /// way to its tab or screen.
    static func editsInPlace(_ row: ConfigRow) -> Bool {
        row.screen == nil && !inContext.contains(row.key)
    }

    /// Whether a row belongs under its tab's Advanced disclosure: the CLI's word, but for the
    /// Advanced tab, whose settings are all advanced and shown as they are, and for the
    /// projects outside the projects folder, a table few ever need.
    static func isAdvanced(_ row: ConfigRow) -> Bool {
        row.tab != SettingsTab.advanced.rawValue && (row.advanced || row.key == "PROJECTS")
    }

    /// The rows by tab, in `tab_order` (ties in the order `config list` first names them).
    /// A row a screen owns is on none of them.
    static func tabs(_ rows: [ConfigRow]) -> [Tab] {
        var order: [String] = []
        var byTab: [String: [ConfigRow]] = [:]
        for row in rows {
            guard row.screen == nil, let tab = row.tab else { continue }
            if byTab[tab] == nil { order.append(tab) }
            byTab[tab, default: []].append(row)
        }
        let tabs = order.map { id -> Tab in
            let rows = byTab[id] ?? []
            let first = rows[0]
            return Tab(id: id, title: Wording.titleCase(first.tabTitle ?? ConfigRow.title(ofTab: id, group: first.group)),
                       order: first.tabOrder ?? ConfigRow.order(ofTab: id),
                       groups: groups(rows.filter { !isAdvanced($0) }),
                       advanced: groups(rows.filter(isAdvanced)))
        }
        return tabs.enumerated()
            .sorted { ($0.element.order, $0.offset) < ($1.element.order, $1.offset) }
            .map(\.element)
    }

    /// A search's matches as Settings shows them: each tab's in `tab_order`, by group — its
    /// key settings' groups, then its advanced ones', a group with both once — then each
    /// screen's.
    static func searchSections(_ rows: [ConfigRow], for query: String) -> [SearchSection] {
        let onTabs = tabs(filter(rows, by: query)).flatMap { tab in
            groups(tab.keyRows + tab.advancedRows).map { group in
                SearchSection(id: "\(tab.id)/\(group.id)",
                              title: sectionTitle(group, on: tab).map { "\(tab.title) › \($0)" } ?? tab.title,
                              rows: group.rows)
            }
        }
        return onTabs + screenResults(rows, for: query).map { SearchSection(id: $0.id, title: $0.title, rows: $0.rows) }
    }

    /// A search's matches among the rows a screen owns, by screen in the sidebar's order. A
    /// screen this build has no section for is left out: it has nowhere to send them.
    static func screenResults(_ rows: [ConfigRow], for query: String) -> [ScreenResult] {
        let found = filter(rows.filter { $0.screen != nil }, by: query)
        return SidebarItem.allCases.compactMap { item in
            let owned = found.filter { $0.screen == item.rawValue }
            return owned.isEmpty ? nil : ScreenResult(screen: item, rows: owned)
        }
    }

    /// The screen that owns `key`'s row, when one does and this build has it.
    static func screen(of key: String, in rows: [ConfigRow]?) -> SidebarItem? {
        rows?.first { $0.key == key }?.screen.flatMap(SidebarItem.init(rawValue:))
    }

    /// A group's section title on its tab, or none where it would only repeat the tab's
    /// name (the Voice group on the Voice tab).
    static func sectionTitle(_ group: Group, on tab: Tab) -> String? {
        group.title.caseInsensitiveCompare(tab.title) == .orderedSame ? nil : group.title
    }

    /// An advanced group's section title, under the Advanced disclosure: its group's name
    /// where the tab has settings from more than one group, else none.
    static func advancedSectionTitle(_ group: Group, on tab: Tab) -> String? {
        Set(tab.rows.map(\.group)).count > 1 ? group.title : nil
    }
}
