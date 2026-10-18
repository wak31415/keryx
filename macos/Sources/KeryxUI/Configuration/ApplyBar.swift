import KeryxKit
import SwiftUI

/// The row that ends a section whose choice needs something done before it is in use: one
/// sentence saying exactly what Apply does, then Revert and Apply (the default button). While
/// it applies, what it is doing in place of the buttons; when it went wrong, the error under
/// the sentence, with Show Details.
struct ApplyBar: View {
    let sentence: String
    /// Apply can run: everything it needs is chosen (the sentence says what is missing).
    var canApply = true
    /// Shown, with a spinner, in place of the buttons while it applies.
    var working: String?
    var failure: StreamFailure?
    let revert: () -> Void
    let apply: () -> Void

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Text(sentence)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
                if let failure {
                    Text(failure.message)
                        .problemStyle()
                        .textSelection(.enabled)
                        .lineLimit(3)
                    if let detail = failure.detail { DetailsDisclosure(detail) }
                }
            }
            Spacer(minLength: 12)
            if let working {
                HStack(spacing: 6) {
                    ProgressView().controlSize(.small)
                    Text(working).foregroundStyle(.secondary)
                }
                .fixedSize()
            } else {
                HStack(spacing: 8) {
                    Button("Revert", action: revert)
                    Button("Apply", action: apply)
                        .keyboardShortcut(.defaultAction)
                        .disabled(!canApply)
                }
                .fixedSize()
            }
        }
    }
}
