import AgentCoreKit
import AuthenticationServices
import SwiftUI
import UIKit

/// What the thread's agent can reach: the user's connectors grouped by what
/// they open up (files, mail, calendar, team chat), each group's connected
/// accounts, and suggestions to connect. Opened from the sparkle in the Today
/// tab's header. Connections belong to the user, so every agent they run can
/// use them. The model lives as long as the sign-in and is loaded in the
/// background at launch, so the screen opens on the list rather than a spinner.
///
/// It speaks only of accounts, never tools: connect one and the agents can use
/// it, disconnect it and they can't. Which tools are on is the web app's
/// business (Customize), for people who want that control.
struct ConnectorsView: View {
    let model: ConnectorsModel
    let name: String
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            content
                .navigationTitle(name)
                .navigationBarTitleDisplayMode(.inline)
                .toolbar(.hidden, for: .navigationBar)
                .navigationDestination(for: ConnectorCategory.self) { category in
                    ConnectorCategoryView(model: model, category: category)
                }
                .navigationDestination(for: ConnectorSearch.self) { _ in
                    AllConnectorsView(model: model)
                }
                .connectedAlert(model: model)
        }
        .task { await model.refreshIfStale() }
        .connectorProblemAlert(model: model)
    }

    @ViewBuilder
    private var content: some View {
        List {
            Section {
                AgentHeader(name: name, close: { dismiss() })
                    .listRowBackground(Color.clear)
                    .listRowInsets(EdgeInsets())
            }

            if model.hasLoaded, model.problem == nil, model.connectors.isEmpty {
                Section {
                    ContentUnavailableView(
                        "No connectors yet",
                        systemImage: "link",
                        description: Text("An administrator hasn't made any connectors available to you.")
                    )
                }
            } else if let problem = model.problem {
                Section {
                    ContentUnavailableView {
                        Label("Couldn't load connectors", systemImage: "exclamationmark.triangle")
                    } description: {
                        Text(problem == .unreachable ? "Check your connection and try again." : "Try again later.")
                    } actions: {
                        Button("Try again") { Task { await model.refresh() } }
                    }
                }
            } else if !model.hasLoaded {
                Section {
                    ProgressView().frame(maxWidth: .infinity)
                }
                .listRowBackground(Color.clear)
            } else {
                Section {
                    ForEach(model.categories) { category in
                        NavigationLink(value: category) {
                            CategoryRow(model: model, category: category)
                        }
                    }
                } header: {
                    Text("What \(name) can reach")
                        .font(.title3.weight(.semibold))
                        .foregroundStyle(.secondary)
                        .textCase(nil)
                } footer: {
                    Text("Accounts you connect work with every agent you use.")
                }

                Section {
                    ForEach(model.suggested.prefix(5)) { connector in
                        ConnectorRow(model: model, connector: connector, showsDisconnect: false)
                    }
                } header: {
                    HStack(alignment: .firstTextBaseline) {
                        Text("Suggested")
                            .font(.title3.weight(.semibold))
                            .foregroundStyle(.secondary)
                        Spacer()
                        NavigationLink(value: ConnectorSearch()) {
                            Label("Search connectors", systemImage: "magnifyingglass")
                                .font(.body)
                        }
                    }
                    .textCase(nil)
                }
            }
        }
        .listStyle(.insetGrouped)
        .refreshable { await model.refresh() }
    }
}

/// The navigation value for the searchable list of every connector.
private struct ConnectorSearch: Hashable {}

/// The agent's mark and name at the top, with the way back out.
private struct AgentHeader: View {
    let name: String
    let close: () -> Void

    var body: some View {
        VStack(spacing: 12) {
            HStack {
                CloseButton(action: close)
                Spacer()
            }
            AgentMark()
            Text(name)
                .font(.largeTitle.weight(.semibold))
                .multilineTextAlignment(.center)
                .accessibilityAddTraits(.isHeader)
        }
        .padding(.bottom, 8)
        .frame(maxWidth: .infinity)
    }
}

private struct CloseButton: View {
    let action: () -> Void

