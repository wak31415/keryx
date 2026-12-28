import KeryxKit
import SwiftUI

/// Whether a coding agent is signed in, as `keryx auth status` reads it: from the doctor's
/// check for that agent (`Claude Code agent`, `Codex agent`, " (default)" after the
/// default's), which an agent that is not enabled has none of. Its detail is the credential
/// when it is ready ("stored subscription login"), else "not installed", "the claude program
/// is missing" or "not signed in".
enum AgentSignInWording {
    enum State: Equatable {
        /// Ready, and on what: the credential the doctor names ("stored subscription login").
        case signedIn(String?)
        case notSignedIn
        /// Its SDK, or the program it runs, is not installed.
        case notInstalled
        /// Not among the agents enabled, so the doctor does not check it.
        case notEnabled
        /// The doctor has not been read yet.
        case unknown
    }

    /// The doctor check's name each agent's starts with (`auth status`'s prefixes).
    static func checkPrefix(_ provider: SignInProvider) -> String? {
        switch provider {
        case .claude: "Claude Code agent"
        case .codex: "Codex agent"
        case .google, .slack, .github: nil
        }
    }

    /// The sign-in's fix id (`signin:claude`): the doctor's own word that it needs one.
    static func fixId(_ provider: SignInProvider) -> String { "signin:" + provider.rawValue }

    /// Read first from the doctor's fix ids — a check that offers this sign-in is one that is
    /// not signed in — then from the agent's check: ready, or (offering no fix) not
    /// installed. A CLI from before fix ids is read from the check's detail.
    static func state(_ provider: SignInProvider, doctor: DoctorReport?) -> State {
        guard let doctor else { return .unknown }
        if doctor.checks.contains(where: { $0.fix == fixId(provider) }) { return .notSignedIn }
        guard let prefix = checkPrefix(provider),
              let check = doctor.checks.first(where: { $0.name.hasPrefix(prefix) }) else { return .notEnabled }
        let detail = check.detail.trimmingCharacters(in: .whitespaces)
        if check.ok {
            // The credential; after "; " when a CLI from before put where the program is first.
            let how = detail.range(of: "; ").map { String(detail[$0.upperBound...]) } ?? detail
            return .signedIn(how.isEmpty ? nil : how)
        }
        // A doctor that gives fix ids offers a sign-in for every agent that wants one: one
        // that is not ready and offers none is not installed.
        if speaksFixIds(doctor) { return .notInstalled }
        let missing = detail.hasPrefix("not installed") || detail.hasSuffix("program is missing")
            || detail.contains("CLI not found")
        return missing ? .notInstalled : .notSignedIn
    }

    /// The doctor is one that gives each check a `fix` (and `hint`): some check carries one.
    static func speaksFixIds(_ doctor: DoctorReport) -> Bool {
        doctor.checks.contains { $0.fix != nil || $0.hint != nil }
    }
}
