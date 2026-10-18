import SwiftUI

/// A number's field, as the Mac draws one: right-aligned digits, a keystroke that cannot be
/// part of a number refused, and a stepper beside it. It edits the
/// caller's text draft, so the caller saves as before (Return, leaving the field, the view
/// going away); a stepper click saves through `stepped` once the clicks pause.
struct NumberInput: View {
    let title: String
    @Binding var text: String
    let whole: Bool
    var focus: FocusState<Bool>.Binding
    var prompt = "Not set"
    var width: CGFloat = 90
    let stepped: () -> Void

    @State private var stepping: Task<Void, Never>?

    var body: some View {
        HStack(spacing: 4) {
            TextField(title, text: Binding(get: { text }, set: { text = Self.filtered($0, whole: whole) }),
                      prompt: Text(prompt))
                .labelsHidden()
                .textFieldStyle(.roundedBorder)
                .monospacedDigit()
                .multilineTextAlignment(.trailing)
                .frame(width: width)
                .focused(focus)
            Stepper(title, onIncrement: { step(1) }, onDecrement: { step(-1) })
                .labelsHidden()
        }
    }

    private func step(_ by: Int) {
        text = Self.stepped(text, by: by, whole: whole)
        stepping?.cancel()
        stepping = Task {
            try? await Task.sleep(for: .milliseconds(600))
            if !Task.isCancelled { stepped() }
        }
    }

    /// `text` one step on, a decimal keeping its fraction; blank or not a number counts from
    /// zero.
    static func stepped(_ text: String, by: Int, whole: Bool) -> String {
        let text = text.trimmingCharacters(in: .whitespaces)
        if whole { return String((Int(text) ?? 0) + by) }
        let next = (Double(text) ?? 0) + Double(by)
        return next == next.rounded() ? String(Int(next)) : String(next)
    }

    /// `text` without what cannot be part of a number: digits, a leading minus, and for a
    /// decimal a single point.
    static func filtered(_ text: String, whole: Bool) -> String {
        var out = ""
        for char in text {
            if char.isASCII, char.isNumber {
                out.append(char)
            } else if char == "-", out.isEmpty {
                out.append(char)
            } else if char == ".", !whole, !out.contains(".") {
                out.append(char)
            }
        }
        return out
    }
}
