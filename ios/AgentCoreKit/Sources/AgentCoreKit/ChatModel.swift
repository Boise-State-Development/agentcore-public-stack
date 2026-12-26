import Foundation
import Observation
import os

private let logger = Logger(subsystem: "AgentCoreKit", category: "chat")

/// One conversation the user can write in: its stored transcript, the message
/// being answered, and the answer as it streams.
///
/// The stored transcript is the record. A turn shows the user's message and
/// the streaming answer on top of it, then the transcript is read again once
/// the turn ends, so what stays on screen is what the server kept.
@MainActor
@Observable
public final class ChatModel {
    public enum Phase: Equatable, Sendable {
        case idle
        /// Sent; nothing back yet.
        case sending
        /// The answer is arriving.
        case streaming
    }

    /// Why a message didn't get its answer.
    public enum SendProblem: Equatable, Sendable {
        /// No answer from the server. Nothing was sent.
        case unreachable
        /// The conversation is already answering, here or elsewhere (409).
        case busy
        /// The server refused the message as made (400, 403, 422).
        case refused
        /// The server failed (5xx, 429).
        case serverError
        /// The connection dropped mid-answer. The server keeps going, so the
        /// answer shows up in the transcript once it finishes.
        case connectionLost
    }

    /// `nil` until a new conversation's first message is sent.
    public private(set) var conversationId: String?
    public private(set) var title: String?
    public private(set) var transcript: Transcript?
    public private(set) var loadProblem: LoadProblem?
    public private(set) var isLoading = false

    public private(set) var phase: Phase = .idle
    public private(set) var sendProblem: SendProblem?
    /// The message being answered, until the transcript has it.
    public private(set) var pendingMessage: String?
    /// The answer as it streams, until the transcript has it.
    public private(set) var live: LiveTurn?
    /// When the message being answered was sent, for the loading line's timer.
    public private(set) var turnStartedAt: Date?
    /// The user pressed Stop on the answer shown.
    public private(set) var wasStopped = false

    /// The files on the message being written.
    public let attachments: AttachmentList
    /// What the user is typing.
    public var draft = ""
    /// A post the user is replying to: its first line goes ahead of the
    /// message as a one-line quote (`ThreadReply`).
    public var quote: String?

    /// A new conversation was created by its first message.
    public var onConversationStarted: (@MainActor (String) -> Void)?

    private let source: SignedInAPI
    private var selection: TurnSelection?
    /// `source.toolChanges.version` when `selection` was read.
    private var selectionToolsVersion = 0
    private var streamTask: Task<Void, Never>?
    /// Bumped by each send and Stop, so a turn that was replaced can't write.
    private var generation = 0
    private let reloadDelay: Duration
    /// What the last send took from the composer, to put back if it didn't go.
    private var unsent: (draft: String, quote: String?, files: [AttachmentList.Item])?
    /// The files on the message being answered, until the transcript has it.
    private var pendingFiles: [AttachmentList.Item] = []
    /// A new conversation's id, once a file went up into it before its first message.
    private var newConversationId: String?

    public init(
        conversationId: String?,
        title: String? = nil,
        source: SignedInAPI,
        reloadDelay: Duration = .seconds(1.5)
    ) {
        self.conversationId = conversationId
        self.title = title
        self.source = source
        self.reloadDelay = reloadDelay
        self.startedNew = conversationId == nil
        if conversationId == nil {
            transcript = Transcript(messages: [])
        }
        attachments = AttachmentList(api: source)
        attachments.conversationId = { [weak self] in self?.idForFiles ?? UUID().uuidString.lowercased() }
    }

    /// Files go into this conversation, so a new one is named before its first message.
    private var idForFiles: String {
        if let conversationId { return conversationId }
        let id = newConversationId ?? UUID().uuidString.lowercased()
        newConversationId = id
        return id
    }

    public var isNew: Bool { conversationId == nil }

    /// The screen opened on a new conversation; its title is "New conversation"
    /// until the server names it.
    public let startedNew: Bool
    public var isAnswering: Bool { phase != .idle }

    public var canSend: Bool {
        phase == .idle && !attachments.isUploading
            && !(draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && attachments.uploadIds.isEmpty)
    }

    /// The conversation in the web app, for prompts the phone can't answer.
    public var webURL: URL? {
        conversationId.flatMap { source.client.server.webURL(forConversation: $0) }
    }

