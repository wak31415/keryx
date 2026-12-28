import Foundation
import Testing
@testable import KeryxKit

/// What the setup wizard asks of the main window: the section each request shows, and
/// how long a request stays pending.
@MainActor
@Suite struct AppRequestTests {
    func makeModel() -> AppModel {
        AppModel(locator: StubLocator(), makeClient: { _ in StubClient() },
                 preferences: Preferences(defaults: freshDefaults()), timing: AppModelTests.noPoll)
    }

    @Test func eachRequestShowsTheSectionThatAnswersIt() {
        #expect(AppRequest.show(.tools).destination == .tools)
        #expect(AppRequest.settings(.agents).destination == .settings)
        #expect(AppRequest.setPin.destination == .settings)
        #expect(AppRequest.signIn(.claude).destination == .settings)
        #expect(AppRequest.signIn(.codex).destination == .settings)
        for provider in [SignInProvider.google, .slack, .github] {
            #expect(AppRequest.signIn(provider).destination == .integrations)
        }
        #expect(AppRequest.connect(integration: "google").destination == .integrations)
        #expect(AppRequest.setUpVoiceHere.destination == .settings)
        #expect(AppRequest.phoneAccount.destination == .settings)
        #expect(AppRequest.pointHere.destination == .settings)
        #expect(AppRequest.plugin(name: "check_email").destination == .tools)
    }

    @Test func eachSettingsRequestNamesItsTab() {
        #expect(AppRequest.settings(.approvals).settingsTab == .approvals)
        #expect(AppRequest.local(.voice).settingsTab == .voice)
        #expect(AppRequest.local(.agents).destination == .settings)
        #expect(AppRequest.setPin.settingsTab == .phone)
        #expect(AppRequest.signIn(.claude).settingsTab == .agents)
        #expect(AppRequest.signIn(.codex).settingsTab == .agents)
        #expect(AppRequest.setUpVoiceHere.settingsTab == .voice)
        #expect(AppRequest.phoneAccount.settingsTab == .phone)
        #expect(AppRequest.pointHere.settingsTab == .phone)
        #expect(AppRequest.setting(key: "X").settingsTab == nil, "the settings say which")
        #expect(AppRequest.signIn(.google).settingsTab == nil)
    }

    @Test func aRequestSelectsItsSectionAndTabAndWaitsToBeAnswered() {
        let model = makeModel()
        model.request(.setPin)
        #expect(model.selection == .settings)
        #expect(model.settingsTab == .phone)
        #expect(model.requested == .setPin)
        model.didHandle(.setPin)
        #expect(model.requested == nil)
    }

    @Test func aSettingRequestOpensTheTabItsRowIsOn() {
        let model = makeModel()
        model.config = Loadable(value: [
            ConfigRow(key: "VAD_THRESHOLD", group: "realtime", tab: "voice", description: "", source: "default",
                      type: "number", required: false, set: false, secret: false, serviceWritable: true,
                      protected: false, value: nil, choices: nil),
        ])
        model.request(.setting(key: "VAD_THRESHOLD"))
        #expect((model.selection, model.settingsTab) == (.settings, .voice))
        model.request(.setting(key: "UNKNOWN"))
        #expect(model.settingsTab == .voice, "a key the settings do not name leaves the tab as it was")
    }

    @Test func answeringAnOlderRequestLeavesANewerOne() {
        let model = makeModel()
        model.request(.signIn(.google))
        model.request(.connect(integration: "google"))
        model.didHandle(.signIn(.google))
        #expect(model.requested == .connect(integration: "google"))
        #expect(model.selection == .integrations)
    }

    @Test func choosingAnotherSectionDropsAnUnansweredRequest() {
        let model = makeModel()
        model.request(.setUpVoiceHere)
        model.selection = .settings
        #expect(model.requested == .setUpVoiceHere, "the same section keeps it")
        model.selection = .sessions
        #expect(model.requested == nil)
        // A request for another section replaces the one before, whatever it was.
        model.request(.setPin)
        model.request(.show(.tools))
        #expect(model.requested == .show(.tools))
        #expect(model.selection == .tools)
    }
}
