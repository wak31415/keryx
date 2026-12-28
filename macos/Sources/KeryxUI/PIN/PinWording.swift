import Foundation
import KeryxKit

/// What the PIN sheet says of `keryx pin --json`, what it lets the owner do, and what it
/// checks in the two fields before the digits go to `keryx pin set --stdin`. Never the
/// digits themselves: nothing here keeps, shows or logs them.
package enum PinWording {
    /// Where the PIN is, as far as setting one goes.
    package enum Kind: Equatable, Sendable {
        /// No PIN anywhere.
        case none
        /// In `KERYX_HOME/pin`.
        case set
        /// `KERYX_HOME/pin` is there and holds no usable PIN: none, and no call can set one.
        case unusable
        /// `KERYX_PIN` in the environment, which wins; `usable` false when it isn't 6-8 digits.
        case environment(usable: Bool)
        /// A place this build does not know.
        case unknown
    }

    package static func kind(_ status: PinStatus) -> Kind {
        switch status.place {
        case .environment: .environment(usable: status.set)
        case .file: status.set ? .set : .unusable
        case nil: status.source == nil ? .none : .unknown
        }
    }

    /// The app may write a PIN: there is none, or one in `KERYX_HOME/pin`. Not past the
    /// environment's, which would win over it.
    package static func canSet(_ status: PinStatus) -> Bool {
        [.none, .set, .unusable].contains(kind(status))
    }

    /// The write puts a new PIN in place of what `KERYX_HOME/pin` holds (`--replace`).
    package static func replaces(_ status: PinStatus) -> Bool {
        [.set, .unusable].contains(kind(status))
    }

    /// Replacing a working PIN asks "Are you sure?" before the fields are shown, and the
    /// digits are then typed twice: the two yeses `keryx setup` asks for. A file with no
    /// usable PIN in it has nothing to lose, as in `keryx setup`.
    package static func asksFirst(_ status: PinStatus) -> Bool {
        kind(status) == .set
    }

    /// The PIN row's tooltip, in place of the CLI's description, which says where the file is
    /// and how a terminal sets it.
    package static let rowDescription = "Asked for before anything is done for a caller."

    /// The button that opens the sheet.
    package static func buttonTitle(_ status: PinStatus?, fallbackSet: Bool = false) -> String {
        (status?.set ?? fallbackSet) ? "Change PIN…" : "Set PIN…"
    }

    /// The sheet's title.
    package static func sheetTitle(_ status: PinStatus) -> String {
        guard canSet(status) else { return "Phone PIN" }
        return asksFirst(status) ? "Change Phone PIN" : "Set Phone PIN"
    }

    /// The sheet's primary button.
    package static func actionTitle(_ status: PinStatus) -> String {
        replaces(status) && kind(status) == .set ? "Change PIN" : "Set PIN"
    }

    // MARK: - The banner

    /// The state at the top of the sheet, when there is something to say: one sentence.
    package struct Banner: Equatable, Sendable {
        package let text: String
        /// What a terminal needs to know (the variable's name), for Show Details only.
        package var terminal: String? = nil
    }

    /// `nil` for a PIN that is set, and for none that no call can set.
    package static func banner(_ status: PinStatus) -> Banner? {
        let variable = "KERYX_PIN, in the environment Keryx runs in"
        return switch kind(status) {
        case .none: status.enrolmentOpen ? Banner(text: "Until you set one, the first caller can choose it.") : nil
        case .set: nil
        case .unusable: Banner(text: "Your PIN doesn't work. Set a new one.")
        case .environment(usable: true):
            Banner(text: "Keryx was started with its own PIN, so it can't be changed here.", terminal: variable)
        case .environment(usable: false):
            Banner(text: "The PIN Keryx was started with isn't 6 to 8 digits.", terminal: variable)
        case .unknown: Banner(text: "Update the app to change this PIN.")
        }
    }

    /// The wrong-PIN lockout, when it holds. Nothing lifts it early, a new PIN included.
    package static func lockLine(_ status: PinStatus, now: Date = .now) -> String? {
        guard status.locked else { return nil }
        let until = status.lockedUntil.map { " until \(time($0, now: now))" } ?? ""
        return "Too many wrong PINs. PIN entry is locked\(until), with a new PIN too."
    }

    /// The time alone today, else the date and the time.
    static func time(_ date: Date, now: Date) -> String {
        Calendar.current.isDate(date, inSameDayAs: now)
            ? date.formatted(date: .omitted, time: .shortened)
            : date.formatted(.dateTime.month(.abbreviated).day().hour().minute())
    }

    /// The line under the PIN's row, only for what is wrong with it.
    package static func caption(_ status: PinStatus?, now: Date = .now) -> String? {
        guard let status else { return nil }
        if status.locked {
            return "Locked" + (status.lockedUntil.map { " until \(time($0, now: now))" } ?? "")
        }
        return kind(status) == .environment(usable: true) ? "Set outside the app" : banner(status)?.text
    }

    // MARK: - The two fields

    /// What is wrong with what is typed, or `nil` while nothing is (or nothing yet worth
    /// saying). `submitted`: the owner has asked to save, so a PIN too short is said too.
    package static func problem(first: String, second: String, submitted: Bool = false) -> String? {
        if first.isEmpty { return submitted ? "Type the new PIN." : nil }
        if !first.allSatisfy(isDigit) { return "Use digits only." }
        if first.count > 8 { return "Use 6 to 8 digits." }
        let typedOut = submitted || !second.isEmpty
        if first.count < 6 { return typedOut ? "Use 6 to 8 digits." : nil }
        if trivial(first) { return "Pick something less guessable than a run or a repeated digit." }
        if second.isEmpty { return submitted ? "Type the PIN again to confirm it." : nil }
        if second != first, submitted || second.count >= first.count { return "The two PINs differ." }
        return nil
    }

    /// Both fields hold the same usable PIN.
    package static func ready(first: String, second: String) -> Bool {
        problem(first: first, second: second, submitted: true) == nil
    }

    /// An ASCII digit: a PIN in another script's digits is one no keypad can enter.
    private static func isDigit(_ character: Character) -> Bool {
        character.isASCII && character.isNumber
    }

    /// One digit repeated, or a straight run up or down: `config.is_trivial_pin`.
    static func trivial(_ digits: String) -> Bool {
        let values = digits.compactMap(\.wholeNumberValue)
        guard values.count == digits.count, values.count > 1 else { return false }
        if Set(values).count == 1 { return true }
        let steps = Set(zip(values, values.dropFirst()).map { $1 - $0 })
        return steps == [1] || steps == [-1]
    }

    // MARK: - Saving

    /// What pressing the sheet's button does next.
    package enum SaveStep: Equatable, Sendable {
        /// The digits won't do yet: say why, and wait.
        case wait
        /// Ask "Replace the PIN?" first: the second yes `keryx setup` asks for.
        case confirm
        /// Run `pin set --stdin`, with `--replace` or not.
        case save(replace: Bool)
    }

    /// The step after the button, given what is typed and whether the owner has just said
    /// yes to "Replace the PIN?" (`agreed`). Anything put in place of what `KERYX_HOME/pin` holds is asked
    /// about, after the digits are typed and before they go: never on Return.
    package static func saveStep(_ status: PinStatus, first: String, second: String,
                                 agreed: Bool) -> SaveStep {
        guard ready(first: first, second: second) else { return .wait }
        let replace = replaces(status)
        if replace, !agreed { return .confirm }
        return .save(replace: replace)
    }

    /// The question before a PIN is replaced, as `keryx setup` asks it.
    package static let replaceTitle = "Replace the PIN?"
    package static let replaceMessage = "The PIN you use on calls now stops working once Keryx restarts."

    // MARK: - What went wrong

    /// Where a refusal belongs, and its sentence. Exit 2 is the digits not doing (they
    /// differ, or are not a usable PIN): said under the fields. Exit 1 is this Mac not
    /// taking a PIN now (one is already set, the environment's wins, it could not be
    /// written): said above them.
    package static func failure(_ error: KeryxError) -> (aboutTheDigits: Bool, text: String) {
        guard case let .failed(_, exitCode, message) = error, !message.isEmpty, !error.isOlderKeryx else {
            return (false, error.message)
        }
        // The refusals the app knows, in its own words; anything else is its sentence for
        // the operation, with Keryx's under Show Details.
        let known = message.lowercased()
        if known.contains("differ") { return (true, "The two PINs differ.") }
        if known.contains("already set") { return (false, "A PIN is already set.") }
        return exitCode == 2 ? (true, "Keryx didn't accept that PIN.") : (false, "The PIN wasn't saved.")
    }
}
