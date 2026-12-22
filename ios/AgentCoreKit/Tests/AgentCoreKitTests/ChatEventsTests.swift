import Foundation
import Testing

@testable import AgentCoreKit

@Suite("ChatEvents")
struct ChatEventsTests {
    private static func parse(_ name: String, _ data: String = "{}") -> ChatEvent {
        ChatEvent.parse(ServerSentEvent(name: name, data: data))
    }

    /// Every event of a body, through the client, as the app reads them.
    private static func events(_ body: String, status: Int = 200) async throws -> [ChatEvent] {
        let stub = StubTransport { _ in (status, body) }
        let client = AgentCoreClient(server: try Fixtures.server, transport: stub)
        let turn = ChatTurnRequest(sessionId: "s-1", message: "Hi", selection: TurnSelection(enabledTools: []))
        var events: [ChatEvent] = []
        for try await event in try await client.chatStream(session: "sealed-value", turn: turn) {
            events.append(event)
        }
        return events
    }

    @Test("text, tool calls and their results")
    func content() {
        #expect(Self.parse("content_block_delta", #"{"contentBlockIndex": 0, "text": "Hi"}"#) == .text("Hi"))
        #expect(
            Self.parse("tool_use", #"{"tool_use": {"toolUseId": "t-1", "name": "search"}}"#)
                == .toolStarted(id: "t-1", name: "search"))
        #expect(
            Self.parse("tool_use", #"{"tool_use_id": "t-1", "name": "search"}"#)
                == .toolStarted(id: "t-1", name: "search"))
        #expect(
            Self.parse("tool_result", #"{"tool_result": {"toolUseId": "t-1", "status": "error"}}"#)
                == .toolFinished(id: "t-1", failed: true))
        #expect(
            Self.parse(
                "tool_result", #"{"message": {"content": [{"toolResult": {"toolUseId": "t-2", "status": "success"}}]}}"#
            )
                == .toolFinished(id: "t-2", failed: false))
        #expect(Self.parse("tool_error", #"{"toolUseId": "t-3"}"#) == .toolFinished(id: "t-3", failed: true))
    }

    @Test("a tool's streaming arguments are never prose")
    func toolInputIsNotText() {
        #expect(
            Self.parse("content_block_delta", #"{"contentBlockIndex": 1, "input": "{\"q\": "}"#)
                == .ignored("content_block_delta"))
    }

    @Test("pauses become prompt cards")
    func pauses() {
        #expect(
            Self.parse(
                "tool_approval_required",
                #"{"interruptId": "i-1", "toolUseId": "t-1", "toolName": "send_email", "message": "Send?"}"#)
                == .prompt(
                    PendingPrompt(id: "i-1", kind: .toolApproval(toolName: "send_email", message: "Send?")),
                    toolUseId: "t-1"))
        #expect(
            Self.parse(
                "user_question_required",
                #"{"interruptId": "i-2", "toolUseId": "t-2", "questions": [{"header": "Term", "question": "Which term?", "multiSelect": false, "options": [{"label": "Fall"}]}]}"#
            ) == .prompt(PendingPrompt(id: "i-2", kind: .question(["Which term?"])), toolUseId: "t-2"))
        #expect(
            Self.parse(
                "mcp_elicitation_required", #"{"interruptId": "i-3", "serverName": "Tracker", "message": "Pick one"}"#)
                == .prompt(
                    PendingPrompt(id: "i-3", kind: .form(serverName: "Tracker", message: "Pick one")), toolUseId: nil))
        #expect(
            Self.parse("browser_login_required", #"{"interruptId": "i-4", "toolUseId": "t-4", "reason": "Portal"}"#)
                == .prompt(PendingPrompt(id: "i-4", kind: .browserSignIn(reason: "Portal")), toolUseId: "t-4"))
    }

    @Test("an OAuth pre-flight has no interrupt id and still shows a card")
    func preflight() {
        #expect(
            Self.parse(
                "oauth_required", #"{"providerId": "github", "authorizationUrl": "https://example.edu/consent"}"#)
                == .prompt(
                    PendingPrompt(id: "oauth-github", kind: .connectAccount(providerId: "github")), toolUseId: nil))
    }

    @Test("failures, titles and done")
    func endings() {
        #expect(
            Self.parse("stream_error", #"{"code": "x", "message": "Model unavailable"}"#)
                == .failure("Model unavailable"))
        #expect(Self.parse("error", #"{"error": "Boom"}"#) == .failure("Boom"))
        #expect(Self.parse("quota_exceeded", #"{"message": "Limit reached"}"#) == .failure("Limit reached"))
        #expect(Self.parse("session_title", #"{"title": "Field trip"}"#) == .title("Field trip"))
        #expect(Self.parse("done") == .done)
        #expect(Self.parse("", #"{"type": "done"}"#) == .done)
    }

    @Test(
        "passthrough, lifecycle and display-only events are skipped",
        arguments: ["event", "message", "result", "init_event_loop", "metadata", "agent_status", "ui_resource"])
    func ignored(name: String) {
        #expect(Self.parse(name, #"{"anything": 1}"#) == .ignored(name))
    }

    @Test("an unknown event, or one that isn't JSON, is skipped by name")
    func unknown() {
        #expect(Self.parse("hologram_frame", #"{"depth": 3}"#) == .unknown("hologram_frame"))
        #expect(Self.parse("telemetry_v9", "not json") == .unknown("telemetry_v9"))
        #expect(Self.parse("", "not json") == .unknown("unparseable"))
    }

    @Test("a stream with unknown events and fields still yields the answer and finishes")
    func unknownsAreNeverFatal() async throws {
        var turn = LiveTurn()
        for event in try await Self.events(ChatFixtures.withUnknowns) {
            turn.apply(event)
        }
        #expect(turn.items == [.text("Hello there.")])
        #expect(turn.isDone)
        #expect(turn.unknownEvents == ["hologram_frame", "telemetry_v9", "future_bare_frame"])
    }

    @Test("the turn request goes to /chat/stream with the session header and an SSE accept")
    func request() async throws {
        let stub = StubTransport { _ in (200, ChatFixtures.event("done")) }
        let client = AgentCoreClient(server: try Fixtures.server, transport: stub)
        let turn = ChatTurnRequest(
            sessionId: "s-1", message: "Hi", selection: TurnSelection(enabledTools: ["web_search"]))
        for try await _ in try await client.chatStream(session: "sealed-value", turn: turn) {}

        let request = try #require(stub.requests.first)
        #expect(request.httpMethod == "POST")
        #expect(request.path == "/api/chat/stream")
        #expect(request.value(forHTTPHeaderField: "Authorization") == "BFF sealed-value")
        #expect(request.value(forHTTPHeaderField: "Accept") == "text/event-stream")
        #expect(request.timeoutInterval == 600)
    }

    @Test(
        "a refusal throws before any event",
        arguments: [
            (409, AgentCoreClientError.serverError(status: 409)), (401, .unauthorized),
            (403, .serverError(status: 403)),
        ])
    func refusal(status: Int, expected: AgentCoreClientError) async throws {
        await #expect(throws: expected) {
            _ = try await Self.events(#"{"detail": "busy"}"#, status: status)
        }
    }

    @Test("Stop posts user_stopped to the conversation's interrupt route")
    func stop() async throws {
        let stub = StubTransport { _ in (204, "") }
        let client = AgentCoreClient(server: try Fixtures.server, transport: stub)
        try await client.stopTurn(session: "sealed-value", conversationId: "c/1")
        let request = try #require(stub.requests.first)
        #expect(request.httpMethod == "POST")
        #expect(request.path == "/api/sessions/c%2F1/interrupt")
        #expect(request.jsonBody == ["reason": "user_stopped"])
    }
}