    /// What the screen shows: the stored messages, then the message being
    /// answered and its answer so far, each as a conversation shows it
    /// (`TranscriptMessage.shown`: no tool calls).
    public var messages: [TranscriptMessage] {
        var messages = transcript?.shownMessages ?? []
        if let pendingMessage {
            let files = pendingFiles.map {
                TranscriptItem.attachment(
                    $0.isImage ? .image : .document, name: $0.filename, uploadId: $0.isImage ? $0.uploadId : nil)
            }
            let text: [TranscriptItem] = pendingMessage.isEmpty ? [] : [.text(pendingMessage)]
            messages.append(TranscriptMessage(id: "pending-user", role: .user, items: files + text))
        }
        if let live, !live.isEmpty,
            let answer = TranscriptMessage(
                id: "live-answer", role: .assistant, items: live.items, prompts: live.prompts
            ).shown
        {
            messages.append(answer)
        }
        return messages
    }

    /// Read the stored transcript.
    public func load() async {
        guard let conversationId, !isLoading else { return }
        isLoading = true
        defer { isLoading = false }
        do {
            transcript = try await source.transcript(of: conversationId)
            loadProblem = nil
        } catch {
            loadProblem = ConversationListModel.problem(for: error)
        }
    }

    /// Send the draft, after the quote when there is one, and stream the answer.
    public func send() {
        let typed = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard canSend else { return }
        let message = ThreadReply.compose(quote: quote, message: typed)
        generation += 1
        let current = generation
        let files = attachments.takeReady()
        pendingFiles = files
        unsent = (typed, quote, files)
        draft = ""
        quote = nil
        pendingMessage = message
        live = nil
        turnStartedAt = .now
        wasStopped = false
        sendProblem = nil
        phase = .sending
        let uploadIds = files.compactMap(\.uploadId)
        streamTask = Task { await run(message, uploadIds: uploadIds, generation: current) }
    }

    /// The web app's Stop: tell the server first, so the request leaves while
    /// the connection is still open, then close the stream.
    public func stop() {
        guard phase != .idle else { return }
        let alreadyDone = live?.isDone == true
        generation += 1
        streamTask?.cancel()
        streamTask = nil
        live?.settleRunningTools()
        phase = .idle

        // A new conversation stopped before the server answered: nothing to show
        // or interrupt yet, so the message goes back to the composer.
        guard let conversationId else {
            restoreComposer()
            pendingMessage = nil
            live = nil
            return
        }
        // `done` already came: the turn is over, so there's nothing to interrupt,
        // and saying so would mark a finished answer as stopped.
        guard !alreadyDone else {
            Task { await reload(expecting: transcript?.messages.count) }
            return
        }
        wasStopped = true
        let source = source
        let countBefore = transcript?.messages.count
        Task {
            do {
                try await source.call { client, sealed throws(AgentCoreClientError) in
                    try await client.stopTurn(session: sealed, conversationId: conversationId)
                }
            } catch {
                logger.error("Stop didn't reach the server: \(String(describing: error), privacy: .public)")
            }
            // The server keeps what was answered before Stop; show what it kept.
            try? await Task.sleep(for: reloadDelay)
            await reload(expecting: countBefore)
        }
    }

    /// The app came back to the foreground. A stream the system cut while the
    /// app was away can't be picked up again, so read what the server kept.
    public func returnedToForeground() async {
        guard sendProblem == .connectionLost || (phase == .idle && pendingMessage != nil) else { return }
        await reload(expecting: transcript?.messages.count)
    }

    /// Read the transcript again, for a Refresh after a lost connection.
    public func refresh() async {
        await reload(expecting: nil)
    }

    // MARK: - Turn

    private func run(_ message: String, uploadIds: [String], generation current: Int) async {
        let countBefore = transcript?.messages.count ?? 0
        let conversationId = self.conversationId ?? (uploadIds.isEmpty ? UUID().uuidString.lowercased() : idForFiles)
        let stream: AsyncThrowingStream<ChatEvent, any Error>
        do {
            let selection = try await selection(for: self.conversationId)
            let turn = ChatTurnRequest(
                sessionId: conversationId, message: message, selection: selection, fileUploadIds: uploadIds)
            stream = try await source.call { client, sealed throws(AgentCoreClientError) in
                try await client.chatStream(session: sealed, turn: turn)
            }
        } catch {
            guard current == generation else { return }
            fail(before: message, error)
            return
        }
        guard current == generation else { return }

        if self.conversationId == nil {
            self.conversationId = conversationId
            onConversationStarted?(conversationId)
        }
        phase = .streaming
        unsent = nil
        var turn = LiveTurn()
        live = turn

        do {
            for try await event in stream {
                guard current == generation else { return }
                turn.apply(event)
                live = turn
                if case .title(let title) = event {
                    self.title = title
                }
            }
        } catch {
            guard current == generation else { return }
            turn.settleRunningTools()
            live = turn
            phase = .idle
            sendProblem = .connectionLost
            logger.error("The answer's connection dropped: \(String(describing: error), privacy: .public)")
            return
        }
        guard current == generation else { return }
        for name in turn.unknownEvents {
            logger.info("Skipped an event this build doesn't know: \(name, privacy: .public)")
        }
        if !turn.isDone {
            // Closed without `done`: treat it as a dropped connection, never resend.
            turn.settleRunningTools()
            live = turn
            sendProblem = .connectionLost
        }
        phase = .idle
        await reload(expecting: countBefore)
    }

