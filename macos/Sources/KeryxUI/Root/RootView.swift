import KeryxKit
import SwiftUI

/// The main window: the sidebar of sections, and the section chosen. While Keryx cannot be
/// found, or has files to move first, that takes the detail's place whatever is selected.
public struct RootView: View {
    @Environment(AppModel.self) private var model

    public init() {}

    /// The section `request` only shows, which the main window answers by showing it.
    static func answers(_ request: AppRequest) -> SidebarItem? {
        if case let .shown(item) = RequestAnswer.of(request) { item } else { nil }
    }

    public var body: some View {
        @Bindable var model = model
        VStack(spacing: 0) {
            // A setting saved as its own row went (a tab, a sidebar section, or a
            // programmatic selection change) has no row left to show a refusal on; this
            // shows it over whatever section is up instead, until it is dismissed.
            if let failure = model.settingSaveFailure {
                SettingSaveFailureBanner(failure: failure)
                Divider()
            }
            NavigationSplitView {
                List(Self.top, selection: $model.selection) { sidebarRow($0) }
                    .safeAreaInset(edge: .top, spacing: 0) { SidebarBrand() }
                    // Settings sits at the foot, as in the apps that keep it in the sidebar:
                    // a one-row list of its own, sharing the selection, so it draws as a row.
                    .safeAreaInset(edge: .bottom, spacing: 0) {
                        List([SidebarItem.settings], selection: $model.selection) { sidebarRow($0) }
                            .scrollDisabled(true)
                            .frame(height: 44)
                    }
                .navigationSplitViewColumnWidth(min: 180, ideal: 200, max: 260)
            } detail: {
                detail
            }
            .toolbar {
                ToolbarItem(placement: .primaryAction) { ApplyChangesButton() }
            }
            // A request that only shows its section is answered by showing it.
            .onChange(of: model.requested, initial: true) { _, requested in
                guard let requested, Self.answers(requested) != nil else { return }
                model.didHandle(requested)
            }
            .navigationTitle(onboarding ? "Keryx" : model.selection.title)
            .navigationSubtitle(onboarding ? "" : subtitle)
        }
        .frame(minWidth: 860, minHeight: 560)
    }

    @ViewBuilder private var detail: some View {
        switch model.menuState {
        case .notFound:
            LocateView()
        default:
            switch model.selection {
            case .overview: OverviewView()
            case .sessions: SessionsView()
            case .tools: ToolsView()
            case .integrations: IntegrationsView()
            case .settings: SettingsView()
            }
        }
    }

    /// The sections above the sidebar's foot: every one but Settings.
    static let top = SidebarItem.allCases.filter { $0 != .settings }

    private func sidebarRow(_ item: SidebarItem) -> some View {
        Label {
            Text(item.title)
        } icon: {
            IconTile(symbol: item.systemImage, tint: Self.tint(item), size: 22)
        }
        .tag(item)
    }

    /// Each section's tile: the mark's three colours for the three sections that are
    /// Keryx's own work, the system's for the two every Mac app has.
    static func tint(_ item: SidebarItem) -> Color {
        switch item {
        case .overview: Color(hex: KeryxMark.hex(.b, dark: false))
        case .sessions: Color(hex: KeryxMark.hex(.c, dark: false))
        case .tools: Color(hex: KeryxMark.hex(.a, dark: false))
        case .integrations: .blue
        case .settings: .gray
        }
    }

    /// Keryx is not found: one screen stands in for every section.
    private var onboarding: Bool {
        model.menuState == .notFound
    }

    /// "Running", "2 results not yet reported": the state, in a few words.
    private var subtitle: String {
        Wording.shortStatus(model.menuState).map(Wording.capitalised) ?? ""
    }
}

/// The mark and the name at the top of the sidebar, on every screen; the mark moves while a
/// session runs, as the Overview's does.
struct SidebarBrand: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 6) {
                KeryxMark(mode: (model.status.value?.tasks.running ?? 0) > 0 ? .working : .idle)
                    .frame(width: 42, height: 42)
                Text("Keryx")
                    .font(.title2.weight(.semibold))
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 12)
            .padding(.top, 2)
            .padding(.bottom, 12)
            .accessibilityElement(children: .combine)
            Divider()
                .padding(.horizontal, 12)
                .padding(.bottom, 8)
        }
    }
}

/// A setting's save, refused or locally invalid, that landed with no row left to show it on
/// (`AppModel.settingSaveFailure`): the same sentence-plus-Show-Details shape as everywhere
/// else, over the whole window, with its own dismiss — never blocking, since nothing here
/// needs an answer.
struct SettingSaveFailureBanner: View {
    @Environment(AppModel.self) private var model
    let failure: StreamFailure

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Text(failure.message)
                .problemStyle()
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
            if let detail = failure.detail {
                DetailsDisclosure(detail)
            }
            Spacer(minLength: 8)
            Button {
                model.dismissSettingSaveFailure()
            } label: {
                Image(systemName: "xmark")
            }
            .buttonStyle(.borderless)
            .accessibilityLabel("Dismiss")
        }
        .padding(10)
        .background(Color.red.opacity(0.08))
    }
}
