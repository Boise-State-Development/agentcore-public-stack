import Foundation

/// A conversation as the transcript screen draws it: the messages a person
/// reads, with protocol-only messages (tool results) folded away and any
/// paused prompt placed under the answer that raised it.
public struct Transcript: Sendable, Equatable {
    public let messages: [TranscriptMessage]
    /// The archive's text-only copy: older than Memory keeps, so no tool calls
    /// or attachments, and the web app offers it read-only.
    public let isArchived: Bool
    /// A standing thread's posts, oldest first. Display rows, not messages: a
    /// post reaches the model inside the user's next message, which the
    /// bubble shows without it (`UserText.withoutThreadBlocks`).
    public let threadPosts: [ThreadPost]
    /// A standing thread's task cards (§9), named by their posts' `taskIds`.
    public let taskCards: [TaskCard]

    public init(
        messages: [TranscriptMessage], isArchived: Bool = false, threadPosts: [ThreadPost] = [],
        taskCards: [TaskCard] = []
    ) {
        self.messages = messages
        self.isArchived = isArchived
        self.threadPosts = threadPosts
        self.taskCards = taskCards
    }

    /// Every prompt still waiting on an answer, in transcript order.
    public var pendingPrompts: [PendingPrompt] {
        messages.flatMap(\.prompts)
    }
}

public struct TranscriptMessage: Sendable, Equatable, Identifiable {
    public enum Role: Sendable, Equatable {
        case user
        case assistant
        /// `system`, or a role this build doesn't know.
        case other
    }

    public let id: String
    public let role: Role
    public let createdAt: Date?
    public let items: [TranscriptItem]
    /// Paused prompts this message raised, waiting on the user.
    public let prompts: [PendingPrompt]

    public init(
        id: String,
        role: Role,
        createdAt: Date? = nil,
        items: [TranscriptItem],
        prompts: [PendingPrompt] = []
    ) {
        self.id = id
        self.role = role
        self.createdAt = createdAt
        self.items = items
        self.prompts = prompts
    }

    func with(prompts: [PendingPrompt]) -> TranscriptMessage {
        TranscriptMessage(id: id, role: role, createdAt: createdAt, items: items, prompts: self.prompts + prompts)
    }
}

public enum TranscriptItem: Sendable, Equatable {
    /// Markdown text, as the model or the user wrote it.
    case text(String)
    /// One tool call: its name and how it ended. Never its arguments or result.
    case tool(name: String, outcome: ToolOutcome)
    /// An attachment: an image is drawn from its upload when `uploadId` is known, and
    /// anything else is labelled.
    case attachment(AttachmentKind, name: String?, uploadId: String? = nil)
    /// A block this build doesn't know how to show.
    case notShown
}

public enum ToolOutcome: Sendable, Equatable {
    /// Still running, in a turn that is streaming now.
    case running
    case succeeded
    case failed
    /// Paused on a prompt that is still waiting on the user.
    case waiting
    /// No result was stored: the turn was stopped or cut off mid-call.
    case noResult
}

public enum AttachmentKind: Sendable, Equatable {
    case image
    case document
}

/// A paused turn's prompt, shown read-only. Answering it is a later screen.
public struct PendingPrompt: Sendable, Equatable, Identifiable {
    public enum Kind: Sendable, Equatable {
        /// A tool asks to be allowed to run.
        case toolApproval(toolName: String?, message: String?)
        /// The agent asked clarifying questions; the text of each.
        case question([String])
        /// A connected service asked for details in a form.
        case form(serverName: String?, message: String?)
        /// A connector needs the user's consent.
        case connectAccount(providerId: String?)
        /// The agent handed the browser over for a sign-in.
        case browserSignIn(reason: String?)
        /// A tool the terminal client runs on the user's machine.
        case localTool(toolName: String?)
        /// A kind this build doesn't know.
        case other(String)
    }

    public let id: String
    public let kind: Kind

    public init(id: String, kind: Kind) {
        self.id = id
        self.kind = kind
    }

    init(_ wire: WireInterrupt) {
        self.id = wire.interruptId
        switch wire.kind {
        case "tool_approval": self.kind = .toolApproval(toolName: wire.toolName, message: wire.message)
        case "user_question": self.kind = .question(wire.questions)
        case "mcp_elicitation": self.kind = .form(serverName: wire.formServerName, message: wire.formMessage)
        case "oauth": self.kind = .connectAccount(providerId: wire.providerId)
        case "browser_login": self.kind = .browserSignIn(reason: wire.reason)
        case "client_tool": self.kind = .localTool(toolName: wire.toolName)
        default: self.kind = .other(wire.kind)
        }
    }
}

// MARK: - Showing

