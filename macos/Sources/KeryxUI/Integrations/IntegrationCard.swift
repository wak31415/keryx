import KeryxKit
import SwiftUI

/// One account on the Integrations screen: its mark and name, who it is connected as, and
/// the one control that connects or manages it. A setting or a problem of its own follows
/// under it.
struct IntegrationCard: View {
    let integration: Integration
    let working: Bool
    let failure: StreamFailure?
    let connect: () -> Void
    let disconnect: () -> Void

    @Environment(AppModel.self) private var model

    var body: some View {
        let config = model.config.value
        LabeledContent {
            HStack(spacing: 8) {
                if working { ProgressView().controlSize(.small) }
                control(config)
            }
            .disabled(working)
        } label: {
            HStack(spacing: 12) {
                ServiceTile(id: integration.id, symbol: IntegrationsWording.symbol(integration.id),
                            tint: IntegrationsWording.tint(integration.id))
                VStack(alignment: .leading, spacing: 2) {
                    Text(integration.title)
                    if let account = IntegrationsWording.account(integration) {
                        Text(account)
                            .font(.callout)
                            .foregroundStyle(.secondary)
                    }
                    if let why = integration.why {
                        Text(why)
                            .font(.callout)
                            .problemStyle(.warning)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            .padding(.vertical, 2)
        }
        .help(integration.description)
        if let failure {
            ErrorText(failure)
        }
        let shown = AgentsView.rows(config ?? [], IntegrationsWording.settingKeys(integration))
        if !shown.isEmpty {
            ConfigRows(rows: shown, titles: Wording.titles(config), focus: nil)
        }
    }

    @ViewBuilder private func control(_ config: [ConfigRow]?) -> some View {
        let connects = IntegrationsWording.connect(integration, config: config) != nil
        if integration.connected {
            Menu("Manage") {
                if connects { Button(IntegrationsWording.change(integration), action: connect) }
                Button(IntegrationsWording.removal(integration), role: .destructive, action: disconnect)
            }
            .fixedSize()
        } else if IntegrationsWording.canDisconnect(integration, config: config) {
            Menu("Connect…") {
                Button(IntegrationsWording.removal(integration), role: .destructive, action: disconnect)
            } primaryAction: {
                connect()
            }
            .fixedSize()
        } else if connects {
            Button("Connect…", action: connect)
        }
    }
}
