import KeryxKit
import SwiftUI

/// Settings: a bar of tabs along the top (General, Voice, Agents, Phone, Approvals,
/// Advanced), and under it the chosen tab. Voice, Agents and Phone are drawn by views of
/// their own; the rest are `keryx config list`'s rows for the tab, by group, with the
/// advanced ones under a collapsed Advanced disclosure that remembers, tab by tab, whether
/// it was opened. A search looks through every tab, the advanced settings too, and shows
/// what it finds under the tabs' names; a setting Tools or Integrations owns is found as a
/// link to that screen, its one editor. Changes go through the CLI (`AppModel.set`,
/// `setSecret`, `unset`); once one lands, a banner at the top offers the restart that loads
/// it. The tab shown is `AppModel.settingsTab`, so a request from another window can choose
/// it.
public struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @State private var search: String
    /// The tab the catalog draws, until another is chosen.
    @State private var drawn: SettingsTab?
    /// The tabs whose Advanced disclosure is open.
    @State private var advancedOpen: Set<String>
    /// Errors to show under rows when the screen first appears (the catalog's write error).
    private let initialErrors: [String: KeryxError]
    /// The PIN sheet, asked for by another window (`AppRequest.setPin`); through `PinFlow`,
    /// so a working PIN is asked about before it is replaced.
    @State private var pinRequested = false
    /// Claude's or Codex's sign-in sheet, from the Agents tab or asked for by another window
    /// (`AppRequest.signIn`).
    @State private var signingIn: SignInProvider?
    /// The setting asked for by another window (`AppRequest.setting`): scrolled to, and
    /// marked a moment.
    @State private var focus: String?

    public init() {
        self.init(search: "")
    }

    package init(search: String, tab: SettingsTab? = nil, advancedOpen: Set<String> = [],
                 errors: [String: KeryxError] = [:]) {
        _search = State(initialValue: search)
        _drawn = State(initialValue: tab)
        _advancedOpen = State(initialValue: advancedOpen)
        initialErrors = errors
    }

    public var body: some View {
        VStack(spacing: 0) {
            ConfigTabBar(tabs: SettingsTab.allCases, selection: searching ? nil : tab, select: { choose($0) })
            Divider()
            if searching {
                configured { rows in results(rows, titles: Wording.titles(rows)) }
            } else {
                content(tab)
                    .id(tab)
            }
        }
        // The tab bar on the very background the forms below it have, whatever the
        // appearance: an empty grouped form is that background.
        .background {
            Form {}
                .formStyle(.grouped)
                .accessibilityHidden(true)
        }
        .searchable(text: $search, prompt: "Search Settings")
        .task {
            await model.refresh(.config)
            // Whether the coding agents are signed in (the Agents tab's sign-ins).
            if model.doctor.value == nil { await model.refresh(.doctor) }
        }
        .onAppear { answer(model.requested) }
        .onChange(of: model.requested) { answer(model.requested) }
        // A setting asked for before the settings were read: answered once they are.
        .onChange(of: model.config.value == nil) { answer(model.requested) }
        .pinSheet(isPresented: $pinRequested)
        .sheet(item: $signingIn, onDismiss: { Task { await model.refresh(.doctor, .setupPlan) } }) { provider in
            SignInSheet(kind: provider)
        }
    }

    /// The tab shown: the catalog's, until one is chosen; else the model's.
    private var tab: SettingsTab {
        drawn ?? model.settingsTab
    }

    @ViewBuilder private func content(_ tab: SettingsTab) -> some View {
        switch tab {
        case .voice:
            VoiceView()
        case .agents:
            AgentsSettingsView(form: { configured { rows in form(.agents, rows: rows) } })
        case .phone:
            PhoneView()
        case .general, .approvals, .advanced:
            configured { rows in form(tab, rows: rows) }
        }
    }

    /// `content` once the settings are read; their loading or failure until then.
    private func configured(@ViewBuilder _ content: @escaping ([ConfigRow]) -> some View) -> some View {
        StateView(model.config, section: "Settings", retry: { Task { await model.refresh(.config) } }, content: content)
    }

    private func form(_ tab: SettingsTab, rows: [ConfigRow]) -> some View {
        ConfigTabForm(tab: ConfigWording.tabs(rows).first { $0.id == tab.rawValue },
                      titles: Wording.titles(rows), errors: initialErrors,
                      advancedOpen: $advancedOpen, focus: $focus, signIn: { signingIn = $0 })
    }

    /// Does what another window asked of Settings (`AppModel.requested`) on the tab the
    /// request chose: the PIN sheet, a coding agent's sign-in, or a setting to show.
    private func answer(_ request: AppRequest?) {
        guard let request else { return }
        // A setting a screen owns is changed there, not here.
        if case let .setting(key) = request, let screen = ConfigWording.screen(of: key, in: model.config.value) {
            model.request(.show(screen))
            return
        }
        guard let answer = Self.answer(request, config: model.config.value) else { return }
        drawn = nil
        search = ""
        if let key = answer.focus {
            if model.config.value?.first(where: { $0.key == key })?.advanced == true {
                advancedOpen.insert(model.settingsTab.rawValue)
            }
            focus = key
        }
        switch answer.sheet {
        case .pin?: pinRequested = true
        case let .signIn(provider)?: signingIn = provider
        case nil: break
        }
        model.didHandle(request)
    }

    /// What this screen does for `request` (`RequestAnswer`), with the settings as read.
    static func answer(_ request: AppRequest, config: [ConfigRow]?) -> (sheet: SettingsSheet?, focus: String?)? {
        ConfigWording.answer(request, config: config)
    }

    // MARK: - A search

    @ViewBuilder private func results(_ rows: [ConfigRow], titles: [String: String]) -> some View {
        let found = ConfigWording.results(rows, for: search)
        let elsewhere = ConfigWording.screenResults(rows, for: search)
        if found.isEmpty, elsewhere.isEmpty {
            ContentUnavailableView.search(text: search)
                .frame(maxHeight: .infinity)
        } else {
            Form {
                if model.configNeedsRestart {
                    RestartBanner()
                }
                ForEach(found) { tab in
                    if !tab.keyRows.isEmpty {
                        Section(ConfigWording.resultTitle(tab, advanced: false)) {
                            ConfigRows(rows: tab.keyRows, titles: titles, errors: initialErrors, focus: nil)
                        }
                    }
                    if !tab.advancedRows.isEmpty {
                        Section(ConfigWording.resultTitle(tab, advanced: true)) {
                            ConfigRows(rows: tab.advancedRows, titles: titles, errors: initialErrors, focus: nil)
                        }
                    }
                }
                ForEach(elsewhere) { result in
                    Section(result.title) {
                        ForEach(result.rows) { row in
                            ScreenLinkRow(row: row, link: result.link, titles: titles) {
                                model.request(.show(result.screen))
                            }
                        }
                    }
                }
            }
            .formStyle(.grouped)
        }
    }

    // MARK: - State

    private var searching: Bool {
        !search.trimmingCharacters(in: .whitespaces).isEmpty
    }

    /// Shows a tab, leaving any search for it.
    private func choose(_ tab: SettingsTab) {
        drawn = nil
        model.settingsTab = tab
        search = ""
    }
}