extension TranscriptMessage {
    /// This message as a conversation shows it: its text, attachments and the
    /// prompts it raised, without its tool calls. A tool call is the agent's
    /// working, not its answer, and on a phone a row per call buries the answer
    /// (a watcher's run makes a dozen). While a call runs, the loading line
    /// names it instead (`LiveTurn.runningTool`). `nil` when nothing is left,
    /// so a message that only called tools takes no space.
    public var shown: TranscriptMessage? {
        let items = items.filter {
            if case .tool = $0 { return false }
            return true
        }
        guard !items.isEmpty || !prompts.isEmpty else { return nil }
        return TranscriptMessage(id: id, role: role, createdAt: createdAt, items: items, prompts: prompts)
    }

    /// The uploads to draw as pictures, which stand outside the user's bubble.
    public var pictures: [Picture] {
        items.compactMap {
            guard case .attachment(.image, let name, let uploadId?) = $0 else { return nil }
            return Picture(uploadId: uploadId, name: name)
        }
    }

    /// Everything else, in order: the bubble's contents.
    public var itemsBesidePictures: [TranscriptItem] {
        items.filter {
            if case .attachment(.image, _, _?) = $0 { return false }
            return true
        }
    }
}

/// An image the user attached.
public struct Picture: Sendable, Equatable, Identifiable {
    public let uploadId: String
    public let name: String?

    public var id: String { uploadId }
}

extension Transcript {
    /// The messages as a conversation shows them (`TranscriptMessage.shown`).
    public var shownMessages: [TranscriptMessage] {
        messages.compactMap(\.shown)
    }
}

// MARK: - Building

extension Transcript {
    /// Build the transcript from every page of `GET /sessions/{id}/messages`, in order.
    init(pages: [MessagesPage]) {
        let wireMessages = pages.flatMap(\.messages)
        let interrupts = pages.flatMap(\.pendingInterrupts)
        let isArchived = pages.contains(where: \.fromArchive)

        var failedByToolUse: [String: Bool] = [:]
        for case let .toolResult(toolUseId?, failed) in wireMessages.flatMap({ $0?.content ?? [] }) {
            failedByToolUse[toolUseId] = failed
        }
        let waiting = Set(interrupts.compactMap(\.toolUseId))

        var messages: [TranscriptMessage] = []
        for (index, wire) in wireMessages.enumerated() {
            guard let wire else {
                messages.append(TranscriptMessage(id: "unreadable-\(index)", role: .other, items: [.notShown]))
                continue
            }
            if let message = Self.message(from: wire, failedByToolUse: failedByToolUse, waiting: waiting) {
                messages.append(message)
            }
        }

        self.init(
            messages: Self.placing(interrupts.map(PendingPrompt.init), from: interrupts, in: messages),
            isArchived: isArchived,
            threadPosts: pages.flatMap(\.threadPosts),
            taskCards: pages.flatMap(\.taskCards))
    }

    private static func message(
        from wire: WireMessage,
        failedByToolUse: [String: Bool],
        waiting: Set<String>
    ) -> TranscriptMessage? {
        let role: TranscriptMessage.Role =
            switch wire.role {
            case "user": .user
            case "assistant": .assistant
            default: .other
            }
        // A Continue's prompt: the web app shows the partial answer and its
        // continuation as one response, so there is nothing to show here.
        if role == .user && wire.continuation {
            return nil
        }
        // A quiet watcher's run prompt: the model reads it, the person reads the answer.
        if role == .user, UserText.isWatchRunPrompt(sent: wire.displayText, stored: wire.content) {
            return nil
        }

        let carriesToolResults = wire.content.contains {
            if case .toolResult = $0 { return true }
            return false
        }
        var items: [TranscriptItem] = []
        var usedDisplayText = false
        // The names the user's images were uploaded under: an image block carries none.
        var imageNames =
            role == .user
            ? wire.content.flatMap { block -> [String] in
                if case .text(let text) = block { return UserText.attachedFiles(in: text).names }
                return []
            }.filter(AttachmentType.isImage)[...] : []

        for block in wire.content {
            switch block {
            case .text(let raw):
                var text = raw
                if role == .user {
                    if let display = wire.displayText, !display.isEmpty {
                        // What the user typed replaces the stored text, once.
                        guard !usedDisplayText else { continue }
                        usedDisplayText = true
                        text = display
                    } else {
                        if carriesToolResults { text = UserText.withoutSteeringTags(text) }
                        text = UserText.attachedFiles(in: text).text
                    }
                    text = UserText.withoutThreadBlocks(text)
                }
                let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
                if !trimmed.isEmpty {
                    items.append(.text(trimmed))
                }
            case .toolUse(let id, let name):
                let outcome: ToolOutcome
                if let id, let failed = failedByToolUse[id] {
                    outcome = failed ? .failed : .succeeded
                } else if let id, waiting.contains(id) {
                    outcome = .waiting
                } else {
                    outcome = .noResult
                }
                items.append(.tool(name: name, outcome: outcome))
            case .toolResult, .reasoning:
                // Folded into the tool row; the model's reasoning isn't shown.
                continue
            case .image:
                items.append(.attachment(.image, name: imageNames.popFirst()))
            case .document(let name):
                items.append(.attachment(.document, name: name))
            case .unknown:
                items.append(.notShown)
            }
        }

        // A user message that only carried tool results is protocol, not speech.
        guard !items.isEmpty else { return nil }
        return TranscriptMessage(
            id: wire.id,
            role: role,
            createdAt: ServerTimestamp.parse(wire.createdAt),
            items: items
        )
    }

