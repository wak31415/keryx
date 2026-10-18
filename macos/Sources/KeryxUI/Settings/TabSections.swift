import AppKit
import KeryxKit
import SwiftUI

/// Settings › Approvals' calls: the switch that pauses them (`keryx approvals --disable`,
/// also in the menu bar), and the latest ones, with all of them a click away.
struct ApprovalCallsSection: View {
    @Environment(AppModel.self) private var model
    @State private var pending: Bool?
    @State private var confirmingOff = false
    @State private var failure: KeryxError?
    @State private var showingAll = false

    var body: some View {
        Section("Recent Calls") {
            Toggle(isOn: paused) {
                Text("Pause approval calls")
                if let caption { Text(caption) }
            }
            .disabled(pending != nil)
            if let failure {
                Text(failure.message)
                    .font(.caption)
                    .problemStyle()
                    .textSelection(.enabled)
            }
            if let report = model.approvals.value, !report.entries.isEmpty {
                ForEach(ApprovalWording.requests(report.entries).filter { !$0.standalone }.prefix(5)) {
                    ApprovalRow(request: $0)
                }
                HStack {
                    Spacer()
                    Button("Show All…") { showingAll = true }
                }
            }
        }
        .confirmationDialog("Pause Approval Calls?", isPresented: $confirmingOff) {
            Button("Pause") { write(false) }
        } message: {
            Text(ApprovalCallsWording.offWarning)
        }
        .sheet(isPresented: $showingAll) {
            ApprovalsSheet()
        }
        .task { await model.refresh(.approvals) }
    }

    private var actual: Bool {
        model.approvals.value?.escalationEnabled ?? model.status.value?.approvals.escalationEnabled ?? true
    }

    /// On while paused: the kill switch, said the way round a person reaches for it.
    private var paused: Binding<Bool> {
        Binding {
            !(pending ?? actual)
        } set: { pause in
            if pause { confirmingOff = true } else { write(true) }
        }
    }

    /// "When a Claude Code prompt has waited 5 minutes, at most 4 an hour", once the approvals have
    /// loaded and while the calls are not paused.
    private var caption: String? {
        guard let report = model.approvals.value, !paused.wrappedValue else { return nil }
        let minutes = Int((report.escalateAfterS / 60).rounded())
        let wait = minutes == 1 ? "1 minute" : "\(minutes) minutes"
        return "When a Claude Code prompt has waited \(wait), at most \(report.maxPerHour) an hour"
    }

    private func write(_ on: Bool) {
        pending = on
        failure = nil
        Task {
            failure = await model.setEscalation(enabled: on)
            pending = nil
        }
    }
}

/// Settings › General's memory: the file the assistant keeps between calls, and the way to
/// tell it about yourself (the setup's profile questions).
struct MemorySection: View {
    @Environment(AppModel.self) private var model
    @State private var telling = false

    var body: some View {
        let who = Wording.assistant(model.status.value) ?? "The assistant"
        Section("Memory") {
            LabeledContent("What \(who) remembers") {
                if let memory = model.memory.value, memory.exists {
                    HStack(spacing: 10) {
                        Text((memory.path as NSString).lastPathComponent)
                            .foregroundStyle(.secondary)
                        Button("Reveal in Finder") {
                            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: memory.path)])
                        }
                    }
                } else if model.memory.value != nil {
                    Text("Nothing yet — \(who) starts it after the first call")
                        .foregroundStyle(.secondary)
                } else if let path = model.status.value?.paths.memory {
                    Text((path as NSString).lastPathComponent)
                        .foregroundStyle(.secondary)
                }
            }
            HStack {
                Spacer()
                Button("Tell \(who) About Yourself…") { telling = true }
            }
        }
        .sheet(isPresented: $telling, onDismiss: { Task { await model.refresh(.memory) } }) { ProfileSheet() }
        .task { await model.refresh(.memory) }
    }
}

/// Settings › Advanced's foot: the version running — and the one a restart would load —
/// and the way to the logs.
struct AboutSection: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        if let status = model.status.value {
            Section("About") {
                if let running = status.version.running {
                    LabeledContent("Version") {
                        if status.health.reachable {
                            VStack(alignment: .trailing, spacing: 2) {
                                Text(OverviewWording.version(running))
                                    .help(running)
                                if let pending = AboutSection.pending(status) {
                                    Text(pending)
                                        .font(.callout)
                                        .problemStyle(.warning)
                                        .help(status.version.checkout ?? "")
                                }
                            }
                        } else {
                            // The stamp the last start wrote: it says nothing about now.
                            Text("Last ran \(OverviewWording.version(running))")
                                .foregroundStyle(.secondary)
                                .help(running)
                        }
                    }
                }
                LabeledContent("Logs") {
                    Button("Reveal Logs") {
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: status.paths.logs)])
                    }
                }
            }
        }
    }

    /// "Restart to load …", only while Keryx answers: otherwise the running stamp may be
    /// from a start long ago.
    static func pending(_ status: StatusReport) -> String? {
        guard status.health.reachable, let running = status.version.running, let checkout = status.version.checkout,
              running != checkout else { return nil }
        return "Restart to load \(OverviewWording.version(checkout))"
    }
}
