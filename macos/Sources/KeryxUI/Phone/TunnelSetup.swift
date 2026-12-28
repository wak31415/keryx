import KeryxKit
import SwiftUI

/// What ngrok still needs before calls can reach this Mac: installing it (with Homebrew,
/// after a click, or its download page without one), then the owner's authtoken. Nothing
/// once it has both. The setup wizard's Phone Line and Settings › Phone both show it.
struct TunnelSetup: View {
    static let token = URL(string: "https://dashboard.ngrok.com/get-started/your-authtoken")!
    static let address = URL(string: "https://dashboard.ngrok.com/domains")!

    @Environment(AppModel.self) private var model
    @Environment(\.openURL) private var openURL
    @State private var typed = ""
    @State private var saving = false
    @State private var error: KeryxError?
    /// Homebrew's `brew`, looked for once rather than on every redraw.
    @State private var homebrew: String?

    var body: some View {
        Group {
            if let tunnel = model.phoneTunnel.value {
                if tunnel.kind == nil {
                    install(tunnel)
                } else if tunnel.signedIn == false {
                    authtoken
                }
            } else if let error = model.phoneTunnel.error, !model.phoneTunnel.isLoading {
                ErrorText(error: error)
            } else {
                ProgressView().controlSize(.small)
            }
        }
        .task { homebrew = model.homebrew }
    }

    @ViewBuilder private func install(_ tunnel: PhoneTunnel) -> some View {
        let install = model.tunnelInstall
        switch install.phase {
        case let .running(line)?:
            row { StatusLine(tone: .working, text: "Installing ngrok…") } control: {
                Button("Cancel") { install.cancel() }
            }
            if let line { DetailsDisclosure(line) }
        case .cancelling?:
            StatusLine(tone: .working, text: "Stopping…")
        case let .failed(failure)?:
            row { ErrorText(failure) } control: {
                Button("Try Again") { install.dismiss(); model.installTunnel() }
            }
        case .finished?, nil:
            if model.tunnelOutsideKeryxPath {
                StatusLine(tone: .warning, text: PhoneWording.tunnelOutsidePath)
            } else {
                row { Text(PhoneWording.tunnelIntro).fixedSize(horizontal: false, vertical: true) } control: {
                    if homebrew != nil {
                        Button("Install ngrok…") { model.installTunnel() }
                    } else if let page = FixAction.tunnelPage(tunnel.installUrl) {
                        Button("Get ngrok…") { openURL(page) }
                        Button("Check Again") { Task { await model.refresh(.phoneTunnel) } }
                    }
                }
            }
        }
    }

    private var authtoken: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text("ngrok Authtoken")
                SecureField("ngrok Authtoken", text: $typed, prompt: Text(verbatim: ""))
                    .textFieldStyle(.roundedBorder)
                    .labelsHidden()
                    .onSubmit(save)
                    .disabled(saving)
                if saving { ProgressView().controlSize(.small) }
                Button("Save", action: save)
                    .disabled(saving || SignInWording.line(typed).isEmpty)
            }
            if let error { ErrorText(error.said("ngrok's authtoken wasn't saved.")) }
            Link("Get Your Authtoken", destination: Self.token)
                .font(.callout)
        }
    }

    private func row(@ViewBuilder _ label: () -> some View, @ViewBuilder control: () -> some View) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            label()
            Spacer(minLength: 8)
            control()
                .controlSize(.regular)
        }
    }

    private func save() {
        let line = SignInWording.line(typed)
        guard !line.isEmpty, !saving else { return }
        saving = true
        Task {
            error = await model.saveTunnelToken(line)
            if error == nil { typed = "" }
            saving = false
        }
    }
}
