import Foundation
import Synchronization
import Testing

@testable import AgentCoreKit

@Suite("NotificationRewrite")
struct NotificationRewriteTests {
    static let id = "1795600000000-cccccccccccc"

    static func row(
        kind: String = "agent_item",
        label: String? = "Grant watch",
        title: String? = "A new call for proposals",
        readAt: String? = nil
    ) -> String {
        var payload: [String: Any] = ["scheduleId": "s-2", "sessionId": "headless-3", "urgency": "today"]
        payload["label"] = label
        payload["title"] = title
        var row: [String: Any] = [
            "notificationId": id, "recipientEmail": "user@example.edu", "kind": kind, "payload": payload,
            "createdAt": "2026-11-30T15:00:00Z", "countsTowardBadge": true,
        ]
        row["readAt"] = readAt
        let data = (try? JSONSerialization.data(withJSONObject: row)) ?? Data()
        return String(decoding: data, as: UTF8.self)
    }

    static func item(_ json: String) throws -> InboxItem {
        try JSONDecoder().decode(InboxItem.self, from: Data(json.utf8))
    }

    // MARK: - Which pushes

    @Test("Only a finding with an id is read")
    func whichPushes() {
        #expect(
            NotificationRewrite.notificationId(payload: ["notificationId": Self.id, "kind": "agent_item"]) == Self.id)
        for kind in ["agent_needs_approval", "agent_needs_input", "schedule_paused", "handoff_done", "", "unknown"] {
            #expect(NotificationRewrite.notificationId(payload: ["notificationId": Self.id, "kind": kind]) == nil)
        }
        #expect(NotificationRewrite.notificationId(payload: ["kind": "agent_item"]) == nil)
        #expect(NotificationRewrite.notificationId(payload: ["notificationId": "", "kind": "agent_item"]) == nil)
        #expect(NotificationRewrite.notificationId(payload: [:]) == nil)
    }

    // MARK: - Text from a row

    @Test("The label over the finding's title")
    func text() throws {
        let text = NotificationRewrite.text(for: try Self.item(Self.row()))
        #expect(text == NotificationText(title: "Grant watch", body: "A new call for proposals"))
    }

    @Test("A read row is rewritten too")
    func readRow() throws {
        let item = try Self.item(Self.row(readAt: "2026-11-30T15:01:00Z"))
        #expect(item.isRead)
        #expect(NotificationRewrite.text(for: item)?.body == "A new call for proposals")
    }

    @Test("No label keeps the push's own title")
    func noLabel() throws {
        let text = NotificationRewrite.text(for: try Self.item(Self.row(label: nil)))
        #expect(text == NotificationText(title: nil, body: "A new call for proposals"))
        #expect(NotificationRewrite.text(for: try Self.item(Self.row(label: "   ")))?.title == nil)
    }

    @Test(
        "No title, an empty one, or another kind keeps the push's text",
        arguments: [
            Self.row(title: nil), Self.row(title: ""), Self.row(title: " \n\t "),
            Self.row(kind: "agent_needs_approval"), Self.row(kind: "schedule_paused"), Self.row(kind: "a_future_kind"),
        ])
    func keepsOriginal(json: String) throws {
        #expect(NotificationRewrite.text(for: try Self.item(json)) == nil)
    }

    @Test("Whitespace is collapsed and long text is cut")
    func clipping() throws {
        let long = String(repeating: "word ", count: 80)
        let text = try #require(
            NotificationRewrite.text(
                for: try Self.item(Self.row(label: String(repeating: "L", count: 90), title: "  two\n\nlines  \(long)"))
            ))
        #expect(text.body.hasPrefix("two lines word"))
        #expect(text.body.count == NotificationRewrite.bodyMaxCharacters)
        #expect(text.body.hasSuffix("…"))
        #expect(text.title?.count == NotificationRewrite.titleMaxCharacters)
        #expect(NotificationRewrite.clipped("short", to: 10) == "short")
        #expect(NotificationRewrite.clipped(String(repeating: "a", count: 10), to: 10)?.count == 10)
        #expect(NotificationRewrite.clipped("abc def ghi", to: 5) == "abc…")
    }

    // MARK: - Reading the row

    static let push = ["notificationId": id, "kind": "agent_item", "sessionId": "headless-3"]

    static func enricher(
        _ transport: any HTTPTransport,
        session: (server: ServerConfiguration, sealed: String)?,
        // Far past any stub answer, even on a loaded CI simulator; cancelled once the read wins.
        deadline: Duration = .seconds(300)
    ) -> NotificationEnricher {
        let found = session.map { [$0] } ?? []
        return NotificationEnricher(
            session: { found.first },
            makeClient: { AgentCoreClient(server: $0, transport: transport) },
            deadline: deadline
        )
    }

    static func server(_ status: Int, _ body: String) -> StubTransport {
        StubTransport { request in
            guard request.httpMethod == "GET", request.path == "/api/notifications/\(id)" else { return (404, "{}") }
            return (status, body)
        }
    }

    @Test("Reads the row as the signed-in user, with a timeout, and marks nothing read")
    func reads() async throws {
        let transport = Self.server(200, Self.row())
        let text = await Self.enricher(transport, session: (try Fixtures.server, "sealed-value")).text(for: Self.push)

        #expect(text == NotificationText(title: "Grant watch", body: "A new call for proposals"))
        #expect(transport.requests.count == 1)
        let request = try #require(transport.requests.first)
        #expect(request.httpMethod == "GET")
        #expect(request.value(forHTTPHeaderField: "Authorization") == "BFF sealed-value")
        #expect(request.timeoutInterval == NotificationEnricher.requestTimeout)
    }

    @Test("Another kind makes no request")
    func otherKind() async throws {
        let transport = Self.server(200, Self.row())
        var push = Self.push
        push["kind"] = "agent_needs_approval"
        #expect(await Self.enricher(transport, session: (try Fixtures.server, "s")).text(for: push) == nil)
        #expect(transport.requests.isEmpty)
    }

    @Test("No shared session keeps the text and makes no request")
    func noSession() async {
        let transport = Self.server(200, Self.row())
        #expect(await Self.enricher(transport, session: nil).text(for: Self.push) == nil)
        #expect(transport.requests.isEmpty)
    }

    @Test(
        "Signed out, gone, a server error or a bad body keeps the text",
        arguments: [
            (401, "{}"), (404, #"{"detail": "Notification not found"}"#), (500, "{}"), (503, "{}"), (200, "not json"),
        ]
    )
    func failures(status: Int, body: String) async throws {
        let text = await Self.enricher(Self.server(status, body), session: (try Fixtures.server, "s")).text(
            for: Self.push)
        #expect(text == nil)
    }

    @Test("Offline keeps the text")
    func offline() async throws {
        let transport = StubTransport { _ in throw URLError(.notConnectedToInternet) }
        #expect(await Self.enricher(transport, session: (try Fixtures.server, "s")).text(for: Self.push) == nil)
    }

    // The hanging read never ends on its own, so the deadline wins however long a loaded CI
    // simulator takes to schedule it (it has stalled this test for over 100 seconds). A
    // cancelled read is the deadline winning; the time limit only stops a broken deadline
    // from hanging the run.
    @Test("No answer before the deadline keeps the text, and the read is cancelled", .timeLimit(.minutes(10)))
    func deadline() async throws {
        let transport = HangingTransport()
        let text = await Self.enricher(transport, session: (try Fixtures.server, "s"), deadline: .milliseconds(50))
            .text(for: Self.push)

        #expect(text == nil)
        #expect(transport.wasCancelled)
    }

    @Test("The extension's enricher needs a shared group")
    func sharedEnricher() {
        let app = SessionKeychainConfiguration.appBundleIdentifierKey
        let group = SessionKeychainConfiguration.accessGroupKey
        #expect(NotificationEnricher.shared(info: [:]) == nil)
        #expect(NotificationEnricher.shared(info: [app: "org.example.agentcore"]) == nil)
        #expect(NotificationEnricher.shared(info: [app: "org.example.agentcore", group: ""]) == nil)
        #expect(
            NotificationEnricher.shared(info: [
                app: "org.example.agentcore", group: "ABCDE12345.org.example.agentcore.shared",
            ])
                != nil)
    }
}

/// A server that never answers: its request ends only when it is cancelled.
final class HangingTransport: HTTPTransport {
    private let cancelled = Mutex(false)

    var wasCancelled: Bool { cancelled.withLock { $0 } }

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        while true {
            do {
                try await Task.sleep(for: .seconds(3_600))
            } catch {
                cancelled.withLock { $0 = true }
                throw error
            }
        }
    }
}
