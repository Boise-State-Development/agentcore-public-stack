import Foundation
import Synchronization
import Testing

@testable import AgentCoreKit

@MainActor
@Suite("TodayModel")
struct TodayModelTests {
    /// Three days of one thread: today links to yesterday, yesterday to Monday,
    /// and Monday to nothing.
    private static func server(
        threadsStatus: Int = 200,
        threads: String = ThreadFixtures.threads,
        links: Bool = true
    ) -> StubTransport {
        StubTransport { request in
            Self.route(request, threadsStatus: threadsStatus, threads: threads, links: links)
        }
    }

    nonisolated private static func route(
        _ request: URLRequest,
        threadsStatus: Int = 200,
        threads: String = ThreadFixtures.threads,
        links: Bool = true
    ) -> (status: Int, body: String) {
        switch (request.httpMethod ?? "GET", request.path) {
        case ("GET", "/api/threads"):
            return (threadsStatus, threadsStatus == 200 ? threads : #"{"detail": "Not found"}"#)
        case ("GET", "/api/sessions/t-today/metadata"):
            return (200, links ? #"{"threadScope": "default", "previousSessionId": "t-yesterday"}"# : "{}")
        case ("GET", "/api/sessions/t-yesterday/metadata"):
            return (200, #"{"threadScope": "default", "previousSessionId": "t-monday"}"#)
        case ("GET", let path) where path.hasSuffix("/metadata"):
            return (200, #"{"threadScope": "default"}"#)
        case ("GET", "/api/sessions/t-today/messages"):
            return (200, ThreadFixtures.todayMessages)
        case ("GET", "/api/sessions/t-yesterday/messages"):
            return (200, Self.day("y", "2026-11-30T15:00:00Z"))
        case ("GET", "/api/sessions/t-monday/messages"):
            return (200, Self.day("mon", "2026-11-29T15:00:00Z"))
        case ("GET", "/api/sessions/t-other/messages"):
            return (200, #"{"messages": []}"#)
        case ("POST", let path) where path.hasSuffix("/read"):
            return (204, "")
        case ("POST", let path) where path.hasSuffix("/feedback"):
            return (200, "{}")
        default:
            return (404, "{}")
        }
    }

    nonisolated private static func day(_ prefix: String, _ at: String) -> String {
        """
        {"messages": [{"id": "\(prefix)-m", "role": "assistant", "createdAt": "\(at)",
          "content": [{"type": "text", "text": "Earlier"}]}],
         "threadPosts": [{"postId": "\(prefix)-post", "postedAt": "\(at)", "text": "An earlier post"}]}
        """
    }

    private static func today(_ transport: StubTransport) throws -> TodayModel {
        let client = AgentCoreClient(server: try Fixtures.server, transport: transport)
        return TodayModel(api: SignedInAPI(client: client, sealed: "sealed-value") {})
    }

    @Test("no threads on a server without them: the route's 404 is an empty list")
    func noThreads() async throws {
        let model = try Self.today(Self.server(threadsStatus: 404))
        await model.refreshThreads()
        #expect(model.hasLoaded)
        #expect(model.threads.isEmpty)
        #expect(model.chat == nil)
    }

    @Test("the first thread opens on its current day, with its posts")
    func opens() async throws {
        let model = try Self.today(Self.server())
        await model.refresh()
        #expect(model.thread?.scope == "default")
        #expect(model.chat?.conversationId == "t-today")
        #expect(model.chat?.title == "Chief of staff")
        #expect(model.posts.map(\.postId) == ["post-0", "post-1", "post-2", "post-3"])
        #expect(model.unreadCount == 1)
        #expect(model.entries.first?.id == "p-post-0")
    }

    @Test("scrolling up reads each day before through previousSessionId, then stops")
    func earlierDays() async throws {
        let model = try Self.today(Self.server())
        await model.refresh()
        await model.loadEarlier()
        #expect(model.earlierDays.map(\.sessionId) == ["t-yesterday"])
        await model.loadEarlier()
        #expect(model.earlierDays.map(\.sessionId) == ["t-monday", "t-yesterday"])
        #expect(model.canLoadEarlier)
        await model.loadEarlier()
        #expect(!model.canLoadEarlier)
        #expect(model.posts.prefix(2).map(\.postId) == ["mon-post", "y-post"])
    }

    @Test("without the link to the day before, Today shows only the current day")
    func noLinks() async throws {
        let model = try Self.today(Self.server(links: false))
        await model.refresh()
        await model.loadEarlier()
        #expect(model.earlierDays.isEmpty)
        #expect(!model.canLoadEarlier)
    }

    @Test("a post on an earlier day is shown by loading back to it")
    func showsEarlierPost() async throws {
        let model = try Self.today(Self.server())
        let shown = await model.show(postId: "mon-post", inSession: "t-monday")
        #expect(shown)
        #expect(model.earlierDays.map(\.sessionId) == ["t-monday", "t-yesterday"])
        #expect(model.focusPostId == "mon-post")
    }

    @Test("switching threads opens the other one's current day")
    func switches() async throws {
        let model = try Self.today(Self.server())
        await model.refresh()
        model.select(scope: "ast-2")
        #expect(model.thread?.title == "Research office")
        #expect(model.chat?.conversationId == "t-other")
        #expect(model.earlierDays.isEmpty)
    }

    @Test("a new day keeps the one on screen as an earlier day")
    func rotation() async throws {
        let rotated = Mutex(false)
        let stub = StubTransport { request in
            if request.path == "/api/threads", rotated.withLock({ $0 }) {
                return (200, #"[{"scope": "default", "title": "Chief of staff", "currentSessionId": "t-tomorrow"}]"#)
            }
            if request.path == "/api/sessions/t-tomorrow/messages" { return (200, #"{"messages": []}"#) }
            return Self.route(request)
        }
        let model = try Self.today(stub)
        await model.refresh()
        rotated.withLock { $0 = true }
        await model.refresh()
        #expect(model.chat?.conversationId == "t-tomorrow")
        #expect(model.earlierDays.map(\.sessionId) == ["t-today"])
        // Scrolling up carries on from the closed day.
        await model.loadEarlier()
        #expect(model.earlierDays.map(\.sessionId) == ["t-yesterday", "t-today"])
    }

    @Test("a post that arrives while the thread is open is marked to animate in")
    func arrivals() async throws {
        let more = Mutex(false)
        let stub = StubTransport { request in
            if request.path == "/api/sessions/t-today/messages", more.withLock({ $0 }) {
                return (
                    200,
                    #"{"messages": [], "threadPosts": [{"postId": "post-0", "text": "a"}, {"postId": "post-9", "text": "new"}]}"#
                )
            }
            return Self.route(request)
        }
        let model = try Self.today(stub)
        await model.refresh()
        #expect(model.arrivals == 0)
        more.withLock { $0 = true }
        await model.refresh()
        #expect(model.arrivals == 1)
        #expect(model.arrivedPostIds == ["post-9"])
    }

    @Test("looking at the thread clears its unread dot on the server")
    func markRead() async throws {
        let stub = Self.server()
        let model = try Self.today(stub)
        await model.refresh()
        await model.markRead()
        #expect(model.unreadCount == 0)
        #expect(stub.requests.contains { $0.httpMethod == "POST" && $0.path == "/api/sessions/t-today/read" })
    }

    @Test("Useful on a post marks every row it wrote, and a second tap clears it")
    func feedback() async throws {
        let stub = StubTransport { request in
            switch (request.httpMethod ?? "GET", request.path) {
            case ("GET", "/api/notifications"):
                return (
                    200,
                    """
                    {"notifications": [
                      {"notificationId": "n-1", "kind": "agent_item",
                       "payload": {"threadSessionId": "t-today", "postId": "post-1", "title": "A"}},
                      {"notificationId": "n-2", "kind": "agent_item",
                       "payload": {"threadSessionId": "t-today", "postId": "post-1", "title": "B"}},
                      {"notificationId": "n-3", "kind": "agent_item", "payload": {"title": "C"}}
                    ], "unreadCount": 3}
                    """
                )
            default:
                return (200, "{}")
            }
        }
        let inbox = InboxModel(
            api: SignedInAPI(client: AgentCoreClient(server: try Fixtures.server, transport: stub), sealed: "s") {})
        await inbox.refresh()
        #expect(inbox.rows(forPost: "post-1").count == 2)

        let post = ThreadPost(postId: "post-1", postedAt: nil, text: "Two finds")
        await inbox.setFeedback(.useful, for: post)
        #expect(inbox.feedback(forPost: "post-1") == .useful)
        let sent = stub.requests.filter { $0.path.hasSuffix("/feedback") }
        #expect(sent.map(\.path) == ["/api/notifications/n-1/feedback", "/api/notifications/n-2/feedback"])
        #expect(sent.first?.httpBody.map { String(decoding: $0, as: UTF8.self) } == #"{"value":"useful"}"#)

        await inbox.setFeedback(nil, for: post)
        #expect(inbox.feedback(forPost: "post-1") == nil)
        #expect(
            stub.requests.last?.httpBody.map { String(decoding: $0, as: UTF8.self) } == #"{"value":null}"#)

        await inbox.markRead(post: "post-1")
        #expect(inbox.unreadCount == 1)
    }

    @Test("a post's items name their inbox rows, so feedback works when the rows aren't loaded")
    func feedbackFromItems() async throws {
        let stub = StubTransport { _ in (200, "{}") }
        let inbox = InboxModel(
            api: SignedInAPI(client: AgentCoreClient(server: try Fixtures.server, transport: stub), sealed: "s") {})
        let post = ThreadPost(
            postId: "post-7", postedAt: nil, text: "Finds",
            items: [
                ThreadPost.Item(title: "A", notificationId: "n-7"),
                ThreadPost.Item(title: "B"),
            ])
        #expect(inbox.feedbackRowIds(for: post) == ["n-7"])
        await inbox.setFeedback(.notUseful, for: post)
        #expect(inbox.feedback(forPost: "post-7") == .notUseful)
        #expect(stub.requests.map(\.path) == ["/api/notifications/n-7/feedback"])

        let none = ThreadPost(postId: "post-8", postedAt: nil, text: "Old post")
        #expect(inbox.feedbackRowIds(for: none).isEmpty)
    }
}
