import KeryxKit
import SwiftUI

/// The wizard's window: one fixed size, every frame laid out the same way.
package enum WizardMetrics {
    package static let size = CGSize(width: 640, height: 640)
    /// The width the frame's sections and sentences keep to.
    static let column: CGFloat = 540
}

/// The large symbol at the top of Welcome and You're Ready (`WizardPage.hero`).
enum WizardSymbol {
    /// The Keryx mark.
    case mark
    case system(String, Color? = nil)
}

/// One frame: a title, the dot strip, the frame's sections, and its buttons — the leading
/// ones on the left, the rest on the right with the primary last. Welcome and You're Ready
/// (`hero`) have a large symbol over the title and a sentence under it.
struct WizardPage<Content: View, Leading: View, Trailing: View>: View {
    var symbol: WizardSymbol?
    let title: String
    var sentence: String?
    /// "Step 3 of 6": the frame shown, of all this run shows; `nil` hides the strip.
    var position: (index: Int, count: Int)?
    /// Welcome's and You're Ready's: lower in the window, with its symbol.
    var hero = false
    @ViewBuilder var content: Content
    @ViewBuilder var leading: Leading
    @ViewBuilder var trailing: Trailing

    var body: some View {
        VStack(spacing: 0) {
            VStack(spacing: 8) {
                if hero {
                    icon
                        .frame(height: 88)
                        .padding(.bottom, 14)
                        .accessibilityHidden(true)
                }
                Text(title)
                    .font(hero ? .largeTitle.weight(.semibold) : .title2.weight(.semibold))
                    .accessibilityAddTraits(.isHeader)
                if let position, position.count > 1 {
                    StepDots(index: position.index, count: position.count)
                }
                if let sentence {
                    Text(sentence)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: 460)
                        .padding(.top, 2)
                }
            }
            .padding(.top, hero ? 120 : 20)
            .padding(.horizontal, 40)

            // In a stack of its own, so an empty frame still takes the room.
            VStack(spacing: 0) {
                content
                Spacer(minLength: 0)
            }
            .frame(maxWidth: WizardMetrics.column)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
            .padding(.top, 14)
            .padding(.horizontal, 24)

            HStack(spacing: 10) {
                leading
                Spacer(minLength: 12)
                trailing
            }
            .controlSize(.large)
            .padding(.horizontal, 24)
            .padding(.bottom, 20)
            .padding(.top, 12)
        }
        .frame(width: WizardMetrics.size.width, height: WizardMetrics.size.height)
    }

    @ViewBuilder private var icon: some View {
        switch symbol {
        case .mark?:
            KeryxMark().frame(width: 88, height: 88)
        case let .system(name, colour)?:
            Image(systemName: name)
                .font(.system(size: 72, weight: .light))
                .foregroundStyle(colour.map { AnyShapeStyle($0) } ?? AnyShapeStyle(.tint))
                .symbolRenderingMode(.hierarchical)
        case nil:
            EmptyView()
        }
    }
}

extension WizardPage where Leading == EmptyView {
    init(symbol: WizardSymbol? = nil, title: String, sentence: String? = nil, position: (index: Int, count: Int)?,
         hero: Bool = false, @ViewBuilder content: () -> Content, @ViewBuilder trailing: () -> Trailing) {
        self.init(symbol: symbol, title: title, sentence: sentence, position: position, hero: hero,
                  content: content, leading: { EmptyView() }, trailing: trailing)
    }
}

extension SetupWizard {
    /// Reads the plan and the settings again (what Continue saved), then moves on to the next
    /// frame that has something to ask — unless the run has moved since `from`, the path when
    /// the button was pressed (a second press, Back), which would move on from the wrong frame.
    func moveOn(_ model: AppModel, from: [WizardFrame]) async {
        await model.refresh(.setupPlan, .config)
        guard path == from else { return }
        advance(WizardFacts(model))
    }
}

/// Why the primary button is not on yet, at the leading edge of the button row.
struct WaitingCaption: View {
    let text: String

    var body: some View {
        Text(text)
            .font(.callout)
            .foregroundStyle(.secondary)
            .lineLimit(2)
            .fixedSize(horizontal: false, vertical: true)
    }
}

/// Where the run is: a dot per frame, the current one in the accent colour and wider.
struct StepDots: View {
    let index: Int
    let count: Int

