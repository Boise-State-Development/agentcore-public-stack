import Foundation
import Synchronization
import Testing

@testable import AgentCoreKit

@MainActor
@Suite("ChatModel")
struct ChatModelTests {
    private final class EndedCounter {
        var count = 0
    }

    /// app-api for one conversation: the selection reads, the stream, and the
    /// transcript, which has the new turn once the stream has been asked for.
    private static func server(
        stream: (Int, String) = (200, ChatFixtures.toolTurn),
        metadata: (Int, String) = (200, ChatFixtures.metadata),
        transcriptGrows: Bool = true,
        transcripts: (before: String, after: String) = (ChatFixtures.transcriptBefore, ChatFixtures.transcriptAfter)
    ) -> StubTransport {
        let streamed = Mutex(false)
        return StubTransport { request in
            switch (request.httpMethod ?? "GET", request.path) {
            case ("GET", "/api/tools/"): return (200, ChatFixtures.tools)
            case ("GET", "/api/skills/"): return (200, ChatFixtures.skills)
            case ("GET", let path) where path.hasSuffix("/metadata"): return metadata
            case ("POST", "/api/chat/stream"):
                streamed.withLock { $0 = true }
                return stream
            case ("POST", let path) where path.hasSuffix("/interrupt"): return (204, "")
            case ("GET", let path) where path.hasSuffix("/messages"):
                let grown = transcriptGrows && streamed.withLock { $0 }
                return (200, grown ? transcripts.after : transcripts.before)
            default: return (404, "{}")
            }
        }
    }

    private static func chat(
        _ transport: any HTTPTransport,
        conversationId: String? = "c-3",
        ended: EndedCounter = EndedCounter()
    ) throws -> ChatModel {
        let client = AgentCoreClient(server: try Fixtures.server, transport: transport)
        return ChatModel(
            conversationId: conversationId,
            source: SignedInAPI(client: client, sealed: "sealed-value") { ended.count += 1 },
            reloadDelay: .milliseconds(1))
    }

    /// Wait for the model to settle; a turn runs in its own task.
    private static func settle(_ until: () -> Bool) async {
        for _ in 0..<400 where !until() {
            try? await Task.sleep(for: .milliseconds(5))
        }
    }

    private static func streamBody(_ stub: StubTransport) throws -> [String: Any] {
        let request = try #require(stub.requests.first { $0.path == "/api/chat/stream" })
        let body = try #require(request.httpBody)
        return try #require(try JSONSerialization.jsonObject(with: body) as? [String: Any])
    }

    @Test("a message goes out with the web app's selection, and the stored answer replaces the stream")
    func sends() async throws {
        let stub = Self.server()
        let model = try Self.chat(stub)
        await model.load()
        #expect(model.messages.count == 2)

        model.draft = "  Is Tuesday free?  "
        #expect(model.canSend)
        model.send()
        #expect(model.draft.isEmpty)
        #expect(model.isAnswering)
        #expect(
            model.messages.last
                == TranscriptMessage(id: "pending-user", role: .user, items: [.text("Is Tuesday free?")]))

        await Self.settle { !model.isAnswering && model.live == nil }
        #expect(model.messages.map(\.id) == ["m-0", "m-1", "m-2", "m-3"])
        #expect(model.pendingMessage == nil)
        #expect(model.sendProblem == nil)
        #expect(model.title == "Field trip")

