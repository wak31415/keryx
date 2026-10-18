import KeryxKit
import SwiftUI

/// The row at the top of Configuration once a change is saved that the running service has
/// yet to load: the same restart, with the same two confirmations, as the Overview's.
struct RestartBanner: View {
    @State private var confirming = false

    var body: some View {
        Section {
            LabeledContent {
                RestartControl(confirming: $confirming,
                               message: "Keryx restarts with your changes and comes back in a few seconds.")
            } label: {
                Label {
                    Text("Restart Keryx to apply your changes")
                } icon: {
                    Image(systemName: "arrow.clockwise").foregroundStyle(.orange)
                }
            }
        }
    }
}

/// Restart…: asked first (`message`), then again when calls are in progress, and off while
/// one runs, while Keryx is starting or stopping, and without the service installed.
/// `confirming` is the first question, so something else can ask it (an Overview message).
struct RestartControl: View {
    @Binding var confirming: Bool
    let message: String

    @Environment(AppModel.self) private var model
    @State private var liveCalls: Int?
    @State private var failure: KeryxError?
    @State private var restarting = false

    var body: some View {
        HStack(spacing: 8) {
            if restarting {
                ProgressView().controlSize(.small)
                Text("Restarting…").foregroundStyle(.secondary)
            }
            Button("Restart…") { confirming = true }
                .disabled(restarting || model.serviceChange != nil || model.status.value?.service.installed == false)
        }
        .confirmationDialog("Restart Keryx?", isPresented: $confirming) {
            Button("Restart") { restart(force: false) }
        } message: {
            Text(message)
        }
        .confirmationDialog(liveCallsTitle, isPresented: Binding(
            get: { liveCalls != nil }, set: { if !$0 { liveCalls = nil } }
        )) {
            Button("Restart Anyway", role: .destructive) { restart(force: true) }
        } message: {
            Text(liveCalls == 1 ? "Restarting ends it." : "Restarting ends them.")
        }
        .alert(failure?.title ?? "", isPresented: Binding(
            get: { failure != nil }, set: { if !$0 { failure = nil } }
        )) {
            Button("OK") {}
        } message: {
            Text(failure?.message ?? "")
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
