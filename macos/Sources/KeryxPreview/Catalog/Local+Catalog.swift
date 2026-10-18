import KeryxKit
import KeryxUI
import SwiftUI

extension ScreenCatalog {
    /// Settings › Agents, Local, on this Mac: a Mac with a model in use and others to
    /// download, a download under way and one that failed, a Mac with no local agent yet,
    /// the model server stopped, starting (llama.cpp downloading, then loading), stopping,
    /// failed and refused, the recommended model shown, a list that failed to load, and the
    /// whole window around it; and on Settings › Voice, This Mac, the speech models
    /// downloading, failed and downloaded, and the voice LLM's own server.
    @MainActor static var localEntries: [Entry] {
        let screen = CGSize(width: 720, height: 900)
        // Tall enough for every section down to the catalog's first rows.
        let whole = CGSize(width: 720, height: 1340)
        return [
            Entry("agents-local-populated", size: screen) {
                AgentsView(local: true, place: .thisMac).environment(AppModel.preview())
            },
            Entry("agents-local-downloading", size: CGSize(width: 720, height: 760)) {
                AgentsView(local: true, place: .thisMac).environment(downloading(.holding(done: 4_200_000_000, total: 7_100_000_000)))
            },
            Entry("agents-local-stopping", size: CGSize(width: 720, height: 760)) {
                AgentsView(local: true, place: .thisMac).environment(stopping)
            },
            Entry("agents-local-stale-server", size: CGSize(width: 720, height: 560)) {
                AgentsView(local: true, place: .thisMac).environment(AppModel.preview(client: PreviewClient(models: .success(staleServer))))
            },
            Entry("agents-local-download-failed", size: CGSize(width: 720, height: 760)) {
                AgentsView(local: true, place: .thisMac).environment(downloading(.events([
                    .progress(done: 1_300_000_000, total: 7_100_000_000),
                    .error("The connection to huggingface.co was lost. Try again to pick up where it stopped."),
                ])))
            },
            Entry("agents-local-agent-menu-fallback", size: CGSize(width: 720, height: 560)) {
                AgentsView(local: true, place: .thisMac).environment(AppModel.preview(client: PreviewClient(
                    options: ["LOCAL_AGENT_MODEL": .success(serverDown)])))
            },
            Entry("agents-local-empty-servers", size: CGSize(width: 720, height: 700)) {
                AgentsView(local: true, place: .thisMac).environment(AppModel.preview(client: PreviewClient(
                    models: .success(PreviewData.modelsEmptyServers))))
            },
            Entry("agents-local-server-down", size: whole) {
                AgentsView(local: true, place: .thisMac).environment(AppModel.preview(client: PreviewClient(models: .success(modelServerDown),
                                                                                 options: serverDownOptions)))
            },
            Entry("agents-local-no-llama", size: whole) {
                AgentsView(local: true, place: .thisMac).environment(AppModel.preview(client: PreviewClient(models: .success(noLlama),
                                                                                 options: serverDownOptions)))
            },
            Entry("agents-local-server-installing", size: whole) {
                // No Homebrew: llama.cpp's release build, downloaded with its size known.
                AgentsView(local: true, place: .thisMac).environment(startingServer(.holding([
                    .step(step: "runtime", message: "Installing llama.cpp build b11399, from its releases"),
                    .progress(step: "runtime", done: 9_437_184, total: 31_457_280),
                ]), report: noLlama))
            },
            Entry("agents-local-server-loading", size: whole) {
                AgentsView(local: true, place: .thisMac).environment(startingServer(.holding([
                    .step(step: "runtime", message: "llama.cpp: /opt/homebrew/bin/llama-server"),
                    .step(step: "unit", message: "Installing the model server's service"),
                    .step(step: "start", message: "Loading the model into llama.cpp at http://127.0.0.1:8090/v1"),
                ])))
            },
            Entry("agents-local-server-stopping", size: whole) {
                AgentsView(local: true, place: .thisMac).environment(stoppingServer)
            },
            Entry("agents-local-server-failed", size: whole) {
                AgentsView(local: true, place: .thisMac).environment(startingServer(.events([
                    .step(step: "runtime", message: "llama.cpp is installed.", detail: "/opt/homebrew/bin/llama-server"),
                    .step(step: "unit", message: "Installing the model server's service"),
                    .step(step: "start", message: "Loading the model into llama.cpp at http://127.0.0.1:8090/v1"),
                    .error(StreamFailure("The model server did not come up, so its service was removed.",
                                         detail: "no answer from http://127.0.0.1:8090/v1/models within 600 s; "
                                             + "its log: /Users/you/.local/state/keryx/logs/keryx-llm.err.log")),
                ])))
            },
            Entry("agents-local-server-refused", size: whole) {
                AgentsView(local: true, place: .thisMac).environment(startingServer(.events(
                    PreviewData.modelsStartRefusedLines.compactMap(StreamEvent<ModelServerStarted>.parse))))
            },
            Entry("voice-local-downloading", size: whole) {
                VoiceView(mode: .here).environment(downloadingVoice(.holding([
                    .step(step: "download", message: "Downloading the voice's speech models into the Hugging Face "
                        + "cache: parakeet-tdt to hear, kokoro to speak"),
                    .progress(step: "download", done: 1_363_148_800, total: 2_726_297_600),
                ])))
            },
            Entry("voice-local-download-failed", size: whole) {
                VoiceView(mode: .here).environment(downloadingVoice(.events([
                    .step(step: "download", message: "Downloading the voice's speech models"),
                    .error(StreamFailure("The voice's speech models could not be downloaded.",
                                         detail: "the connection to huggingface.co was lost")),
                ])))
            },
            Entry("voice-local-ready", size: whole) {
                VoiceView(mode: .here).environment(AppModel.preview(client: PreviewClient(voice: .success(PreviewData.voiceHere))))
            },
            Entry("voice-local-models-shown", size: screen) {
                VoiceView(mode: .here).environment({
                    let model = AppModel.preview()
                    model.modelsSpotlight = "voice-models"
                    return model
                }())
            },
            Entry("agents-local-recommended-shown", size: screen) {
                AgentsView(local: true, place: .thisMac).environment({
                    let model = AppModel.preview(client: PreviewClient(models: .success(noAgent),
                                                                       options: serverDownOptions))
                    model.modelsSpotlight = "qwen3-coder-30b-a3b"
                    return model
                }())
            },
            // The voice LLM's own server: running beside the agent's (the memory bar showing
            // all three, over what this Mac gives models), starting, refused for want of a
            // model, a model of its own being chosen from the LLM's Apply; and the sheet's
            // question.
            Entry("voice-local-llm-running", size: whole) {
                VoiceView(mode: .here).environment(AppModel.preview(client: PreviewClient(
                    models: .success(ownLLM), voice: .success(PreviewData.voiceOwnLLM), service: .success(voiceLLMUnit))))
            },
            Entry("voice-local-llm-starting", size: whole) {
                VoiceView(mode: .here).environment({
                    let model = AppModel.preview(client: PreviewClient(
                        models: .success(ownLLM), voice: .success(voiceLLMDown), service: .success(voiceLLMUnit),
                        voiceLLMServer: .holding(Array(PreviewData.voiceLLMServerStartLines.prefix(3)
                            .compactMap(ModelServerEvent.parse)))))
                    model.runVoiceLLMServer()
                    return model
                }())
            },
            Entry("voice-local-llm-refused", size: whole) {
                VoiceView(mode: .here).environment({
                    let model = AppModel.preview(client: PreviewClient(
                        models: .success(ownLLM), voice: .success(voiceLLMDown), service: .success(voiceLLMUnit),
                        voiceLLMServer: .events(PreviewData.voiceLLMServerRefusedLines.compactMap(ModelServerEvent.parse))))
                    model.runVoiceLLMServer()
                    return model
                }())
            },
            Entry("voice-local-llm-choosing", size: whole) {
                VoiceView(mode: .here).environment({
                    let model = AppModel.preview(client: PreviewClient(voiceLLM: .holding(Array(
                        PreviewData.voiceLLMHereLines.prefix(5).compactMap(VoiceLLMEvent.parse)))))
                    model.chooseVoiceLLM(.here(model: "qwen3.5-4b"))
                    return model
                }())
            },
            // The selection is the setting: Claude in use, as the tab opens; Local picked with
            // its model server to start (the footer's Apply), and Apply under way; and the local
            // agent in use with another model picked, which restarts the server.
            Entry("agents-cloud", size: screen) {
                AgentsView().environment(AppModel.preview())
            },
            Entry("agents-local-pending", size: screen) {
                AgentsView(local: true, place: .thisMac).environment(AppModel.preview(client: PreviewClient(
                    models: .success(modelServerDown), options: serverDownOptions)))
            },
            Entry("agents-local-applying", size: whole) {
                AgentsView(local: true, place: .thisMac).environment({
                    let model = AppModel.preview(client: PreviewClient(
                        models: .success(modelServerDown), options: serverDownOptions,
                        modelServer: .holding([.step(step: "start", message: "Loading the model into llama.cpp at "
                            + "http://127.0.0.1:8090/v1")])))
                    Task { _ = await model.useLocalAgentHere(model: nil, start: true) }
                    return model
                }())
            },
            Entry("agents-local-model-pending", size: screen) {
                AgentsView(local: true, place: .thisMac, model: "gpt-oss-20b").environment(localInUse)
            },
            // The whole screen: Advanced is at its foot, under the catalog.
            Entry("agents-local-advanced", size: CGSize(width: 720, height: 1800)) {
                AgentsView(local: true, place: .thisMac).environment(AppModel.preview())
            },
            Entry("agents-local-error", size: CGSize(width: 720, height: 420)) {
                AgentsView(local: true, place: .thisMac).environment(AppModel.preview(client: PreviewClient(
                    models: .failure(.timedOut(command: "keryx models list --json")))))
            },
            Entry("window-settings-agents-local", size: windowSize) {
                RootView().environment(onModels)
            },
        ]
    }

