import Foundation
import Testing
@testable import KeryxKit
import KeryxPreview
@testable import KeryxUI

/// The Overview's "Needs your attention": at most one plain sentence per doctor section,
/// each taking you to the one place that fixes it. Optional things nobody turned on never
/// appear; something set but broken does.
@MainActor @Suite struct OverviewMessagesTests {
    func check(_ section: String, _ name: String, severity: String = "hard", unset: Bool = true,
               fix: String? = nil, ok: Bool = false) -> DoctorCheck {
        DoctorCheck(name: name, detail: "", severity: severity, section: section, state: ok ? "ok" : "missing",
                    ok: ok, unset: unset, title: nil, unknown: nil, fix: fix)
    }

    func report(_ checks: [DoctorCheck]) -> DoctorReport {
        var report = PreviewData.doctor
        report.checks = checks
        report.ok = checks.allSatisfy(\.ok)
        return report
    }

    /// Keryx not installed is soft and unset to doctor, but it is why calls go unanswered:
    /// said, with Start, as the status card above says it is not running.
    @Test func keryxNotInstalledIsSaid() {
        let notInstalled = check("service", "background process", severity: "soft", unset: true,
                                 fix: "service:install")
        let messages = OverviewMessages.of(report([notInstalled]), status: nil, context: SetupContext(), assistant: nil)
        #expect(messages.map(\.text) == ["Keryx isn't answering calls"])
        #expect(messages.map(\.action) == [.start])
        // Another soft, unset check is still something optional left off.
        let optional = check("plugins", "check_email", severity: "soft", unset: true)
        #expect(OverviewMessages.of(report([optional]), status: nil, context: SetupContext(), assistant: nil).isEmpty)
    }

    @Test func thePreviewsChecksAreFourPlainSentences() {
        let messages = OverviewMessages.of(PreviewData.doctor, status: nil, context: SetupContext(), assistant: "Lyra")
        #expect(messages.map(\.text) == [
            "Add an OpenAI API key for the voice",
            "Sign in to Claude to run sessions",
            "Connect a phone line",
            "Email answers is on but Google isn't connected",
        ])
        #expect(messages.map(\.action) == [
            .request(.setting(key: "OPENAI_API_KEY")), .request(.signIn(.claude)), .request(.phoneAccount),
            .request(.signIn(.google)),
        ])
    }

    @Test func softAndUnsetIsNeverSaidButSoftAndBrokenIs() {
        let quiet = report([check("plugins", "cluster_stats", severity: "soft", unset: true, fix: "plugin:cluster_stats")])
        #expect(OverviewMessages.of(quiet, status: nil, context: SetupContext(), assistant: nil).isEmpty)
        let broken = report([check("plugins", "cluster_stats", severity: "soft", unset: false, fix: "plugin:cluster_stats")])
        let said = OverviewMessages.of(broken, status: nil, context: SetupContext(), assistant: nil)
        #expect(said.map(\.action) == [.request(.plugin(name: "cluster_stats"))])
    }

    @Test func oneSentencePerSectionAndEachSectionItsPlace() {
        let messages = OverviewMessages.of(report([
            check("phone", "PUBLIC_HOST", fix: "phone:tunnel"), check("phone", "Twilio credentials", fix: "phone:account"),
            check("owner", "PIN", fix: "pin"), check("google", "google", fix: "integration:google"),
            check("settings", "config file"), check("service", "Keryx running", fix: "start"),
            check("security", "secret files private"), check("local", "model server", fix: "models:start"),
        ]), status: nil, context: SetupContext(), assistant: "Lyra")
        #expect(messages.map(\.section) == ["phone", "owner", "google", "settings", "service", "security", "local"])
        #expect(messages.map(\.action) == [
            .request(.settings(.phone)), .request(.setPin), .request(.connect(integration: "google")),
            .request(.settings(.advanced)), .start, .fixPermissions, .request(.local(.agents)),
        ])
    }

    /// A newer version on disk is Apply Changes in the toolbar, never a line here too.
    @MainActor @Test func aNewerVersionOnDiskIsApplyChangesNotALine() {
        var status = PreviewData.status
        status.health.reachable = true
        status.version.running = "v0.1.0"
        status.version.checkout = "v0.1.0-3-gabc"
        #expect(OverviewMessages.of(report([]), status: status, context: SetupContext(), assistant: nil).isEmpty)
        #expect(AboutSection.pending(status) != nil)
    }

    /// `doctor --fix` only tightens file modes: Fix is offered for those checks alone.
    @Test func onlyLooseFilesAreOfferedFix() {
        for name in ["secret files private", "data dir private"] {
            let said = OverviewMessages.of(report([check("security", name, severity: "soft", unset: false)]),
                                           status: nil, context: SetupContext(), assistant: nil)
            #expect(said.map(\.action) == [.fixPermissions], "\(name)")
        }
        let folder = OverviewMessages.of(report([check("security", "data dir writable")]),
                                         status: nil, context: SetupContext(), assistant: nil)
        #expect(folder.map(\.text) == ["Keryx can't write to its data folder"])
        #expect(folder.map(\.action) == [.request(.settings(.advanced))])
        let git = OverviewMessages.of(report([check("security", "outside git", severity: "soft", unset: false)]),
                                      status: nil, context: SetupContext(), assistant: nil)
        #expect(git.map(\.action) == [.request(.settings(.advanced))])
    }
}