    var body: some View {
        let button = Button(action: action) {
            Image(systemName: "chevron.left")
                .font(.title3.weight(.medium))
                .frame(width: 48, height: 48)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(Text("Close"))
        if #available(iOS 26.0, *) {
            button.glassEffect(.regular.interactive(), in: .circle)
        } else {
            button.background(.bar, in: .circle)
        }
    }
}

/// The sparkle, large: the same mark the Today tab's header shows.
private struct AgentMark: View {
    var body: some View {
        let icon = Image(systemName: "sparkles")
            .font(.system(size: 44, weight: .semibold))
            .foregroundStyle(.tint)
            .frame(width: 112, height: 112)
            .accessibilityHidden(true)
        if #available(iOS 26.0, *) {
            icon.glassEffect(.regular, in: .circle)
        } else {
            icon.background(.bar, in: .circle)
        }
    }
}

/// One group: its name, what's connected, and those connectors' icons, or an
/// empty slot to add one.
private struct CategoryRow: View {
    let model: ConnectorsModel
    let category: ConnectorCategory

    var body: some View {
        let connected = model.connected(in: category)
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(category.title)
                    .font(.title3.weight(.medium))
                Text(subtitle(connected))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
            }
            Spacer(minLength: 8)
            if connected.isEmpty {
                EmptySlot()
            } else {
                IconStack(connectors: connected, symbol: category.symbolName)
            }
        }
        .padding(.vertical, 6)
        .accessibilityElement(children: .combine)
    }

    private func subtitle(_ connected: [Connector]) -> String {
        guard !connected.isEmpty else {
            let checking =
                model.isReadingStatus && model.connectors(in: category).contains { model.state(of: $0) == .unknown }
            return checking ? String(localized: "Checking…") : String(localized: "Not connected")
        }
        return connected.map(\.displayName).formatted(.list(type: .and))
    }
}

/// Up to three connected connectors' icons, overlapping.
private struct IconStack: View {
    let connectors: [Connector]
    let symbol: String

    var body: some View {
        HStack(spacing: -14) {
            ForEach(connectors.prefix(3)) { connector in
                ConnectorIcon(connector: connector, size: 48, symbol: symbol)
            }
        }
        .accessibilityHidden(true)
    }
}

/// The dashed circle with a plus, where a connected account would go.
private struct EmptySlot: View {
    var body: some View {
        Image(systemName: "plus")
            .font(.title3)
            .foregroundStyle(.secondary)
            .frame(width: 48, height: 48)
            .overlay(Circle().strokeBorder(.secondary, style: StrokeStyle(lineWidth: 1, dash: [4, 4])))
            .accessibilityHidden(true)
    }
}

/// A connector's icon: the admin's upload when there is one, else a symbol
/// for what it reaches.
struct ConnectorIcon: View {
    let connector: Connector
    var size: CGFloat = 40
    /// The symbol to show with no uploaded icon, when a group's own fits better.
    var symbol: String?

    var body: some View {
        Group {
            if let data = connector.iconImageData, let image = UIImage(data: data) {
                Image(uiImage: image)
                    .resizable()
                    .scaledToFit()
                    .padding(size * 0.22)
            } else {
                Image(systemName: symbol ?? connector.symbolName)
                    .font(.system(size: size * 0.4, weight: .medium))
                    .foregroundStyle(.tint)
            }
        }
        .frame(width: size, height: size)
        .background(Color(.systemBackground), in: .circle)
        .overlay(Circle().strokeBorder(Color(.separator), lineWidth: 0.5))
        .accessibilityHidden(true)
    }
}

/// One connector with its state and the action that changes it. Also the
/// assistant setup's sign-in list (`AssistantReadyView`).
struct ConnectorRow: View {
    let model: ConnectorsModel
    let connector: Connector
    let showsDisconnect: Bool
    @Environment(\.webAuthenticationSession) private var webAuthenticationSession
    @State private var confirmingDisconnect = false