    var body: some View {
        HStack(spacing: 6) {
            ForEach(1...max(count, 1), id: \.self) { dot in
                Capsule()
                    .fill(dot == index ? AnyShapeStyle(.tint) : dot < index
                        ? AnyShapeStyle(.tint.opacity(0.4)) : AnyShapeStyle(.quaternary))
                    .frame(width: dot == index ? 18 : 6, height: 6)
            }
        }
        .padding(.vertical, 2)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(WizardWording.stepOf(index, count))
        .help(WizardWording.stepOf(index, count))
    }
}

/// A part of a frame that asks one thing: a header, and what it asks. Done, it can fold to
/// one line with a tick — the frame gets calmer as it is answered, never longer.
struct WizardSection<Content: View>: View {
    let title: String
    /// What the header says it is doing: done, still working, or nothing.
    var state: SectionState = .open
    @ViewBuilder var content: Content

    enum SectionState: Equatable {
        case open
        /// Answered; its work (a download, a sign-in) is under way.
        case working
        case done
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                Text(title)
                    .font(.headline)
                Spacer(minLength: 0)
                switch state {
                case .open: EmptyView()
                case .working:
                    ProgressView().controlSize(.small)
                        .accessibilityLabel("Working")
                case .done:
                    Image(systemName: "checkmark.circle.fill")
                        .foregroundStyle(.green)
                        .accessibilityLabel("Done")
                }
            }
            content
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.quinary, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }
}

/// A section that is set: one line, a tick, what it is set to, and Change.
struct FoldedSection: View {
    let title: String
    let summary: String
    /// The button's words: Change, or what it opens ("Change PIN…").
    var changeTitle = "Change"
    var change: (() -> Void)?

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: "checkmark.circle.fill")
                .foregroundStyle(.green)
                .accessibilityLabel("Done")
            VStack(alignment: .leading, spacing: 1) {
                Text(title).font(.headline)
                Text(summary)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
            Spacer(minLength: 8)
            if let change {
                Button(changeTitle) { change() }
                    .controlSize(.regular)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.quinary, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }
}

/// One choice of a few, one to a line: its title, what it costs at the trailing edge, and the
/// whole line to click. One that can't be chosen is greyed, with why in place of the cost.
struct RadioRows<Choice: Hashable & Identifiable>: View {
    let choices: [Choice]
    @Binding var selection: Choice
    let title: (Choice) -> String
    let caption: (Choice) -> String?
    var unavailable: (Choice) -> String? = { _ in nil }

    var body: some View {
        VStack(spacing: 0) {
            ForEach(choices) { row($0) }
        }
        .accessibilityElement(children: .contain)
    }

    private func row(_ choice: Choice) -> some View {
        let chosen = choice == selection
        let why = unavailable(choice)
        return Button {
            selection = choice
        } label: {
            HStack(spacing: 8) {
                Image(systemName: chosen ? "largecircle.fill.circle" : "circle")
                    .foregroundStyle(chosen ? AnyShapeStyle(.tint) : AnyShapeStyle(.secondary))
                    .accessibilityHidden(true)
                Text(title(choice))
                Spacer(minLength: 12)
                if let said = why ?? caption(choice) {
                    Text(said)
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(.vertical, 4)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(why != nil)
        .opacity(why != nil ? 0.55 : 1)
        .accessibilityAddTraits(chosen ? [.isSelected] : [])
    }
}

/// A frame's Continue: why it is not on yet is its tooltip.
struct ContinueButton: View {
    /// Why it is off; `nil` when it is on.
    let waiting: String?
    var saving = false
    let action: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            if saving { ProgressView().controlSize(.small) }
            Button("Continue", action: action)
                .buttonStyle(.borderedProminent)
                .keyboardShortcut(.defaultAction)
                .disabled(waiting != nil || saving)
                .accessibilityHint(waiting ?? "")
        }
        .help(waiting ?? "")
    }
}

/// A line at a section's foot: what its work is doing, or how it ended.
struct StatusLine: View {
    enum Tone: Equatable { case none, working, ok, problem, warning }

    let tone: Tone
    let text: String
    /// Determinate progress, 0…1.
    var fraction: Double?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                switch tone {
                case .none:
                    Image(systemName: "circle.dashed").foregroundStyle(.secondary)
                case .working:
                    ProgressView().controlSize(.small)
                case .ok:
                    Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                case .problem:
                    Image(systemName: "xmark.octagon.fill").foregroundStyle(.red)
                case .warning:
                    Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                }
                Text(text)
                    .foregroundStyle(tone == .none ? .secondary : .primary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let fraction {
                ProgressView(value: fraction)
                    .progressViewStyle(.linear)
            }
        }
        .font(.callout)
    }
}
