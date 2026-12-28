import Foundation
import KeryxKit

/// What the wizard says. The assistant is named as `ASSISTANT_NAME` names it ("Lyra"), the
/// service is Keryx, and this Mac is "this Mac".
package enum WizardWording {
    package static func stepOf(_ index: Int, _ count: Int) -> String { "Step \(index) of \(count)" }

    /// The assistant's name: the setting, else what the status says, else a phrase.
    package static func assistant(_ facts: WizardFacts, status: StatusReport? = nil) -> String {
        facts.text("ASSISTANT_NAME") ?? Wording.assistant(status) ?? "the assistant"
    }

    // MARK: - Welcome

    package static let welcomeTitle = "Welcome to Keryx"

    /// Under the title: what Keryx does, or that setup goes on; nothing for a review.
    package static func welcome(mode: SetupWizardMode, resuming: Bool, assistant: String) -> String? {
        if mode == .review { return nil }
        return resuming ? "Pick up where you left off."
            : "\(assistant) answers your phone calls and runs coding sessions on this Mac."
    }

    package static func welcomeButton(resuming: Bool) -> String { resuming ? "Continue Setup" : "Get Started" }

    /// What a new owner will need, said before they start.
    package static let welcomeNeeds = "You need an OpenAI API key, a Claude or ChatGPT plan, and a Twilio account "
        + "with a phone number."

    package static let needsUpdatingTitle = "Keryx Needs Updating"
    package static let needsUpdating = "Update Keryx, then open setup again."
    package static let notFoundTitle = "Keryx Wasn't Found"
    package static let notFound = "Install Keryx, or choose the folder it's in."
    package static let checkingThisMac = "Checking this Mac…"

    // MARK: - About You

    package static let aboutTitle = "About You"
    /// The number fields' tooltip; the first of several says it is called first.
    package static func callersCaption(_ assistant: String) -> String { "\(assistant) answers calls from these numbers only" }
    package static let ownerPlaceholder = "the owner"
    package static func ringsThisOne(_ assistant: String) -> String { "\(assistant) calls this number first" }

    // MARK: - Models

    package static let modelsTitle = "Voice and Agent"
    package static func voicePlace(_ place: VoicePlace) -> String {
        switch place {
        case .openai: "OpenAI"
        case .thisMac: "This Mac"
        case .elsewhere: "Your Own Server"
        }
    }

    /// What the voice costs there, beside its name.
    package static func voiceCaption(_ place: VoicePlace) -> String? {
        switch place {
        case .openai: "About $0.06 to $0.11 a minute"
        case .thisMac: "Free, slower"
        case .elsewhere: nil
        }
    }

    package static func workPlace(_ place: WorkPlace) -> String {
        switch place {
        case .claude: "Claude"
        case .codex: "Codex"
        case .thisMac: "This Mac"
        case .elsewhere: "Your Own Server"
        }
    }

    package static func workCaption(_ place: WorkPlace) -> String? {
        place == .thisMac ? "Free, needs 32 GB of memory" : nil
    }

    /// The Language Model pop-up's tooltip while the voice uses the agent's.
    package static func sharedWords(tight: Bool, assistant: String) -> String {
        tight ? "Not enough memory for a second model, so \(assistant) replies more slowly"
            : "\(assistant) replies a little more slowly than with a model of its own"
    }
    /// The Language Model while the voice's words come from elsewhere, chosen in Voice.
    package static let asSetNow = "As Set in Settings"
    package static let loading = "Loading…"
    package static let chooseModel = "Choose a Model"

    /// Where an API key is made, by the setting it goes in.
    package static func keyPage(_ key: String) -> URL? {
        switch key {
        case "OPENAI_API_KEY", "CODEX_API_KEY": URL(string: "https://platform.openai.com/api-keys")
        case "ANTHROPIC_API_KEY": URL(string: "https://console.anthropic.com/settings/keys")
        default: nil
        }
    }

    /// How a cloud agent is signed in, from the doctor's word for its credential.
    package static func signedIn(_ how: String?, agent: String) -> String {
        let said = how?.lowercased() ?? ""
        if said.contains("key") { return "Signed in with an API key" }
        if said.contains("subscription") || said.contains("login") || said.contains("plan") || said.contains("oauth") {
            return agent == "Codex" ? "Signed in on your ChatGPT plan" : "Signed in on your \(agent) plan"
        }
        return "Signed in to \(agent)"
    }

    // MARK: - PIN

    package static func pinCaption(_ assistant: String) -> String {
        "You enter it on a call before \(assistant) acts on a request"
    }
    package static let pinNow = "Choose Now"
    package static let pinLater = "On First Call"

    // MARK: - Phone Line

    package static let phoneTitle = "Phone Line"
    package static func phoneSentence(_ assistant: String) -> String {
        "A number to call \(assistant) on, and a way for Twilio to reach this Mac."
    }
    package static let setUpLater = "Set Up Later"
    /// Beside Point It Here….
    package static let pointHereCaption = "Twilio still sends calls to the old address. This is the one change "
        + "Keryx makes outside this Mac."
    /// Sub-step 1, before an account is connected.
    package static let twilioIntro = "Your Account SID and Auth Token are on the front page of the Twilio "
        + "Console. No account yet? A trial one is free and comes with a number."
    /// Sub-step 3: why, before anything is asked.
    package static let reachIntro = "Twilio has to be able to reach this Mac from the internet. Keryx uses "
        + "Cloudflare Tunnel, a small free program, to let calls in."
    package static let addressLabel = "Address for calls"
    package static let addressCaption = "A hostname on a domain you own, routed to this tunnel in Cloudflare."
    package static let noDomain = "No domain? Cloudflare Tunnel needs one that you own. Choose Set Up Later, "
        + "and come back to Settings › Phone when you have one."
    package static let tunnelMissing = "Not installed yet"
    /// Under "Installing Cloudflare Tunnel…": Homebrew's own lines are for Show Details.
    package static let tunnelInstalling = "Homebrew is downloading it. This takes a minute."
    /// Installed where Homebrew puts it, which the PATH Keryx runs with does not reach.
    package static let tunnelOutsidePath = "Installed, in a folder Keryx doesn't look in yet"

    // MARK: - Checking and Ready

    package static let checkingTitle = "Checking"
    package static let readyTitle = "You're Ready"
    package static let nearlyTitle = "Nearly Ready"

    package static func ready(number: String?) -> String {
        "Call \(number.map(PhoneDisplay.format) ?? "your Twilio number") from your phone."
    }

    package static let nearlyReady = "Connect Twilio in Settings › Phone to take calls."

    /// Everything set up, but the number still rings its old address.
    package static let notPointed = "Point your number to this Mac in Settings › Phone."

    /// A row's title: the four by name, any other step by the plan's title.
    package static func checkRow(_ row: CheckRow, plan: SetupPlan?) -> String {
        switch row {
        case .voice: "Voice"
        case .work: "Agent"
        case .phone: "Phone"
        case .service: answeringCalls
        case let .step(id):
            switch id {
            case "owner": "Your Details"
            case "pin": "Your PIN"
            case "local": "This Mac's Models"
            default: plan?.step(id).map(stepTitle) ?? Wording.titleCase(id)
            }
        }
    }

    /// A plan step's title as the app says it, in title case: the CLI's, but for the step
    /// that starts Keryx, whose CLI title ("Background service") the owner never reads.
    package static func stepTitle(_ step: SetupStep) -> String {
        step.id == "service" ? answeringCalls : Wording.titleCase(step.title)
    }

    /// A step's `why` in the app's words: each setting's key said by its title.
    package static func why(_ step: SetupStep?, titles: [String: String]) -> String? {
        guard var why = step?.why, !why.isEmpty else { return nil }
        // "Owner name: …": the check's own title before the colon, which the row's says already.
        if let colon = why.range(of: ": "), why[..<colon.lowerBound].count < 32,
           !why[..<colon.lowerBound].contains("/") {
            why = String(why[colon.upperBound...])
        }
        return Wording.sentence(Wording.capitalised(CheckWording.detail(why, titles: titles).text))
    }

    /// The service step and the Overview's group for it: said as what it is for, the unit
    /// itself kept out of sight.
    package static let answeringCalls = "Answering Calls"
    package static func serviceSentence(_ assistant: String) -> String {
        "While Keryx is open, \(assistant) answers your calls."
    }
    package static let whenever = "Optional"
}

/// A phone number as a person reads it: E.164 grouped where the grouping is certain (+1, +44),
/// else as saved.
package enum PhoneDisplay {
    package static func format(_ number: String) -> String {
        let digits = number.dropFirst()
        guard number.hasPrefix("+"), digits.allSatisfy(\.isNumber) else { return number }
        if digits.hasPrefix("1"), digits.count == 11 {
            let rest = Array(digits.dropFirst())
            return "+1 \(String(rest[0..<3])) \(String(rest[3..<6])) \(String(rest[6...]))"
        }
        if digits.hasPrefix("44"), digits.count == 12 {
            let rest = Array(digits.dropFirst(2))
            return "+44 \(String(rest[0..<4])) \(String(rest[4...]))"
        }
        return number
    }
}
