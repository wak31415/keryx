import KeryxKit
import SwiftUI

/// One plugin's rows: a switch that turns it on or off (`plugins install` / `plugins
/// remove`), or the button for what it needs first; what is wrong with it; and its settings by type,
/// while it is on or cannot be turned on without them.
///
/// A plugin that is on saves each setting as it is committed (`plugins set`). One that is
/// off keeps them in its draft until it is turned on, when they go with the install.
struct PluginCard: View {
    let plugin: Plugin
    /// Its section's header connects the account it needs, so its own row does not.
    let connectsAbove: Bool
    let working: Bool
    let failure: StreamFailure?
    @Binding var draft: PluginDraft
    let turnOn: () -> Void
    let turnOff: () -> Void
    /// `title`: the field's own, when this save goes with no row left to show a refusal on
    /// (the window-level banner, named for it); `nil` for the card's own inline failure.
    let save: (PluginValues, String?) -> Void
    /// Asked for by another window: tinted a moment.
    var marked = false

    @Environment(AppModel.self) private var model
    @State private var problems: [String: String] = [:]
    @State private var showsMore = false

    @ViewBuilder var body: some View {
        let first = PluginsWording.first(plugin, integrations: model.integrations.value)
        let fields = PluginsWording.shown(plugin, first: first)
        LabeledContent {
            HStack(spacing: 8) {
                if working { ProgressView().controlSize(.small) }
                if let first, !connectsAbove {
                    Button(first.title) { model.request(first.request) }
                }
                if plugin.installed || first == nil || connectsAbove {
                    Toggle(plugin.title, isOn: Binding(get: { plugin.installed },
                                                       set: { $0 ? turnOn() : turnOff() }))
                        .toggleStyle(.switch)
                        .labelsHidden()
                        .disabled(!plugin.installed && first != nil)
                }
            }
            .disabled(working)
        } label: {
            HStack(spacing: 12) {
                ServiceTile(id: PluginsWording.service(plugin.name), symbol: PluginsWording.symbol(plugin.name),
                            tint: PluginsWording.tint(plugin.name))
                VStack(alignment: .leading, spacing: 2) {
                    Text(plugin.title)
                    if first == nil, let problem = PluginsWording.problem(plugin) {
                        Text(problem)
                            .font(.callout)
                            .problemStyle(.warning)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            .padding(.vertical, 2)
        }
        .help(plugin.description)
        .id(plugin.name)
        .background {
            RoundedRectangle(cornerRadius: 6)
                .fill(Color.accentColor.opacity(marked ? 0.14 : 0))
                .padding(.horizontal, -6)
                .padding(.vertical, -2)
        }
        // Under the title they belong to, past the tile.
        ForEach(fields.important) { row($0).padding(.leading, 40) }
        if !fields.more.isEmpty {
            DisclosureGroup("Advanced", isExpanded: $showsMore) {
                ForEach(fields.more) { row($0) }
            }
            .padding(.leading, 40)
        }
        if let failure { ErrorText(failure) }
    }

    @ViewBuilder private func row(_ field: PluginField) -> some View {
        if field.kind == .map {
            ClusterTableRows(field: field, table: draft.clusters ?? PluginsWording.table(field.value),
                             hosts: model.sshHosts.value, keepsOne: plugin.installed, disabled: working) { table in
                if plugin.installed {
                    save(PluginValues(clusters: table), nil)
                } else {
                    draft.clusters = table
                }
            }
        } else {
            PluginFieldRow(field: field, value: draft.settings[field.key] ?? PluginsWording.text(field.value),
                           problem: problems[field.key], disabled: working) { commit(field, $0, onDisappear: $1) }
        }
    }

    /// `onDisappear`: the field was saved as its row went (a section switch tore it down
    /// before a blur could commit it), so there is no row left here to show a refusal on —
    /// it goes to the model's window-level banner, named for this field, instead of
    /// `problems`/`failures`.
    private func commit(_ field: PluginField, _ typed: String, onDisappear: Bool) {
        switch PluginsWording.parse(typed, as: field.kind) {
        case let .failure(problem):
            if onDisappear {
                model.reportSettingSaveFailure(title: field.title, sentence: problem.message)
            } else {
                problems[field.key] = problem.message
            }
        case let .success(value):
            problems[field.key] = nil
            if plugin.installed {
                guard value != PluginsWording.text(field.value) else { return }
                save(PluginValues(settings: [field.key: value]), onDisappear ? field.title : nil)
            } else {
                draft.settings[field.key] = value == PluginsWording.text(field.value) ? nil : value
            }
        }
    }
}