    var body: some View {
        HStack(spacing: 12) {
            ConnectorIcon(connector: connector)
            VStack(alignment: .leading, spacing: 2) {
                Text(connector.displayName)
                    .font(.body.weight(.medium))
                if showsDisconnect, model.state(of: connector) == .connected {
                    if model.isTurnedOff(connector) {
                        Text("Connected, turned off")
                            .font(.subheadline)
                            .foregroundStyle(Color.statusWarning)
                    } else {
                        Text("Connected")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }
                }
            }
            Spacer(minLength: 8)
            action
        }
        .padding(.vertical, 4)
        .swipeActions {
            if showsDisconnect, model.state(of: connector) == .connected {
                Button("Disconnect", role: .destructive) { confirmingDisconnect = true }
            }
        }
        .contextMenu {
            if showsDisconnect, model.state(of: connector) == .connected {
                Button("Disconnect", systemImage: "link.badge.minus", role: .destructive) {
                    confirmingDisconnect = true
                }
            }
        }
        .confirmationDialog(
            "Disconnect \(connector.displayName)?",
            isPresented: $confirmingDisconnect,
            titleVisibility: .visible
        ) {
            Button("Disconnect", role: .destructive) {
                Task { await model.disconnect(connector) }
            }
        } message: {
            Text(
                "Agents stop using it until you connect it again. To remove access completely, also remove the app from your account with the provider."
            )
        }
    }

    @ViewBuilder
    private var action: some View {
        if model.working.contains(connector.providerId) || model.turningOn.contains(connector.providerId) {
            ProgressView()
        } else if showsDisconnect, model.isTurnedOff(connector) {
            // Disconnect stays a swipe or a long press away.
            Button("Turn on") { Task { await model.turnOn(connector) } }
                .buttonStyle(.borderedProminent)
                .tint(.accentFill)
                .buttonBorderShape(.capsule)
                .accessibilityLabel(Text("Turn on \(connector.displayName)"))
        } else {
            switch model.state(of: connector) {
            case .connected where showsDisconnect:
                Button("Disconnect", role: .destructive) { confirmingDisconnect = true }
                    .buttonStyle(.bordered)
                    .buttonBorderShape(.capsule)
            case .connected:
                Image(systemName: "checkmark.circle.fill")
                    .foregroundStyle(.green)
                    .accessibilityLabel(Text("Connected"))
            case .notConnected, .unknown:
                Button("Connect") {
                    Task { await model.connect(connector, using: authenticate) }
                }
                .buttonStyle(.bordered)
                .buttonBorderShape(.capsule)
                .accessibilityLabel(Text("Connect \(connector.displayName)"))
            }
        }
    }

    /// The provider's consent in the system sheet, ending on the app's own
    /// scheme (`ConnectorConsentCallback`).
    private func authenticate(
        _ url: URL, _ callbackScheme: String, _ browserSession: SignInBrowserSession
    ) async throws -> URL {
        do {
            return try await webAuthenticationSession.authenticate(
                using: url,
                callback: .customScheme(callbackScheme),
                preferredBrowserSession: browserSession == .ephemeral ? .ephemeral : .shared,
                additionalHeaderFields: [:]
            )
        } catch let error as ASWebAuthenticationSessionError where error.code == .canceledLogin {
            throw WebAuthenticationCancelled()
        }
    }
}

/// One group's connectors, to connect or disconnect each.
private struct ConnectorCategoryView: View {
    let model: ConnectorsModel
    let category: ConnectorCategory

    var body: some View {
        List {
            Section {
                ForEach(model.connectors(in: category)) { connector in
                    ConnectorRow(model: model, connector: connector, showsDisconnect: true)
                }
            } footer: {
                Text(category.footer)
            }
        }
        .navigationTitle(category.title)
        .navigationBarTitleDisplayMode(.inline)
        .refreshable { await model.refresh() }
    }
}

/// Every connector, searchable by name.
private struct AllConnectorsView: View {
    let model: ConnectorsModel
    @State private var query = ""

