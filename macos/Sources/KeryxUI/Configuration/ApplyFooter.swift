import KeryxKit
import SwiftUI

/// One of the footer's buttons, and what it does.
struct FooterButton {
    let title: String
    var enabled = true
    let action: () -> Void
}

/// What the footer of Settings › Voice and Agents says, and its buttons: a choice to apply,
/// one being applied step by step, or one that didn't work.
struct FooterContent {
    enum Phase {
        /// What Apply does, or why it can't yet.
        case pending(sentence: String)
        /// Applying: every step of the run, the one under way with its bytes so far when it
        /// downloads; or asked to stop, and not yet stopped.
        case running(steps: [RunStep], progress: (done: Int64, total: Int64?)?, stopping: Bool)
        /// Why it didn't work, in a sentence under `title`, what the CLI added under Show
        /// Details; `guidance`, a refusal that is a step to take first rather than an error.
        case failed(title: String?, failure: StreamFailure, guidance: Bool)
    }

    var phase: Phase
    /// Revert, or Dismiss where nothing was picked.
    var back: FooterButton?
    /// Apply, Try Again, or the step a refusal asks for: the default button.
    var primary: FooterButton?
    /// Cancel, where the run under way can be stopped.
    var cancel: (() -> Void)?
}

/// A refusal said as the step to take first, with the button that takes it.
struct Guidance {
    let title: String
    let message: String
    var primary: FooterButton?
}

extension View {
    /// `footer` under this view, which takes the height left.
    func pinnedFooter(@ViewBuilder _ footer: () -> some View) -> some View {
        VStack(spacing: 0) {
            self
            footer()
        }
    }
}

/// The footer pinned to the foot of Settings › Voice and Agents while a choice waits to be
/// applied, is being applied, or failed to be: a bar under a divider, as a window's own.
struct ApplyFooter: View {
    let content: FooterContent
    /// Keryx's paths, so a log the failure names can be offered (`RunLog`).
    var paths: Paths?

    var body: some View {
        VStack(spacing: 0) {
            Divider()
            phase
                .padding(.horizontal, 20)
                .padding(.vertical, 12)
        }
        .background(.bar)
        .preference(key: FooterApplies.self, value: content.primary != nil)
    }

    @ViewBuilder private var phase: some View {
        switch content.phase {
        case let .pending(sentence):
            HStack(spacing: 16) {
                Text(sentence)
                    // Bounded, never fixedSize: measured narrow, a fixed-size wrap asked for
                    // more height than the window and pushed the whole window off-screen.
                    .lineLimit(4)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .textSelection(.enabled)
                buttons
            }
        case let .running(steps, progress, stopping):
            running(steps, progress: progress, stopping: stopping)
        case let .failed(title, failure, guidance):
            HStack(alignment: .bottom, spacing: 16) {
                failed(title, failure: failure, guidance: guidance)
                    .frame(maxWidth: .infinity, alignment: .leading)
                buttons
            }
        }
    }

    private var buttons: some View {
        HStack(spacing: 8) {
            if let back = content.back {
                Button(back.title, action: back.action)
                    .disabled(!back.enabled)
            }
            if let primary = content.primary {
                Button(primary.title, action: primary.action)
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(!primary.enabled)
            }
        }
        .fixedSize()
    }

    private func running(_ steps: [RunStep], progress: (done: Int64, total: Int64?)?, stopping: Bool) -> some View {
        let fraction = progress.flatMap { sizes in
            sizes.total.flatMap { $0 > 0 ? Double(sizes.done) / Double($0) : nil }
        }
        let bar = StepBar(steps.map(\.state), fraction: fraction)
        let title = stopping ? "Stopping…" : bar.current.map { steps[$0].title } ?? "Finishing…"
        let sizes = stopping ? nil : progress.flatMap { RunSteps.sizes(done: $0.done, total: $0.total) }
        return VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(title)
                    .lineLimit(1)
                if let sizes {
                    Text(sizes)
                        .foregroundStyle(.secondary)
                        .monospacedDigit()
                        .lineLimit(1)
                }
                Spacer(minLength: 8)
                if let position = bar.position {
                    Text(position)
                        .foregroundStyle(.secondary)
                        .monospacedDigit()
                }
            }
            HStack(spacing: 12) {
                SegmentedBar(bar: bar)
                if let cancel = content.cancel {
                    Button("Cancel", action: cancel)
                        .disabled(stopping)
                }
            }
        }
    }

    private func failed(_ title: String?, failure: StreamFailure, guidance: Bool) -> some View {
        let said = RunLog.split(failure.message)
        let detail = failure.detail.map(RunLog.split)
        let log = (said.log ?? detail?.log).flatMap { RunLog.file($0, paths: paths) }
        let more = detail?.text ?? ""
        return Label {
            VStack(alignment: .leading, spacing: 4) {
                if let title { Text(title) }
                Text(Wording.sentence(said.text))
                    .foregroundStyle(title == nil ? .primary : .secondary)
                    .lineLimit(4)
                    .textSelection(.enabled)
                if !more.isEmpty {
                    DetailsDisclosure(more, log: log)
                } else if let log {
                    Button("Show Log") { RunLog.show(log) }
                        .help("Shows the log in the Finder")
                }
            }
        } icon: {
            if guidance {
                Image(systemName: "info.circle.fill").foregroundStyle(.tint)
            } else {
                Image(systemName: "xmark.octagon.fill").foregroundStyle(.red)
                    .accessibilityLabel("Failed")
            }
        }
    }
}

