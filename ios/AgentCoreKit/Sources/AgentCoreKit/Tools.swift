import Foundation
import Observation

/// One tool the user can reach, as `GET /tools/` lists it (camelCase aliases).
///
/// The phone reads the same rows the web app's `ToolService` does, so the
/// tools a phone turn sends, and what the access screen says is on, match what
/// the web app would send and show.
public struct UserTool: Sendable, Equatable, Identifiable, Decodable {
    public let toolId: String
    public let displayName: String
    /// On for the next turn, whoever decided it: the user, the catalog default
    /// or an admin's pin.
    public let isEnabled: Bool
    /// An admin pinned it: always on, not the user's to change.
    public let alwaysOn: Bool
    /// The connector it needs before it works, or `nil` when it needs none.
    public let requiresOauthProvider: String?
    /// `active`, or a retiring status (`deprecated`, `disabled`, …): a retiring
    /// tool can be turned off but not on (docs/specs/mcp-server-retirement.md §7).
    public let status: String
    /// An MCP server's own tools, each with its own on/off. Empty for any
    /// other tool.
    public let serverTools: [ServerTool]

    public var id: String { toolId }
    public var isRetiring: Bool { status != "active" }

    public init(
        toolId: String,
        displayName: String? = nil,
        isEnabled: Bool = false,
        alwaysOn: Bool = false,
        requiresOauthProvider: String? = nil,
        status: String = "active",
        serverTools: [ServerTool] = []
    ) {
        self.toolId = toolId
        self.displayName = displayName ?? toolId
        self.isEnabled = isEnabled
        self.alwaysOn = alwaysOn
        self.requiresOauthProvider = requiresOauthProvider
        self.status = status
        self.serverTools = serverTools
    }

    private enum CodingKeys: String, CodingKey {
        case toolId, displayName, isEnabled, alwaysOn, requiresOauthProvider, status, serverTools
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        toolId = try container.decode(String.self, forKey: .toolId)
        let name = container.lenient(String.self, forKey: .displayName) ?? ""
        displayName = name.isEmpty ? toolId : name
        isEnabled = container.lenient(Bool.self, forKey: .isEnabled) ?? false
        alwaysOn = container.lenient(Bool.self, forKey: .alwaysOn) ?? false
        let provider = container.lenient(String.self, forKey: .requiresOauthProvider)
        requiresOauthProvider = provider?.isEmpty == true ? nil : provider
        status = container.lenient(String.self, forKey: .status) ?? "active"
        serverTools = container.lenientList(ServerTool.self, forKey: .serverTools).elements.compactMap(\.self)
    }

    /// Whether the user has any part of this tool on by their own choice. A
    /// pinned tool, or a server's pinned tool, is on whatever the user does, so
    /// it says nothing about what they chose. Mirrors the backend's
    /// `ToolCatalogService._user_has_on` and the web's `isOnByUser`.
    public var isOnByUser: Bool {
        if alwaysOn { return false }
        if !serverTools.isEmpty { return serverTools.contains { $0.enabled && !$0.alwaysOn } }
        return isEnabled
    }

    /// The tool can be switched on from here: not pinned (already on) and not retiring.
    public var canTurnOn: Bool { !alwaysOn && !isRetiring }
}

/// One tool of an MCP server.
public struct ServerTool: Sendable, Equatable, Decodable {
    public let name: String
    public let enabled: Bool
    public let alwaysOn: Bool

    public init(name: String, enabled: Bool, alwaysOn: Bool = false) {
        self.name = name
        self.enabled = enabled
        self.alwaysOn = alwaysOn
    }

    private enum CodingKeys: String, CodingKey { case name, enabled, alwaysOn }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        name = try container.decode(String.self, forKey: .name)
        enabled = container.lenient(Bool.self, forKey: .enabled) ?? false
        alwaysOn = container.lenient(Bool.self, forKey: .alwaysOn) ?? false
    }
}

