import KeryxKit
import SwiftUI

/// Phone Line: the Twilio account (the account sheet, which checks the pair before saving),
/// the number Lyra answers (`TWILIO_NUMBER`), and the address Twilio reaches this Mac at
/// (ngrok, then `PUBLIC_HOST`) — each shown once the one before it is done, each folding to
/// a ticked line. Continue saves them, then asks before pointing the number here
/// (`PointHereSheet`), the one write outside this Mac.
///
/// Set Up Later goes to Checking and ends on Nearly Ready.
package struct PhoneLineFrame: View {
    @Environment(AppModel.self) private var model
    @Environment(SetupWizard.self) private var wizard
    @Environment(\.openURL) private var openURL
    @State private var editingAccount = false
    @State private var pointing = false
    /// The number picked, until it is saved.
    @State private var picked: String?
    @State private var host: String
    @State private var savingNumber = false
    @State private var savingHost = false
    @State private var failure: KeryxError?
    /// Parts the owner asked to change, though done.
    @State private var changingNumber = false
    @State private var changingAddress = false
    @State private var leaving = false
    /// Where the run was when Continue asked to point the number here.
    @State private var from: [WizardFrame] = []
    @FocusState private var hostFocused: Bool

    package init(host: String = "") {
        _host = State(initialValue: host)
    }

    static let signUp = URL(string: "https://www.twilio.com/try-twilio")!
    static let buyNumber = URL(string: "https://console.twilio.com/us1/develop/phone-numbers/manage/search")!

    package var body: some View {
        let facts = WizardFacts(model)
        let who = WizardWording.assistant(facts, status: model.status.value)
        let steps = PhoneSteps(facts: facts, numbers: model.phoneNumbers.value, tunnel: model.phoneTunnel.value,
                               webhooks: model.phoneWebhooks.value)
        WizardPage(symbol: .system("phone"), title: WizardWording.phoneTitle,
                   sentence: WizardWording.phoneSentence(who), position: wizard.position(facts)) {
            ScrollView {
                VStack(spacing: 6) {
                    account(steps)
                    if steps.accountDone { number(steps) }
                    if steps.accountDone, !steps.choices.isEmpty { address(steps) }
                    if let failure {
                        ErrorText(failure.said("That wasn't saved."))
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }
            .scrollBounceBehavior(.basedOnSize)
        } leading: {
            Button(WizardWording.setUpLater) { setUpLater(facts) }
                .disabled(leaving)
        } trailing: {
            if leaving { ProgressView().controlSize(.small) }
            Button("Back") { wizard.back() }
                .keyboardShortcut(.cancelAction)
                .disabled(leaving)
            Button("Continue") { proceed(steps) }
                .buttonStyle(.borderedProminent)
                .keyboardShortcut(.defaultAction)
                .disabled(!steps.canContinue(pickedNumber: picked, typedHost: typedHost) || leaving)
        }
        .sheet(isPresented: $editingAccount, onDismiss: { Task { await readPhone() } }) {
            TwilioAccountSheet(savedSID: facts.text("TWILIO_ACCOUNT_SID"))
        }
        .sheet(isPresented: $pointing, onDismiss: { Task { await pointed() } }) {
            if let report = model.phoneWebhooks.value { PointHereSheet(report: report) }
        }
        .task {
            if host.isEmpty { host = facts.text("PUBLIC_HOST") ?? "" }
            await readPhone()
            // The hostname the tunnel already routes here, when the CLI knows it.
            if host.isEmpty, let known = model.phoneTunnel.value?.hostname { host = known }
        }
    }

    private var typedHost: String { host.trimmingCharacters(in: .whitespaces) }

    // MARK: - The parts

    @ViewBuilder private func account(_ steps: PhoneSteps) -> some View {
        if steps.accountDone {
            FoldedSection(title: "Twilio Account", summary: steps.accountName ?? "") { editingAccount = true }
        } else {
            WizardSection(title: "Twilio Account") {
                let refused = steps.sidSet && steps.tokenSet && !model.phoneNumbers.isLoading
                    ? model.phoneNumbers.value?.error : nil
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    if model.phoneNumbers.isLoading {
                        StatusLine(tone: .working, text: "Checking with Twilio…")
                    } else if let refused {
                        ErrorText(StreamFailure(PhoneSteps.refused, detail: refused))
                    } else if !steps.sidSet {
                        Link("Create a Free Account", destination: Self.signUp)
                    }
                    Spacer(minLength: 8)
                    Button(steps.sidSet ? "Change…" : "Connect…") { editingAccount = true }
                        .controlSize(.regular)
                }
            }
        }
    }

    @ViewBuilder private func number(_ steps: PhoneSteps) -> some View {
        if steps.numberDone, !changingNumber {
            FoldedSection(title: "Phone Number", summary: steps.savedNumber.map(PhoneDisplay.format) ?? "") {
                changingNumber = true
            }
        } else {
            WizardSection(title: "Phone Number") {
                if steps.choices.isEmpty {
                    HStack(spacing: 8) {
                        StatusLine(tone: .warning, text: "This account has no number yet.")
                        Spacer(minLength: 8)
                        Button("Buy a Number…") { openURL(Self.buyNumber) }
                        Button("Check Again") { Task { await readPhone() } }
                    }
                    .controlSize(.regular)
                } else {
                    HStack(spacing: 8) {
                        Picker("Number", selection: numberSelection(steps)) {
                            ForEach(steps.choices) { Text($0.label).tag($0.number) }
                        }
                        .labelsHidden()
                        .fixedSize()
                        if savingNumber { ProgressView().controlSize(.small) }
                    }
                }
            }
        }
    }

    /// The number shown: the one picked, else the saved one, else the account's first.
    private func numberSelection(_ steps: PhoneSteps) -> Binding<String> {
        Binding {
            picked ?? steps.savedNumber ?? steps.choices.first?.number ?? ""
        } set: { number in
            picked = number
            save(number: number)
        }
    }

    @ViewBuilder private func address(_ steps: PhoneSteps) -> some View {
        if steps.reachDone, !changingAddress {
            FoldedSection(title: "Public Address", summary: steps.savedHost ?? "") { changingAddress = true }
        } else {
            WizardSection(title: "Public Address") {
                if steps.tunnelReady {
                    HStack(spacing: 8) {
                        TextField("Public Address", text: $host, prompt: Text(PhoneWording.addressPrompt))
                            .textFieldStyle(.roundedBorder)
                            .labelsHidden()
                            .focused($hostFocused)
                            .onSubmit { saveHost() }
                            // One save at a time: an edit typed while one is in flight would
                            // otherwise be dropped by the guard in `saveHost`.
                            .disabled(savingHost)
                        if savingHost { ProgressView().controlSize(.small) }
                        Link("Find Your Address", destination: TunnelSetup.address)
                    }
                    .onChange(of: hostFocused) { _, focused in if !focused { saveHost() } }
                    // Back (Esc), closing the window or a Fix… elsewhere tears the frame down
                    // without ending editing first: what was typed is saved all the same.
                    .onDisappear { saveHost(gone: true) }
                } else {
                    TunnelSetup()
                }
            }
        }
    }

    // MARK: - Writing

    private func readPhone() async {
        await model.refresh(.config)
        await model.refreshPhone()
    }

    private func save(number: String) {
        savingNumber = true
        failure = nil
        Task {
            defer { savingNumber = false }
            if let error = await model.set(key: "TWILIO_NUMBER", to: number) {
                failure = error
                return
            }
            picked = nil
            await model.refresh(.phoneWebhooks, .setupPlan)
        }
    }

    /// Saves the address once it is committed (Return, leaving the field, or the frame going
    /// away — `gone`), when changed. A failure once the frame is gone has no row left to show
    /// it on, so it goes to the window's save-failure banner.
    private func saveHost(gone: Bool = false) {
        let value = typedHost
        guard !value.isEmpty, !savingHost, value != WizardFacts(model).text("PUBLIC_HOST") else { return }
        savingHost = true
        failure = nil
        let title = WizardFacts(model).row("PUBLIC_HOST")?.shownTitle ?? "the address"
        Task {
            defer { savingHost = false }
            if let error = await model.set(key: "PUBLIC_HOST", to: value) {
                if gone { model.reportSettingSaveFailure(title: title, error: error) } else { failure = error }
                return
            }
            await model.refresh(.phoneTunnel, .phoneWebhooks, .setupPlan)
        }
    }

    /// Saves what is picked or typed and not yet saved, then moves on — after asking to point
    /// the number here, when it does not yet and Twilio says where it does.
    private func proceed(_ steps: PhoneSteps) {
        leaving = true
        failure = nil
        from = wizard.path
        Task {
            defer { leaving = false }
            if let error = await WizardWrite.apply(steps.writes(pickedNumber: picked, typedHost: typedHost), with: model) {
                failure = error
                return
            }
            await model.refresh(.phoneWebhooks)
            if let report = model.phoneWebhooks.value, PhoneWording.canApply(report) {
                pointing = true
            } else {
                await wizard.moveOn(model, from: from)
            }
        }
    }

    /// The question is answered: on only when the number points here now.
    private func pointed() async {
        await model.refresh(.phoneWebhooks, .setupPlan)
        if model.phoneWebhooks.value?.matches == true { await wizard.moveOn(model, from: from) }
    }

    /// Leaves the phone for later: recorded as such (`setup mark phone`), so the plan says it
    /// is deferred, and the run ends on Nearly Ready.
    private func setUpLater(_ facts: WizardFacts) {
        leaving = true
        failure = nil
        let from = wizard.path
        Task {
            defer { leaving = false }
            if let error = await WizardWrite.apply(PhoneSteps.later(facts), with: model) {
                failure = error
                return
            }
            await wizard.moveOn(model, from: from)
        }
    }
}

/// Where the parts of Phone Line stand, from the settings and Twilio's answers.
package struct PhoneSteps {
    let facts: WizardFacts
    let numbers: PhoneNumbers?
    let tunnel: PhoneTunnel?
    let webhooks: PhoneWebhooks?

    package init(facts: WizardFacts, numbers: PhoneNumbers?, tunnel: PhoneTunnel?, webhooks: PhoneWebhooks?) {
        self.facts = facts
        self.numbers = numbers
        self.tunnel = tunnel
        self.webhooks = webhooks
    }

    /// What a refused account says; Twilio's own words (and its status code) are details.
    static let refused = "Twilio didn't accept the account SID and auth token."

    var sidSet: Bool { facts.text("TWILIO_ACCOUNT_SID") != nil }
    var tokenSet: Bool { facts.row("TWILIO_AUTH_TOKEN")?.set == true }
    var accountName: String? { numbers?.account.flatMap { $0.isEmpty ? nil : $0 } }
    /// Twilio answered with the account's name.
    package var accountDone: Bool { sidSet && tokenSet && accountName != nil }

    var choices: [PhoneWording.NumberChoice] {
        PhoneWording.choices(numbers?.numbers ?? [], saved: nil)
    }
    var savedNumber: String? { facts.text("TWILIO_NUMBER") }
    /// A number is saved, and the account has it.
    package var numberDone: Bool {
        guard let saved = savedNumber else { return false }
        return numbers?.numbers.contains { $0.number == saved } ?? false
    }

    var savedHost: String? { facts.text("PUBLIC_HOST") }
    /// ngrok is installed, and signed in (`nil` for a tunnel program with no sign-in to read).
    var tunnelReady: Bool { tunnel?.kind != nil && tunnel?.signedIn != false }
    /// Calls can reach this Mac, at an address that is saved.
    package var reachDone: Bool { tunnelReady && savedHost != nil }

    /// Twilio sends the number's calls here.
    package var pointedHere: Bool { webhooks?.matches == true && webhooks?.error == nil }

    /// What Continue saves that is not saved yet: the number shown (the account's first, if
    /// none was picked) and the hostname typed.
    package func writes(pickedNumber: String?, typedHost: String) -> [WizardWrite] {
        var writes: [WizardWrite] = []
        if savedNumber == nil || (pickedNumber != nil && pickedNumber != savedNumber),
           let number = pickedNumber ?? choices.first?.number {
            writes.append(.set("TWILIO_NUMBER", number))
        }
        if !typedHost.isEmpty, typedHost != savedHost { writes.append(.set("PUBLIC_HOST", typedHost)) }
        return writes
    }

    /// Set Up Later: recorded through the CLI (the phone step is always `deferrable`), so the
    /// plan says so.
    package static func later(_ facts: WizardFacts) -> [WizardWrite] {
        [.mark("phone")]
    }

    /// All three are done, or will be once what is picked and typed is saved.
    package func canContinue(pickedNumber: String?, typedHost: String) -> Bool {
        let number = numberDone || (accountDone && (pickedNumber != nil || !choices.isEmpty))
        let host = savedHost != nil || !typedHost.isEmpty
        return accountDone && number && tunnelReady && host
    }
}
