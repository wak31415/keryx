import Foundation
import Testing
@testable import KeryxKit
import KeryxPreview
import KeryxTestSupport
@testable import KeryxUI

/// The app's half of `setup-parity.json`: for each run's answers, the commands the setup
/// wizard sends are the ones `tests/setup/test_mac_parity.py` replays against `keryx setup`.
@MainActor @Suite struct SetupParityTests {
    struct Command: Decodable, Equatable, Sendable {
        var argv: [String]
        var stdin: String?
    }

    struct Table: Decodable, Sendable {
        var runs: [String: [Command]]
    }

    nonisolated static let table: Table = {
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appending(path: "KeryxKitTests/Fixtures/setup-parity.json")
        return try! JSONDecoder().decode(Table.self, from: Data(contentsOf: file))
    }()

    /// A new Mac's settings, with `values` saved.
    static func facts(_ values: [String: JSONValue] = [:]) -> WizardFacts {
        WizardFacts(plan: PreviewData.setupPlan, config: PreviewData.config.map { row in
            var row = row
            row.set = values[row.key] != nil
            row.value = values[row.key] ?? (row.key == "AGENT_BACKEND" ? .string("claude") : nil)
            return row
        })
    }

    static func aboutYou(_ answers: AboutYouAnswers, pin: PinChoice, _ model: AppModel) async {
        let save = PinRules.save(PreviewData.pinNone, choice: pin, folded: false, stepDone: false)
        _ = await AboutYouSave.run(answers.writes(from: facts()), pin: save, digits: "482915",
                                   status: PreviewData.pinNone, model: model)
    }

    static func models(_ choice: ModelsChoice, _ model: AppModel, voice: VoiceStatus = PreviewData.voice) async {
        _ = await WizardWrite.apply(
            ModelsRules.writes(choice, facts: facts(), voice: voice, models: PreviewData.models), with: model)
    }

    /// Each run's answers, given to the frames as their Continue, Check and Save give them.
    static let answers: [String: @MainActor (AppModel) async -> Void] = [
        "about you": { model in
            await aboutYou(AboutYouAnswers(name: "Ada", assistant: "Vega", numbers: ["+447700900123", "+15550100200"]),
                           pin: .now, model)
        },
        "the PIN left to the first call": { model in
            await aboutYou(AboutYouAnswers(name: "Ada", assistant: "", numbers: ["+15550001111"]), pin: .firstCall, model)
        },
        "OpenAI's voice and Codex": { model in
            _ = await model.setSecret("OPENAI_API_KEY", value: "sk-test")
            await models(ModelsChoice(voice: .openai, work: .codex), model)
        },
        "a voice and a model on servers elsewhere": { model in
            _ = await model.useVoiceServer(url: "http://gpu-box:8765", key: .stored, keepAnyway: false)
            _ = await model.set(key: "LOCAL_AGENT_BASE_URL", to: "http://gpu-box:11434")
            await models(ModelsChoice(voice: .elsewhere, work: .elsewhere, serverModel: "gpt-oss-20b",
                                      harness: "openai-responses"), model)
        },
        "about you, then the phone": { model in
            await aboutYou(AboutYouAnswers(name: "", assistant: "", numbers: ["+1 555 000 1111"]), pin: .now, model)
            _ = await model.set(key: "TWILIO_ACCOUNT_SID", to: "AC" + String(repeating: "0", count: 32))
            _ = await model.setSecret("TWILIO_AUTH_TOKEN", value: "tok")
            let steps = PhoneSteps(facts: facts(), numbers: PreviewData.phoneNumbers, tunnel: PreviewData.phoneTunnel,
                                   webhooks: nil)
            _ = await WizardWrite.apply(steps.writes(pickedNumber: "+15550001111", typedHost: "ada.ngrok-free.dev"),
                                        with: model)
            _ = await model.applyPhoneWebhooks()
        },
        "the phone left for later": { model in
            _ = await WizardWrite.apply(PhoneSteps.later(facts()), with: model)
        },
    ]

    @Test(arguments: table.runs.keys.sorted())
    func theAppSendsWhatTheTerminalsAnswersAreHeldTo(_ run: String) async throws {
        let (model, fake) = SetupWizardTests.model()
        let give = try #require(Self.answers[run])
        await give(model)
        let sent = fake.requests.map { request in
            Command(argv: Array(request.arguments.dropFirst(KeryxLocation.fixture.prefixArguments.count)),
                    stdin: request.stdin.map { String(decoding: $0, as: UTF8.self) })
        }
        let changes = sent.filter { command in
            command.stdin != nil || command.argv.starts(with: ["config", "set"])
                || command.argv.starts(with: ["config", "unset"]) || command.argv.starts(with: ["setup", "mark"])
                || command.argv.starts(with: ["voice", "use"]) || command.argv.contains("--apply")
        }
        #expect(changes == Self.table.runs[run])
    }
}
