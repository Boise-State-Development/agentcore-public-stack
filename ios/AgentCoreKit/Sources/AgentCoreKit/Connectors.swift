import Foundation
import Observation
import os

private let logger = Logger(subsystem: "AgentCoreKit", category: "connectors")

/// One connector the user may connect: an OAuth provider an admin enabled for
/// their role (`GET /connectors/`, snake_case). Connecting it lets every agent
/// the user runs use the tools that need it.
public struct Connector: Sendable, Equatable, Identifiable, Decodable {
    public let providerId: String
    public let displayName: String
    /// `google`, `microsoft`, `slack`, … or one this build has never seen.
    public let providerType: String
    public let iconName: String
    /// An admin-uploaded icon as a `data:` URL, which wins over `iconName`.
    public let iconData: String?

    public var id: String { providerId }

    public init(
        providerId: String, displayName: String, providerType: String, iconName: String = "",
        iconData: String? = nil
    ) {
        self.providerId = providerId
        self.displayName = displayName
        self.providerType = providerType
        self.iconName = iconName
        self.iconData = iconData
    }

    private enum CodingKeys: String, CodingKey {
        case providerId, displayName, providerType, iconName, iconData
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        providerId = try container.decode(String.self, forKey: .providerId)
        let name = container.lenient(String.self, forKey: .displayName) ?? ""
        displayName = name.isEmpty ? Self.titleCased(providerId) : name
        providerType = container.lenient(String.self, forKey: .providerType) ?? "custom"
        iconName = container.lenient(String.self, forKey: .iconName) ?? ""
        iconData = container.lenient(String.self, forKey: .iconData)
    }

    /// The admin-uploaded icon's bytes, when there is one.
    public var iconImageData: Data? {
        guard let iconData, iconData.hasPrefix("data:"), let comma = iconData.firstIndex(of: ",") else { return nil }
        let header = iconData[..<comma]
        guard header.hasSuffix(";base64") else { return nil }
        return Data(base64Encoded: String(iconData[iconData.index(after: comma)...]))
    }

    /// What the connector lets an agent do, read from its type and name, since
    /// the catalog carries no category. A connector that fits none is `.other`.
    public var categories: Set<ConnectorCategory> {
        let words = "\(providerId) \(displayName)".lowercased()
        func mentions(_ terms: [String]) -> Bool { terms.contains { words.contains($0) } }

        var found: Set<ConnectorCategory> = []
        if mentions(["drive", "docs", "document", "onedrive", "sharepoint", "dropbox", "notion", "files", "confluence"])
            || ["dropbox", "notion"].contains(providerType)
        {
            found.insert(.filesAndDocs)
        }
        if mentions(["mail", "outlook", "inbox"]) {
            found.insert(.mail)
        }
        if mentions(["calendar"]) {
            found.insert(.calendar)
        }
        if mentions(["slack", "teams", "chat"]) || providerType == "slack" {
            found.insert(.teamChat)
        }
        // One connection to a whole suite reaches its files, mail and calendar.
        if found.isEmpty, ["google", "microsoft"].contains(providerType),
            mentions(["workspace", "365", "office"])
        {
            found = [.filesAndDocs, .mail, .calendar]
        }
        return found.isEmpty ? [.other] : found
    }

    /// `google-tasks` → `Google Tasks`, the web app's fallback name.
    static func titleCased(_ providerId: String) -> String {
        providerId
            .split(whereSeparator: { $0 == "-" || $0 == "_" })
            .map { $0.prefix(1).uppercased() + $0.dropFirst() }
            .joined(separator: " ")
    }
}

/// The groups the access screen shows, in order.
public enum ConnectorCategory: String, Sendable, CaseIterable, Identifiable {
    case filesAndDocs
    case mail
    case calendar
    case teamChat
    case other

    public var id: String { rawValue }
}

/// Whether the user has a usable grant for a connector.
public enum ConnectionState: Sendable, Equatable {
    /// Not asked yet, or the status read failed. Never shown as "not connected":
    /// a timed-out read would send the user into a consent they don't need.
    case unknown
    case connected
    case notConnected
}

/// Why a Connect, Disconnect or Turn on didn't finish.
public enum ConnectorProblem: Error, Sendable, Equatable {
    /// The provider said no, usually because the user declined.
    case declined(name: String)
    case failed(name: String)
    case disconnectFailed(name: String)
    /// Turn on, for a connector connected with nothing of it in use, didn't save.
    case turnOnFailed(name: String)
    /// No answer from the server.
    case unreachable
}

