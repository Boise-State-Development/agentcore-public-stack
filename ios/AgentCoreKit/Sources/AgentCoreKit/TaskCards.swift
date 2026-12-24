import Foundation

// A standing thread's task cards (docs/specs/chief-of-staff-thread.md §9): work a
// watcher offers to do, which the user approves or waves off. Each card is a
// `kind: "suggested"` handoff row on the thread's day session, replayed on
// `GET /sessions/{id}/messages` as `handoffs` and named by its post's `taskIds`.
// The row decides what the card shows; the app never invents a state.

/// One task card, as `HandoffView` describes it.
public struct TaskCard: Sendable, Hashable, Identifiable, Decodable {
    /// What the card shows, derived from the row (§9.1, ST.8 as built).
    public enum State: Sendable, Hashable {
        /// Waiting for the user: Start or Not now.
        case offered
        /// Run was accepted and the task hasn't started yet.
        case starting
        case working
        /// The task paused on an approval or a question, in its own conversation.
        case waitingForYou
        case done
        case stopped
        /// Left open past its 7 days, or set aside when newer cards arrived.
        case expired
        /// The user said Not now. The card is hidden.
        case dismissed
        /// A status this build doesn't know; its status line is shown as is.
        case other(String)

        /// Whether the card's buttons are Start / Not now.
        public var isOffered: Bool { self == .offered }

        /// Whether the task is still moving, so the card is worth reading again soon.
        public var isInFlight: Bool { self == .starting || self == .working }
    }

    /// What the card proposes (§9.9), for its icon and label.
    public enum Kind: Sendable, Hashable {
        /// A reply, written out for the user to accept.
        case reply
        /// Changes to the user's calendar: declines, moves, holds.
        case calendar
        /// Anything else, and any kind this build doesn't know.
        case other

        init(wireValue: String?) {
            switch wireValue {
            case "reply": self = .reply
            case "calendar": self = .calendar
            default: self = .other
            }
        }
    }

    public let handoffId: String
    /// The thread's day session the card lives on.
    public let sessionId: String
    public let title: String
    /// Why it's offered: one line.
    public let tldr: String?
    public let kind: Kind
    /// The solution as the user reads it: a reply's text, the calendar changes.
    /// Written by a watch run from what it read, so it is drawn as plain text only.
    public let proposal: String?
    /// The Agent as the watcher named it, unresolved.
    public let agentHint: String?
    /// The Agent that runs it, once Run picked one.
    public let agentName: String?
    public let agentId: String?
    /// `status` as the server sends it (`open`, `running`, `needs_input`, …).
    public let status: String
    public let statusLine: String?
    /// The task's own conversation, once it was run.
    public let targetSessionId: String?
    /// The instructions the Agent is given. Empty on the replay of an unrun card:
    /// read the row (`GET …/handoffs/{id}`) for them.
    public let request: String
    public let createdAt: Date?
    public let expiresAt: Date?
    public let runClaimedAt: Date?
    /// The user edited the instructions before Run.
    public let promptEdited: Bool
    public let updatedAt: Date?
    /// When the user marked it done in their task list (§9.11).
    public let resolvedAt: Date?
    /// The key of the item it is about, in the post that offered it.
    public let itemKey: String?
    /// The user typed this task themselves, so it isn't a suggestion.
    public let isUsersOwn: Bool

    public var id: String { handoffId }