/// One tab drawn from `config list`'s rows: its key settings by group, then the rest under
/// one Advanced disclosure, its groups as headings inside it. The Agents tab opens on the
/// coding agents' sign-ins.
struct ConfigTabForm: View {
    let tab: ConfigWording.Tab?
    let titles: [String: String]
    let errors: [String: KeryxError]
    @Binding var advancedOpen: Set<String>
    @Binding var focus: String?
    let signIn: (SignInProvider) -> Void

    @Environment(AppModel.self) private var model

    var body: some View {
        ScrollViewReader { proxy in
            Form {
                if model.configNeedsRestart {
                    RestartBanner()
                }
                if tab?.id == SettingsTab.agents.rawValue {
                    AgentSignInSection(open: signIn)
                }
                if let tab {
                    ForEach(tab.groups) { group in
                        Section {
                            ConfigRows(rows: group.rows, titles: titles, errors: errors, focus: focus)
                        } header: {
                            if let title = ConfigWording.sectionTitle(group, on: tab) {
                                Text(title)
                            }
                        }
                    }
                    if !tab.advanced.isEmpty {
                        Section {
                            DisclosureGroup(isExpanded: advancedBinding(tab.id)) {
                                ForEach(tab.advanced) { group in
                                    if let title = ConfigWording.advancedSectionTitle(group, on: tab) {
                                        Text(title)
                                            .font(.subheadline.weight(.semibold))
                                            .foregroundStyle(.secondary)
                                            .frame(maxWidth: .infinity, alignment: .leading)
                                            .padding(.top, 6)
                                    }
                                    ConfigRows(rows: group.rows, titles: titles, errors: errors, focus: focus,
                                               separated: true)
                                }
                            } label: {
                                LabeledContent("Advanced") {
                                    Text(ConfigWording.advancedCount(tab))
                                        .foregroundStyle(.secondary)
                                }
                            }
                        }
                    }
                }
                if tab?.id == SettingsTab.general.rawValue {
                    AppPreferencesSections()
                }
            }
            .formStyle(.grouped)
            .onChange(of: focus, initial: true) { _, key in
                guard let key else { return }
                Task {
                    // Once the rows are laid out.
                    await Task.yield()
                    withAnimation { proxy.scrollTo(key, anchor: .center) }
                    try? await Task.sleep(for: .seconds(3))
                    if focus == key { withAnimation(.easeOut(duration: 0.6)) { focus = nil } }
                }
            }
        }
    }

