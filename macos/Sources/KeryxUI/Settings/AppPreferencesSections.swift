import AppKit
import KeryxKit
import SwiftUI

/// Whether the app opens at login, and the way to change it: the app's `SMAppService`
/// registration, handed in so this screen can be drawn without one.
public struct LoginItemControl {
    public enum State: Equatable, Sendable {
        case on, off
        /// Registered, but the owner has yet to allow it in System Settings.
        case needsApproval
    }

    public var state: () -> State
    public var set: (Bool) throws -> Void
    public var openSystemSettings: () -> Void

    public init(state: @escaping () -> State, set: @escaping (Bool) throws -> Void,
                openSystemSettings: @escaping () -> Void) {
        self.state = state
        self.set = set
        self.openSystemSettings = openSystemSettings
    }
}

extension EnvironmentValues {
    /// The app's login item; none where there is no app to register (a test).
    public var loginItem: LoginItemControl? {
        get { self[LoginItemKey.self] }
        set { self[LoginItemKey.self] = newValue }
    }
}

private struct LoginItemKey: EnvironmentKey {
    static var defaultValue: LoginItemControl? { nil }
}

/// The app's own settings, at the foot of Settings › General: which Keryx it talks to, and
/// whether it opens at login.
struct AppPreferencesSections: View {
    @Environment(AppModel.self) private var model
    @Environment(\.preferences) private var preferences
    @Environment(\.loginItem) private var loginItem
    /// `Preferences` is not observable, so the chosen folder is mirrored here.
    @State private var folder: String?
    @State private var login: LoginItemControl.State = .off
    @State private var loginError: String?

    var body: some View {
        Group {
            Section {
                Picker(selection: folderChoice) {
                    Text("Automatic").tag(FolderChoice.automatic)
                    if let folder {
                        Text(Self.tilde(folder)).tag(FolderChoice.chosen)
                    }
                    Divider()
                    Text("Choose Folder…").tag(FolderChoice.choose)
                } label: {
                    Text("Keryx folder")
                    if let folderProblem {
                        Text(folderProblem).problemStyle(.warning)
                    }
                }
                if let loginItem {
                    Toggle(isOn: loginBinding) {
                        Text("Open at login")
                        if let loginError {
                            Text(loginError)
                                .problemStyle()
                                .textSelection(.enabled)
                        }
                    }
                    if login == .needsApproval {
                        LabeledContent("Allow Keryx in Login Items") {
                            Button("Open Login Items…") { loginItem.openSystemSettings() }
                        }
                    }
                }
            }
        }
        .onAppear {
            folder = preferences.keryxFolder
            login = loginItem?.state() ?? .off
        }
    }

    /// Said only when Keryx was not found, or not in the folder chosen.
    private var folderProblem: String? {
        guard !model.location.isLoading else { return nil }
        if folder != nil, let found = model.location.value, found.source != .preference {
            return "Keryx isn't in that folder."
        }
        return model.location.error == nil ? nil : "Keryx wasn't found."
    }

    static func tilde(_ path: String) -> String {
        (path as NSString).abbreviatingWithTildeInPath
    }

    // MARK: - Choosing a folder

    private enum FolderChoice: Hashable { case automatic, chosen, choose }

    private var folderChoice: Binding<FolderChoice> {
        Binding {
            folder == nil ? .automatic : .chosen
        } set: { choice in
            switch choice {
            case .automatic: use(nil)
            case .chosen: break
            case .choose: if let path = chooseFolder() { use(path) }
            }
        }
    }

    private func chooseFolder() -> String? {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.message = "Choose the folder Keryx is in."
        panel.prompt = "Choose"
        if let folder { panel.directoryURL = URL(fileURLWithPath: folder) }
        return panel.runModal() == .OK ? panel.url?.path : nil
    }

    private func use(_ path: String?) {
        guard path != folder else { return }
        folder = path
        preferences.keryxFolder = path
        Task { await model.relocate() }
    }

    // MARK: - Login

    private var loginBinding: Binding<Bool> {
        Binding {
            login != .off
        } set: { on in
            guard let loginItem else { return }
            do {
                try loginItem.set(on)
                loginError = nil
            } catch {
                loginError = error.localizedDescription
            }
            login = loginItem.state()
        }
    }
}