    public init(
        handoffId: String,
        sessionId: String,
        title: String,
        tldr: String? = nil,
        kind: Kind = .other,
        proposal: String? = nil,
        agentHint: String? = nil,
        agentName: String? = nil,
        agentId: String? = nil,
        status: String = "open",
        statusLine: String? = nil,
        targetSessionId: String? = nil,
        request: String = "",
        createdAt: Date? = nil,
        expiresAt: Date? = nil,
        runClaimedAt: Date? = nil,
        promptEdited: Bool = false,
        updatedAt: Date? = nil,
        resolvedAt: Date? = nil,
        itemKey: String? = nil,
        isUsersOwn: Bool = false
    ) {
        self.handoffId = handoffId
        self.sessionId = sessionId
        self.title = title
        self.tldr = tldr
        self.kind = kind
        self.proposal = proposal
        self.agentHint = agentHint
        self.agentName = agentName
        self.agentId = agentId
        self.status = status
        self.statusLine = statusLine
        self.targetSessionId = targetSessionId
        self.request = request
        self.createdAt = createdAt
        self.expiresAt = expiresAt
        self.runClaimedAt = runClaimedAt
        self.promptEdited = promptEdited
        self.updatedAt = updatedAt
        self.resolvedAt = resolvedAt
        self.itemKey = itemKey
        self.isUsersOwn = isUsersOwn
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.handoffId = try container.decode(String.self, forKey: .handoffId)
        // Only a suggestion is a task card; every other handoff row is someone else's.
        guard container.lenient(String.self, forKey: .kind) == "suggested" else {
            throw DecodingError.dataCorruptedError(
                forKey: .kind, in: container, debugDescription: "Not a suggested handoff")
        }
        self.sessionId = container.lenient(String.self, forKey: .sessionId) ?? ""
        self.title = Self.text(container.lenient(String.self, forKey: .title)) ?? ""
        self.tldr = Self.text(container.lenient(String.self, forKey: .tldr))
        self.kind = Kind(wireValue: container.lenient(String.self, forKey: .taskKind))
        self.proposal = Self.text(container.lenient(String.self, forKey: .proposal))
        self.agentHint = Self.text(container.lenient(String.self, forKey: .agentHint))
        self.agentName = Self.text(container.lenient(String.self, forKey: .agentName))
        self.agentId = Self.text(container.lenient(String.self, forKey: .agentId))
        self.status = container.lenient(String.self, forKey: .status) ?? "open"
        self.statusLine = Self.text(container.lenient(String.self, forKey: .statusLine))
        self.targetSessionId = Self.text(container.lenient(String.self, forKey: .targetSessionId))
        self.request = container.lenient(String.self, forKey: .request) ?? ""
        self.createdAt = ServerTimestamp.parse(container.lenient(String.self, forKey: .createdAt))
        self.expiresAt = ServerTimestamp.parse(container.lenient(String.self, forKey: .expiresAt))
        self.runClaimedAt = ServerTimestamp.parse(container.lenient(String.self, forKey: .runClaimedAt))
        self.promptEdited = container.lenient(Bool.self, forKey: .promptEdited) ?? false
        self.updatedAt = ServerTimestamp.parse(container.lenient(String.self, forKey: .updatedAt))
        self.resolvedAt = ServerTimestamp.parse(container.lenient(String.self, forKey: .resolvedAt))
        let origin = container.lenient([String: JSONValue].self, forKey: .origin)
        self.itemKey = Self.text(origin?["itemKey"]?.stringValue)
        self.isUsersOwn = origin?["source"]?.stringValue == "user"
    }

    enum CodingKeys: String, CodingKey {
        case handoffId
        case sessionId
        case kind
        case title
        case tldr
        case taskKind
        case proposal
        case agentHint
        case agentName
        case agentId
        case status
        case statusLine
        case targetSessionId
        case request
        case createdAt
        case expiresAt
        case runClaimedAt
        case promptEdited
        case updatedAt
        case resolvedAt
        case origin
    }

    private static func text(_ value: String?) -> String? {
        guard let value = value?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty else { return nil }
        return value
    }

    /// What the card shows, as of `now`.
    public func state(now: Date = .now) -> State {
        switch status {
        case "open":
            if runClaimedAt != nil { return .starting }
            if let expiresAt, expiresAt <= now { return .expired }
            return .offered
        case "running": return .working
        case "needs_input": return .waitingForYou
        case "done": return .done
        case "stopped": return .stopped
        case "dismissed":
            // The server sets an expired card aside with this line; the user's Not now has none.
            return statusLine == "Expired" ? .expired : .dismissed
        case "abandoned": return .expired
        default: return .other(status)
        }
    }

    /// The same card, set to a state the user just caused, until the server says otherwise.
    func with(status: String, runClaimedAt: Date? = nil, targetSessionId: String? = nil) -> TaskCard {
        TaskCard(
            handoffId: handoffId, sessionId: sessionId, title: title, tldr: tldr, kind: kind,
            proposal: proposal, agentHint: agentHint,
            agentName: agentName, agentId: agentId, status: status, statusLine: statusLine,
            targetSessionId: targetSessionId ?? self.targetSessionId, request: request, createdAt: createdAt,
            expiresAt: expiresAt, runClaimedAt: runClaimedAt ?? self.runClaimedAt, promptEdited: promptEdited,
            updatedAt: updatedAt, resolvedAt: resolvedAt, itemKey: itemKey, isUsersOwn: isUsersOwn)
    }
}

/// `handoffs` on a messages page, keeping only task cards.
struct TaskCardList: Decodable {
    let cards: [TaskCard]

    init(_ cards: [TaskCard] = []) {
        self.cards = cards
    }

    init(from decoder: any Decoder) throws {
        cards = try LenientList<TaskCard>(from: decoder).elements.compactMap(\.self)
    }
}

/// An Agent the user can hand work to: their own finished Agents and their pins,
/// the set the web app's `@`-mention lists.
public struct MentionableAgent: Sendable, Equatable, Identifiable {
    public let agentId: String
    public let name: String

    public var id: String { agentId }

    public init(agentId: String, name: String) {
        self.agentId = agentId
        self.name = name
    }

    /// The Agent a card's `agentHint` names: the exact name, else the one name equal
    /// ignoring case and surrounding space. `nil` for no hint, no match or two
    /// that differ only in case, and then Run sends no Agent, so the thread's own
    /// runs it. No fuzzy match: a confident wrong Agent is worse than the default
    /// (`matchSuggestedAgent` in the web app).
    public static func match(hint: String?, in agents: [MentionableAgent]) -> MentionableAgent? {
        guard let wanted = hint?.trimmingCharacters(in: .whitespacesAndNewlines), !wanted.isEmpty else {
            return nil
        }
        if let exact = agents.first(where: { $0.name == wanted }) { return exact }
        let folded = wanted.lowercased()
        let matches = agents.filter { $0.name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == folded }
        return matches.count == 1 ? matches.first : nil
    }
}

