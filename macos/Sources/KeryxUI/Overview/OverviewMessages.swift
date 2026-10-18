import KeryxKit

/// One thing on the Overview that needs the owner: a plain sentence, and what clicking it
/// does — the one place that fixes it, as System Settings' own messages do.
struct OverviewMessage: Equatable, Identifiable {
    enum Action: Equatable {
        /// Shows where it is fixed (`AppModel.request`), on the row when it can.
        case request(AppRequest)
        /// Keryx started answering calls: the status card's Start.
        case start
        /// `keryx doctor --fix`: Keryx's secret files made owner-only.
        case fixPermissions
        /// The restart that loads the newer version.
        case restart
    }

    let section: String
    let text: String
    let action: Action

    var id: String { section }
}

/// The doctor's report as the Overview says it: at most one sentence per section, in the
/// doctor's order. A hard failure is said; a soft one only when something is set and still
/// does not work — an optional thing nobody turned on is never a message.
enum OverviewMessages {
    static func of(_ doctor: DoctorReport?, status: StatusReport?, context: SetupContext,
                   assistant: String?) -> [OverviewMessage] {
        let who = assistant ?? "The assistant"
        var messages: [OverviewMessage] = []
        for check in doctor?.checks ?? [] where says(check) && !messages.contains(where: { $0.section == check.section }) {
            guard let text = sentence(check, who: who, context: context) else { continue }
            messages.append(OverviewMessage(section: check.section, text: text, action: action(check)))
        }
        if let status, AboutSection.pending(status) != nil {
            messages.append(OverviewMessage(section: "version", text: "A restart will load the latest version",
                                            action: .restart))
        }
        return messages
    }

    /// Worth saying: failed, hard — or soft and set — and not merely unasked (Twilio not
    /// answering is no fault of the setup).
    static func says(_ check: DoctorCheck) -> Bool {
        !check.ok && !check.couldNotAsk && (check.severity == "hard" || !check.unset)
    }

    /// The sentence for a check's section; nil for a section the Overview leaves to the
    /// setup (the profile, the project briefs, a migration, which has a screen of its own).
    static func sentence(_ check: DoctorCheck, who: String, context: SetupContext) -> String? {
        let fix = FixAction(check.fix)
        switch check.section {
        case "voice":
            return fix == .secret("OPENAI_API_KEY") ? "\(who) can't speak — add your OpenAI key"
                : "\(who) can't speak yet — finish the voice settings"
        case "agents":
            if case let .signIn(provider)? = fix { return "\(SignInWording.name(provider)) isn't signed in, so tasks can't run" }
            return "Tasks can't run yet — finish the agent settings"
        case "local":
            return "The local model isn't ready yet"
        case "owner":
            return fix == .pin ? "Callers can't be trusted yet — set a PIN" : "Keryx doesn't know who may call yet"
        case "phone":
            switch fix {
            case .phoneWebhooks?: return "Calls to your number go elsewhere — point it here"
            case .phoneTunnel? where !check.unset: return "Calls can't reach this Mac — check the tunnel"
            default: return "Calls can't reach you yet — connect your phone line"
            }
        case "google":
            return "Google isn't connected for the agents"
        case "plugins":
            let tool = context.pluginTitle(check.name) ?? check.displayTitle
            switch fix {
            case let .signIn(provider)?:
                return "\(tool) is on but \(SignInWording.name(provider)) isn't connected"
            case let .integration(id)?:
                let account = context.integrationTitle(id) ?? FixAction.integrationNames[id] ?? id
                return "\(tool) is on but \(account) isn't connected"
            default:
                return "\(tool) isn't working"
            }
        case "issues":
            return "Issue reports are on but GitHub isn't ready"
        case "settings":
            return "Keryx can't read some of its settings"
        case "service":
            return "Keryx isn't answering calls"
        case "security":
            switch check.name {
            case _ where fixedByDoctor.contains(check.name): return "Some of Keryx's private files can be read by others"
            case "data dir writable": return "Keryx can't write to its data folder"
            case "outside git": return "Keryx's private files are inside a git folder"
            default: return "Keryx can't read some of its settings"
            }
        case "profile", "projects", "import":
            return nil
        default:
            return "\(title(ofSection: check.section)) needs attention"
        }
    }

    /// The checks `keryx doctor --fix` mends: it makes files and folders owner-only, and
    /// nothing else.
    static let fixedByDoctor: Set<String> = ["secret files private", "data dir private"]

    /// A message's button, for one that does something in place; nil for one that shows a
    /// place, whose sentence is the click.
    static func button(_ action: OverviewMessage.Action) -> String? {
        switch action {
        case .request: nil
        case .start: "Start"
        case .fixPermissions: "Fix"
        case .restart: "Restart…"
        }
    }

    /// A section the doctor names that this build has no sentence for, by name.
    static func title(ofSection section: String) -> String {
        Wording.capitalised(section.replacingOccurrences(of: "_", with: " "))
    }

    /// Where a click takes you: the check's own fix where it names a place, else its
    /// section's place.
    static func action(_ check: DoctorCheck) -> OverviewMessage.Action {
        switch check.section {
        case "service": return .start
        case "security" where fixedByDoctor.contains(check.name): return .fixPermissions
        default: break
        }
        switch FixAction(check.fix) {
        case let .signIn(provider)?: return .request(.signIn(provider))
        case let .secret(key)?, let .setting(key)?: return .request(.setting(key: key))
        case let .plugin(name)?: return .request(.plugin(name: name))
        case let .integration(id)?: return .request(.connect(integration: id))
        case .pin?: return .request(.setPin)
        case .phoneAccount?: return .request(.phoneAccount)
        case .phoneWebhooks?: return .request(.pointHere)
        case .voiceHere?, .voiceDownload?, .voiceLLM?: return .request(.local(.voice))
        case .startModelServer?, .chooseModel?: return .request(.local(.agents))
        case .startKeryx?: return .start
        case .phoneTunnel?, .migrate?, nil: break
        }
        switch check.section {
        case "voice": return .request(.settings(.voice))
        case "agents": return .request(.settings(.agents))
        case "local": return .request(.local(.agents))
        case "owner", "phone": return .request(.settings(.phone))
        case "google", "issues": return .request(.show(.integrations))
        case "plugins": return .request(.show(.tools))
        default: return .request(.settings(.advanced))
        }
    }
}