    /// Nothing was sent: put the message back in the composer.
    private func fail(before message: String, _ error: AgentCoreClientError) {
        pendingMessage = nil
        live = nil
        phase = .idle
        restoreComposer(fallback: message)
        switch error {
        case .unreachable: sendProblem = .unreachable
        case .serverError(status: 409): sendProblem = .busy
        case .serverError(status: 403), .rejected, .serverError(status: 422): sendProblem = .refused
        default: sendProblem = .serverError
        }
    }

    /// Put what the last send took back in the composer, unless the user has
    /// started typing again.
    private func restoreComposer(fallback: String? = nil) {
        if let files = unsent?.files { attachments.putBack(files) }
        unsent?.files = []
        guard draft.isEmpty else { return }
        if let unsent {
            draft = unsent.draft
            quote = quote ?? unsent.quote
        } else if let text = fallback ?? pendingMessage {
            draft = text
        }
    }

    /// The user's tools and skills, and the conversation's own model, Agent and
    /// mode. Read once per screen, as the web app reads them once per page, and
    /// again only after the user changed their tools on another screen of this
    /// sign-in (`ToolChanges`): connecting a connector that turned tools on, a
    /// toggle, Turn on. The tool list is in the cached prompt prefix, so it must
    /// change when the user acts and never on its own.
    private func selection(for conversationId: String?) async throws(AgentCoreClientError) -> TurnSelection {
        let toolsVersion = source.toolChanges.version
        if let selection, selectionToolsVersion == toolsVersion { return selection }
        let tools = try await source.call { client, sealed throws(AgentCoreClientError) in
            try await client.enabledTools(session: sealed)
        }
        let skills = try await source.call { client, sealed throws(AgentCoreClientError) in
            try await client.enabledSkills(session: sealed)
        }
        var settings = ConversationSettings()
        if let conversationId {
            do {
                settings = try await source.call { client, sealed throws(AgentCoreClientError) in
                    try await client.conversationSettings(session: sealed, conversationId: conversationId)
                }
            } catch .notSupported {
                // No metadata row yet: the conversation runs on the user's defaults.
            }
        }
        let selection = TurnSelection(
            enabledTools: tools,
            enabledSkills: skills,
            modelId: settings.lastModel,
            assistantId: settings.assistantId,
            selectedPromptId: settings.selectedPromptId
        )
        self.selection = selection
        selectionToolsVersion = toolsVersion
        return selection
    }

    /// Read the transcript, and stop showing the turn on top once it has the
    /// message. Memory can lag a moment behind the stream, so one more try
    /// follows; until then the streamed copy stays on screen.
    private func reload(expecting countBefore: Int?) async {
        guard let conversationId else { return }
        let current = generation
        for attempt in 0..<2 {
            if attempt > 0 {
                try? await Task.sleep(for: reloadDelay)
            }
            guard current == generation else { return }
            guard let fresh = try? await source.transcript(of: conversationId), current == generation else {
                continue
            }
            if pendingMessage == nil || countBefore == nil || fresh.messages.count > (countBefore ?? 0) {
                transcript = fresh
                pendingMessage = nil
                live = nil
                if sendProblem == .connectionLost { sendProblem = nil }
                return
            }
        }
    }
}

extension ConversationListModel {
    /// A conversation to read and write in.
    public func chat(for conversationId: String, title: String?) -> ChatModel {
        ChatModel(conversationId: conversationId, title: title, source: source)
    }

    /// A new conversation. It joins the list once its first message is sent.
    public func newChat() -> ChatModel {
        let model = ChatModel(conversationId: nil, source: source)
        model.onConversationStarted = { [weak self] _ in
            Task { await self?.refresh() }
        }
        return model
    }
}
