import AppKit
import KeryxKit
import SwiftUI

/// The first section of the window: whether Keryx is answering calls, what needs the
/// owner — a few plain sentences, each a click from the place that fixes it — and the
/// latest sessions.
public struct OverviewView: View {
    @Environment(AppModel.self) private var model
    /// The restart's question, asked from the status card or from a message.
    @State private var confirmingRestart = false

    public init() {}

    public var body: some View {
        StateView(model.status, section: "Overview", retry: { Task { await model.refresh(.status) } }) { status in
            Form {
                ServiceSection(status: status, confirmingRestart: $confirmingRestart)
                MessagesSection(status: status) { confirmingRestart = true }
                RecentSessionsSection()
            }
            .formStyle(.grouped)
        }
        .task {
            // The status and the doctor are already polled; these are read here — the
            // settings for the titles doctor's details are said in.
            await model.refresh(.service)
            if model.tasks.value == nil { await model.refresh(.tasks) }
            if model.config.value == nil { await model.refresh(.config) }
            // What the checks' buttons say: a PIN to set or change, a tunnel to install, a
            // plugin's and an account's names.
            await model.refresh(.pin, .phoneTunnel, .integrations, .plugins)
        }
    }
}

// MARK: - Keryx

private struct ServiceSection: View {
    let status: StatusReport

    @Binding var confirmingRestart: Bool

    @Environment(AppModel.self) private var model
    @State private var liveCalls: Int?
    @State private var failure: KeryxError?
    @State private var restarting = false

