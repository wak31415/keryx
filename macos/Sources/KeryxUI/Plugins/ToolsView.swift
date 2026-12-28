import AppKit
import KeryxKit
import SwiftUI

/// Tools: what the assistant can do on a call. The plugins, each on or off with its
/// settings or the account it needs first; the web search's model; and the owner's own tools
/// in the tools folder, with any the next call would refuse and why. Nothing here needs a
/// restart: tools load with each call.
public struct ToolsView: View {
    /// The settings this screen owns (`config list`'s `screen`): the web search's model.
    nonisolated static let keys: Set<String> = [WebSearchSection.key]

    @Environment(AppModel.self) private var model
    /// Plugins with a change under way, by name.
    @State private var working: Set<String> = []
    /// What went wrong on each card, by name, said under it.
    @State private var failures: [String: StreamFailure]
    /// The settings of plugins that are off, until they are turned on.
    @State private var drafts: [String: PluginDraft] = [:]
    /// The plugin asked for by another window (`AppRequest.plugin`), marked a moment.
    @State private var marked: String?

    public init() {
        self.init(failures: [:])
    }

    /// `failures`: what each card says went wrong when the screen appears (the catalog's).
    package init(failures: [String: StreamFailure]) {
        _failures = State(initialValue: failures)
    }

    public var body: some View {
        StateView(model.plugins, section: "Tools", retry: { Task { await model.refresh(.plugins) } }) { report in
            ScrollViewReader { proxy in
            Form {
                ForEach(PluginsWording.groups(report, integrations: model.integrations.value)) { group in
                    Section {
                        ForEach(group.plugins) { card($0, connectsAbove: group.connect != nil) }
                    } header: {
                        if let title = group.title {
                            HStack {
                                Text(title)
                                Spacer()
                                if let connect = group.connect {
                                    Button("Connect…") { model.request(connect) }
                                        .controlSize(.small)
                                }
                            }
                        }
                    }
                }
                WebSearchSection()
                OwnToolsSection(directory: report.directory)
            }
            .formStyle(.grouped)
            // The window would otherwise hand the first plugin's first field the keyboard,
            // its text selected, as the screen appears.
            .background(NoInitialFocus())
            // A plugin asked for by the setup wizard or the Overview: scrolled to.
            .onChange(of: model.requested, initial: true) { _, requested in
                guard let requested, let name = Self.answers(requested) else { return }
                model.didHandle(requested)
                marked = name
                Task {
                    await Task.yield()
                    withAnimation { proxy.scrollTo(name, anchor: .top) }
                    try? await Task.sleep(for: .seconds(3))
                    if marked == name { withAnimation(.easeOut(duration: 0.6)) { marked = nil } }
                }
            }
            }
        }
        .task {
            await model.refresh(.plugins, .tools, .integrations)
            if model.sshHosts.value == nil { await model.refresh(.sshHosts) }
            if model.config.value == nil { await model.refresh(.config) }
        }
    }

    private func card(_ plugin: Plugin, connectsAbove: Bool) -> some View {
        PluginCard(
            plugin: plugin,
            connectsAbove: connectsAbove,
            working: working.contains(plugin.name),
            failure: failures[plugin.name],
            draft: Binding(get: { drafts[plugin.name] ?? PluginDraft() }, set: { drafts[plugin.name] = $0 }),
            turnOn: { turnOn(plugin) },
            turnOff: { turnOff(plugin) },
            save: { values, title in save(plugin, values, title: title) },
            marked: marked == plugin.name)
    }

    /// The plugin `request` asks this screen to show (`RequestAnswer`); `nil` for another.
    static func answers(_ request: AppRequest) -> String? {
        if case let .plugin(name) = RequestAnswer.of(request) { name } else { nil }
    }

    // MARK: - Actions

    /// Installs it with what its draft holds; the draft goes once it is on.
    private func turnOn(_ plugin: Plugin) {
        let values = drafts[plugin.name]?.values ?? PluginValues()
        perform(plugin, .on) {
            let result = await model.installPlugin(plugin.name, values: values)
            if case .success = result { drafts[plugin.name] = nil }
            return result
        }
    }

    private func turnOff(_ plugin: Plugin) {
        perform(plugin, .off) { await model.removePlugin(plugin.name) }
    }

