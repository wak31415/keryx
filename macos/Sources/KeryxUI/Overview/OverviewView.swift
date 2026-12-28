import AppKit
import KeryxKit
import SwiftUI

/// The first section of the window: whether Keryx is answering calls, what needs the
/// owner (a few plain sentences, each a click from the place that fixes it) and the latest
/// sessions.
public struct OverviewView: View {
    @Environment(AppModel.self) private var model
    /// The restart's question.
    @State private var confirmingRestart = false

    public init() {}

    public var body: some View {
        StateView(model.status, section: "Overview", retry: { Task { await model.refresh(.status) } }) { status in
            Form {
                ServiceSection(status: status, confirmingRestart: $confirmingRestart)
                MessagesSection(status: status)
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

/// Whether Keryx is answering calls, and the one button that goes with it: Start while it
/// should be and isn't, else Restart….
private struct ServiceSection: View {
    let status: StatusReport

    @Binding var confirmingRestart: Bool

    @Environment(AppModel.self) private var model
    @State private var failure: KeryxError?

    var body: some View {
        let state = ServiceWording.answering(status, step: model.answeringStep, change: model.serviceChange,
                                             failure: model.startFailure, finishingStop: model.finishingPreviousStop)
        Section {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    if state.busy {
                        ProgressView().controlSize(.small)
                    } else {
                        StatusDot(state.tone)
                    }
                    Text(state.text)
                        .font(.title3.weight(.semibold))
                    if let calls {
                        Text(calls).foregroundStyle(.secondary)
                    }
                    Spacer()
                    if state.offersStart {
                        Button("Start") { start() }
                            .disabled(model.serviceChange != nil || model.finishingPreviousStop)
                    } else if status.service.installed {
                        RestartControl(confirming: $confirmingRestart, message: OverviewWording.restartMessage)
                    }
                }
                if let hint = state.hint {
                    Text(hint)
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                }
                if let details = state.details {
                    DetailsDisclosure(details)
                }
            }
            .padding(.vertical, 4)

            if status.restart.state == "failed" {
                Label {
                    Text("The last restart failed")
                    if let reason = status.restart.failure, !reason.isEmpty {
                        Text(Wording.sentence(reason))
                            .foregroundStyle(.secondary)
                            .textSelection(.enabled)
                    }
                } icon: {
                    Image(systemName: "exclamationmark.circle.fill").foregroundStyle(.red)
                }
            }
        }
        .errorAlert($failure)
    }

    /// Said only while there is one.
    private var calls: String? {
        switch status.health.liveSessions ?? 0 {
        case 0: nil
        case 1: "1 call in progress"
        case let count: "\(count) calls in progress"
        }
    }

    /// Start: the fallback when Keryx should be answering and isn't. The app starts it by
    /// itself, so this asks nothing first; it goes the one way the app starts Keryx
    /// (`startAnswering`), joining a start already under way.
    private func start() {
        Task {
            if case let .failure(error) = await model.startAnswering() { failure = error }
        }
    }
}

// MARK: - Needs your attention

/// What needs the owner (`OverviewMessages`), each sentence a button to where it is fixed;
/// no section when nothing does.
private struct MessagesSection: View {
    let status: StatusReport

    @Environment(AppModel.self) private var model
    @State private var working = false
    @State private var failure: KeryxError?

    var body: some View {
        let messages = OverviewMessages.of(model.doctor.value, status: status, context: SetupContext(model),
                                           assistant: Wording.assistant(status))
        Group {
            if !messages.isEmpty {
                Section("Needs Attention") {
                    ForEach(messages) { message in
                        if message.action == .fixPermissions {
                            LabeledContent {
                                Button("Fix") { run(message.action) }
                                    .disabled(working)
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
                }
            } else if let error = model.doctor.error, model.doctor.value == nil, !model.doctor.isLoading {
                Section("Needs Attention") {
                    LabeledContent {
                        Button("Try Again") { Task { await model.refresh(.doctor) } }
                    } label: {
                        Text(error.title(loading: "Setup"))
                        Text(error.message).textSelection(.enabled)
                    }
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

/// A request in Settings › Approvals: what last happened to it, what it was, and when.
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

        /// What it was about: the request's summary, as its first event carries it.
        var summary: String? {
            events.last { !$0.what.trimmingCharacters(in: .whitespaces).isEmpty }?.what
        }
    }

    /// The audit's events (oldest first) gathered by request, the request with the newest
    /// event first. An event that belongs to no request (the broker starting) is no prompt,
    /// and left out.
    static func requests(_ entries: [ApprovalEntry]) -> [Request] {
        var order: [String] = []
        var events: [String: [ApprovalEntry]] = [:]
        for entry in entries {
            guard let id = key(entry.requestId) else { continue }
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

