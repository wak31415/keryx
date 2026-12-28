import KeryxKit
import SwiftUI

/// Apply Changes, at the top right of the window whenever Keryx must restart to load
/// something: a saved change it has yet to read, or a newer version on disk. A click
/// restarts it; the one question is the one a restart cannot avoid, calls in progress.
struct ApplyChangesButton: View {
    /// Filled, unless the screen below has a filled button of its own.
    var filled = true

    @Environment(AppModel.self) private var model
    @State private var liveCalls: Int?
    @State private var failure: KeryxError?
    @State private var restarting = false

    /// Whether Keryx has something to load that only a restart loads.
    static func needed(_ model: AppModel) -> Bool {
        model.configNeedsRestart || model.status.value.map(AboutSection.pending) == true
    }

    var body: some View {
        if Self.needed(model) || restarting {
            HStack(spacing: 8) {
                if restarting {
                    ProgressView().controlSize(.small)
                }
                Button("Apply Changes") { restart(force: false) }
                    .modifier(Filled(on: filled))
                    .disabled(restarting || model.serviceChange != nil || model.status.value?.service.installed == false)
                    .help("Restarts Keryx so it loads your changes")
            }
            .confirmationDialog(liveCallsTitle, isPresented: Binding(
                get: { liveCalls != nil }, set: { if !$0 { liveCalls = nil } }
            )) {
                Button("Apply Anyway", role: .destructive) { restart(force: true) }
            } message: {
                Text(liveCalls == 1 ? "Applying restarts Keryx, which ends it." : "Applying restarts Keryx, which ends them.")
            }
            .alert(failure?.title ?? "", isPresented: Binding(
                get: { failure != nil }, set: { if !$0 { failure = nil } }
            )) {
                Button("OK") {}
            } message: {
                Text(failure?.message ?? "")
            }
        }
    }

    private var liveCallsTitle: String {
        liveCalls == 1 ? "1 call is in progress." : "\(liveCalls ?? 0) calls are in progress."
    }

    private func restart(force: Bool) {
        restarting = true
        Task {
            let error = await model.restart(force: force)
            restarting = false
            if case let .liveCalls(count) = error {
                liveCalls = count
            } else {
                failure = error
            }
        }
    }
}

private struct Filled: ViewModifier {
    let on: Bool

    func body(content: Content) -> some View {
        if on { content.buttonStyle(.borderedProminent) } else { content.buttonStyle(.bordered) }
    }
}