    private func advancedBinding(_ tab: String) -> Binding<Bool> {
        Binding {
            advancedOpen.contains(tab)
        } set: { isOpen in
            if isOpen { advancedOpen.insert(tab) } else { advancedOpen.remove(tab) }
        }
    }
}

/// Setting rows, each marked a moment while it is the one asked for (`focus`). Inside an
/// Advanced disclosure, where the form draws no separators of its own, `separated` spaces
/// and divides them as the form above them is.
struct ConfigRows: View {
    let rows: [ConfigRow]
    let titles: [String: String]
    var errors: [String: KeryxError] = [:]
    let focus: String?
    var separated = false

    var body: some View {
        ForEach(Array(rows.enumerated()), id: \.element.id) { index, row in
            if separated, index > 0 { Divider() }
            ConfigRowView(row: row, titles: titles, error: errors[row.key])
                .id(row.key)
                .padding(.vertical, separated ? 4 : 0)
                .background {
                    RoundedRectangle(cornerRadius: 6)
                        .fill(Color.accentColor.opacity(focus == row.key ? 0.14 : 0))
                        .padding(.horizontal, -6)
                        .padding(.vertical, -2)
                }
        }
    }
}

/// A setting a screen owns, as a search finds it: its title and description, and in place
/// of an editor the link to the screen that has the one ("Change in Tools ›").
private struct ScreenLinkRow: View {
    let row: ConfigRow
    let link: String
    let titles: [String: String]
    let open: () -> Void

    var body: some View {
        LabeledContent {
            Button(link, action: open)
                .buttonStyle(.link)
        } label: {
            Text(row.shownTitle)
            if !row.description.isEmpty {
                Text(ConfigWording.described(ConfigDescriptions.text(row), titles: titles))
                    .lineLimit(2)
                    .truncationMode(.tail)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .help(ConfigWording.tooltip(row))
        .id(row.key)
    }
}

/// Settings › Agents, until it has a view of its own: Cloud (the coding agents' rows) or
/// Local (the models on this Mac). The control only changes what is shown; it opens on the
/// branch in use, and on Local when asked to (`AppRequest.local`).
struct AgentsSettingsView<CloudForm: View>: View {
    @ViewBuilder let form: () -> CloudForm

    @Environment(AppModel.self) private var model
    @State private var local: Bool?

    var body: some View {
        let shown = local ?? inUse
        VStack(spacing: 0) {
            Picker("", selection: Binding { shown } set: { local = $0 }) {
                Text("Cloud").tag(false)
                Text("Local").tag(true)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .fixedSize()
            .padding(.top, 10)
            if shown { ModelsView() } else { form() }
        }
        // Local Models answers it once shown, at what is left to do there.
        .onChange(of: model.requested, initial: true) { _, requested in
            if let requested, ModelsView.answers(requested) { local = true }
        }
    }

    /// Whether the agent nobody named is the local one (`AGENT_BACKEND`).
    private var inUse: Bool {
        model.config.value?.first { $0.key == "AGENT_BACKEND" }?.value == .string("local")
    }
}
