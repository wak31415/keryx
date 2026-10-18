import KeryxKit
import SwiftUI

/// A Settings tab's advanced settings (`config list`'s `tab` and `advanced`), under a
/// collapsed Advanced disclosure at the foot of a tab drawn by a view of its own (Voice,
/// Agents, Phone), which shows its key settings in place. Nothing is drawn before the
/// settings are read, or for a tab with no advanced setting. `except`: advanced settings the
/// view shows in place instead, which are not repeated here.
struct ScreenAdvancedSection: View {
    let tab: SettingsTab
    let except: Set<String>

    @Environment(AppModel.self) private var model
    @State private var open: Bool

    /// `open`: whether the disclosure starts open (the catalog's).
    init(tab: SettingsTab, except: Set<String> = [], open: Bool = false) {
        self.tab = tab
        self.except = except
        _open = State(initialValue: open)
    }

    var body: some View {
        let all = model.config.value ?? []
        let rows = Self.rows(all, on: tab).filter { !except.contains($0.key) }
        if !rows.isEmpty {
            let titles = Wording.titles(all)
            Section {
                DisclosureGroup(isExpanded: $open) {
                    ConfigRows(rows: rows, titles: titles, focus: model.settingsFocus, separated: true)
                } label: {
                    LabeledContent("Advanced") {
                        Text(rows.count == 1 ? "1 setting" : "\(rows.count) settings")
                            .foregroundStyle(.secondary)
                    }
                }
            }
            // The setting asked for is one of these: opened, so it can be scrolled to.
            .onChange(of: model.settingsFocus, initial: true) { _, key in
                if let key, rows.contains(where: { $0.key == key }) { open = true }
            }
        }
    }

    /// The advanced rows on `tab`, in `config list`'s order.
    static func rows(_ rows: [ConfigRow], on tab: SettingsTab) -> [ConfigRow] {
        rows.filter { $0.tab == tab.rawValue && $0.advanced }
    }
}