/// Where a connector's consent ends (docs/specs/native-app-auth.md D9,
/// native connector consent).
///
/// AgentCore refuses the app's own scheme as a return URL, so the app sends
/// app-api's forward, `<server>/connectors/native-callback/<scheme>`, which
/// app-api allows only for a scheme in `NATIVE_AUTH_REDIRECT_URIS`. AgentCore
/// redirects there with `session_id` (or `error`), and app-api forwards the
/// same query to `<scheme>://oauth-complete`, which the sheet catches. The
/// `session_id` is redeemed by `POST /connectors/complete-consent` for the
/// signed-in user only, so it is worthless to anyone else.
public struct ConnectorConsentCallback: Sendable, Equatable {
    /// The app's scheme, which the web authentication sheet waits for.
    public let scheme: String
    /// The `OAuth2CallbackUrl` the app sends: app-api's forward to the app.
    public let uri: String

    public init(server: ServerConfiguration, redirect: NativeRedirect) {
        self.scheme = redirect.scheme
        var url = server.baseURL
        for component in ["connectors", "native-callback", redirect.scheme] {
            url.append(component: component, directoryHint: .notDirectory)
        }
        self.uri = url.absoluteString
    }

    /// The `session_id` the redirect carries.
    public func sessionURI(from callback: URL) throws(ConnectorConsentError) -> String {
        guard
            callback.scheme?.lowercased() == scheme,
            callback.host() == "oauth-complete",
            let items = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.queryItems
        else { throw .unexpectedCallback }
        if let reason = items.first(where: { $0.name == "error" })?.value {
            throw .providerReported(reason)
        }
        guard let session = items.first(where: { $0.name == "session_id" })?.value, !session.isEmpty else {
            throw .unexpectedCallback
        }
        return session
    }
}

public enum ConnectorConsentError: Error, Sendable, Equatable {
    case unexpectedCallback
    /// The redirect carried an OAuth `error`, e.g. `access_denied`.
    case providerReported(String)
}

// MARK: - Calls

struct ConnectorList: Decodable {
    let connectors: [Connector]

    private enum CodingKeys: String, CodingKey { case connectors }

    init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        connectors = container.lenientList(Connector.self, forKey: .connectors).elements.compactMap(\.self)
    }
}

/// `initiate-consent`'s answer: already connected, or where to consent.
struct ConsentStart: Decodable, Sendable {
    let connected: Bool
    let authorizationUrl: String?

    private enum CodingKeys: String, CodingKey { case connected, authorizationUrl }

    init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        connected = container.lenient(Bool.self, forKey: .connected) ?? false
        authorizationUrl = container.lenient(String.self, forKey: .authorizationUrl)
    }
}

extension SignedInAPI {
    func connectors() async throws(AgentCoreClientError) -> [Connector] {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.connectors(session: sealed)
        }
    }

    func connectorStatus(_ providerId: String, callback: String) async throws(AgentCoreClientError) -> Bool {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.connectorStatus(session: sealed, providerId: providerId, callbackURL: callback)
        }
    }

    func initiateConsent(_ providerId: String, callback: String) async throws(AgentCoreClientError) -> ConsentStart {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.initiateConsent(session: sealed, providerId: providerId, callbackURL: callback)
        }
    }

    func completeConsent(sessionURI: String, providerId: String) async throws(AgentCoreClientError) -> [String] {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.completeConsent(session: sealed, sessionURI: sessionURI, providerId: providerId)
        }
    }

    func disconnect(_ providerId: String) async throws(AgentCoreClientError) {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.disconnectConnector(session: sealed, providerId: providerId)
        }
    }
}

// MARK: - Model