    /// The 4b on the voice LLM's own server beside the agent's model, as the CLI says it on
    /// a 36 GB Mac where the owner chose it: more than the Mac gives models.
    private static var ownLLM: ModelsReport {
        var report = PreviewData.models
        report.voiceLlmRecommended = "qwen3.5-4b"
        report.voiceLlmSeparate = true
        report.models = report.models.map { entry in
            var entry = entry
            if entry.name == "qwen3.5-4b" { entry.downloaded = true }
            return entry
        }
        return report
    }

    /// The voice LLM's own server installed and running.
    private static var voiceLLMUnit: ServiceReport {
        var report = PreviewData.service
        report.units.voiceLlm?.installed = true
        report.units.voiceLlm?.active = true
        return report
    }

    /// …and not serving its model.
    private static var voiceLLMDown: VoiceStatus {
        var voice = PreviewData.voiceOwnLLM
        voice.llm?.reachable = false
        return voice
    }

    /// A model downloading Gemma 4 12B, the recommended model, with its pull doing `pull`.
    @MainActor private static func downloading(_ pull: PreviewClient.Pull) -> AppModel {
        let model = AppModel.preview(client: PreviewClient(pull: pull))
        model.download("gemma-4-12b")
        return model
    }

    /// A download asked to stop, still stopping.
    @MainActor private static var stopping: AppModel {
        let model = downloading(.slowToStop(done: 4_200_000_000, total: 7_100_000_000))
        // The first progress event lands on the next turn of the main actor; until then
        // there is nothing running to cancel.
        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.05))
        model.downloads.cancel("gemma-4-12b")
        return model
    }

    /// gpt-oss 20B chosen, and the model server still running Qwen3-Coder: the restart that
    /// loads it is still to come.
    private static var staleServer: ModelsReport {
        var report = PreviewData.models
        report.servers.localAgent.model = "gpt-oss-20b"
        report.servers.llm.model = "gpt-oss-20b"
        report.servers.llm.servedModel = "qwen3-coder-30b-a3b"
        return report
    }

    /// The model server not answering, so the agent's menu holds the downloaded models.
    private static var serverDown: ConfigOptions {
        var list = PreviewData.options["LOCAL_AGENT_MODEL"]!
        list.source = "catalog"
        list.live = false
        list.error = "the model server isn't answering at 127.0.0.1:8090"
        list.options = list.options.map { ConfigOption(value: $0.value, label: $0.label, detail: "downloaded") }
        return list
    }

    /// A model chosen for the model server, which is not running and has no service.
    static var modelServerDown: ModelsReport {
        var report = PreviewData.models
        report.servers.llm.reachable = false
        report.servers.llm.servedModel = nil
        report.servers.llm.unitInstalled = false
        return report
    }

    /// The lists with the model server not answering: the agent's menu holds the
    /// downloaded models, none of them "serving".
    private static var serverDownOptions: [String: Result<ConfigOptions, KeryxError>] {
        var lists = PreviewData.options.mapValues { Result<ConfigOptions, KeryxError>.success($0) }
        lists["LOCAL_AGENT_MODEL"] = .success(serverDown)
        return lists
    }

    /// …and llama.cpp not installed either: what Start Model Server installs first.
    private static var noLlama: ModelsReport {
        var report = modelServerDown
        report.servers.llm.binary = nil
        return report
    }

    /// No local model chosen yet: what Voice's Show Recommended Model leads to.
    private static var noAgent: ModelsReport {
        var report = modelServerDown
        report.servers.llm.model = nil
        report.servers.localAgent.model = nil
        report.servers.localAgent.baseUrl = nil
        report.servers.localAgent.enabled = false
        return report
    }

    /// The model server starting from Local Models, doing `script`.
    @MainActor private static func startingServer(_ script: PreviewClient.Script<ModelServerStarted>,
                                                  report: ModelsReport = modelServerDown) -> AppModel {
        let model = AppModel.preview(client: PreviewClient(models: .success(report), options: serverDownOptions,
                                                           modelServer: script))
        model.runModelServer()
        return model
    }

    /// A start asked to stop, still stopping.
    @MainActor private static var stoppingServer: AppModel {
        let model = startingServer(.slowToStop([
            .step(step: "runtime", message: "llama.cpp: /opt/homebrew/bin/llama-server"),
            .step(step: "unit", message: "Installing the model server's service"),
        ]))
        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.05))
        model.modelServerRun.cancel()
        return model
    }

    /// The speech models downloading, doing `script`.
    @MainActor private static func downloadingVoice(_ script: PreviewClient.Script<VoiceModelsDownloaded>) -> AppModel {
        let model = AppModel.preview(client: PreviewClient(voiceDownload: script))
        model.downloadVoiceModels()
        return model
    }

    /// The local agent in use, on this Mac's model server.
    @MainActor private static var localInUse: AppModel {
        let rows = PreviewData.config.map { row in
            var row = row
            if row.key == "AGENT_BACKEND" { row.value = .string("local") }
            return row
        }
        return AppModel.preview(client: PreviewClient(config: .success(rows)))
    }

    /// The whole window, on Local Models.
    /// Settings › Agents, opened on Local as the setup wizard's Choose a Model opens it.
    @MainActor private static var onModels: AppModel {
        let model = AppModel.preview()
        model.request(.local(.agents))
        return model
    }
}