    /// `title`: the field's own, when this save goes with no row left to show a refusal on
    /// (the window-level banner, named for it, rather than this card's own `failures`).
    private func save(_ plugin: Plugin, _ values: PluginValues, title: String? = nil) {
        perform(plugin, .settings, title: title) { await model.setPlugin(plugin.name, values: values) }
    }

    /// Runs `work` for the card, with its spinner up; a failure is said under it — or, with
    /// `title`, on the model's window-level banner instead, since the row that asked for it
    /// is already gone.
    private func perform(_ plugin: Plugin, _ change: PluginChange, title: String? = nil,
                         _ work: @escaping @MainActor () async -> Result<PluginResult, KeryxError>) {
        let name = plugin.name
        working.insert(name)
        failures[name] = nil
        Task {
            if case let .failure(error) = await work() {
                if let title {
                    model.reportSettingSaveFailure(title: title, error: error)
                } else {
                    failures[name] = PluginsWording.failure(error, change, plugin: plugin)
                }
            }
            working.remove(name)
        }
    }
}

/// The web search's model: it is built in, and there only with an OpenAI key.
struct WebSearchSection: View {
    nonisolated static let key = "OPENAI_WEB_SEARCH_MODEL"

    @Environment(AppModel.self) private var model

    var body: some View {
        let config = model.config.value ?? []
        if config.first(where: { $0.key == "OPENAI_API_KEY" })?.set == true {
            Section { ConfigRows(rows: AgentsView.rows(config, [Self.key]), titles: Wording.titles(config), focus: nil) }
        }
    }
}

/// The owner's own voice tools: each by name, any file the next call would refuse and why,
/// and the folder they are in.
package struct OwnToolsSection: View {
    let directory: String

    @Environment(AppModel.self) private var model

    package init(directory: String) {
        self.directory = directory
    }

    package var body: some View {
        Section {
            switch (model.tools.value, model.tools.error) {
            case let (report?, _):
                let own = PluginsWording.ownTools(report, plugins: model.plugins.value)
                if own.tools.isEmpty, own.refused.isEmpty {
                    Text("Ask \(Wording.assistant(model.status.value) ?? "the assistant") on a call to make a tool.")
                        .foregroundStyle(.secondary)
                }
                ForEach(own.tools) { tool in
                    LabeledContent(tool.name) {
                        if tool.needsPin { Text("Needs PIN") }
                    }
                    .help(tool.description)
                }
                ForEach(own.refused) { refused in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(refused.file)
                        Text(PluginsWording.refusal(refused.reason))
                            .font(.callout)
                            .problemStyle(.warning)
                            .textSelection(.enabled)
                        if PluginsWording.refusal(refused.reason) == PluginsWording.couldNotLoad {
                            DetailsDisclosure(refused.reason)
                        }
                    }
                }
            case let (nil, error?):
                ErrorText(error: error)
            case (nil, nil):
                ProgressView().controlSize(.small)
            }
        } header: {
            HStack {
                Text("Your Own Tools")
                Spacer()
                Button("Show in Finder") { Reveal.inFinder(directory) }
                    .controlSize(.small)
            }
        }
    }
}

/// Shows a folder in Finder, or the nearest one above it that exists.
enum Reveal {
    static func inFinder(_ path: String) {
        var url = URL(fileURLWithPath: path)
        while !FileManager.default.fileExists(atPath: url.path), url.pathComponents.count > 1 {
            url.deleteLastPathComponent()
        }
        NSWorkspace.shared.activateFileViewerSelecting([url])
    }
}

/// Keeps the window from starting with a text field of this screen focused: the window's
/// first responder is this empty view, and a field focused as the screen appears is let go.
struct NoInitialFocus: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView { Resting() }
    func updateNSView(_ nsView: NSView, context: Context) {}

    private final class Resting: NSView {
        override var acceptsFirstResponder: Bool { true }

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            guard let window else { return }
            if !window.isVisible { window.initialFirstResponder = self }
            DispatchQueue.main.async { [weak self, weak window] in
                guard let self, let window, let editor = window.firstResponder as? NSTextView, editor.isFieldEditor
                else { return }
                window.makeFirstResponder(self)
            }
        }
    }
}
