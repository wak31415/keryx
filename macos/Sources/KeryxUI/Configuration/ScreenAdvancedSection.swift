import KeryxKit
import SwiftUI

/// A Settings tab's advanced settings (`config list`'s `tab` and `advanced`), under a
/// collapsed Advanced disclosure at the foot of a tab drawn by a view of its own (Voice,
/// Agents, Phone), which shows its key settings in place. Nothing is drawn before the
/// settings are read, or for a tab with no advanced setting.
struct ScreenAdvancedSection: View {
    let tab: SettingsTab

    @Environment(AppModel.self) private var model
    @State private var open: Bool

    /// `open`: whether the disclosure starts open (the catalog's).
    init(tab: SettingsTab, open: Bool = false) {
        self.tab = tab
        _open = State(initialValue: open)
    }

    var body: some View {
        let all = model.config.value ?? []
        let rows = Self.rows(all, on: tab)
        if !rows.isEmpty {
            let titles = Wording.titles(all)
            Section {
                DisclosureGroup(isExpanded: $open) {
                    ForEach(Array(rows.enumerated()), id: \.element.id) { index, row in
                        if index > 0 { Divider() }
                        ConfigRowView(row: row, titles: titles)
                            .padding(.vertical, 4)
                    }
                } label: {
                    LabeledContent("Advanced") {
                        Text(rows.count == 1 ? "1 setting" : "\(rows.count) settings")
                            .foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    /// The advanced rows on `tab`, in `config list`'s order.
    static func rows(_ rows: [ConfigRow], on tab: SettingsTab) -> [ConfigRow] {
        rows.filter { $0.tab == tab.rawValue && $0.advanced }
    }
}