/// Whether the footer shown has the window's one filled button, which leaves the toolbar's
/// Apply Changes plain.
struct FooterApplies: PreferenceKey {
    static let defaultValue = false
    static func reduce(value: inout Bool, nextValue: () -> Bool) { value = value || nextValue() }
}

/// A run's steps as one bar: a segment per step, the done ones in the accent colour, the
/// one under way filling as it goes (or moving, when it can't say how far), the rest empty.
struct SegmentedBar: View {
    let bar: StepBar

    var body: some View {
        HStack(spacing: 3) {
            ForEach(Array(bar.segments.enumerated()), id: \.offset) { _, segment in
                Capsule()
                    .fill(.quaternary)
                    .overlay(alignment: .leading) { fill(segment) }
                    .clipShape(Capsule())
            }
        }
        .frame(height: 6)
        .accessibilityElement()
        .accessibilityLabel("Progress")
        .accessibilityValue(bar.position ?? "")
    }

    @ViewBuilder private func fill(_ segment: StepBar.Segment) -> some View {
        switch segment {
        case .done:
            Capsule().fill(Color.accentColor)
        case .failed:
            Capsule().fill(Color.red)
        case .pending:
            EmptyView()
        case let .current(fraction?):
            GeometryReader { space in
                Capsule().fill(Color.accentColor).frame(width: space.size.width * fraction)
            }
        case .current(nil):
            Capsule().fill(Color.accentColor)
                .phaseAnimator([0.3, 0.75]) { view, opacity in view.opacity(opacity) } animation: { _ in
                    .easeInOut(duration: 0.8)
                }
        }
    }
}

/// The footers the two tabs build.
@MainActor enum Footers {
    /// A choice to apply: Revert, and Apply once it can run (the sentence says why not).
    static func pending(_ sentence: String, canApply: Bool, revert: @escaping () -> Void,
                        apply: @escaping () -> Void) -> FooterContent {
        FooterContent(phase: .pending(sentence: sentence), back: FooterButton(title: "Revert", action: revert),
                      primary: FooterButton(title: "Apply", enabled: canApply, action: apply))
    }

    /// Applying a choice that is one quick step (`title`), which can't be stopped.
    static func saving(_ title: String) -> FooterContent {
        FooterContent(phase: .running(steps: [RunStep(id: "save", title: title, state: .current)], progress: nil,
                                      stopping: false))
    }

    /// `pending` that didn't work: why, Revert, and Try Again (its Apply).
    static func failed(_ failure: StreamFailure, from pending: FooterContent) -> FooterContent {
        FooterContent(phase: .failed(title: nil, failure: failure, guidance: false), back: pending.back,
                      primary: pending.primary.map { FooterButton(title: "Try Again", action: $0.action) })
    }

    /// A run of its own on the tab (a download, a server started): its steps while it runs,
    /// with Cancel; once it failed, why (or the step a refusal asks for, `guidance`), with
    /// Dismiss and `retry`; nothing before it ran or once it worked.
    static func run<Done>(_ run: StreamRun<Done>, order: RunSteps.Order, failureTitle: String,
                          cancel: (() -> Void)? = nil, retry: (() -> Void)?,
                          guidance: (StreamFailure) -> Guidance? = { _ in nil }) -> FooterContent? {
        let dismiss = FooterButton(title: "Dismiss") { run.dismiss() }
        switch run.phase {
        case nil, .finished?:
            return nil
        case let .failed(failure)?:
            if let said = guidance(failure) {
                return FooterContent(phase: .failed(title: said.title, failure: StreamFailure(said.message), guidance: true),
                                     back: dismiss, primary: said.primary)
            }
            return FooterContent(phase: .failed(title: failureTitle, failure: failure, guidance: false), back: dismiss,
                                 primary: retry.map { FooterButton(title: "Try Again", action: $0) })
        case .running?, .cancelling?:
            let progress = run.activity?.progress.map { (done: $0.done, total: $0.total) }
            return FooterContent(phase: .running(steps: RunSteps.steps(order, reached: run.lastStep, stage: .running),
                                                 progress: progress, stopping: run.phase == .cancelling),
                                 cancel: cancel ?? { run.cancel() })
        }
    }
}