/// The rules the phone shares with the web app's `ToolService` and
/// `connector-tools.ts`, so the two clients send and save the same things.
public enum ToolSelection {
    /// The ids a turn sends as `enabled_tools`: a tool's bare id when it is on
    /// and, for an MCP server, when all of its tools are on; otherwise the
    /// scoped id (`tool::name`) of each of its tools that is on. A turn that
    /// sent a bare id for a partly-on server would run tools the user turned
    /// off and re-write the cached prompt prefix the web app's turns built.
    public static func enabledIds(_ tools: [UserTool]) -> [String] {
        var ids: [String] = []
        for tool in tools {
            if tool.serverTools.isEmpty {
                if tool.isEnabled { ids.append(tool.toolId) }
                continue
            }
            let on = tool.serverTools.filter(\.enabled)
            if on.count == tool.serverTools.count {
                ids.append(tool.toolId)
            } else {
                ids.append(contentsOf: on.map { scopedId(tool.toolId, $0.name) })
            }
        }
        return ids
    }

    /// The preference writes that switch a whole tool on or off, as the web's
    /// whole-server toggle makes them: the tool, and each of its tools that is
    /// not pinned, so a stale per-tool value can't win over the new state.
    public static func toggle(_ tool: UserTool, on: Bool) -> [String: Bool] {
        var prefs = [tool.toolId: on]
        for sub in tool.serverTools where !sub.alwaysOn {
            prefs[scopedId(tool.toolId, sub.name)] = on
        }
        return prefs
    }

    /// The preference writes that turn a connector's tools on, the same ones
    /// `complete-consent` makes (`enable_connector_tools`): empty when the user
    /// already has one of them on, so a subset they chose is never undone.
    public static func turnOn(_ connectorTools: [UserTool]) -> [String: Bool] {
        guard !connectorTools.contains(where: \.isOnByUser) else { return [:] }
        var prefs: [String: Bool] = [:]
        for tool in connectorTools where tool.canTurnOn {
            prefs.merge(toggle(tool, on: true)) { _, new in new }
        }
        return prefs
    }

    static func scopedId(_ toolId: String, _ name: String) -> String { "\(toolId)::\(name)" }
}

/// What a connector's tools look like to the user.
public struct ConnectorToolSummary: Sendable, Equatable {
    public let tools: [UserTool]
    /// How many are on for the next turn, pinned ones included.
    public var onCount: Int { tools.filter(\.isEnabled).count }
    /// None of them are on by the user's choice and at least one could be. A
    /// connected connector in this state is the silent failure: connected, and
    /// the agent never gets its tools.
    public var canTurnOn: Bool { !tools.contains(where: \.isOnByUser) && tools.contains(where: \.canTurnOn) }

    public init(tools: [UserTool]) {
        self.tools = tools
    }
}

/// Bumped whenever the user changes which tools are on (a toggle, Turn on, or
/// connecting a connector that turned some on). Shared by every screen of one
/// sign-in through `SignedInAPI`, so an open conversation, which reads its
/// turn selection once, knows to read it again before its next send.
///
/// Only the user's own actions bump it: the tool list is part of the cached
/// prompt prefix, and it must never change behind their back mid-conversation.
@MainActor
@Observable
public final class ToolChanges {
    public private(set) var version = 0

    public init() {}

    func bump() { version += 1 }
}

/// `GET /tools/`.
struct UserToolsPage: Decodable {
    let tools: [UserTool]

    var enabledIds: [String] { ToolSelection.enabledIds(tools) }

    private enum CodingKeys: String, CodingKey { case tools }

    init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        tools = container.lenientList(UserTool.self, forKey: .tools).elements.compactMap(\.self)
    }
}

/// `PUT /tools/preferences`. Encoded with default keys: the preference keys are
/// tool ids, and a scoped one (`tool::name`) must reach the server as written.
struct ToolPreferencesRequest: Encodable {
    let preferences: [String: Bool]
}

/// `complete-consent`'s answer: the tools connecting turned on (snake_case).
struct CompleteConsentResult: Decodable {
    let enabledToolIds: [String]

    private enum CodingKeys: String, CodingKey { case enabledToolIds }

    init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        enabledToolIds = container.lenient([String].self, forKey: .enabledToolIds) ?? []
    }
}

extension SignedInAPI {
    func userTools() async throws(AgentCoreClientError) -> [UserTool] {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.userTools(session: sealed)
        }
    }

    func saveToolPreferences(_ preferences: [String: Bool]) async throws(AgentCoreClientError) {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.saveToolPreferences(session: sealed, preferences: preferences)
        }
    }
}