/// `GET /agents` and `GET /agents/pins`, reduced to ids and names.
struct AgentList: Decodable {
    let agents: [MentionableAgent]

    init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        let own = container.lenientList(Row.self, forKey: .agents).elements.compactMap(\.self)
            // A draft isn't something to hand work to.
            .filter { $0.status == nil || $0.status == "COMPLETE" }
        let pins = container.lenientList(Row.self, forKey: .pins).elements.compactMap(\.self)
        agents = (own + pins).map { MentionableAgent(agentId: $0.agentId, name: $0.name) }
    }

    enum CodingKeys: String, CodingKey { case agents, pins }

    private struct Row: Decodable {
        let agentId: String
        let name: String
        let status: String?

        init(from decoder: any Decoder) throws {
            let container = try decoder.container(keyedBy: CodingKeys.self)
            agentId = try container.decode(String.self, forKey: .agentId)
            name = try container.decode(String.self, forKey: .name)
            status = container.lenient(String.self, forKey: .status)
        }

        enum CodingKeys: String, CodingKey { case agentId, name, status }
    }
}

/// `POST …/handoffs/{id}/run`'s 202.
public struct TaskRunStarted: Sendable, Equatable, Decodable {
    public let handoffId: String
    public let runId: String
    public let targetSessionId: String
}

/// Why Run didn't start the task.
public enum TaskRunProblem: Error, Sendable, Equatable {
    /// Already run or set aside, here or on the web (409).
    case alreadyHandled
    /// The thread has no Agent of its own and none was chosen (422).
    case needsAgent
    /// The Agent, or the card, isn't there for this user (404).
    case unavailable
    /// The files aren't usable any more, or there are too many (400).
    case filesRefused
    /// The session is gone (401).
    case signedOut
    case unreachable
    case failed
}

// MARK: - Today

extension SignedInAPI {
    func taskCard(_ handoffId: String, in conversationId: String) async throws(AgentCoreClientError) -> TaskCard {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.taskCard(session: sealed, conversationId: conversationId, handoffId: handoffId)
        }
    }

    func dismissTaskCard(_ handoffId: String, in conversationId: String) async throws(AgentCoreClientError) {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.dismissTaskCard(session: sealed, conversationId: conversationId, handoffId: handoffId)
        }
    }

    func mentionableAgents() async throws(AgentCoreClientError) -> [MentionableAgent] {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.mentionableAgents(session: sealed)
        }
    }

    func runTaskCard(
        _ handoffId: String, in conversationId: String, agentId: String?, prompt: String?,
        fileUploadIds: [String]
    ) async throws(TaskRunProblem) -> TaskRunStarted {
        do {
            return try await client.runTaskCard(
                session: sealed, conversationId: conversationId, handoffId: handoffId, agentId: agentId,
                prompt: prompt, fileUploadIds: fileUploadIds)
        } catch {
            if error == .signedOut { onSessionEnded() }
            throw error
        }
    }
}

/// What the Run sheet shows: the card's full instructions, and the Agent its
/// hint names when one matches (else the thread's own Agent runs it).
public struct TaskRunDraft: Sendable, Equatable, Identifiable {
    public let card: TaskCard
    /// The instructions the Agent will be given, for the user to edit.
    public let prompt: String
    /// The Agent the hint names; `nil` runs the thread's own.
    public let agent: MentionableAgent?

    public var id: String { card.handoffId }

    public init(card: TaskCard, prompt: String, agent: MentionableAgent?) {
        self.card = card
        self.prompt = prompt
        self.agent = agent
    }

    /// The prompt to send: `nil` when the user left it as it was and added no
    /// note, so the server keeps the card's own and doesn't count it as edited.
    public func promptToSend(_ edited: String, note: String = "") -> String? {
        let trimmed = edited.trimmingCharacters(in: .whitespacesAndNewlines)
        let note = note.trimmingCharacters(in: .whitespacesAndNewlines)
        if !note.isEmpty {
            let instructions = trimmed.isEmpty ? prompt : trimmed
            return String((instructions + Self.noteHeading + note).prefix(Self.maxPromptLength))
        }
        guard !trimmed.isEmpty, trimmed != prompt.trimmingCharacters(in: .whitespacesAndNewlines) else {
            return nil
        }
        return String(trimmed.prefix(TaskRunDraft.maxPromptLength))
    }

    /// The Run route's own cap (`TASK_RUN_PROMPT_MAX_CHARS`).
    public static let maxPromptLength = 4_000

    /// Goes between the instructions and the user's note, so the note wins where the
    /// two differ. The web's `TASK_NOTE_HEADING`, word for word.
    static let noteHeading = "\n\nA note from me, which comes first where it differs from the above:\n"

    /// How long a note can be after instructions of this length.
    public static func maxNoteLength(after instructions: String) -> Int {
        max(0, maxPromptLength - instructions.count - noteHeading.count)
    }
}
