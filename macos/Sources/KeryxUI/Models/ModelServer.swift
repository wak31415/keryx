import KeryxKit
import SwiftUI

/// The agent's model server on this Mac, while it is not serving the model chosen: that it is
/// not running, or runs another, and the button that starts it (`keryx models start`, whose
/// steps the tab's footer shows). Nothing while all is well.
struct ModelServerRow: View {
    let report: ModelsReport

    @Environment(AppModel.self) private var model

    var body: some View {
        let llm = report.servers.llm
        let stale = report.servers.localAgent.model.flatMap {
            ServedModel.stale(llm, configured: $0, models: report.models)
        }
        if !model.modelServerRun.isBusy, report.modelServerDown || stale != nil {
            LabeledContent("Model server") {
                HStack(spacing: 8) {
                    StatusDot(stale == nil ? .error : .warning)
                    Text(stale.map { served in
                        "Running " + (report.models.first { $0.name == served }?.title ?? served)
                    } ?? "Not running")
                    Button(stale == nil ? "Start" : "Restart") { model.runModelServer() }
                        .accessibilityLabel(stale == nil ? "Start Model Server" : "Restart Model Server")
                        .disabled(!model.canStartModelServer)
                        .help(model.voiceSetup.isBusy ? "Wait for the voice setup to finish" : "")
                }
            }
            .id(ModelsAnchor.modelServer)
        }
    }
}

/// Restart and Stop for the agent's model server, under Advanced: stopping it frees its
/// memory.
struct ModelServerControls: View {
    let llm: LLMServer
    @Binding var failure: KeryxError?

    @Environment(AppModel.self) private var model
    @State private var confirmingStop = false

    var body: some View {
        let question = ModelsWording.stopQuestion(assistant: Wording.assistant(model.status.value))
        HStack(spacing: 8) {
            if model.stoppingModelServer { ProgressView().controlSize(.small) }
            Button("Stop") {
                // Only while the voice on this Mac takes its words from it.
                if model.voice.value?.kind == .here, model.voiceWordsAreTheAgents { confirmingStop = true } else { stop() }
            }
            .accessibilityLabel("Stop Model Server")
            .disabled(model.stoppingModelServer || model.modelServerRun.isBusy || model.voiceSetup.isBusy)
            // Served by something else (Ollama), it is not this Mac's to start.
            if llm.model != nil, llm.reachable {
                Button("Restart") { model.runModelServer() }
                    .accessibilityLabel("Restart Model Server")
                    .disabled(model.stoppingModelServer || !model.canStartModelServer)
            }
        }
        .help(model.voiceSetup.isBusy ? "Wait for the voice setup to finish" : "")
        .confirmationDialog(question.title, isPresented: $confirmingStop) {
            Button("Stop Model Server", role: .destructive, action: stop)
        } message: {
            Text(question.message)
        }
    }

    private func stop() {
        Task {
            if case let .failure(error) = await model.stopModelServer() { failure = error }
        }
    }
}

// MARK: - Catalog

/// Every model in the catalog, to download. Which one sessions use is chosen above it.
struct CatalogSection: View {
    let report: ModelsReport
    /// The model asked to be shown, marked a moment.
    let marked: String?

    @Environment(AppModel.self) private var model

    var body: some View {
        let downloads = model.downloads
        Section("Models") {
            ForEach(ModelsOrder.sorted(report.models)) { entry in
                ModelRow(
                    entry: entry,
                    action: ModelRow.action(for: entry, phase: downloads.active[entry.name]),
                    available: report.hardware.modelMemoryGb,
                    busy: downloads.isBusy,
                    download: { model.download(entry.name) },
                    cancel: { downloads.cancel(entry.name) })
                .id(entry.name)
                // The one asked to be shown, tinted a moment.
                .background {
                    RoundedRectangle(cornerRadius: 6)
                        .fill(Color.accentColor.opacity(marked == entry.name ? 0.14 : 0))
                        .padding(.horizontal, -6)
                        .padding(.vertical, -2)
                }
            }
        }
    }
}

/// What the model server is serving, against what the local agent is set to use.
enum ServedModel {
    /// Whether the running server is serving `name` — by the name it was given, or by the
    /// catalog title an older server reported.
    static func serves(_ llm: LLMServer, _ name: String, models: [CatalogModel]) -> Bool {
        guard llm.reachable, let served = llm.servedModel else { return false }
        return served == name || served == models.first { $0.name == name }?.title
    }

    /// The model the running server says it serves, when that is not `configured` — the
    /// restart that loads `configured` is still to come. `nil` when it is, or when the
    /// server is not running or did not say.
    static func stale(_ llm: LLMServer, configured: String, models: [CatalogModel]) -> String? {
        guard llm.reachable, let served = llm.servedModel, !serves(llm, configured, models: models) else { return nil }
        return served
    }
}

/// The catalog's order on screen: the recommended model first, then those that fit this
/// Mac, then the rest — each group in the catalog's own order.
enum ModelsOrder {
    static func sorted(_ models: [CatalogModel]) -> [CatalogModel] {
        models.enumerated().sorted { a, b in
            let (ra, rb) = (rank(a.element), rank(b.element))
            return ra != rb ? ra < rb : a.offset < b.offset
        }.map(\.element)
    }

    private static func rank(_ entry: CatalogModel) -> Int {
        entry.recommended ? 0 : entry.fits ? 1 : 2
    }
}
