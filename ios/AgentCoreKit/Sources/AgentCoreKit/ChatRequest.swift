import Foundation

/// The body of `POST /chat/stream` (`InvocationRequest`), as the phone sends it.
///
/// app-api relays it to the agent, which restores the conversation from
/// memory by `session_id`, so a turn carries the new message only. Every
/// optional field is left out when unset, so the server's own default
/// applies: an absent `enabled_tools` would mean every tool the user's role
/// grants, which is why the app always sends the user's own list.
///
/// No `client_surface`: the phone gets the web prompt, byte for byte. A phone
/// surface would be a backend prompt change (`SURFACE_GUIDANCE`), proposed
/// separately.
public struct ChatTurnRequest: Sendable, Equatable, Encodable {
    public let sessionId: String
    public let message: String
    public let modelId: String?
    public let enabledTools: [String]
    public let enabledSkills: [String]?
    /// The Agent (or project harness) the conversation is bound to. The server
    /// refuses a turn that names a different one.
    public let assistantId: String?
    /// The conversation mode. Never sent with an Agent, whose instructions govern.
    public let selectedPromptId: String?

    public init(sessionId: String, message: String, selection: TurnSelection) {
        self.sessionId = sessionId
        self.message = message
        self.modelId = selection.modelId
        self.enabledTools = selection.enabledTools
        self.enabledSkills = selection.enabledSkills.isEmpty ? nil : selection.enabledSkills
        self.assistantId = selection.assistantId
        self.selectedPromptId = selection.assistantId == nil ? selection.selectedPromptId : nil
    }

    enum CodingKeys: String, CodingKey {
        case sessionId = "session_id"
        case message
        case modelId = "model_id"
        case enabledTools = "enabled_tools"
        case enabledSkills = "enabled_skills"
        // `rag_assistant_id`, not `assistant_id`: the AgentCore Runtime 424s on the latter.
        case assistantId = "rag_assistant_id"
        case selectedPromptId = "selected_prompt_id"
    }
}

/// What a turn runs with, the same choices the web app's send makes
/// (`TurnSelectionService`): the user's tools and skills as they set them,
/// and the conversation's own model, Agent and mode.
///
/// Matching the web app matters for cost as well as behaviour. The tool list
/// and the model are part of the prompt-cache prefix, so a phone turn that
/// sent a different set would re-write the conversation's whole cached prefix.
public struct TurnSelection: Sendable, Equatable {
    public var enabledTools: [String]
    public var enabledSkills: [String]
    /// The conversation's last model (`preferences.lastModel`), or `nil` for
    /// the user's default, which is what a new conversation gets.
    public var modelId: String?
    public var assistantId: String?
    public var selectedPromptId: String?

    public init(
        enabledTools: [String],
        enabledSkills: [String] = [],
        modelId: String? = nil,
        assistantId: String? = nil,
        selectedPromptId: String? = nil
    ) {
        self.enabledTools = enabledTools
        self.enabledSkills = enabledSkills
        self.modelId = modelId
        self.assistantId = assistantId
        self.selectedPromptId = selectedPromptId
    }
}

/// `GET /tools/`: the tools the user can reach, each with whether it's on.
struct UserToolsPage: Decodable {
    let enabledIds: [String]

    init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        let tools = container.lenientList(Entry.self, forKey: .tools).elements.compactMap(\.self)
        enabledIds = tools.filter(\.isEnabled).map(\.id)
    }

    enum CodingKeys: String, CodingKey { case tools }

    struct Entry: Decodable {
        let id: String
        let isEnabled: Bool

        init(from decoder: any Decoder) throws {
            let container = try decoder.container(keyedBy: CodingKeys.self)
            id = try container.decode(String.self, forKey: .toolId)
            isEnabled = container.lenient(Bool.self, forKey: .isEnabled) ?? false
        }

        enum CodingKeys: String, CodingKey { case toolId, isEnabled }
    }
}

/// `GET /skills/`: the skills the user can reach, each with whether it's on.
struct UserSkillsPage: Decodable {
    let enabledIds: [String]