    var body: some View {
        Section {
            HStack(spacing: 12) {
                KeryxMark(mode: status.tasks.running > 0 ? .working : .idle)
                    .frame(width: 40, height: 40)
                VStack(alignment: .leading, spacing: 2) {
                    Text(headline)
                        .font(.title3.weight(.semibold))
                    Text(byline)
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
            }
            .padding(.vertical, 4)

            LabeledContent("Answering calls") {
                let line = answering
                HStack(spacing: 10) {
                    VStack(alignment: .trailing, spacing: 2) {
                        HStack(spacing: 6) {
                            if line.busy {
                                ProgressView().controlSize(.small)
                            } else {
                                StatusDot(line.tone)
                            }
                            Text(line.text)
                        }
                        .help(line.help)
                        if let hint = line.hint {
                            Text(hint)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .multilineTextAlignment(.trailing)
                                .textSelection(.enabled)
                        }
                        if let details = line.details {
                            DetailsDisclosure(details)
                                .frame(maxWidth: 320)
                        }
                    }
                    if line.offersStart {
                        Button("Start") { start() }
                            .disabled(model.serviceChange != nil || model.finishingPreviousStop)
                            .help("Starts Keryx answering calls")
                    }
                }
            }

            LabeledContent("Calls in progress") {
                if status.health.reachable {
                    Text(calls)
                } else {
                    Text("Not reachable").foregroundStyle(.secondary)
                }
            }

            if !status.tasks.ok || status.tasks.running + status.tasks.unreported > 0 {
                LabeledContent("Sessions") {
                    Text(sessions)
                }
            }

            if status.restart.state == "failed" {
                LabeledContent("Last restart") {
                    VStack(alignment: .trailing, spacing: 2) {
                        HStack(spacing: 6) {
                            StatusDot(.error)
                            Text("Failed")
                        }
                        if let reason = status.restart.failure, !reason.isEmpty {
                            Text(Wording.sentence(reason))
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .multilineTextAlignment(.trailing)
                                .textSelection(.enabled)
                        }
                    }
                }
            }

            HStack {
                if restarting {
                    ProgressView().controlSize(.small)
                    Text("Restarting…").foregroundStyle(.secondary)
                }
                Spacer()
                Button("Restart…") { confirmingRestart = true }
                    .disabled(restarting || model.serviceChange != nil || !status.service.installed)
            }
        }
        .confirmationDialog("Restart Keryx?", isPresented: $confirmingRestart) {
            Button("Restart") { restart(force: false) }
        } message: {
            Text(OverviewWording.restartMessage)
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

    private var headline: String {
        status.health.reachable ? "Keryx is answering calls" : model.menuState.headline
    }

    /// "Lyra · Claude": the assistant, and the agent it sends work to.
    private var byline: String {
        [status.assistant.name, Wording.agent(status.agents.default)]
            .filter { !$0.isEmpty }.joined(separator: " · ")
    }

    /// Whether Keryx answers calls, in a word (`ServiceWording.answering`).
    private var answering: ServiceWording.Answering {
        ServiceWording.answering(status, step: model.answeringStep, change: model.serviceChange,
                                 failure: model.startFailure, finishingStop: model.finishingPreviousStop)
    }

    /// Start: the fallback when Keryx should be answering and isn't. The app starts it by
    /// itself, so this asks nothing first; it goes the one way the app starts Keryx
    /// (`startAnswering`), joining a start already under way.
    private func start() {
        Task {
            if case let .failure(error) = await model.startAnswering() { failure = error }
        }
    }

    private var calls: String {
        switch status.health.liveSessions ?? 0 {
        case 0: "None"
        case let count: "\(count)"
        }
    }

    private var sessions: String {
        let tasks = status.tasks
        guard tasks.ok else { return "Unknown" }
        var parts: [String] = []
        if tasks.running > 0 { parts.append("\(tasks.running) running") }
        if tasks.unreported > 0 { parts.append("\(tasks.unreported) not yet told") }
        return parts.joined(separator: " · ")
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

// MARK: - Needs your attention

/// What needs the owner (`OverviewMessages`), each sentence a button to where it is fixed;
/// "Keryx is set up" when nothing does.
private struct MessagesSection: View {
    let status: StatusReport
    let restart: () -> Void

    @Environment(AppModel.self) private var model
    @State private var working = false
    @State private var failure: KeryxError?

    var body: some View {
        Section("Needs Your Attention") {
            if let doctor = model.doctor.value {
                let messages = OverviewMessages.of(doctor, status: status, context: SetupContext(model),
                                                   assistant: Wording.assistant(status))
                if messages.isEmpty {
                    Label {
                        Text("Nothing — Keryx is set up")
                    } icon: {
                        Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                    }
                }
                ForEach(messages) { message in
                    if let title = OverviewMessages.button(message.action) {
                        LabeledContent {
                            Button(title) { run(message.action) }
                                .disabled(working || (message.action == .start && model.serviceChange != nil))
                        } label: {
                            label(message)
                        }
                    } else {
                        // The sentence is the way there, as in System Settings.
                        Button { run(message.action) } label: {
                            HStack {
                                label(message)
                                Spacer()
                                Image(systemName: "chevron.right").foregroundStyle(.tertiary)
                            }
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                    }
                }
            } else if let error = model.doctor.error, !model.doctor.isLoading {
                LabeledContent {
                    Button("Try Again") { Task { await model.refresh(.doctor) } }
                } label: {
                    Text(error.title(loading: "Setup"))
                    Text(error.message).textSelection(.enabled)
                }
            } else {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("Checking setup…").foregroundStyle(.secondary)
                }
            }
        }
        .errorAlert($failure)
    }

    private func label(_ message: OverviewMessage) -> some View {
        Label {
            Text(message.text)
        } icon: {
            Image(systemName: "exclamationmark.circle.fill").foregroundStyle(.orange)
        }
    }

    private func run(_ action: OverviewMessage.Action) {
        switch action {
        case let .request(request):
            model.request(request)
        case .restart:
            restart()
        case .start:
            Task { if case let .failure(error) = await model.startAnswering() { failure = error } }
        case .fixPermissions:
            working = true
            Task {
                failure = await model.fixPermissions()
                working = false
            }
        }
    }
}

// MARK: - Recent sessions

/// The latest three sessions, each opening on Sessions.
private struct RecentSessionsSection: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        if let tasks = model.tasks.value, !tasks.isEmpty {
            Section {
                ForEach(tasks.prefix(3)) { task in
                    Button {
                        model.selectedTaskID = task.id
                        model.selection = .sessions
                    } label: {
                        SessionRow(task: task)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            } header: {
                HStack {
                    Text("Recent Sessions")
                    Spacer()
                    Button("Show All") { model.selection = .sessions }
                        .buttonStyle(.link)
                        .font(.callout)
                }
            }
        }
    }
}

/// The checklist in the wizard's words, where the doctor's would be a second vocabulary for
/// the same thing: answering calls, the Twilio account, the address for calls, the tunnel, and
/// "this Mac" for "this machine".
enum ChecklistWording {
    static func title(_ check: DoctorCheck) -> String {
        switch check.name {
        case "Twilio credentials": "Twilio Account"
        case "PUBLIC_HOST": "Address for Calls"
        case "tunnel": "Cloudflare Tunnel"
        default: CheckWording.title(check.displayTitle)
        }
    }

    /// What was found, said plainly where the wizard says it; anything else as the doctor
    /// says it, "this machine" said as "this Mac". The "background process" check's own
    /// two ways to fail (`missing`: never installed; `failed`: installed, not running) are wording, never a unit's name — `CheckWording.detail` is what reads
    /// the raw detail and strips it, keeping the full original behind Show Details, so
    /// that stays true here too rather than being duplicated or short-circuited.
    static func detail(_ check: DoctorCheck) -> String {
        if !check.ok {
            switch check.name {
            case "Twilio credentials" where check.state == "missing": return "Not connected"
            case "PUBLIC_HOST" where check.state == "missing": return "Not set"
            case "tunnel" where check.detail.contains("not installed"): return "Not installed"
            default: break
            }
        }
        return check.detail.replacingOccurrences(of: "this machine", with: "this Mac")
    }
}

/// What turning the approval calls off is said to mean, in the Overview and the menu alike.
enum ApprovalCallsWording {
    static let offWarning = "Keryx won't ring you about Claude Code prompts until you turn this back on."
}

/// A request in the Overview: what last happened to it, what it was, and when.
struct ApprovalRow: View {
    let request: ApprovalWording.Request

    var body: some View {
        let title = request.outcome
        let detail = request.summary
        LabeledContent {
            Text(ApprovalWording.time(request.latest.ts))
                .monospacedDigit()
        } label: {
            HStack(spacing: 6) {
                Text(title)
                    .layoutPriority(1)
                if let detail {
                    Text(detail)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.tail)
                        .help(detail)
                }
            }
        }
    }
}

/// How the approval audit's events read in the app.
enum ApprovalWording {
    /// A title for the event, and the detail beside it: what `keryx approvals --json` puts in
    /// `what` — the request's summary (a command, a question), else a reason or an answer —
    /// as the session wrote it.
    static func describe(_ entry: ApprovalEntry) -> (String, String?) {
        (title(entry.event), detail(entry.what.trimmingCharacters(in: .whitespaces)))
    }

    /// The broker's audit events (`keryx/approvals/broker.py`), in words. An event this build
    /// does not know is shown as its name, humanised.
    static func title(_ event: String) -> String {
        switch event {
        case "started": "Started listening for prompts"
        case "raised": "Claude Code asked"
        case "escalated": "Called you"
        case "escalation_skipped": "Didn't call"
        case "escalation_failed": "Call failed"
        case "armed": "Read out the choices"
        case "keypad_unrecognised": "Key not recognised"
        case "settled": "Settled"
        case "verdict_discarded": "Answer came too late"
        case "resolve_fallback": "Answered at the keyboard"
        case "resolve_unmatched": "Answer matched nothing"
        default: Wording.capitalised(event.replacingOccurrences(of: "_", with: " "))
        }
    }

    private static func detail(_ what: String) -> String? {
        what.isEmpty ? nil : what
    }

    /// One prompt Claude Code raised, and everything that happened to it.
    struct Request: Identifiable, Equatable {
        let id: String
        /// Its events, newest first; never empty.
        let events: [ApprovalEntry]

        var latest: ApprovalEntry { events[0] }

        /// What happened to it, in a few words: its last event before it was settled —
        /// "Settled" alone says nothing about how.
        var outcome: String {
            ApprovalWording.title((events.first { $0.event != "settled" } ?? latest).event)
        }

        /// Not a prompt: the broker starting, and the like.
        var standalone: Bool { id.hasPrefix("event-") }

        /// What it was about: the request's summary, as its first event carries it.
        var summary: String? {
            events.last { !$0.what.trimmingCharacters(in: .whitespaces).isEmpty }?.what
        }
    }

    /// The audit's events (oldest first) gathered by request, the request with the newest
    /// event first. An event that belongs to no request (the broker starting) stands alone.
    static func requests(_ entries: [ApprovalEntry]) -> [Request] {
        var order: [String] = []
        var events: [String: [ApprovalEntry]] = [:]
        for (index, entry) in entries.enumerated() {
            let id = key(entry.requestId) ?? "event-\(index)"
            if let at = order.firstIndex(of: id) { order.remove(at: at) }
            order.append(id)
            events[id, default: []].append(entry)
        }
        return order.reversed().map { Request(id: $0, events: (events[$0] ?? []).reversed()) }
    }

    private static func key(_ requestId: JSONValue?) -> String? {
        switch requestId {
        case nil, .null?: nil
        case let value?: "request-" + value.displayText
        }
    }

    /// The entry's time: the time alone today, else the date and time.
    static func time(_ ts: String, now: Date = .now) -> String {
        guard let date = date(ts) else { return ts }
        if Calendar.current.isDate(date, inSameDayAs: now) {
            return date.formatted(date: .omitted, time: .shortened)
        }
        return date.formatted(.dateTime.month(.abbreviated).day().hour().minute())
    }

    /// Parsed with the decoder every CLI document is read with, so the formats agree.
    static func date(_ ts: String) -> Date? {
        guard let data = try? JSONEncoder().encode(ts) else { return nil }
        return try? JSON.decoder.decode(Date.self, from: data)
    }
}

