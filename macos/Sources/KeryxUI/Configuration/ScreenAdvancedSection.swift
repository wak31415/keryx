import KeryxKit
import SwiftUI

/// A Settings tab's advanced settings (`config list`'s `tab` and `advanced`), under a
/// collapsed Advanced disclosure at the foot of a tab drawn by a view of its own (Voice,
/// Agents, Phone), which shows its key settings in place. Nothing is drawn before the
/// settings are read, or for a tab with no advanced setting. `except`: advanced settings the
/// view shows in place instead, or that do nothing for what it shows. `extra`: rows of the view's own
/// that belong here, over the settings, which edit `extraKeys`.
struct ScreenAdvancedSection<Extra: View>: View {
    let tab: SettingsTab
    let except: Set<String>
    let extraKeys: Set<String>
    let extra: Extra

    @Environment(AppModel.self) private var model
    @State private var open: Bool

    /// `open`: whether the disclosure starts open (the catalog's).
    init(tab: SettingsTab, except: Set<String> = [], extraKeys: Set<String> = [], open: Bool = false,
         @ViewBuilder extra: () -> Extra = { EmptyView() }) {
        self.tab = tab
        self.except = except
        self.extraKeys = extraKeys
        self.extra = extra()
        _open = State(initialValue: open)
    }

    var body: some View {
        let all = model.config.value ?? []
        let rows = ConfigWording.advancedRows(all, on: tab).filter { !except.contains($0.key) }
        if !rows.isEmpty {
            let titles = Wording.titles(all)
            Section {
                DisclosureGroup("Advanced", isExpanded: $open) {
                    extra
                    ConfigRows(rows: rows, titles: titles, focus: model.settingsFocus, separated: true)
                }
            }
            // The setting asked for is one of these: opened, so it can be scrolled to.
            .onChange(of: model.settingsFocus, initial: true) { _, key in
                if let key, extraKeys.contains(key) || rows.contains(where: { $0.key == key }) { open = true }
            }
        }
    }
}

extension ConfigWording {
    /// The advanced rows on `tab`, in `config list`'s order.
    static func advancedRows(_ rows: [ConfigRow], on tab: SettingsTab) -> [ConfigRow] {
        rows.filter { $0.tab == tab.rawValue && isAdvanced($0) }
    }
}
