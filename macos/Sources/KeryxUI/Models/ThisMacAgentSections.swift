import AppKit
import KeryxKit
import SwiftUI

/// Settings › Agents › Local, on this Mac: what this Mac can run and how its memory is
/// shared, the agent's model server (`keryx models start`), and every model in the catalog
/// to download, or to use for the work (`keryx models use`, which leaves the default agent
/// as it is). The voice's own models are on Settings › Voice.
struct ThisMacAgentSections: View {
    let report: ModelsReport
    /// The model asked to be shown, marked a moment.
    let marked: String?

    @Environment(AppModel.self) private var model
    @State private var failure: KeryxError?

    var body: some View {
        ThisMacSection(report: report)
        ModelServerSection(report: report)
        CatalogSection(report: report, marked: marked) { use($0) }
            .errorAlert($failure)
    }

    /// The work's model, for the model server to load at its next start; `AGENT_BACKEND` is
    /// Use Local Agent's to change.
    private func use(_ entry: CatalogModel) {
        Task { failure = await model.use(model: entry.name, defaultAgent: false) }
    }
}

/// A catalog row asked to be shown: tinted a moment.
private struct Marked: ViewModifier {
    let on: Bool

    func body(content: Content) -> some View {
        content.background {
            RoundedRectangle(cornerRadius: 6)
                .fill(Color.accentColor.opacity(on ? 0.14 : 0))
                .padding(.horizontal, -6)
                .padding(.vertical, -2)
        }
    }
}

// MARK: - This Mac

private struct ThisMacSection: View {
    let report: ModelsReport

    @Environment(AppModel.self) private var model

    var body: some View {
        let hardware = report.hardware
        Section("This Mac") {
            LabeledContent {
                Text("\(Formatting.gigabytes(hardware.modelMemoryGb)) of \(Formatting.gigabytes(Self.total(hardware)))")
                    .textSelection(.enabled)
            } label: {
                Text("Memory for models")
                Text(Self.runsOn(hardware))
            }
            MemoryBar(shares: MemoryShares.of(report, voice: model.voice.value), available: hardware.modelMemoryGb)
            if let free = Self.freeBytes(near: report.modelsDir) {
                LabeledContent("Free disk") {
                    Text(Formatting.bytes(free))
                        .textSelection(.enabled)
                }
            }
            LabeledContent("Models folder") {
                HStack(spacing: 10) {
                    Text((report.modelsDir as NSString).abbreviatingWithTildeInPath)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                        .textSelection(.enabled)
                        .help(report.modelsDir)
                    Button("Reveal in Finder") { Self.reveal(report.modelsDir) }
                }
            }
        }
    }

    /// The memory the models share: the card's own when there is one, else the Mac's.
    static func total(_ hardware: Hardware) -> Double {
        hardware.vramGb > 0 ? hardware.vramGb : hardware.ramGb
    }

    /// "Apple silicon · Metal", "CPU only".
    static func runsOn(_ hardware: Hardware) -> String {
        switch hardware.accelerator {
        case "cpu": return "CPU only"
        case let accelerator:
            let name = ["metal": "Metal", "cuda": "CUDA", "rocm": "ROCm", "vulkan": "Vulkan"][accelerator]
                ?? accelerator.uppercased()
            return [hardware.gpu, name].compactMap { $0 }.joined(separator: " · ")
        }
    }

    /// Free space on the volume the models folder is on — asked of the nearest folder that
    /// exists, since the models folder itself appears only with the first download.
    static func freeBytes(near path: String) -> Int64? {
        let values = try? existing(path).resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey])
        return values?.volumeAvailableCapacityForImportantUsage
    }

    /// The folder in Finder, or the nearest one that exists.
    static func reveal(_ path: String) {
        NSWorkspace.shared.activateFileViewerSelecting([existing(path)])
    }

    /// `path`, or the nearest folder above it that exists.
    private static func existing(_ path: String) -> URL {
        var url = URL(fileURLWithPath: path)
        while !FileManager.default.fileExists(atPath: url.path), url.pathComponents.count > 1 {
            url.deleteLastPathComponent()
        }
        return url
    }
}

// MARK: - Model server

/// The llama.cpp server that runs the chosen model: whether it answers, and Start (or
/// Restart) and Stop. Start is `keryx models start`, step by step — llama.cpp installed
/// when it is missing, its service, the model loaded, the model it serves checked — with
/// Cancel; a server that doesn't come up has its service removed by the CLI.
private struct ModelServerSection: View {
    let report: ModelsReport

    @Environment(AppModel.self) private var model
    @State private var stopping = false
    @State private var failure: KeryxError?
    @State private var confirmingStop = false

