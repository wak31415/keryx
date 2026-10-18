import KeryxKit
import SwiftUI

/// The models the voice on this Mac hears and speaks with (`VOICE_SERVER_STT`, `_TTS`),
/// whether they are on this Mac yet, and Download (`keryx voice download`) to fetch them
/// ahead of the voice server's first start.
struct VoiceModelsSection: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        Section {
            if let voice = model.voice.value {
                rows(voice)
            } else if let error = model.voice.error {
                Text(error.message)
                    .foregroundStyle(.secondary)
                    .textSelection(.enabled)
            } else {
                HStack {
                    ProgressView().controlSize(.small)
                    Text("Reading the voice…").foregroundStyle(.secondary)
                }
            }
        } header: {
            Text("Speech Models")
        } footer: {
            Text("What the voice on this Mac hears and speaks with, chosen above.")
                .font(.callout)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .id(ModelsAnchor.voiceModels)
        // The speech models' names, as their lists say them.
        .task {
            await model.loadOptions("VOICE_SERVER_STT")
            await model.loadOptions("VOICE_SERVER_TTS")
        }
    }

    @ViewBuilder private func rows(_ voice: VoiceStatus) -> some View {
        let here = voice.here
        let run = model.voiceDownloadRun
        if let display = RunDisplay.of(run), run.result == nil {
            StreamRunView(groups: [RunStepGroup(steps: RunSteps.steps(RunSteps.voiceDownload, reached: run.lastStep,
                                                                      stage: RunSteps.stage(run.phase)))],
                          display: display, cancel: { run.cancel() }, failureTitle: ModelsWording.downloadFailed,
                          paths: model.status.value?.paths) {
                Button("Dismiss") { run.dismiss() }
                Button("Try Again") { model.downloadVoiceModels() }
            }
        } else {
            // Not beside a voice setup, which fetches them too — nor one waiting on its model server.
            downloadRow(here, settingUp: !model.canDownloadVoiceModels)
        }
    }

    private func downloadRow(_ here: HereVoice, settingUp: Bool) -> some View {
        let ready = here.modelsReady
        let names = VoiceWording.speechModels(here, stt: model.options["VOICE_SERVER_STT"]?.value,
                                              tts: model.options["VOICE_SERVER_TTS"]?.value).names
        return LabeledContent {
            if ready {
                Label(ModelsWording.speechModels(ready: true), systemImage: "checkmark.circle.fill")
                    .foregroundStyle(.secondary)
            } else {
                HStack(spacing: 8) {
                    Text(ModelsWording.speechModels(ready: false))
                        .foregroundStyle(.secondary)
                    Button("Download") { model.downloadVoiceModels() }
                        .disabled(settingUp)
                        .help(settingUp ? "The voice setup is downloading them" : "")
                }
            }
        } label: {
            Text("Speech models")
            Text(ready ? names : names + ". " + ModelsWording.speechModelsNote)
        }
    }
}
