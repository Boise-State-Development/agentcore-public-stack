import Foundation
import Testing

@testable import AgentCoreKit

@Suite("LockScreenAnswer")
struct LockScreenAnswerTests {
    static let id = InboxFixtures.waitingId

    static let oneApproval = """
        {"notificationId": "\(id)", "sessionId": "headless-1", "prompts": [
          {"interruptId": "i-approve", "kind": "tool_approval", "toolName": "send_email",
           "toolUseId": "t-1", "toolInput": "{}", "message": "Send this email?"}]}
        """

    /// A server with one waiting approval; `respond` answers with the given status and body.
    static func server(
        prompts: (Int, String) = (200, oneApproval),
        respond: (Int, String) = (202, InboxFixtures.respond())
    ) -> StubTransport {
        StubTransport { request in
            switch (request.httpMethod ?? "GET", request.path) {
            case ("GET", "/api/notifications/\(id)/prompts"):
                return prompts
            case ("POST", "/api/notifications/\(id)/respond"):
                return respond
            default:
                return (404, "{}")
            }
        }
    }

    static func answer(_ transport: StubTransport) throws -> LockScreenAnswer {
        LockScreenAnswer(
            client: AgentCoreClient(server: try Fixtures.server, transport: transport), sealed: "sealed-value")
    }

    @Test(
        "Approve and Decline send the review's own answer",
        arguments: [(LockScreenAnswer.Decision.approve, "approved"), (.decline, "declined")]
    )
    func sends(decision: LockScreenAnswer.Decision, expected: String) async throws {
        let transport = Self.server()
        let outcome = try await Self.answer(transport).answer(notificationId: Self.id, decision)

        #expect(outcome == .sent)
        let post = try #require(transport.requests.first { $0.httpMethod == "POST" })
        #expect(post.value(forHTTPHeaderField: "Authorization") == "BFF sealed-value")
        let body = try #require(post.httpBody)
        let json = try #require(try JSONSerialization.jsonObject(with: body) as? [String: [[String: String]]])
        #expect(json == ["responses": [["interruptId": "i-approve", "response": expected]]])
    }

    @Test("A second answer is already answered")
    func alreadyAnswered() async throws {
        let refused = #"{"detail": {"code": "already_answered", "message": "This was already answered."}}"#
        let outcome = try await Self.answer(Self.server(respond: (409, refused)))
            .answer(notificationId: Self.id, .approve)
        #expect(outcome == .alreadyAnswered)
    }

    @Test("A row answered before the prompts are read is already answered")
    func alreadyAnsweredOnRead() async throws {
        let refused = #"{"detail": {"code": "already_answered", "message": "x"}}"#
        let outcome = try await Self.answer(Self.server(prompts: (409, refused))).answer(
            notificationId: Self.id, .approve)
        #expect(outcome == .alreadyAnswered)
    }

    @Test("A 409 without the already-answered code means scheduled runs are off")
    func scheduledRunsOff() async throws {
        let refused = #"{"detail": "Scheduled runs aren't turned on for your account."}"#
        let outcome = try await Self.answer(Self.server(respond: (409, refused))).answer(
            notificationId: Self.id, .approve)
        #expect(outcome == .scheduledRunsOff)
    }

    @Test("An expired pause says so")
    func expired() async throws {
        let refused = #"{"detail": {"code": "expired", "message": "x"}}"#
        let outcome = try await Self.answer(Self.server(prompts: (410, refused))).answer(
            notificationId: Self.id, .decline)
        #expect(outcome == .expired)
    }

    @Test("More than one prompt, or one that isn't an approval, opens the app and sends nothing")
    func notOneApproval() async throws {
        let transport = Self.server(prompts: (200, InboxFixtures.prompts))
        let outcome = try await Self.answer(transport).answer(notificationId: Self.id, .approve)
        #expect(outcome == .openApp)
        #expect(!transport.requests.contains { $0.httpMethod == "POST" })
    }

    @Test("A signed-out session, or no network, is reported")
    func signedOutAndOffline() async throws {
        #expect(
            try await Self.answer(Self.server(prompts: (401, "{}"))).answer(notificationId: Self.id, .approve)
                == .signedOut)
        #expect(
            try await Self.answer(Self.server(respond: (503, "{}"))).answer(notificationId: Self.id, .approve)
                == .failed)
    }

    @MainActor
    @Test("No saved session means nothing to answer with")
    func noSavedSession() throws {
        let server = try Fixtures.server
        #expect(LockScreenAnswer.saved(serverStore: MemoryServerStore(), sessionStore: MemorySessionStore()) == nil)
        #expect(
            LockScreenAnswer.saved(serverStore: MemoryServerStore(server), sessionStore: MemorySessionStore()) == nil)
        let sessions = MemorySessionStore([server.baseURL.absoluteString: "sealed-value"])
        #expect(LockScreenAnswer.saved(serverStore: MemoryServerStore(server), sessionStore: sessions) != nil)
    }
}