    var body: some View {
        let llm = report.servers.llm
        let run = model.modelServerRun
        let configured = report.servers.localAgent.model ?? llm.model
        Section {
            LabeledContent {
                VStack(alignment: .trailing, spacing: 2) {
                    HStack(spacing: 6) {
                        StatusDot(llm.reachable ? .ok : .inactive)
                        Text(ModelsWording.serverState(llm))
                            .textSelection(.enabled)
                    }
                    if let configured, let served = ServedModel.stale(llm, configured: configured, models: report.models) {
                        Text("Serving \(title(of: served)) — restart the model server to load \(title(of: configured))")
                            .font(.callout)
                            .problemStyle(.warning)
                            .multilineTextAlignment(.trailing)
                    }
                }
            } label: {
                Text("Status")
                // What runs it, and whether it starts at login, under the one status line; the
                // program's path is behind Reveal in Finder.
                Text(ModelsWording.serverCaption(llm))
            }
            progress(run)
            // While a start runs or has failed, its own rows are the ones to act on.
            if run.phase == nil || run.result != nil {
                controls(report.servers)
            }
        } header: {
            Text("Agent Model Server")
        }
        .id(ModelsAnchor.modelServer)
        .confirmationDialog(stopQuestion.title, isPresented: $confirmingStop) {
            Button("Stop Model Server", role: .destructive, action: stop)
        } message: {
            Text(stopQuestion.message)
        }
    }

    /// A start under way, or one that went wrong; one that worked says so in Status.
    @ViewBuilder private func progress(_ run: StreamRun<ModelServerStarted>) -> some View {
        if case let .failed(failure)? = run.phase, LocalRefusal.of(failure.message) == .needsModel {
            RunGuidanceRow(title: ModelsWording.chooseModelFirst, message: ModelsWording.chooseModelDetail) {
                Button("Dismiss") { run.dismiss() }
            }
        } else if let display = RunDisplay.of(run), case .finished = display {
            EmptyView()
        } else if let display = RunDisplay.of(run) {
            StreamRunView(groups: [RunStepGroup(steps: RunSteps.steps(RunSteps.modelServer, reached: run.lastStep,
                                                                      stage: RunSteps.stage(run.phase)))],
                          display: display, cancel: { model.cancelModelServer() },
                          failureTitle: ModelsWording.serverFailed, paths: model.status.value?.paths) {
                Button("Dismiss") { run.dismiss() }
                Button("Try Again") { model.runModelServer() }
            }
        }
    }

    /// Start or Restart, and Stop; or why it can't be started from here.
    @ViewBuilder private func controls(_ servers: Servers) -> some View {
        let llm = servers.llm
        let cannot = ModelsWording.cannotStart(servers)
        HStack(spacing: 8) {
            if let binary = llm.binary, !stopping {
                Button("Reveal in Finder") { ThisMacSection.reveal(binary) }
                    .help("Shows llama.cpp's server program in the Finder")
            }
            if stopping {
                ProgressView().controlSize(.small)
                Text("Stopping…").foregroundStyle(.secondary)
            } else if let failure {
                let said = VoiceWording.errorText(failure, operation: "The model server didn't stop.",
                                                  titles: Wording.titles(model.config.value))
                VStack(alignment: .leading, spacing: 4) {
                    Text(said.message)
                        .problemStyle()
                        .textSelection(.enabled)
                        .lineLimit(3)
                    if let detail = said.detail { DetailsDisclosure(detail) }
                }
            } else if let cannot {
                Text(cannot).foregroundStyle(.secondary)
            }
            Spacer()
            if llm.unitInstalled || llm.reachable {
                Button("Stop Model Server") {
                    // Only while the voice on this Mac takes its words from it.
                    if model.voice.value?.kind == .here, model.voiceWordsAreTheAgents { confirmingStop = true } else { stop() }
                }
                .disabled(stopping || model.stoppingModelServer || model.modelServerRun.isBusy || model.voiceSetup.isBusy)
                .help(model.voiceSetup.isBusy ? "Wait for the voice setup to finish" : "")
            }
            if cannot == nil {
                Button(llm.reachable ? "Restart Model Server" : "Start Model Server") {
                    failure = nil
                    model.runModelServer()
                }
                .disabled(stopping || !model.canStartModelServer)
                .help(model.voiceSetup.isBusy ? "Wait for the voice setup to finish" : "")
            }
        }
    }

    private var stopQuestion: (title: String, message: String) {
        ModelsWording.stopQuestion(assistant: Wording.assistant(model.status.value))
    }

    private func stop() {
        stopping = true
        failure = nil
        Task {
            if case let .failure(error) = await model.stopModelServer() { failure = error }
            stopping = false
        }
    }

    private func title(of name: String) -> String {
        report.models.first { $0.name == name }?.title ?? name
    }
}

// MARK: - Catalog

private struct CatalogSection: View {
    let report: ModelsReport
    /// The model asked to be shown, marked a moment.
    let marked: String?
    let choose: (CatalogModel) -> Void

    @Environment(AppModel.self) private var model

    var body: some View {
        let downloads = model.downloads
        Section {
            ForEach(ModelsOrder.sorted(report.models)) { entry in
                ModelRow(
                    entry: entry,
                    action: ModelRow.action(for: entry, phase: downloads.active[entry.name],
                                            inUse: report.servers.localAgent.model == entry.name),
                    available: report.hardware.modelMemoryGb,
                    busy: downloads.isBusy,
                    download: { model.download(entry.name) },
                    cancel: { downloads.cancel(entry.name) },
                    use: { choose(entry) })
                .id(entry.name)
                .modifier(Marked(on: marked == entry.name))
            }
        } header: {
            Text("Models")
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

// MARK: - Shared

/// "127.0.0.1:8090" from a server's URL, else the loopback address and its port.
enum Address {
    static func of(_ url: String?, port: Int) -> String {
        if let url, let parts = URLComponents(string: url), let host = parts.host {
            return "\(host):\(parts.port ?? port)"
        }
        return "127.0.0.1:\(port)"
    }
}
