import KeryxKit
import SwiftUI

/// Welcome to Keryx: what Keryx does, what it needs, and the way in. Writes nothing; Not Now
/// closes the window for this launch.
package struct WelcomeFrame: View {
    let close: () -> Void

    @Environment(AppModel.self) private var model
    @Environment(SetupWizard.self) private var wizard

    package init(close: @escaping () -> Void) {
        self.close = close
    }

    package var body: some View {
        let facts = WizardFacts(model)
        let resuming = WizardFlow.resuming(mode: wizard.mode, facts: facts)
        let sentence = WizardWording.welcome(mode: wizard.mode, resuming: resuming,
                                             assistant: WizardWording.assistant(facts, status: model.status.value))
        WizardPage(symbol: .mark, title: WizardWording.welcomeTitle, sentence: sentence, position: nil, hero: true) {
            if wizard.mode == .firstRun, !resuming {
                Text(WizardWording.welcomeNeeds)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 420)
                    .fixedSize(horizontal: false, vertical: true)
            }
        } trailing: {
            Button("Not Now") { close() }
                .keyboardShortcut(.cancelAction)
            Button(WizardWording.welcomeButton(resuming: resuming)) { wizard.advance(facts) }
                .buttonStyle(.borderedProminent)
                .keyboardShortcut(.defaultAction)
        }
    }
}
