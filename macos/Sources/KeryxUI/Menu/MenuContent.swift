import AppKit
import KeryxKit
import SwiftUI

/// What the menu's items do outside KeryxUI: the app opens its windows and quits.
public struct MenuActions {
    public var openWindow: () -> Void
    public var openSession: (Int) -> Void
    public var quit: () -> Void
    /// Opens the setup wizard, every frame prefilled (review).
    public var openSetup: () -> Void

    public init(openWindow: @escaping () -> Void, openSession: @escaping (Int) -> Void,
                quit: @escaping () -> Void, openSetup: @escaping () -> Void = {}) {
        self.openWindow = openWindow
        self.openSession = openSession
        self.quit = quit
        self.openSetup = openSetup
    }
}

/// The menu bar menu, for `.menuBarExtraStyle(.menu)`: only text, buttons, toggles,
/// dividers and sections, which is all an `NSMenu` can show.
public struct MenuContent: View {
    /// How many sessions the menu lists, and how long each item may be.
    static let sessionLimit = 3
    static let titleLimit = 40

    @Environment(AppModel.self) private var model
    private let actions: MenuActions

    public init(actions: MenuActions) {
        self.actions = actions
    }

    public var body: some View {
        Text(Self.stateLine(model.menuState, status: model.status.value))
        if localModelStopped { Text("Local model is stopped") }
        if let download { Text(download) }

        if !sessions.isEmpty {
            Divider()
            ForEach(sessions) { task in
                Button(Self.title(task)) { actions.openSession(task.id) }
            }
        }

        Divider()

        Button("Open Keryx") { actions.openWindow() }
            .keyboardShortcut("o")
        Button("Run Setup Wizard…") { actions.openSetup() }
        Button("Restart Keryx…") { MenuAlerts.restart(model: model) }
            .disabled(model.client == nil || model.status.value?.service.installed != true)
        Toggle("Call Me When Claude Code Is Waiting", isOn: approvalCalls)
            .disabled(model.status.value == nil)

        Divider()

        Button("Settings…") { Self.openSettings(model, open: actions.openWindow) }
            .keyboardShortcut(",")
        Button("Quit Keryx") { actions.quit() }
            .keyboardShortcut("q")
    }

    /// Whether Keryx is running, stopped or missing. Results waiting to be told are in the
    /// list under it, not the state itself.
    static func stateLine(_ state: MenuState, status: StatusReport?) -> String {
        if case .attention = state, let status, status.storage.ok, status.restart.state != "failed",
           status.health.reachable || status.service.active {
            return MenuState.idle.headline
        }
        return state.headline
    }

    /// Sessions running, then those finished but not yet told, newest first.
    private var sessions: [TaskItem] {
        let tasks = model.tasks.value ?? []
        let live = tasks.filter { $0.status == .running }
        let untold = tasks.filter { $0.status != .running && $0.told == false }
        return Array((live + untold).prefix(Self.sessionLimit))
    }

    /// "Track down why the approval hook…".
    static func title(_ task: TaskItem) -> String {
        Wording.truncated(Wording.capitalised(task.description), to: titleLimit)
    }

    /// Sessions run on the model on this Mac, and its server does not answer.
    private var localModelStopped: Bool {
        guard let servers = model.models.value?.servers, servers.localAgent.enabled,
              servers.localAgent.model != nil else { return false }
        return !servers.llm.reachable
    }

    /// "Downloading Gemma 4 12B — 42%" while a download runs, "Stopping the download…"
    /// while one stops.
    private var download: String? {
        guard let current = model.downloads.current else { return nil }
        let title = model.models.value?.models.first { $0.name == current.name }?.title ?? current.name
        switch current.phase {
        case let .running(done, total):
            guard total > 0 else { return "Downloading \(title)" }
            let percent = Int((Double(done) / Double(total) * 100).rounded(.down))
            return "Downloading \(title) — \(percent)%"
        case .cancelling:
            return "Stopping the download…"
        case .failed, .finished:
            return nil
        }
    }

    private var approvalCalls: Binding<Bool> {
        Binding {
            model.approvalCalls
        } set: { on in
            Task {
                if let error = await model.setApprovalCalls(on) { MenuAlerts.show(error) }
            }
        }
    }
}

/// The menu's dialogs, where there is no window to hold one: the restart's confirmation (and,
/// when calls are in progress, a second one), and errors, as app-modal alerts.
@MainActor enum MenuAlerts {
    static func restart(model: AppModel) {
        NSApp.activate()
        let confirm = NSAlert()
        confirm.messageText = "Restart Keryx?"
        confirm.informativeText = OverviewWording.restartMessage
        confirm.addButton(withTitle: "Restart")
        confirm.addButton(withTitle: "Cancel")
        guard confirm.runModal() == .alertFirstButtonReturn else { return }
        Task {
            switch await model.restart(force: false) {
            case nil:
                return
            case let .liveCalls(count):
                let anyway = NSAlert()
                anyway.messageText = count == 1 ? "1 call is in progress." : "\(count) calls are in progress."
                anyway.informativeText = count == 1 ? "Restarting ends it." : "Restarting ends them."
                anyway.addButton(withTitle: "Restart Anyway").hasDestructiveAction = true
                anyway.addButton(withTitle: "Cancel")
                guard anyway.runModal() == .alertFirstButtonReturn else { return }
                if let error = await model.restart(force: true) { show(error) }
            case let error?:
                show(error)
            }
        }
    }

    static func show(_ error: KeryxError) {
        NSApp.activate()
        let alert = NSAlert()
        alert.messageText = error.title
        alert.informativeText = error.message
        alert.runModal()
    }
}

extension MenuContent {
    /// Settings…: the main window, on Settings › General — the app has no settings window
    /// of its own.
    static func openSettings(_ model: AppModel, open: () -> Void) {
        model.request(.settings(.general))
        open()
    }
}