    var body: some View {
        let found = model.search(query)
        let connected = found.filter { model.state(of: $0) == .connected }
        let available = found.filter { model.state(of: $0) != .connected }
        List {
            if !connected.isEmpty {
                Section("Connected") {
                    ForEach(connected) { connector in
                        ConnectorRow(model: model, connector: connector, showsDisconnect: true)
                    }
                }
            }
            if !available.isEmpty {
                Section("Available") {
                    ForEach(available) { connector in
                        ConnectorRow(model: model, connector: connector, showsDisconnect: true)
                    }
                }
            }
        }
        .overlay {
            if !query.isEmpty, model.search(query).isEmpty {
                ContentUnavailableView.search(text: query)
            }
        }
        .navigationTitle("Connectors")
        .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always), prompt: "Search connectors")
    }
}

extension View {
    /// Says a connector the user just connected is ready.
    func connectedAlert(model: ConnectorsModel) -> some View {
        alert(
            model.justConnected.map { String(localized: "\($0) connected") } ?? "",
            isPresented: Binding(
                get: { model.justConnected != nil },
                set: { if !$0 { model.justConnected = nil } }
            ),
            presenting: model.justConnected
        ) { _ in
            Button("OK") { model.justConnected = nil }
        } message: { _ in
            Text("Your agents can use it from your next message.")
        }
    }

    /// Says why a Connect or Disconnect didn't finish.
    func connectorProblemAlert(model: ConnectorsModel) -> some View {
        alert(
            model.actionProblem?.title ?? "",
            isPresented: Binding(
                get: { model.actionProblem != nil },
                set: { if !$0 { model.actionProblem = nil } }
            ),
            presenting: model.actionProblem
        ) { _ in
            Button("OK") { model.actionProblem = nil }
        } message: { problem in
            Text(problem.message)
        }
    }
}

extension ConnectorProblem {
    fileprivate var title: String {
        switch self {
        case .declined(let name): String(localized: "\(name) wasn't connected")
        case .failed(let name): String(localized: "Couldn't connect \(name)")
        case .disconnectFailed(let name): String(localized: "Couldn't disconnect \(name)")
        case .turnOnFailed(let name): String(localized: "Couldn't turn on \(name)")
        case .unreachable: String(localized: "Can't reach the server")
        }
    }

    fileprivate var message: String {
        switch self {
        case .declined: String(localized: "Access wasn't allowed. You can connect it again any time.")
        case .failed, .disconnectFailed, .turnOnFailed: String(localized: "Try again in a moment.")
        case .unreachable: String(localized: "Check your connection and try again.")
        }
    }
}

extension ConnectorCategory {
    var title: String {
        switch self {
        case .filesAndDocs: String(localized: "Files and docs")
        case .mail: String(localized: "Mail")
        case .calendar: String(localized: "Calendar")
        case .teamChat: String(localized: "Team chat")
        case .other: String(localized: "More connections")
        }
    }

    fileprivate var footer: String {
        switch self {
        case .filesAndDocs: String(localized: "Connected, your agents can find and read your files when you ask.")
        case .mail: String(localized: "Connected, your agents can read your mail when you ask.")
        case .calendar: String(localized: "Connected, your agents can see your schedule when you ask.")
        case .teamChat: String(localized: "Connected, your agents can read your team's messages when you ask.")
        case .other: String(localized: "Each connector reaches the service it's named for.")
        }
    }

    var symbolName: String {
        switch self {
        case .filesAndDocs: "doc.on.doc"
        case .mail: "envelope"
        case .calendar: "calendar"
        case .teamChat: "bubble.left.and.bubble.right"
        case .other: "link"
        }
    }
}

extension Connector {
    /// A symbol for what the connector reaches, for one with no uploaded icon.
    fileprivate var symbolName: String {
        ConnectorCategory.allCases.first { categories.contains($0) }?.symbolName ?? "link"
    }
}

#Preview("Access") {
    ConnectorsView(model: PreviewData.connectors(), name: "Chief of staff")
}

#Preview("A group") {
    let model = PreviewData.connectors()
    NavigationStack {
        ConnectorCategoryView(model: model, category: .calendar)
    }
    .task { await model.refresh() }
}

#Preview("Every connector") {
    let model = PreviewData.connectors()
    NavigationStack {
        AllConnectorsView(model: model)
    }
    .task { await model.refresh() }
}
