import Foundation
import Synchronization
import Testing

@testable import AgentCoreKit

@Suite("TaskCards")
struct TaskCardsTests {
    private static func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try JSONDecoder().decode(type, from: Data(json.utf8))
    }

    @Test("the thread's handoffs keep only task cards, decoded leniently")
    func replay() throws {
        let page = try Self.decode(MessagesPage.self, TaskFixtures.messages)
        #expect(page.taskCards.map(\.handoffId) == ["h-1", "h-2", "h-3"])
        let card = page.taskCards[0]
        #expect(card.title == "Draft a reply to the budget email")
        #expect(card.tldr == "The office asked for numbers by Friday.")
        #expect(card.agentHint == "Writing helper")
        #expect(card.sessionId == "t-today")
        #expect(card.request.isEmpty)
        #expect(card.expiresAt != nil)
        #expect(card.runClaimedAt == nil)
        #expect(!card.promptEdited)
        #expect(page.taskCards[1].runClaimedAt != nil)
        #expect(page.taskCards[1].promptEdited)
        #expect(page.threadPosts.first?.taskIds == ["h-1", "h-2", "h-9"])
        #expect(Transcript(pages: [page]).taskCards.count == 3)
    }

    @Test("a page with no handoffs, or handoffs that aren't a list, has no cards")
    func noCards() throws {
        #expect(try Self.decode(MessagesPage.self, #"{"messages": []}"#).taskCards.isEmpty)
        #expect(try Self.decode(MessagesPage.self, #"{"messages": [], "handoffs": {"a": 1}}"#).taskCards.isEmpty)
    }

    private static let now = Date(timeIntervalSince1970: 1_796_166_000)

    @Test(
        "the card's state comes from the row",
        arguments: [
            ("open", nil, nil, nil, TaskCard.State.offered),
            ("open", nil, 60.0, nil, .offered),
            ("open", nil, -60.0, nil, .expired),
            ("open", -5.0, nil, nil, .starting),
            ("running", -5.0, nil, nil, .working),
            ("needs_input", -5.0, nil, nil, .waitingForYou),
            ("done", -5.0, nil, nil, .done),
            ("stopped", -5.0, nil, "It ran out of time", .stopped),
            ("dismissed", nil, nil, "Expired", .expired),
            ("dismissed", nil, nil, nil, .dismissed),
            ("someday", nil, nil, nil, .other("someday")),
        ] as [(String, Double?, Double?, String?, TaskCard.State)])
    func state(status: String, claimed: Double?, expires: Double?, line: String?, expected: TaskCard.State) {
        let card = TaskCard(
            handoffId: "h", sessionId: "s", title: "T", status: status, statusLine: line,
            expiresAt: expires.map { Self.now.addingTimeInterval($0) },
            runClaimedAt: claimed.map { Self.now.addingTimeInterval($0) })
        #expect(card.state(now: Self.now) == expected)
    }

    private static let agents = [
        MentionableAgent(agentId: "a-1", name: "Writing helper"),
        MentionableAgent(agentId: "a-2", name: "Twin"),
        MentionableAgent(agentId: "a-3", name: "TWIN"),
    ]

    @Test(
        "an Agent hint matches only an exact name, or one name equal ignoring case",
        arguments: [
            ("Writing helper", "a-1"),
            ("  writing HELPER ", "a-1"),
            ("Twin", "a-2"),
            // Two names equal ignoring case: a coin toss, so none.
            ("twin", nil),
            ("Writing", nil),
            ("", nil),
        ] as [(String, String?)])
    func agentMatch(hint: String, expected: String?) {
        #expect(MentionableAgent.match(hint: hint, in: Self.agents)?.agentId == expected)
    }

    @Test("an unchanged prompt sends none, an edited one is trimmed and capped")
    func promptToSend() {
        let draft = TaskRunDraft(
            card: TaskCard(handoffId: "h", sessionId: "s", title: "T"), prompt: "Draft it.\n", agent: nil)
        #expect(draft.promptToSend("Draft it.") == nil)
        #expect(draft.promptToSend("   ") == nil)
        #expect(draft.promptToSend(" Draft it shorter. ") == "Draft it shorter.")
        let long = String(repeating: "a", count: 5_000)
        #expect(draft.promptToSend(long)?.count == TaskRunDraft.maxPromptLength)
    }
}