        let body = try Self.streamBody(stub)
        #expect(body["session_id"] as? String == "c-3")
        #expect(body["message"] as? String == "Is Tuesday free?")
        #expect(body["model_id"] as? String == "example.model-v1")
        #expect(body["enabled_tools"] as? [String] == ["web_search", "read_calendar"])
        #expect(body["enabled_skills"] as? [String] == ["deck-maker"])
        #expect(body["selected_prompt_id"] as? String == "concise")
    }

    @Test("the tools are read once per conversation, and again only after the user changes them")
    func toolsReReadAfterAChange() async throws {
        let stub = Self.server()
        let client = AgentCoreClient(server: try Fixtures.server, transport: stub)
        let source = SignedInAPI(client: client, sealed: "sealed-value") {}
        let model = ChatModel(conversationId: "c-3", source: source, reloadDelay: .milliseconds(1))
        await model.load()
        let toolReads = { stub.requests.filter { $0.path == "/api/tools/" }.count }

        for (message, expectedReads) in [("One", 1), ("Two", 1)] {
            model.draft = message
            model.send()
            await Self.settle { !model.isAnswering && model.live == nil }
            #expect(toolReads() == expectedReads)
        }

        // A toggle or a connect elsewhere in the app.
        source.toolChanges.bump()
        model.draft = "Three"
        model.send()
        await Self.settle { !model.isAnswering && model.live == nil }
        #expect(toolReads() == 2)
    }

    @Test("a watcher's run opens on its answer, and a reply continues that conversation")
    func watchRunReply() async throws {
        let stub = Self.server(transcripts: (ChatFixtures.watchRunBefore, ChatFixtures.watchRunAfter))
        let model = try Self.chat(stub, conversationId: "headless-run-1")
        await model.load()
        // No run prompt, no tool calls: only what the watcher reported.
        #expect(model.messages.map(\.id) == ["m-2"])
        #expect(model.transcript?.messages.map(\.id) == ["m-1", "m-2"])

        model.draft = "Is Tuesday free?"
        model.send()
        #expect(model.turnStartedAt != nil)
        await Self.settle { !model.isAnswering && model.live == nil }
        #expect(model.messages.map(\.id) == ["m-2", "m-3", "m-4"])
        #expect(try Self.streamBody(stub)["session_id"] as? String == "headless-run-1")
    }

    @Test("an Agent's conversation names its Agent")
    func agentConversation() async throws {
        let stub = Self.server(metadata: (200, ChatFixtures.agentMetadata))
        let model = try Self.chat(stub)
        model.draft = "Hi"
        model.send()
        await Self.settle { !model.isAnswering }
        let body = try Self.streamBody(stub)
        #expect(body["rag_assistant_id"] as? String == "agent-1")
        #expect(body["selected_prompt_id"] == nil)
        #expect(body["model_id"] == nil)
    }

    @Test("a new conversation gets its id from the first message, and reads no settings")
    func newConversation() async throws {
        let stub = Self.server()
        let model = try Self.chat(stub, conversationId: nil)
        var started: [String] = []
        model.onConversationStarted = { started.append($0) }
        #expect(model.isNew)
        #expect(model.messages.isEmpty)

        model.draft = "Is Tuesday free?"
        model.send()
        await Self.settle { !model.isAnswering && model.live == nil }

        let id = try #require(model.conversationId)
        #expect(id == id.lowercased())
        #expect(started == [id])
        #expect(try Self.streamBody(stub)["session_id"] as? String == id)
        #expect(try Self.streamBody(stub)["model_id"] == nil)
        #expect(!stub.requests.contains { $0.path.hasSuffix("/metadata") })
        #expect(model.webURL?.absoluteString == "https://ai.example.edu/s/\(id)")
    }

    @Test("a conversation that is already answering puts the message back")
    func busy() async throws {
        let model = try Self.chat(Self.server(stream: (409, #"{"detail": "busy"}"#)))
        await model.load()
        model.draft = "Again?"
        model.send()
        await Self.settle { !model.isAnswering }
        #expect(model.sendProblem == .busy)
        #expect(model.draft == "Again?")
        #expect(model.pendingMessage == nil)
        #expect(model.messages.count == 2)
    }

    @Test("a reply to a post sends its first line as a quote ahead of the message")
    func quotedReply() async throws {
        let stub = Self.server()
        let model = try Self.chat(stub)
        await model.load()
        model.quote = "Two new calls for proposals.\nThe first closes Friday."
        model.draft = "Which one?"
        model.send()
        #expect(model.quote == nil)
        #expect(model.pendingMessage == "> Two new calls for proposals.\n\nWhich one?")
        await Self.settle { !model.isAnswering && model.live == nil }
        #expect(try Self.streamBody(stub)["message"] as? String == "> Two new calls for proposals.\n\nWhich one?")
    }

    @Test("a refused reply puts both the words and the quote back")
    func quotedReplyRefused() async throws {
        let model = try Self.chat(Self.server(stream: (409, #"{"detail": "busy"}"#)))
        await model.load()
        model.quote = "The budget email"
        model.draft = "Draft a reply"
        model.send()
        await Self.settle { !model.isAnswering }
        #expect(model.draft == "Draft a reply")
        #expect(model.quote == "The budget email")
    }

    @Test("a 401 ends the session")
    func signedOut() async throws {
        let ended = EndedCounter()
        let model = try Self.chat(Self.server(stream: (401, "{}")), ended: ended)
        model.draft = "Hi"
        model.send()
        await Self.settle { !model.isAnswering }
        #expect(ended.count == 1)
    }

    @Test("a stream that closes without done is a lost connection, never a resend")
    func connectionLost() async throws {
        let stub = Self.server(stream: (200, ChatFixtures.cutOff), transcriptGrows: false)
        let model = try Self.chat(stub)
        await model.load()
        model.draft = "Search"
        model.send()
        await Self.settle { !model.isAnswering && model.sendProblem != nil }
        try? await Task.sleep(for: .milliseconds(20))

        #expect(model.sendProblem == .connectionLost)
        #expect(model.live?.items.last == .tool(name: "web_search", outcome: .noResult))
        // The streamed copy stays until the server has the turn.
        #expect(model.pendingMessage == "Search")
        #expect(stub.requests.filter { $0.path == "/api/chat/stream" }.count == 1)
    }

    @Test("Stop tells the server, closes the stream and keeps what was answered")
    func stop() async throws {
        let stub = Self.server()
        let transport = HangingStreamTransport(stub: stub, opening: ChatFixtures.cutOff)
        let model = try Self.chat(transport)
        await model.load()
        model.draft = "Search"
        model.send()
        await Self.settle { model.live?.items.count == 2 }
        #expect(model.phase == .streaming)

        model.stop()
        #expect(!model.isAnswering)
        #expect(model.wasStopped)
        #expect(model.live?.items.last == .tool(name: "web_search", outcome: .noResult))
        await Self.settle { stub.requests.contains { $0.path.hasSuffix("/interrupt") } }

        let interrupt = try #require(stub.requests.first { $0.path.hasSuffix("/interrupt") })
        #expect(interrupt.path == "/api/sessions/c-3/interrupt")
        #expect(interrupt.jsonBody == ["reason": "user_stopped"])
        await Self.settle { transport.cancelled }
        #expect(transport.cancelled)
    }
}

/// A server whose stream sends its opening lines, then stays open until the
/// reader goes away, like a turn still running. Everything else is `stub`.
private final class HangingStreamTransport: HTTPTransport {
    let stub: StubTransport
    let opening: String
    private let wasCancelled = Mutex(false)

    init(stub: StubTransport, opening: String) {
        self.stub = stub
        self.opening = opening
    }

    var cancelled: Bool { wasCancelled.withLock { $0 } }

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        try await stub.send(request)
    }

    func lines(for request: URLRequest) async throws -> (HTTPURLResponse, AsyncThrowingStream<String, any Error>) {
        let (_, response) = try await stub.send(request)
        let lines = opening.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
        let stream = AsyncThrowingStream<String, any Error> { continuation in
            for line in lines {
                continuation.yield(line)
            }
            continuation.onTermination = { _ in
                self.wasCancelled.withLock { $0 = true }
            }
        }
        return (response, stream)
    }
}