    init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        let skills = container.lenientList(Entry.self, forKey: .skills).elements.compactMap(\.self)
        enabledIds = skills.filter(\.isEnabled).map(\.id)
    }

    enum CodingKeys: String, CodingKey { case skills }

    struct Entry: Decodable {
        let id: String
        let isEnabled: Bool

        init(from decoder: any Decoder) throws {
            let container = try decoder.container(keyedBy: CodingKeys.self)
            id = try container.decode(String.self, forKey: .skillId)
            isEnabled = container.lenient(Bool.self, forKey: .isEnabled) ?? false
        }

        enum CodingKeys: String, CodingKey { case skillId, isEnabled }
    }
}

private func nonEmpty(_ value: String?) -> String? {
    value.flatMap { $0.isEmpty ? nil : $0 }
}

/// The choices `GET /sessions/{id}/metadata` keeps for a conversation (`SessionPreferences`).
public struct ConversationSettings: Sendable, Equatable, Decodable {
    public let lastModel: String?
    public let assistantId: String?
    public let selectedPromptId: String?
    /// Set on a standing thread's day session (chief-of-staff-thread.md §5.5, §6.2).
    public let thread: ThreadSessionLink

    public init(
        lastModel: String? = nil,
        assistantId: String? = nil,
        selectedPromptId: String? = nil,
        thread: ThreadSessionLink = ThreadSessionLink()
    ) {
        self.lastModel = lastModel
        self.assistantId = assistantId
        self.selectedPromptId = selectedPromptId
        self.thread = thread
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        let preferences = container.lenient(Preferences.self, forKey: .preferences)
        lastModel = preferences?.lastModel
        assistantId = preferences?.assistantId
        selectedPromptId = preferences?.selectedPromptId
        // Read where the server puts them, and in the preferences or the day's seed
        // as a fallback: each is optional, and absent on an ordinary conversation.
        let seed = container.lenient(ThreadFields.self, forKey: .threadSeed)
        thread = ThreadSessionLink(
            threadScope: nonEmpty(container.lenient(String.self, forKey: .threadScope))
                ?? preferences?.thread.threadScope,
            previousSessionId: nonEmpty(container.lenient(String.self, forKey: .previousSessionId))
                ?? preferences?.thread.previousSessionId ?? seed?.previousSessionId
        )
    }

    enum CodingKeys: String, CodingKey { case preferences, threadScope, previousSessionId, threadSeed }

    private struct Preferences: Decodable {
        let lastModel: String?
        let assistantId: String?
        let selectedPromptId: String?
        let thread: ThreadSessionLink

        init(from decoder: any Decoder) throws {
            let container = try decoder.container(keyedBy: CodingKeys.self)
            lastModel = nonEmpty(container.lenient(String.self, forKey: .lastModel))
            assistantId = nonEmpty(container.lenient(String.self, forKey: .assistantId))
            selectedPromptId = nonEmpty(container.lenient(String.self, forKey: .selectedPromptId))
            thread = ThreadSessionLink(
                threadScope: nonEmpty(container.lenient(String.self, forKey: .threadScope)),
                previousSessionId: nonEmpty(container.lenient(String.self, forKey: .previousSessionId))
            )
        }

        enum CodingKeys: String, CodingKey {
            case lastModel, assistantId, selectedPromptId, threadScope, previousSessionId
        }
    }

    private struct ThreadFields: Decodable {
        let previousSessionId: String?

        init(from decoder: any Decoder) throws {
            let container = try decoder.container(keyedBy: CodingKeys.self)
            previousSessionId = nonEmpty(container.lenient(String.self, forKey: .previousSessionId))
        }

        enum CodingKeys: String, CodingKey { case previousSessionId }
    }
}

extension ServerConfiguration {
    /// A conversation in the web app, for what the phone can't do yet.
    ///
    /// The web app is served from the deployment's root and app-api under
    /// `/api`, so the web address is the server's with a trailing `/api`
    /// dropped. A deployment laid out differently gets a link to its root path
    /// plus the conversation, which may not open; the app says where to go too.
    public func webURL(forConversation conversationId: String) -> URL? {
        guard var components = URLComponents(url: baseURL, resolvingAgainstBaseURL: false) else { return nil }
        var path = components.path
        if path.lowercased().hasSuffix("/api") {
            path.removeLast(4)
        }
        components.path = path
        guard var url = components.url else { return nil }
        url.append(component: "s", directoryHint: .notDirectory)
        url.append(component: conversationId, directoryHint: .notDirectory)
        return url
    }
}
