import KeryxKit

/// How the Overview says whether Keryx is answering calls, and its tunnel's unit. The app
/// starts and stops Keryx's unit itself, so the unit and its manager are never named, and
/// the word "service" is never said.
enum ServiceWording {
    /// The Overview's headline: a dot (or a spinner while it starts or stops), the state, a
    /// line under it when there is more to say, and whether Start is offered, only when Keryx
    /// should run and doesn't, as the fallback for a start that failed or never ran.
    struct Answering: Equatable {
        var tone: StatusDot.Tone
        var text: String
        var hint: String?
        var busy = false
        var offersStart = false
        /// What Keryx printed, for Show Details only: never the line.
        var details: String?
    }

    /// What is said while the first start waits for the last Quit's stop to finish.
    static let finishingStop = "Finishing stopping…"

    /// The headline from the status, what keeping Keryx answering asks for (`step`), the start
    /// or stop under way (`change`), the last start's failure, and whether the first start is
    /// waiting for the last Quit's stop (`finishingStop`).
    static func answering(_ status: StatusReport, step: AnsweringStep, change: AppModel.ServiceChange?,
                          failure: KeryxError?, finishingStop: Bool = false) -> Answering {
        let s = status.service
        if finishingStop { return Answering(tone: .inactive, text: Self.finishingStop, busy: true) }
        switch change {
        case .installing?: return Answering(tone: .inactive, text: "Starting…", busy: true)
        case .uninstalling?: return Answering(tone: .inactive, text: "Stopping…", busy: true)
        case nil: break
        }
        if status.health.reachable || (s.ok && s.installed && s.active) {
            return Answering(tone: .ok, text: "Keryx is answering calls")
        }
        if !s.ok {
            return Answering(tone: .warning, text: "Keryx couldn't be checked",
                             hint: s.error.flatMap { AppFacing.isFit($0) ? Wording.sentence($0) : nil })
        }
        if let failure {
            // The app's own words; what Keryx printed only under Show Details.
            return Answering(tone: .error, text: "Keryx couldn't start", offersStart: true,
                             details: failure.said("Keryx couldn't start answering calls.").detail)
        }
        return Answering(tone: .inactive, text: "Keryx isn't answering calls", offersStart: step == .start)
    }

    /// The tunnel's unit in a word.
    static func tunnel(_ unit: UnitState) -> (tone: StatusDot.Tone, text: String) {
        switch (unit.installed, unit.active) {
        case (false, _): (.inactive, "Not installed")
        case (true, true): (.ok, "Running")
        case (true, false): (.inactive, "Not running")
        }
    }
}
