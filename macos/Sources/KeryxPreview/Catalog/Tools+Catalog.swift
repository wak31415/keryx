import KeryxKit
import KeryxUI
import SwiftUI

extension ScreenCatalog {
    /// The Tools section and the owner's own tools: the plugins as a sandbox has
    /// them (Slack reports on, Email answers on and not loading, Billing on and not ready, Cluster
    /// stats off), every account connected with Cluster stats on and a host in its table, a
    /// plugin that would not turn on, the owner's own tools (and none), a list that failed
    /// to load, and the window.
    @MainActor static var toolsEntries: [Entry] {
        let screen = CGSize(width: 720, height: 1900)
        return [
            Entry("tools-populated", size: screen) {
                ToolsView().environment(AppModel.preview())
            },
            Entry("tools-all-on", size: screen) {
                ToolsView().environment(AppModel.preview(client: PreviewClient(
                    integrations: .success(everyAccount), plugins: .success(allOn))))
            },
            Entry("tools-failure", size: CGSize(width: 720, height: 520)) {
                ToolsView(failures: ["slack_report": StreamFailure(
                    "Couldn't turn on Slack reports.", detail: "slack_report was not turned on: channel_id is empty (or name "
                        + "an mcp_server whose config has one)")])
                    .environment(AppModel.preview(client: PreviewClient(plugins: .success(slackOff))))
            },
            Entry("tools-own-tools", size: CGSize(width: 720, height: 560)) {
                ownTools(AppModel.preview())
            },
            Entry("tools-no-own-tools", size: CGSize(width: 720, height: 340)) {
                ownTools(AppModel.preview(client: PreviewClient(tools: .success(onlyPlugins))))
            },
            Entry("tools-error", size: CGSize(width: 720, height: 420)) {
                ToolsView().environment(AppModel.preview(client: PreviewClient(
                    plugins: .failure(.timedOut(command: "keryx plugins list --json")))))
            },
            Entry("window-tools", size: windowSize) {
                RootView().environment(pluginsWindow)
            },
        ]
    }

    /// The owner's own tools on their own, as they sit under the plugins.
    @MainActor private static func ownTools(_ model: AppModel) -> some View {
        Form {
            OwnToolsSection(directory: PreviewData.plugins.directory)
        }
        .formStyle(.grouped)
        .environment(model)
    }

    /// Every account connected.
    private static var everyAccount: IntegrationsReport {
        var report = PreviewData.integrations
        for index in report.integrations.indices {
            report.integrations[index].connected = true
            report.integrations[index].why = nil
        }
        return report
    }

    /// Every plugin on and ready, Cluster stats asking one host.
    private static var allOn: PluginsReport {
        var report = PreviewData.plugins
        for index in report.plugins.indices {
            report.plugins[index].on = true
            report.plugins[index].installed = true
            report.plugins[index].ready = true
            report.plugins[index].why = nil
            report.plugins[index].refused = nil
            for field in report.plugins[index].fields.indices where report.plugins[index].fields[field].key == "clusters" {
                report.plugins[index].fields[field].value = .object(["cluster": .string("gpu")])
            }
        }
        return report
    }

    /// Slack off, its channel not given yet.
    private static var slackOff: PluginsReport {
        var report = PreviewData.plugins
        report.plugins = report.plugins.map { plugin in
            guard plugin.name == "slack_report" else { return plugin }
            var plugin = plugin
            plugin.on = false
            plugin.installed = false
            plugin.ready = false
            plugin.why = "Needs the ID of a Slack channel to post to."
            for field in plugin.fields.indices { plugin.fields[field].value = .string("") }
            return plugin
        }
        return report
    }

    /// Only the plugins' own tools, and nothing refused.
    private static var onlyPlugins: ToolsReport {
        var report = PreviewData.tools
        report.tools = report.tools.filter { ["check_billing", "slack_report"].contains($0.name) }
        report.refused = []
        return report
    }

    /// The whole window, on Plugins.
    @MainActor private static var pluginsWindow: AppModel {
        let model = AppModel.preview()
        model.selection = .tools
        return model
    }
}