    /// Put each prompt under the message that raised it, else the last answer,
    /// else at the end on a message of its own.
    private static func placing(
        _ prompts: [PendingPrompt],
        from interrupts: [WireInterrupt],
        in messages: [TranscriptMessage]
    ) -> [TranscriptMessage] {
        guard !prompts.isEmpty else { return messages }
        var messages = messages
        let lastAssistant = messages.lastIndex { $0.role == .assistant }
        var unplaced: [PendingPrompt] = []

        for (prompt, interrupt) in zip(prompts, interrupts) {
            let anchor =
                interrupt.triggeringMessageId.flatMap { id in messages.firstIndex { $0.id == id } }
                ?? lastAssistant
            if let anchor {
                messages[anchor] = messages[anchor].with(prompts: [prompt])
            } else {
                unplaced.append(prompt)
            }
        }
        if !unplaced.isEmpty {
            messages.append(TranscriptMessage(id: "pending-prompts", role: .assistant, items: [], prompts: unplaced))
        }
        return messages
    }
}

/// What the server adds to a stored user message that the user didn't type.
enum UserText {
    /// The `[Attached files: a.pdf, b.png]` line the server ends the stored text with
    /// (`PromptBuilder.build_prompt`): the names in it, and the text without it. The web app
    /// reads the same line to show a message's files.
    static func attachedFiles(in text: String) -> (names: [String], text: String) {
        guard text.hasSuffix("]"), let start = text.range(of: "\n\n[Attached files: ", options: .backwards) else {
            return ([], text)
        }
        let names = text[start.upperBound...].dropLast().components(separatedBy: ", ")
        return (names, String(text[..<start.lowerBound]))
    }

    /// A quiet watcher's run starts its user message with a `<watch_state>`
    /// block (`build_watch_prompt`), then its standing instructions, a morning
    /// brief's held items, and the schedule's prompt. The worker writes that
    /// message and nobody typed it, so the conversation opens on the run's
    /// answer instead. The server escapes every `<` inside the block, so a
    /// closing tag in the text is the block's own; a person can't type the
    /// pair by accident.
    ///
    /// `sent` is the message's `displayText`, the text the turn was sent with.
    /// The server stores one whenever it added to the prompt before the model
    /// read it (an Agent's or a project's context, for one), and then it is the
    /// worker's whole message. Without one the stored text is what was sent.
    static func isWatchRunPrompt(sent displayText: String?, stored content: [WireBlock]) -> Bool {
        if let displayText, !displayText.isEmpty {
            return startsWithWatchState(displayText)
        }
        let firstText = content.lazy.compactMap { block -> String? in
            if case .text(let text) = block { return text }
            return nil
        }.first
        return firstText.map(startsWithWatchState) ?? false
    }

    private static func startsWithWatchState(_ text: String) -> Bool {
        let text = text.drop(while: \.isWhitespace)
        return text.hasPrefix("<watch_state>") && text.contains("</watch_state>")
    }

    /// A standing thread's turn carries what the model needs ahead of the
    /// user's words: `<thread_context>` (the day's seed, first message only)
    /// and `<check_ins>` (the posts since the user's last message), in
    /// `apis/shared/threads/turn.py`. The bubble shows the user's words; the
    /// posts are shown once, from their own rows. The server escapes every `<`
    /// inside a block, so a closing tag is the block's own.
    static func withoutThreadBlocks(_ text: String) -> String {
        var text = text
        var removed = false
        for tag in threadBlockTags {
            while let open = text.range(of: "<\(tag)>"),
                let close = text.range(of: "</\(tag)>", range: open.upperBound..<text.endIndex)
            {
                var end = close.upperBound
                while end < text.endIndex, text[end].isWhitespace {
                    end = text.index(after: end)
                }
                text.removeSubrange(open.lowerBound..<end)
                removed = true
            }
        }
        return removed ? text.trimmingCharacters(in: .whitespacesAndNewlines) : text
    }

    static let threadBlockTags = ["thread_context", "check_ins"]

    /// A message typed mid-turn rides on the tool results, wrapped for the
    /// model (`STEER_OPEN_TAG` in `session/hooks/steering.py`).
    static func withoutSteeringTags(_ text: String) -> String {
        text.replacing("<user_message_during_turn>", with: "")
            .replacing("</user_message_during_turn>", with: "")
    }
}