/// The access screen: the connectors the user can use, which are connected,
/// and Connect / Disconnect. Connecting runs the provider's consent in the
/// system's web authentication sheet and finishes it here, as the web app's
/// `/oauth-complete` page does.
///
/// The phone speaks only of connectors, never tools: connected means the
/// user's agents can use it. Tools are read only to find a connector that is
/// connected while none of its tools are on (turned off on the web), which
/// shows as turned off with a Turn on, and to tell open conversations when
/// connecting or Turn on changed which tools are on.
@MainActor
@Observable
public final class ConnectorsModel {
    public private(set) var connectors: [Connector] = []
    public private(set) var hasLoaded = false
    /// The load in flight, which a second refresh joins.
    private var refreshing: Task<Void, Never>?
    /// When the last load that read the list finished.
    private var loadedAt: ContinuousClock.Instant?
    public private(set) var problem: LoadProblem?
    /// True while the connectors' statuses are being read, so a group with no
    /// answer yet reads as checking rather than not connected.
    public private(set) var isReadingStatus = false
    /// Connectors with a Connect or Disconnect in flight.
    public private(set) var working: Set<String> = []
    /// Connectors with a Turn on in flight.
    public private(set) var turningOn: Set<String> = []
    /// The last Connect, Disconnect or Turn on that didn't finish, for an alert.
    public var actionProblem: ConnectorProblem?
    /// The name of the connector the user just connected, to say it's ready.
    /// The view clears it.
    public var justConnected: String?
    /// Every tool the user can reach (`GET /tools/`), read only to tell which
    /// connected connectors are turned off. Never shown.
    private(set) var tools: [UserTool] = []
    private var states: [String: ConnectionState] = [:]

    let api: SignedInAPI
    let consent: ConnectorConsentCallback

    public init(api: SignedInAPI, consent: ConnectorConsentCallback) {
        self.api = api
        self.consent = consent
    }

    public func state(of connector: Connector) -> ConnectionState {
        states[connector.providerId] ?? .unknown
    }

    /// The groups that have at least one connector, in display order.
    public var categories: [ConnectorCategory] {
        ConnectorCategory.allCases.filter { category in
            connectors.contains { $0.categories.contains(category) }
        }
    }

    public func connectors(in category: ConnectorCategory) -> [Connector] {
        connectors.filter { $0.categories.contains(category) }
    }

    public func connected(in category: ConnectorCategory) -> [Connector] {
        connectors(in: category).filter { state(of: $0) == .connected }
    }

    /// Connectors the user hasn't connected, by name.
    public var suggested: [Connector] {
        connectors.filter { state(of: $0) == .notConnected }
    }