@Suite("Task card client calls")
struct TaskCardClientTests {
    private static func client(_ handler: @escaping StubTransport.Handler) throws -> (AgentCoreClient, StubTransport) {
        let stub = StubTransport(handler)
        return (AgentCoreClient(server: try Fixtures.server, transport: stub), stub)
    }

    @Test("Run posts the Agent and the prompt it was given, and reads the 202")
    func run() async throws {
        let (client, stub) = try Self.client { _ in
            (202, #"{"handoffId": "h-1", "runId": "run-1", "targetSessionId": "c-9"}"#)
        }
        let started = try await client.runTaskCard(
            session: "s", conversationId: "t-today", handoffId: "h-1", agentId: "a-1", prompt: "Do it")
        #expect(started.targetSessionId == "c-9")
        let request = try #require(stub.requests.first)
        #expect(request.httpMethod == "POST")
        #expect(request.path == "/api/sessions/t-today/handoffs/h-1/run")
        let body = try #require(request.httpBody)
        let json = try #require(try JSONSerialization.jsonObject(with: body) as? [String: String])
        #expect(json == ["agentId": "a-1", "prompt": "Do it"])
    }

    @Test("Run with no Agent and no edit sends an empty body")
    func runDefaults() async throws {
        let (client, stub) = try Self.client { _ in
            (202, #"{"handoffId": "h-1", "runId": "run-1", "targetSessionId": "c-9"}"#)
        }
        _ = try await client.runTaskCard(session: "s", conversationId: "t", handoffId: "h-1", agentId: nil, prompt: nil)
        #expect(stub.requests.first?.httpBody.map { String(decoding: $0, as: UTF8.self) } == "{}")
    }

    @Test(
        "Run's refusals each say why",
        arguments: [
            (409, TaskRunProblem.alreadyHandled), (422, .needsAgent), (404, .unavailable), (401, .signedOut),
            (500, .failed),
        ] as [(Int, TaskRunProblem)])
    func runRefused(status: Int, expected: TaskRunProblem) async throws {
        let (client, _) = try Self.client { _ in (status, #"{"detail": "no"}"#) }
        await #expect(throws: expected) {
            try await client.runTaskCard(session: "s", conversationId: "t", handoffId: "h", agentId: nil, prompt: nil)
        }
    }

    @Test("the mentionable Agents are the finished own ones, then pins, each once")
    func agents() async throws {
        let (client, stub) = try Self.client { request in
            switch request.path {
            case "/api/agents":
                return (
                    200,
                    #"{"agents": [{"agentId": "a-1", "name": "Writer", "status": "COMPLETE"}, {"agentId": "a-2", "name": "Half done", "status": "DRAFT"}]}"#
                )
            case "/api/agents/pins":
                return (
                    200, #"{"pins": [{"agentId": "a-1", "name": "Writer"}, {"agentId": "a-3", "name": "Pinned one"}]}"#
                )
            default: return (404, "{}")
            }
        }
        let agents = try await client.mentionableAgents(session: "s")
        #expect(agents.map(\.agentId) == ["a-1", "a-3"])
        #expect(stub.requests.first?.query("include_drafts") == "false")
    }

    @Test("a server without Agents has none to match")
    func noAgents() async throws {
        let (client, _) = try Self.client { _ in (404, "{}") }
        #expect(try await client.mentionableAgents(session: "s").isEmpty)
    }
}

@MainActor
@Suite("TodayModel task cards")
struct TodayModelTaskCardsTests {
    /// The status the dismiss route answers, changeable mid-test.
    private final class DismissStatus: Sendable {
        let value: Mutex<Int>

        init(_ value: Int) {
            self.value = Mutex(value)
        }
    }

    private static func today(dismissStatus: DismissStatus = DismissStatus(204)) throws -> (TodayModel, StubTransport) {
        let stub = StubTransport { request in
            let method = request.httpMethod ?? "GET"
            switch (method, request.path) {
            case ("GET", "/api/threads"):
                return (200, #"[{"scope": "default", "title": "Chief of staff", "currentSessionId": "t-today"}]"#)
            case ("GET", "/api/sessions/t-today/messages"):
                return (200, TaskFixtures.messages)
            case ("GET", "/api/sessions/t-today/handoffs/h-1"):
                return (200, TaskFixtures.fullCard(status: "open"))
            case ("POST", "/api/sessions/t-today/handoffs/h-1/dismiss"):
                return (dismissStatus.value.withLock { $0 }, "")
            case ("POST", "/api/sessions/t-today/handoffs/h-1/run"):
                return (202, #"{"handoffId": "h-1", "runId": "run-1", "targetSessionId": "c-9"}"#)
            case ("GET", "/api/agents"):
                return (200, #"{"agents": [{"agentId": "a-1", "name": "Writing helper", "status": "COMPLETE"}]}"#)
            case ("GET", "/api/agents/pins"):
                return (200, #"{"pins": []}"#)
            default:
                return (404, "{}")
            }
        }
        let client = AgentCoreClient(server: try Fixtures.server, transport: stub)
        return (TodayModel(api: SignedInAPI(client: client, sealed: "sealed-value") {}), stub)
    }

    @Test("a post shows its cards in its order, without the waved-off ones; a result post shows none")
    func cardsForPost() async throws {
        let (model, _) = try Self.today()
        await model.refresh()
        let posts = model.posts
        #expect(model.taskCards(for: posts[0]).map(\.handoffId) == ["h-1", "h-2"])
        #expect(model.taskCards(for: posts[1]).isEmpty)
    }

    @Test("a card named by its offer and a later wait shows once, under the wait")
    func cardShownOnce() async throws {
        let stub = StubTransport { request in
            switch request.path {
            case "/api/threads":
                return (200, #"[{"scope": "default", "title": "Chief of staff", "currentSessionId": "t-today"}]"#)
            case "/api/sessions/t-today/messages": return (200, TaskFixtures.offerThenWait)
            default: return (404, "{}")
            }
        }
        let client = AgentCoreClient(server: try Fixtures.server, transport: stub)
        let model = TodayModel(api: SignedInAPI(client: client, sealed: "sealed-value") {})
        await model.refresh()
        let posts = model.posts
        #expect(model.taskCards(for: posts[0]).map(\.handoffId) == ["h-2"])
        #expect(model.taskCards(for: posts[1]).isEmpty)
        #expect(model.taskCards(for: posts[2]).map(\.handoffId) == ["h-1"])
    }

    @Test("a started or finished post names the card it reports, and shows no card of its own")
    func reportedTask() async throws {
        let (model, _) = try Self.today()
        await model.refresh()
        let posts = model.posts
        #expect(posts[2].kind == .taskStarted)
        #expect(posts[2].reportsTask && posts[1].reportsTask && !posts[0].reportsTask)
        #expect(model.taskCards(for: posts[2]).isEmpty)
        #expect(model.reportedTask(for: posts[2])?.handoffId == "h-2")
        #expect(model.reportedTask(for: posts[1])?.handoffId == "h-3")
        #expect(model.reportedTask(for: posts[0]) == nil)
    }

    @Test("a card carries its kind and the proposal the user reads; an unknown kind is a suggestion")
    func proposal() async throws {
        let (model, _) = try Self.today()
        await model.refresh()
        let card = try #require(model.taskCards.first { $0.handoffId == "h-1" })
        #expect(card.kind == .reply)
        #expect(card.proposal == "Hi Sam,\n\nThe numbers are attached.")
        let plain = try #require(model.taskCards.first { $0.handoffId == "h-2" })
        #expect(plain.kind == .other)
        #expect(plain.proposal == nil)
    }

    @Test("Start runs the card as it was offered, in one step")
    func start() async throws {
        let (model, stub) = try Self.today()
        await model.refresh()
        let card = try #require(model.taskCards.first { $0.handoffId == "h-1" })
        #expect(await model.start(card))
        #expect(model.taskCards.first { $0.handoffId == "h-1" }?.state() == .starting)
        #expect(model.taskProblems.isEmpty)
        let run = try #require(stub.requests.first { $0.path.hasSuffix("/run") })
        let body = try #require(run.httpBody)
        #expect(try JSONSerialization.jsonObject(with: body) as? [String: String] == ["agentId": "a-1"])
    }

    @Test("Not now hides the card at once, and brings it back if the server refuses")
    func dismiss() async throws {
        let status = DismissStatus(500)
        let (model, stub) = try Self.today(dismissStatus: status)
        await model.refresh()
        let card = try #require(model.taskCards.first { $0.handoffId == "h-1" })

        #expect(await model.dismiss(card) == false)
        #expect(model.taskCards(for: model.posts[0]).map(\.handoffId) == ["h-1", "h-2"])

        status.value.withLock { $0 = 204 }
        #expect(await model.dismiss(card))
        #expect(model.taskCards(for: model.posts[0]).map(\.handoffId) == ["h-2"])
        #expect(stub.requests.filter { $0.path.hasSuffix("/dismiss") }.count == 2)
    }

    @Test("Approve reads the full instructions and the Agent the hint names; Run shows Starting")
    func approveAndRun() async throws {
        let (model, stub) = try Self.today()
        await model.refresh()
        let card = try #require(model.taskCards.first { $0.handoffId == "h-1" })
        let draft = try await model.draft(for: card)
        #expect(draft.prompt == "Draft a short reply with the Q3 numbers.")
        #expect(draft.agent?.agentId == "a-1")

        try await model.run(draft, prompt: draft.prompt)
        let started = try #require(model.taskCards.first { $0.handoffId == "h-1" })
        #expect(started.state() == .starting)
        #expect(started.targetSessionId == "c-9")
        #expect(model.hasTasksInFlight)
        let run = try #require(stub.requests.first { $0.path.hasSuffix("/run") })
        let body = try #require(run.httpBody)
        // The prompt was left as it was, so only the Agent is sent.
        #expect(try JSONSerialization.jsonObject(with: body) as? [String: String] == ["agentId": "a-1"])

        // The replay still shows the card unrun until its row catches up, so Starting stays.
        await model.refresh()
        #expect(model.taskCards.first { $0.handoffId == "h-1" }?.state() == .starting)
        #expect(model.taskChat(for: started)?.conversationId == "c-9")
    }

    /// A string the stub reads, changeable mid-test.
    private final class Shared: Sendable {
        let value: Mutex<String>

        init(_ value: String) {
            self.value = Mutex(value)
        }

        var current: String { value.withLock { $0 } }

        func set(_ next: String) {
            value.withLock { $0 = next }
        }
    }

    /// Today is `t-waiting` until `current` moves it on; the waiting card's row reads `cardStatus`.
    private static func waitingDay(current: Shared, cardStatus: Shared) throws -> TodayModel {
        let stub = StubTransport { request in
            switch (request.httpMethod ?? "GET", request.path) {
            case ("GET", "/api/threads"):
                let day = current.current
                return (200, #"[{"scope": "default", "title": "Chief of staff", "currentSessionId": "\#(day)"}]"#)
            case ("GET", "/api/sessions/t-waiting/messages"):
                return (200, TaskFixtures.waiting)
            case ("GET", "/api/sessions/t-next/messages"):
                return (200, #"{"messages": [], "threadPosts": [], "handoffs": []}"#)
            case ("GET", "/api/sessions/t-waiting/handoffs/h-5"):
                return (200, TaskFixtures.waitingCard(status: cardStatus.current))
            default:
                return (404, "{}")
            }
        }
        let client = AgentCoreClient(server: try Fixtures.server, transport: stub)
        return TodayModel(api: SignedInAPI(client: client, sealed: "sealed-value") {})
    }

    @Test("an answer shows Working at once, and a replay still reading Waiting doesn't undo it")
    func answered() async throws {
        let model = try Self.waitingDay(current: Shared("t-waiting"), cardStatus: Shared("needs_input"))
        await model.refresh()
        let card = try #require(model.taskCards.first { $0.handoffId == "h-5" })
        #expect(card.state() == .waitingForYou)

        model.answered(card)
        #expect(model.taskCards.first { $0.handoffId == "h-5" }?.state() == .working)
        #expect(model.hasTasksInFlight)
        await model.refresh()
        #expect(model.taskCards.first { $0.handoffId == "h-5" }?.state() == .working)
    }

    @Test("a card from an earlier day keeps what the app read since, across a refresh")
    func earlierDayCard() async throws {
        let current = Shared("t-waiting")
        let status = Shared("needs_input")
        let model = try Self.waitingDay(current: current, cardStatus: status)
        await model.refresh()
        let card = try #require(model.taskCards.first { $0.handoffId == "h-5" })
        model.answered(card)

        // The thread moves on to a new day; the card's day is kept but never read again.
        current.set("t-next")
        await model.refresh()
        #expect(model.earlierDays.map(\.sessionId) == ["t-waiting"])
        #expect(model.taskCards.first { $0.handoffId == "h-5" }?.state() == .working)

        // The task finishes; following it reads the card's row, and a refresh keeps that.
        status.set("done")
        await model.refreshTasksInFlight()
        #expect(model.taskCards.first { $0.handoffId == "h-5" }?.state() == .done)
        await model.refresh()
        #expect(model.taskCards.first { $0.handoffId == "h-5" }?.state() == .done)
    }
}

enum TaskFixtures {
    static let messages = """
        {"messages": [],
         "threadPosts": [
          {"postId": "post-1", "postedAt": "2026-12-01T15:00:00Z", "kind": "finding", "text": "Two things.",
           "taskIds": ["h-1", "h-2", "h-9", ""]},
          {"postId": "post-2", "postedAt": "2026-12-01T16:00:00Z", "kind": "task_result", "text": "Here's the draft.",
           "taskIds": ["h-3"]},
          {"postId": "post-3", "postedAt": "2026-12-01T16:05:00Z", "kind": "task_started", "text": "I've started.",
           "label": "Book a room", "taskIds": ["h-2"]}
         ],
         "handoffs": [
          {"handoffId": "h-1", "sessionId": "t-today", "kind": "suggested", "status": "open",
           "title": "Draft a reply to the budget email", "tldr": "The office asked for numbers by Friday.",
           "agentHint": "Writing helper", "agentId": "", "agentName": "", "request": "",
           "taskKind": "reply", "proposal": "Hi Sam,\\n\\nThe numbers are attached.",
           "expiresAt": "2099-12-08T15:00:00Z", "origin": {"scheduleId": "s-1"}, "somethingNew": true},
          {"handoffId": "h-2", "sessionId": "t-today", "kind": "suggested", "status": "running",
           "title": "Book a room", "runClaimedAt": "2026-12-01T15:05:00Z", "promptEdited": true,
           "targetSessionId": "c-8"},
          {"handoffId": "h-3", "sessionId": "t-today", "kind": "suggested", "status": "done",
           "title": "Summarise the proposal", "targetSessionId": "c-7"},
          {"handoffId": "h-4", "sessionId": "t-today", "kind": "mention", "status": "done", "title": "Not a card"},
          {"kind": "suggested", "title": "No id"}
         ]}
        """

    static let waiting = """
        {"messages": [],
         "threadPosts": [
          {"postId": "post-w", "postedAt": "2026-12-01T16:00:00Z", "kind": "waiting", "text": "Waiting for you.",
           "taskIds": ["h-5"], "runSessionId": "c-5"}
         ],
         "handoffs": [
          {"handoffId": "h-5", "sessionId": "t-waiting", "kind": "suggested", "status": "needs_input",
           "title": "Check the duplicate entries", "runClaimedAt": "2026-12-01T15:55:00Z", "targetSessionId": "c-5"}
         ]}
        """

    /// An offer of two cards, the first one started, then its run waiting on the user.
    static let offerThenWait = """
        {"messages": [],
         "threadPosts": [
          {"postId": "post-1", "postedAt": "2026-12-01T15:00:00Z", "kind": "finding", "text": "Two things.",
           "taskIds": ["h-1", "h-2"]},
          {"postId": "post-2", "postedAt": "2026-12-01T15:01:00Z", "kind": "task_started", "text": "I've started.",
           "label": "Draft a reply", "taskIds": ["h-1"]},
          {"postId": "post-3", "postedAt": "2026-12-01T15:02:00Z", "kind": "waiting", "text": "Waiting for you.",
           "label": "Draft a reply", "taskIds": ["h-1"], "runSessionId": "c-1"}
         ],
         "handoffs": [
          {"handoffId": "h-1", "sessionId": "t-today", "kind": "suggested", "status": "needs_input",
           "title": "Draft a reply", "runClaimedAt": "2026-12-01T15:01:00Z", "targetSessionId": "c-1"},
          {"handoffId": "h-2", "sessionId": "t-today", "kind": "suggested", "status": "open",
           "title": "Book a room", "expiresAt": "2099-12-08T15:00:00Z"}
         ]}
        """

    static func waitingCard(status: String) -> String {
        """
        {"handoffId": "h-5", "sessionId": "t-waiting", "kind": "suggested", "status": "\(status)",
         "title": "Check the duplicate entries", "runClaimedAt": "2026-12-01T15:55:00Z", "targetSessionId": "c-5"}
        """
    }

    static func fullCard(status: String) -> String {
        """
        {"handoffId": "h-1", "sessionId": "t-today", "kind": "suggested", "status": "\(status)",
         "title": "Draft a reply to the budget email", "agentHint": "Writing helper",
         "request": "Draft a short reply with the Q3 numbers."}
        """
    }
}
