import Foundation
import Testing
@testable import KeryxKit
import KeryxPreview

/// Settings' Apply: each part only once the one before has worked, and a failure leaves what
/// was in use as it was.
@MainActor
@Suite struct ApplyTests {
    func makeModel(client: StubClient) async -> AppModel {
        let model = AppModel(locator: StubLocator(), makeClient: { _ in client },
                             preferences: Preferences(defaults: freshDefaults()),
                             timing: AppModelTests.noPoll)
        await model.start()
        await model.refresh(.models, .voice, .config)
        return model
    }

    static func setup(_ events: [VoiceSetupEvent]) -> @Sendable (String?) -> VoiceSetupStream {
        { _ in
            VoiceSetupStream(AsyncThrowingStream { continuation in
                for event in events { continuation.yield(event) }
                continuation.finish()
            })
        }
    }

    static let previous = ["VOICE_SERVER_STT": "parakeet-tdt", "VOICE_SERVER_TTS": "kokoro",
                           "VOICE_SERVER_VOICE": "af_heart"]

    @Test func aSpeechModelIsWrittenThenTheVoiceServerRestartsOnIt() async {
        let client = StubClient { $0.voiceHere = Self.setup([.done(baseURL: "http://127.0.0.1:8765/v1")]) }
        let model = await makeModel(client: client)
        defer { model.stop() }
        let outcome = await model.applyVoiceHere(settings: ["VOICE_SERVER_STT": "whisper"], previous: Self.previous,
                                                 llm: nil, setUp: false)
        #expect(outcome == .success(true))
        let written = client.calls.firstIndex(of: "config set VOICE_SERVER_STT whisper")
        let started = client.calls.firstIndex(of: "voice use here")
        #expect(written != nil && started != nil && written! < started!)
    }

    @Test func aSetupThatFailsPutsTheSettingsBack() async {
        let client = StubClient { $0.voiceHere = Self.setup([.error("The speech models could not be downloaded.")]) }
        let model = await makeModel(client: client)
        defer { model.stop() }
        let outcome = await model.applyVoiceHere(settings: ["VOICE_SERVER_STT": "whisper"], previous: Self.previous,
                                                 llm: nil, setUp: true)
        #expect(outcome == .success(false))
        let back = client.calls.lastIndex(of: "config set VOICE_SERVER_STT parakeet-tdt")
        let started = client.calls.firstIndex(of: "voice use here")
        #expect(back != nil && started != nil && started! < back!)
        #expect(model.voiceSetup.phase == .failed("The speech models could not be downloaded."), "its run says why")
    }

    /// The voice LLM's change restarts the voice server itself: no second restart follows.
    @Test func aVoiceLLMChangeThatRestartedTheVoiceIsEnough() async {
        let done = VoiceLLMChosen(source: "here", model: "qwen3.5-4b", url: "http://127.0.0.1:8091/v1",
                                  voiceRestarted: true, voiceRestartNeeded: false)
        let client = StubClient {
            $0.voiceLLM = { _ in VoiceLLMStream(AsyncThrowingStream { $0.yield(.done(done)); $0.finish() }) }
        }
        let model = await makeModel(client: client)
        defer { model.stop() }
        let outcome = await model.applyVoiceHere(settings: ["VOICE_SERVER_VOICE": "af_bella"], previous: Self.previous,
                                                 llm: .here(model: "qwen3.5-4b"), setUp: false)
        #expect(outcome == .success(true))
        #expect(client.calls.contains("voice llm here qwen3.5-4b"))
        #expect(!client.calls.contains { $0.hasPrefix("voice use here") })
    }

    @Test func aVoiceLLMChangeThatFailsSetsNothingUp() async {
        let client = StubClient {
            $0.voiceLLM = { _ in VoiceLLMStream(AsyncThrowingStream { $0.yield(.error("It didn't come up.")); $0.finish() }) }
        }
        let model = await makeModel(client: client)
        defer { model.stop() }
        let outcome = await model.applyVoiceHere(settings: [:], previous: Self.previous,
                                                 llm: .here(model: "qwen3.5-4b"), setUp: true)
        #expect(outcome == .success(false))
        #expect(!client.calls.contains { $0.hasPrefix("voice use here") })
    }

    /// The local agent on this Mac: the model chosen, its server started, and only then the work.
    @Test func theLocalAgentGetsTheWorkOnlyOnceItsServerServes() async {
        let started = ModelServerStarted(url: "http://127.0.0.1:8090/v1", servedModel: "gpt-oss-20b")
        let client = StubClient {
            $0.modelServer = { _ in ModelServerStream(AsyncThrowingStream { $0.yield(.done(started)); $0.finish() }) }
        }
        let model = await makeModel(client: client)
        defer { model.stop() }
        let outcome = await model.useLocalAgentHere(model: "gpt-oss-20b", start: true)
        #expect(outcome == .success(true))
        let chosen = client.calls.firstIndex { $0.hasPrefix("models use gpt-oss-20b") }
        let start = client.calls.firstIndex(of: "models start")
        let work = client.calls.firstIndex(of: "config set AGENT_BACKEND local")
        #expect(chosen != nil && start != nil && work != nil && chosen! < start! && start! < work!)
    }

    @Test func aModelServerThatFailsLeavesTheWorkWhereItWas() async {
        let client = StubClient {
            $0.modelServer = { _ in ModelServerStream(AsyncThrowingStream { $0.yield(.error("No answer.")); $0.finish() }) }
        }
        let model = await makeModel(client: client)
        defer { model.stop() }
        let outcome = await model.useLocalAgentHere(model: nil, start: true)
        #expect(outcome == .success(false))
        #expect(!client.calls.contains { $0.hasPrefix("config set AGENT_BACKEND") })
        #expect(model.modelServerRun.failure != nil)
    }
}
