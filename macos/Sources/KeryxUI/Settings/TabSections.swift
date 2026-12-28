import AppKit
import KeryxKit
import SwiftUI

/// Settings › Approvals' one switch: whether Keryx rings about a Claude Code prompt left
/// waiting (`AppModel.setApprovalCalls`, also in the menu bar).
struct ApprovalCallsSwitch: View {
    /// The setting it stands for, beside the kill switch.
    static let key = "APPROVALS_ENABLED"

    @Environment(AppModel.self) private var model
    @State private var pending: Bool?
    @State private var failure: KeryxError?

    var body: some View {
        Section {
            Toggle(isOn: Binding { pending ?? model.approvalCalls } set: { write($0) }) {
                Text("Call me when Claude Code is waiting")
                if let failure {
                    Text(failure.message)
                        .problemStyle()
                        .textSelection(.enabled)
                }
            }
            .help("Turning this on adds a hook to Claude Code's settings")
            .disabled(pending != nil)
            .id(Self.key)
        }
    }

    private func write(_ on: Bool) {
        pending = on
        failure = nil
        Task {
            failure = await model.setApprovalCalls(on)
            pending = nil
        }
    }
}

/// Settings › Approvals' latest prompts, with all of them a click away.
struct RecentApprovalsSection: View {
    @Environment(AppModel.self) private var model
    @State private var showingAll = false

    var body: some View {
        let requests = ApprovalWording.requests(model.approvals.value?.entries ?? [])
        Group {
            if !requests.isEmpty {
                Section("Recent") {
                    ForEach(requests.prefix(5)) { ApprovalRow(request: $0) }
                    if requests.count > 5 {
                        Button("Show All…") { showingAll = true }
                    }
                }
            }
        }
        .sheet(isPresented: $showingAll) {
            ApprovalsSheet()
        }
        .task { await model.refresh(.approvals) }
    }
}

/// Settings › General's memory: the file the assistant keeps between calls, and the way to
/// tell it about yourself (the setup's profile questions).
struct MemorySection: View {
    @Environment(AppModel.self) private var model
    @State private var telling = false

    var body: some View {
        let who = Wording.assistant(model.status.value) ?? "the assistant"
        Section {
            LabeledContent("Memory") {
                HStack(spacing: 8) {
                    if let memory = model.memory.value, memory.exists {
                        Button("Show in Finder") {
                            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: memory.path)])
                        }
                    }
                    Button("Tell \(who) About Yourself…") { telling = true }
                }
            }
            .help("What \(who) remembers between calls")
        }
        .sheet(isPresented: $telling, onDismiss: { Task { await model.refresh(.memory) } }) { ProfileSheet() }
        .task { await model.refresh(.memory) }
    }
}

/// Settings › Advanced's foot: the version, and the way to the logs.
struct AboutSection: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        if let status = model.status.value {
            Section("About") {
                // While Keryx is stopped the running stamp is from a start long ago.
                if let version = status.health.reachable ? status.version.running
                    : status.version.checkout ?? status.version.running {
                    LabeledContent("Version", value: OverviewWording.shortVersion(version))
                        .help(OverviewWording.version(version))
                }
                LabeledContent("Logs") {
                    Button("Show in Finder") {
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: status.paths.logs)])
                    }
                }
            }
        }
    }

    /// Whether a restart would load another version, asked only while Keryx answers:
    /// otherwise the running stamp may be from a start long ago.
    static func pending(_ status: StatusReport) -> Bool {
        guard status.health.reachable, let running = status.version.running,
              let checkout = status.version.checkout else { return false }
        return running != checkout
    }
}