    /// Connectors whose name matches `query`; all of them when it's empty.
    public func search(_ query: String) -> [Connector] {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return connectors }
        return connectors.filter { $0.displayName.localizedStandardContains(trimmed) }
    }

    /// The tools that need this connector, in the server's order.
    func tools(for connector: Connector) -> [UserTool] {
        tools.filter { $0.requiresOauthProvider == connector.providerId }
    }

    /// Connected, but the user's agents don't use it: none of its tools are on
    /// by the user's choice and at least one could be. Happens when they were
    /// all turned off on the web, or the connector was connected before
    /// connecting turned them on.
    public func isTurnedOff(_ connector: Connector) -> Bool {
        state(of: connector) == .connected && ConnectorToolSummary(tools: tools(for: connector)).canTurnOn
    }

    /// Let the user's agents use a connected connector again, by the rule
    /// connecting applies (`ToolSelection.turnOn`).
    public func turnOn(_ connector: Connector) async {
        let id = connector.providerId
        let prefs = ToolSelection.turnOn(tools(for: connector))
        guard !prefs.isEmpty, !turningOn.contains(id) else { return }
        turningOn.insert(id)
        defer { turningOn.remove(id) }
        do {
            try await api.saveToolPreferences(prefs)
        } catch {
            actionProblem = error == .unreachable ? .unreachable : .turnOnFailed(name: connector.displayName)
            return
        }
        api.toolChanges.bump()
        await loadTools()
    }

    /// Re-read the tools. A failed read keeps the list shown.
    private func loadTools() async {
        do {
            tools = try await api.userTools()
        } catch {
            logger.info("Couldn't read the tools")
        }
    }

    /// Read the list, then every connector's status at once. A refresh asked for
    /// while one is out joins it rather than reading everything twice, so the
    /// load the app starts in the background and the screen's own one are one.
    public func refresh() async {
        if let refreshing {
            await refreshing.value
            return
        }
        let load = Task { await self.load() }
        refreshing = load
        await load.value
        refreshing = nil
    }

    /// Refresh unless a load finished cleanly within `maxAge`: what opening the
    /// screen calls, so the list the app loaded at launch shows with no wait and
    /// isn't read again straight away. Pull to refresh always reads.
    public func refreshIfStale(maxAge: Duration = .seconds(60)) async {
        if refreshing == nil, let loadedAt, ContinuousClock.now - loadedAt < maxAge { return }
        await refresh()
    }

    private func load() async {
        let list: [Connector]
        do {
            list = try await api.connectors()
        } catch .notSupported {
            list = []
        } catch {
            if !hasLoaded { problem = ConnectionsLoad.problem(for: error) }
            hasLoaded = true
            return
        }
        connectors = list.sorted {
            $0.displayName.localizedStandardCompare($1.displayName) == .orderedAscending
        }
        problem = nil
        hasLoaded = true

        await loadTools()

        isReadingStatus = true
        defer { isReadingStatus = false }
        // The reads run side by side, and each status shows as soon as it lands.
        let callback = consent.uri
        let reads = list.map { connector in
            let id = connector.providerId
            return Task { [api] in
                let state: ConnectionState
                do {
                    state = try await api.connectorStatus(id, callback: callback) ? .connected : .notConnected
                } catch {
                    state = .unknown
                }
                // A Connect or Disconnect that finished while the read was out wins over it.
                if !self.working.contains(id) { self.states[id] = state }
            }
        }
        for read in reads {
            await read.value
        }
        loadedAt = .now
    }

    /// Connect one connector: the provider's consent in the system sheet, then
    /// finish it on the server. Closing the sheet is not a problem.
    public func connect(_ connector: Connector, using authenticate: WebAuthenticator) async {
        let id = connector.providerId
        guard !working.contains(id) else { return }
        working.insert(id)
        defer { working.remove(id) }

        let start: ConsentStart
        do {
            start = try await api.initiateConsent(id, callback: consent.uri)
        } catch {
            actionProblem = error == .unreachable ? .unreachable : .failed(name: connector.displayName)
            return
        }
        if start.connected {
            states[id] = .connected
            return
        }
        guard let raw = start.authorizationUrl, let url = URL(string: raw) else {
            actionProblem = .failed(name: connector.displayName)
            return
        }

        let callback: URL
        do {
            // Safari's cookies, so a provider the user is signed in to doesn't ask again.
            callback = try await authenticate(url, consent.scheme, .shared)
        } catch is WebAuthenticationCancelled {
            return
        } catch {
            actionProblem = .failed(name: connector.displayName)
            return
        }

        let sessionURI: String
        do {
            sessionURI = try consent.sessionURI(from: callback)
        } catch .providerReported(let reason) {
            logger.info("Consent ended with a provider error")
            actionProblem =
                reason == "access_denied"
                ? .declined(name: connector.displayName) : .failed(name: connector.displayName)
            return
        } catch {
            actionProblem = .failed(name: connector.displayName)
            return
        }

        let enabled: [String]
        do {
            enabled = try await api.completeConsent(sessionURI: sessionURI, providerId: id)
            states[id] = .connected
        } catch {
            actionProblem = error == .unreachable ? .unreachable : .failed(name: connector.displayName)
            return
        }
        justConnected = connector.displayName
        // Connecting turned the connector's tools on server-side (none were on).
        // Tell open conversations to re-read before their next send.
        guard !enabled.isEmpty else { return }
        api.toolChanges.bump()
        await loadTools()
    }

    /// Stop agents using this connector until the user connects it again. The
    /// grant at the provider stays until it expires or the user removes it there.
    public func disconnect(_ connector: Connector) async {
        let id = connector.providerId
        guard !working.contains(id) else { return }
        working.insert(id)
        defer { working.remove(id) }
        do {
            try await api.disconnect(id)
            states[id] = .notConnected
        } catch {
            actionProblem = error == .unreachable ? .unreachable : .disconnectFailed(name: connector.displayName)
        }
    }
}

private enum ConnectionsLoad {
    static func problem(for error: AgentCoreClientError) -> LoadProblem {
        error == .unreachable ? .unreachable : .serverError
    }
}

extension SessionModel {
    /// The access screen's model for whoever is signed in, or `nil` when nobody is.
    public func makeConnectors() -> ConnectorsModel? {
        guard case .signedIn = phase, let server, let api = signedInAPI() else { return nil }
        return ConnectorsModel(api: api, consent: ConnectorConsentCallback(server: server, redirect: redirect))
    }
}
