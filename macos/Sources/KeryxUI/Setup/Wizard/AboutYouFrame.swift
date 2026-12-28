import KeryxKit
import SwiftUI

/// About You: the owner's name and the assistant's, the phones they call from, and the PIN. Continue writes only what changed, with `config set`
/// (`OWNER_NAME`, `ASSISTANT_NAME`, `ALLOWED_CALLERS`, `OWNER_NUMBER`), then the PIN: typed
/// twice here and sent on `pin set --stdin`, or left to the first call (`setup mark pin`).
/// A PIN that works is changed only through the PIN sheet and its two confirmations. The
/// digits live only in this frame's two fields, are never shown or logged, and are emptied
/// once saved and whenever the frame goes. A blank name is "the owner"; at least one number
/// is needed.
package struct AboutYouFrame: View {
    @Environment(AppModel.self) private var model
    @Environment(SetupWizard.self) private var wizard
    @State private var name: String
    @State private var assistant: String
    @State private var numbers: [String]
    @State private var pinChoice: PinChoice = .now
    @State private var first: String
    @State private var second: String
    @State private var changingPin = false
    /// The sections the owner asked to change, though they are set.
    @State private var changing: Set<String> = []
    @State private var saving = false
    @State private var failure: KeryxError?
    /// A refusal of the digits themselves, said under the fields.
    @State private var digitsProblem: String?
    @FocusState private var focus: Int?

    /// From what is saved, or — the catalog's — what is typed already (made-up digits,
    /// shown as dots).
    package init(facts: WizardFacts? = nil, typed: AboutYouAnswers? = nil, pin: String = "") {
        let saved = facts.map { AboutYouAnswers(name: $0.text("OWNER_NAME") ?? "",
                                                assistant: $0.text("ASSISTANT_NAME") ?? "",
                                                numbers: CallerNumbers.saved($0).map(PhoneDisplay.format)) }
        let start = typed ?? saved ?? AboutYouAnswers(name: "", assistant: "", numbers: [])
        _name = State(initialValue: start.name)
        _assistant = State(initialValue: start.assistant)
        _numbers = State(initialValue: start.numbers.isEmpty ? [""] : start.numbers)
        _seeded = State(initialValue: facts != nil || typed != nil)
        _first = State(initialValue: pin)
        _second = State(initialValue: pin)
    }

    /// Filled in from the settings once they are read (a fresh frame reads them as it opens).
    @State private var seeded: Bool

    package var body: some View {
        let facts = WizardFacts(model)
        let who = WizardWording.assistant(facts, status: model.status.value)
        let answers = AboutYouAnswers(name: name, assistant: assistant, numbers: numbers)
        let numbersReady = CallerNumbers.list(numbers) != nil
        let nameReady = assistant.isEmpty || AboutYouAnswers.assistantProblem(assistant) == nil
        let pinReady = PinRules.answered(model.pin.value, choice: pinChoice, first: first, second: second,
                                         folded: folded("pin", set: facts.done("pin")))
        let numberWrong = numbers.contains { CallerNumbers.problem($0) != nil }
        let waiting: String? = if numberWrong { "Fix the number to continue" }
            else if !numbersReady { "Add a number to continue" }
            else if !nameReady { "Fix the assistant's name to continue" }
            else if !pinReady { "Type the PIN twice, or set it on your first call" }
            else { nil }
        WizardPage(title: WizardWording.aboutTitle, position: wizard.position(facts)) {
            // A third number, or an error under each, may not fit: the sections scroll then.
            ScrollView {
                VStack(spacing: 10) {
                    nameSection(facts)
                    phoneSection(facts, assistant: who)
                    pinSection(facts, assistant: who)
                    if let failure {
                        ErrorText(failure.said("Your details weren't saved."))
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }
            .scrollBounceBehavior(.basedOnSize)
        } trailing: {
            Button("Back") { wizard.back() }
                .keyboardShortcut(.cancelAction)
                .disabled(saving)
            ContinueButton(waiting: waiting, saving: saving) { save(answers, facts: facts) }
        }
        .onAppear(perform: seed)
        .onChange(of: model.config.value == nil) { seed() }
        .onChange(of: first) { digitsProblem = nil }
        .onChange(of: second) { digitsProblem = nil }
        .onDisappear(perform: forgetDigits)
        .pinSheet(isPresented: $changingPin)
        .task { await model.refresh(.pin) }
    }

    // MARK: - Your name

    @ViewBuilder private func nameSection(_ facts: WizardFacts) -> some View {
        if folded("name", set: facts.text("OWNER_NAME") != nil) {
            FoldedSection(title: "Your Name", summary: summaryName(facts)) { changing.insert("name") }
        } else {
            WizardSection(title: "Your Name") {
                VStack(alignment: .leading, spacing: 8) {
                    TextField("Your name", text: $name, prompt: Text(WizardWording.ownerPlaceholder))
                        .textFieldStyle(.roundedBorder)
                        .labelsHidden()
                    assistantField(facts)
                }
            }
        }
    }

    /// The assistant's name, from the CLI's list (`config options ASSISTANT_NAME`).
    @ViewBuilder private func assistantField(_ facts: WizardFacts) -> some View {
        let problem = assistant.isEmpty ? nil : AboutYouAnswers.assistantProblem(assistant)
        VStack(alignment: .leading, spacing: 4) {
            LabeledContent("Assistant") {
                OptionMenu(key: "ASSISTANT_NAME", title: "Assistant's name",
                           current: assistant.isEmpty ? (facts.text("ASSISTANT_NAME") ?? "") : assistant) {
                    assistant = $0
                }
            }
            if let problem {
                Text(problem).font(.caption).foregroundStyle(.red)
            }
        }
    }

    // MARK: - Your phone

    @ViewBuilder private func phoneSection(_ facts: WizardFacts, assistant who: String) -> some View {
        let saved = CallerNumbers.saved(facts)
        if folded("phone", set: facts.row("ALLOWED_CALLERS")?.set == true && !saved.isEmpty) {
            FoldedSection(title: "Your Phone", summary: saved.map(PhoneDisplay.format).joined(separator: ", ")) {
                changing.insert("phone")
            }
        } else {
            WizardSection(title: "Your Phone") {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(numbers.indices, id: \.self) { index in
                        numberRow(index, assistant: who)
                    }
                    if numbers.count < 5 {
                        Button {
                            numbers.append("")
                            focus = numbers.count - 1
                        } label: {
                            Label("Add Another", systemImage: "plus.circle")
                        }
                        .buttonStyle(.borderless)
                    }
                }
            }
        }
    }

    private func numberRow(_ index: Int, assistant who: String) -> some View {
        let problem = CallerNumbers.problem(numbers[index])
        return VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 8) {
                TextField("Phone number", text: $numbers[index], prompt: Text("+44 7700 900123"))
                    .textFieldStyle(.roundedBorder)
                    .labelsHidden()
                    .focused($focus, equals: index)
                    .frame(width: 220)
                    .help(index == 0 && numbers.count > 1 ? WizardWording.ringsThisOne(who)
                        : WizardWording.callersCaption(who))
                if index > 0 {
                    Button {
                        numbers.remove(at: index)
                    } label: {
                        Image(systemName: "minus.circle")
                    }
                    .buttonStyle(.borderless)
                    .accessibilityLabel("Remove This Number")
                }
            }
            if let problem {
                Text(problem).font(.caption).foregroundStyle(.red)
            }
        }
    }

    // MARK: - Your PIN

    @ViewBuilder private func pinSection(_ facts: WizardFacts, assistant who: String) -> some View {
        if let status = model.pin.value {
            if !PinRules.asksForDigits(status) {
                pinState(status)
            } else if folded("pin", set: facts.done("pin")) {
                // Left to the first call before: said, and changed by choosing again.
                FoldedSection(title: "Your PIN", summary: WizardWording.pinLater) {
                    changing.insert("pin")
                }
            } else {
                pinChoiceSection(assistant: who)
            }
        } else if let error = model.pin.error {
            WizardSection(title: "Your PIN") { ErrorText(error.said("Keryx couldn't say whether a PIN is set.")) }
        } else {
            WizardSection(title: "Your PIN") { StatusLine(tone: .working, text: "Checking the PIN…") }
        }
    }

    /// A PIN that works, or one Keryx was started with.
    @ViewBuilder private func pinState(_ status: PinStatus) -> some View {
        switch PinWording.kind(status) {
        case .set:
            FoldedSection(title: "Your PIN", summary: "A PIN is set", changeTitle: "Change PIN…") { changingPin = true }
        case .unusable:
            // Not replaced inline: the sheet asks "Replace the PIN?" before it does.
            WizardSection(title: "Your PIN") {
                HStack {
                    StatusLine(tone: .warning, text: PinWording.banner(status)?.text ?? "")
                    Spacer()
                    Button("Set PIN…") { changingPin = true }
                        .controlSize(.regular)
                }
            }
        case .environment(usable: true):
            FoldedSection(title: "Your PIN", summary: PinWording.banner(status)?.text ?? "")
        default:
            WizardSection(title: "Your PIN") {
                StatusLine(tone: .warning, text: PinWording.banner(status)?.text ?? "")
            }
        }
    }

    private func pinChoiceSection(assistant who: String) -> some View {
        WizardSection(title: "Your PIN") {
            VStack(alignment: .leading, spacing: 8) {
                Picker("Your PIN", selection: $pinChoice) {
                    Text(WizardWording.pinNow).tag(PinChoice.now)
                    Text(WizardWording.pinLater).tag(PinChoice.firstCall)
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .fixedSize()
                if pinChoice == .now {
                    HStack(spacing: 8) {
                        SecureField("PIN", text: $first, prompt: Text("6 to 8 digits"))
                            .textFieldStyle(.roundedBorder)
                            .labelsHidden()
                            .frame(width: 120)
                            .help(WizardWording.pinCaption(who))
                        SecureField("PIN again", text: $second, prompt: Text("Again"))
                            .textFieldStyle(.roundedBorder)
                            .labelsHidden()
                            .frame(width: 120)
                        if let problem = digitsProblem ?? PinWording.problem(first: first, second: second) {
                            Text(problem).font(.caption).foregroundStyle(.red)
                        }
                    }
                } else if let risk = model.pin.value.flatMap(PinWording.banner)?.text {
                    Text(risk)
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
            }
        }
    }

    // MARK: - State

    /// Folded: first-run, set, and not asked to change.
    private func folded(_ section: String, set: Bool) -> Bool {
        wizard.mode == .firstRun && set && !changing.contains(section)
    }

    private func summaryName(_ facts: WizardFacts) -> String {
        let owner = facts.text("OWNER_NAME") ?? WizardWording.ownerPlaceholder
        guard facts.row("ASSISTANT_NAME")?.set == true, let other = facts.text("ASSISTANT_NAME") else { return owner }
        return "\(owner), with \(other) as the assistant"
    }

    /// The fields from the settings, once, when they are read.
    private func seed() {
        guard !seeded, model.config.value != nil else { return }
        seeded = true
        let facts = WizardFacts(model)
        name = facts.text("OWNER_NAME") ?? ""
        assistant = facts.text("ASSISTANT_NAME") ?? ""
        let saved = CallerNumbers.saved(facts).map(PhoneDisplay.format)
        numbers = saved.isEmpty ? [""] : saved
        // Left to the first call before: that is the answer until changed.
        if facts.done("pin") { pinChoice = .firstCall }
    }

    private func forgetDigits() {
        first = ""
        second = ""
    }

    private func save(_ answers: AboutYouAnswers, facts: WizardFacts) {
        let status = model.pin.value
        let pin = PinRules.save(status, choice: pinChoice, folded: folded("pin", set: facts.done("pin")),
                                stepDone: facts.done("pin"))
        saving = true
        failure = nil
        let from = wizard.path
        Task {
            defer { saving = false }
            switch await AboutYouSave.run(answers.writes(from: facts), pin: pin, digits: first, status: status,
                                          model: model) {
            case .saved:
                forgetDigits()
                await wizard.moveOn(model, from: from)
            case let .failed(error):
                failure = error
            case let .digits(problem):
                digitsProblem = problem
            }
        }
    }
}
