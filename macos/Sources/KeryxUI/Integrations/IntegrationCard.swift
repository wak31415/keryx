import KeryxKit
import SwiftUI

/// One account on the Integrations screen: what it is, whether it is connected (and if not,
/// why), what connects or disconnects it, and the plugins that read it.
struct IntegrationCard: View {
    let integration: Integration
    let working: Bool
    let failure: StreamFailure?
    let connect: () -> Void
    /// Replace a secret that is set.
    let change: (IntegrationSecret) -> Void
    let disconnect: () -> Void

    @Environment(AppModel.self) private var model

    var body: some View {
        let config = model.config.value
        Section {
            header(config)
            detail(config)
            let tools = IntegrationsWording.tools(integration, plugins: model.plugins.value)
            if !tools.isEmpty {
                LabeledContent("Used by") {
                    HStack(spacing: 10) {
                        ForEach(tools, id: \.name) { tool in
                            Button(tool.title) { model.request(.plugin(name: tool.name)) }
                                .buttonStyle(.link)
                                .help("Show in Tools")
                        }
                    }
                }
            }
            let shown = AgentsView.rows(config ?? [], IntegrationsWording.settingKeys(integration.id))
            if !shown.isEmpty {
                ConfigRows(rows: shown, titles: Wording.titles(config), focus: nil)
            }
            let advanced = AgentsView.rows(config ?? [], IntegrationsWording.advancedKeys(integration.id))
            if !advanced.isEmpty {
                DisclosureGroup("Advanced") {
                    ConfigRows(rows: advanced, titles: Wording.titles(config), focus: nil, separated: true)
                }
            }
            if let failure {
                Text(failure.message)
                    .font(.callout)
                    .problemStyle()
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                if let detail = failure.detail { DetailsDisclosure(detail) }
            }
        }
    }

    private func header(_ config: [ConfigRow]?) -> some View {
        HStack(alignment: .top, spacing: 12) {
            ServiceTile(id: integration.id, symbol: IntegrationsWording.symbol(integration.id),
                        tint: IntegrationsWording.tint(integration.id))
            VStack(alignment: .leading, spacing: 2) {
                Text(integration.title)
                    .font(.body.weight(.semibold))
                Text(integration.description)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 16)
            HStack(spacing: 6) {
                StatusDot(IntegrationsWording.tone(integration, config: config))
                Text(IntegrationsWording.status(integration, config: config))
                    .foregroundStyle(.secondary)
            }
            .fixedSize()
        }
        .padding(.vertical, 2)
        .accessibilityElement(children: .combine)
    }

    /// What connects it, how it stands, and the buttons.
    private func detail(_ config: [ConfigRow]?) -> some View {
        LabeledContent {
            HStack(spacing: 8) {
                if working {
                    ProgressView().controlSize(.small)
                }
                buttons(config)
            }
            .disabled(working)
        } label: {
            switch IntegrationsWording.connect(integration) {
            case let .secret(secret):
                // "Key" when the card is named after it already ("OpenAI admin key").
                Text(secret.title.caseInsensitiveCompare(integration.title) == .orderedSame
                    ? "Key" : Wording.capitalised(secret.title))
                Text(secret.set ? "Set" : integration.why ?? "Not set")
            case .signIn:
                Text("Sign-in")
                if integration.connected {
                    Text("Signed in. Disconnect also removes the stored sign-in.")
                } else if let why = integration.why {
                    Text(why)
                }
            case .issueReports:
                Text("Issue reports")
                if let why = integration.why {
                    Text(why)
                } else {
                    Text("Filed with gh on \(IntegrationsWording.issueRepo(config) ?? "Keryx's own repository")")
                }
            case nil:
                Text(integration.why ?? "")
            }
        }
    }

    @ViewBuilder private func buttons(_ config: [ConfigRow]?) -> some View {
        // The buttons agree with the status: Disconnect only for what is connected, Turn Off
        // for what is only turned on.
        let canRemove = IntegrationsWording.canDisconnect(integration, config: config)
        let removal = IntegrationsWording.removal(integration)
        switch IntegrationsWording.connect(integration) {
        case let .secret(secret):
            if secret.set {
                Button(removal, action: disconnect)
                Button("Change…") { change(secret) }
            } else {
                if canRemove { Button(removal, action: disconnect) }
                Button(IntegrationsWording.addSecret(secret), action: connect)
            }
        case .signIn:
            if canRemove { Button(removal, action: disconnect) }
            if IntegrationsWording.needsClientFile(integration) {
                Button("Add Client File…", action: connect)
            } else {
                Button(integration.connected ? "Sign In Again…" : "Sign In…", action: connect)
            }
        case .issueReports:
            if IntegrationsWording.issueReportsOn(config) ?? integration.connected {
                Button("Turn Off…", action: disconnect)
            } else {
                Button("Turn On…", action: connect)
            }
        case nil:
            if canRemove { Button(removal, action: disconnect) }
        }
    }
}
