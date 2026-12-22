import Foundation
import Synchronization
import Testing

@testable import AgentCoreKit

// Answering a paused task card from Today: finding its wait, the one-tap
// answer and its refusals, and the readable summary of what the call would do.
// The wait is the `agent_needs_*` row whose `sessionId` is the task's own
// conversation (docs/specs/chief-of-staff-thread.md, ST.9 iOS answer path).

private enum TaskAnswerFixtures {
    static let waitId = "1795900000000-aaaaaaaaaaaa"
    static let taskSession = "headless-task-1"

    static let card = TaskCard(
        handoffId: "h-1", sessionId: "t-today", title: "Reply to the budget email", status: "needs_input",
        targetSessionId: taskSession)

    static func row(
        id: String = waitId, session: String = taskSession, kind: String = "agent_needs_approval",
        promptKind: String = "tool_approval", answerable: Bool = true, resolution: String = "null",
        expiresAt: String = "2099-01-01T00:00:00Z"
    ) -> String {
        """
        {"notificationId": "\(id)", "kind": "\(kind)", "createdAt": "2026-12-01T15:00:00Z",
         "payload": {"sessionId": "\(session)", "runId": "run-task-1", "label": "Reply to the budget email",
           "handoffId": "h-1", "threadSessionId": "t-today", "expiresAt": "\(expiresAt)",
           "answerable": \(answerable), "prompts": [{"interruptId": "i-send", "kind": "\(promptKind)",
           "toolName": "gmail___send_message"}]},
         "resolution": \(resolution)}
        """
    }

    static func page(_ rows: String...) -> String {
        #"{"notifications": [\#(rows.joined(separator: ","))], "unreadCount": \#(rows.count)}"#
    }

    static let approvalPrompts = """
        {"notificationId": "\(waitId)", "sessionId": "\(taskSession)", "prompts": [
          {"interruptId": "i-send", "kind": "tool_approval", "toolName": "gmail___send_message",
           "toolInput": "{\\"to\\": [\\"office@example.edu\\"], \\"subject\\": \\"Re: Budget\\", \\"body\\": \\"Numbers attached.\\"}"},
          {"interruptId": "i-label", "kind": "tool_approval", "toolName": "gmail___label_message",
           "toolInput": "{\\"label\\": \\"Budget\\"}"}
        ]}
        """

    static let questionPrompts = """
        {"prompts": [{"interruptId": "i-ask", "kind": "user_question",
          "questions": "[{\\"header\\": \\"Tone\\", \\"question\\": \\"How formal?\\", \\"options\\": [{\\"label\\": \\"Formal\\"}]}]"}]}
        """

    static let respond = #"""
        {"resumeRunId": "run-resume-1", "resolution": {"state": "applying", "at": "2026-12-01T15:01:00Z"}}
        """#

    static func refusal(_ code: String) -> String {
        #"{"detail": {"code": "\#(code)", "message": "Example."}}"#
    }

    static func run(_ status: String) -> String {
        #"{"runId": "run-resume-1", "status": "\#(status)"}"#
    }
}

@MainActor
@Suite("Answering a task")
struct TaskAnswerTests {
    private typealias F = TaskAnswerFixtures

    private static func api(_ transport: StubTransport) throws -> SignedInAPI {
        SignedInAPI(client: AgentCoreClient(server: try Fixtures.server, transport: transport), sealed: "sealed-value")
        {}
    }

    private static func review(_ transport: StubTransport) throws -> InboxReviewModel {
        InboxReviewModel(
            notificationId: F.waitId, label: "Reply to the budget email", api: try api(transport),
            pollInterval: .zero, giveUpAfter: .seconds(60))
    }

    /// A server for the task's wait: its prompts, the respond route and the resumed run.
    private static func server(
        prompts: String = F.approvalPrompts, respond: (status: Int, body: String) = (202, F.respond),
        runStatus: String = "completed"
    ) -> StubTransport {
        StubTransport { request in
            switch (request.httpMethod ?? "GET", request.path) {
            case ("GET", "/api/notifications/\(F.waitId)/prompts"): return (200, prompts)
            case ("POST", "/api/notifications/\(F.waitId)/respond"): return respond
            case ("GET", "/api/runs/run-resume-1"): return (200, F.run(runStatus))
            default: return (404, "{}")
            }
        }
    }

    // MARK: - Finding the wait

    @Test("a task's wait is the open row for its own conversation, read again when the page doesn't have it")
    func findsTheWait() async throws {
        let reads = Mutex(0)
        let stub = StubTransport { _ in
            let read = reads.withLock {
                $0 += 1
                return $0
            }
            // The first page predates the pause; the second has it.
            return read == 1
                ? (200, F.page(F.row(id: "1795800000000-bbbbbbbbbbbb", session: "headless-other")))
                : (200, F.page(F.row(), F.row(id: "1795800000000-bbbbbbbbbbbb", session: "headless-other")))
        }
        let inbox = InboxModel(api: try Self.api(stub))
        await inbox.refresh()

        let wait = try #require(await inbox.wait(forTask: F.card))
        #expect(wait.item.id == F.waitId)
        #expect(wait.card == F.card)
        #expect(reads.withLock { $0 } == 2)

        // Now loaded: found without another read.
        _ = await inbox.wait(forTask: F.card)
        #expect(reads.withLock { $0 } == 2)
    }

    @Test(
        "a wait the phone can't answer leaves Answer to open the conversation",
        arguments: [
            F.row(promptKind: "browser_login", answerable: false),
            F.row(resolution: #"{"state": "applying", "at": "2026-12-01T15:01:00Z"}"#),
            F.row(expiresAt: "2026-01-01T00:00:00Z"),
            F.row(kind: "handoff_needs_input"),
            F.row(session: "headless-other"),
        ])
    func noWait(row: String) async throws {
        let inbox = InboxModel(api: try Self.api(StubTransport { _ in (200, F.page(row)) }))
        await inbox.refresh()
        #expect(await inbox.wait(forTask: F.card) == nil)
    }

    @Test("a card that was never run has no wait, and reads nothing")
    func neverRun() async throws {
        let stub = StubTransport { _ in (200, F.page(F.row())) }
        let inbox = InboxModel(api: try Self.api(stub))
        let card = TaskCard(handoffId: "h-2", sessionId: "t-today", title: "Not run yet")
        #expect(await inbox.wait(forTask: card) == nil)
        #expect(stub.requests.isEmpty)
    }

    // MARK: - The answer

    @Test(
        "Approve and Decline answer every approval in one send, in the respond route's shape",
        arguments: [(true, "approved"), (false, "declined")])
    func decideAll(approve: Bool, wire: String) async throws {
        let stub = Self.server()
        let review = try Self.review(stub)
        await review.load()
        #expect(review.isApprovalsOnly)

        await review.decideAll(approve: approve)

        #expect(review.phase == .ended(.finished))
        let sent = try #require(stub.requests.first { $0.path.hasSuffix("/respond") })
        #expect(sent.value(forHTTPHeaderField: "Authorization") == "BFF sealed-value")
        let httpBody = try #require(sent.httpBody)
        let body = try #require(try JSONSerialization.jsonObject(with: httpBody) as? [String: Any])
        let responses = try #require(body["responses"] as? [[String: Any]])
        #expect(responses.map { $0["interruptId"] as? String } == ["i-send", "i-label"])
        #expect(responses.allSatisfy { $0["response"] as? String == wire })
        #expect(stub.requests.filter { $0.path.hasSuffix("/respond") }.count == 1)
    }

    @Test("a question isn't answered by Approve: it waits for its own answer")
    func questionNeedsItsAnswer() async throws {
        let stub = Self.server(prompts: F.questionPrompts)
        let review = try Self.review(stub)
        await review.load()
        #expect(review.phase == .answering)
        #expect(review.isApprovalsOnly == false)

        await review.decideAll(approve: true)
        #expect(review.phase == .answering)
        #expect(stub.requests.contains { $0.path.hasSuffix("/respond") } == false)

        var draft = QuestionsDraft()
        draft.toggle(
            "Formal", for: Question(header: "Tone", question: "How formal?", options: [.init(label: "Formal")]))
        review.drafts["i-ask"] = .questions(draft)
        await review.send()
        #expect(review.phase == .ended(.finished))
    }

    @Test(
        "the answer's refusals each say what happened",
        arguments: [
            (409, F.refusal("already_answered"), InboxReviewModel.Phase.alreadyAnswered),
            (410, F.refusal("expired"), .expired),
            (409, #"{"detail": "Scheduled runs aren't turned on for your account."}"#, .scheduledRunsOff),
            (422, F.refusal("invalid_answers"), .openConversationInstead),
            (404, #"{"detail": "Not found"}"#, .openConversationInstead),
        ])
    func refusals(status: Int, body: String, phase: InboxReviewModel.Phase) async throws {
        let review = try Self.review(Self.server(respond: (status, body)))
        await review.load()
        await review.decideAll(approve: true)
        #expect(review.phase == phase)
    }

    @Test("a send that fails for a passing reason keeps the approval to send again")
    func passingFailure() async throws {
        let review = try Self.review(Self.server(respond: (503, "{}")))
        await review.load()
        await review.decideAll(approve: true)
        #expect(review.phase == .answering)
        #expect(review.sendProblem == .serverError)
        #expect(review.canSend)
    }

    @Test("a resumed task that pauses again says so")
    func pausesAgain() async throws {
        let review = try Self.review(Self.server(runStatus: "needs_user"))
        await review.load()
        await review.decideAll(approve: true)
        #expect(review.phase == .ended(.waitingAgain))
    }

    // MARK: - The summary

    private static var utc: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC") ?? .gmt
        return calendar
    }

    @Test("an email reads as who, what and the message")
    func email() {
        let summary = ToolActionSummary(
            toolName: "gmail___send_message",
            toolInput: #"""
                {"to": ["office@example.edu", "dean@example.edu"], "cc": "user@example.edu",
                 "subject": "Re: Budget\nfigures", "body": "Numbers attached.", "threadId": "t-1"}
                """#)
        #expect(summary.action == "Send message")
        #expect(summary.service == "Gmail")
        #expect(
            summary.lines == [
                .init(label: "To", value: .text("office@example.edu, dean@example.edu")),
                .init(label: "Cc", value: .text("user@example.edu")),
                .init(label: "Subject", value: .text("Re: Budget figures")),
            ])
        #expect(summary.body == "Numbers attached.")
    }

    @Test("a message wrapped the way Outlook sends one is read one level down")
    func wrappedMessage() {
        let summary = ToolActionSummary(
            toolName: "outlook___sendMail",
            toolInput: #"""
                {"message": {"subject": "Agenda",
                   "body": {"contentType": "Text", "content": "See you at 3."},
                   "toRecipients": [{"emailAddress": {"address": "team@example.edu"}}]},
                 "saveToSentItems": true}
                """#)
        #expect(summary.action == "Send mail")
        #expect(summary.service == "Outlook")
        #expect(summary.lines.first == .init(label: "To", value: .text("team@example.edu")))
        #expect(summary.lines.contains(.init(label: "Subject", value: .text("Agenda"))))
        #expect(summary.body == "See you at 3.")
    }

    @Test("a calendar change reads as the event, its times and its guests")
    func calendarEvent() throws {
        let summary = ToolActionSummary(
            toolName: "update_event",
            toolInput: #"""
                {"eventId": "e-1", "summary": "Budget review",
                 "start": {"dateTime": "2026-12-04T15:00:00-07:00"}, "end": {"dateTime": "2026-12-04T16:00:00Z"},
                 "location": "Room A-101", "attendees": [{"email": "office@example.edu"}, {"email": "user@example.edu"}],
                 "description": "Moved from Wednesday."}
                """#, calendar: Self.utc)
        #expect(summary.action == "Update event")
        #expect(summary.service == nil)
        let start = try #require(ISO8601DateFormatter().date(from: "2026-12-04T22:00:00Z"))
        let end = try #require(ISO8601DateFormatter().date(from: "2026-12-04T16:00:00Z"))
        #expect(
            summary.lines == [
                .init(label: "Title", value: .text("Budget review")),
                .init(label: "Starts", value: .date(start)),
                .init(label: "Ends", value: .date(end)),
                .init(label: "Where", value: .text("Room A-101")),
                .init(label: "Guests", value: .text("office@example.edu, user@example.edu")),
            ])
        #expect(summary.body == "Moved from Wednesday.")
    }

    @Test("an all-day event is a day, and a time with no zone is shown as written")
    func days() {
        let summary = ToolActionSummary(
            toolName: "create_event",
            toolInput: #"{"title": "Offsite", "start": {"date": "2026-12-04"}, "end": "2026-12-05T09:00:00"}"#)
        #expect(
            summary.lines.contains(.init(label: "Starts", value: .day(DateComponents(year: 2026, month: 12, day: 4)))))
        #expect(summary.lines.contains(.init(label: "Ends", value: .text("2026-12-05T09:00:00"))))
    }

    @Test(
        "a tool name reads as words, whatever its spelling",
        arguments: [
            ("send_message", "Send message", String?.none),
            ("respondToEvent", "Respond to event", nil),
            ("google-calendar___create-event", "Create event", "Google Calendar"),
            ("zoom___meeting_create", "Meeting create", "Zoom"),
        ])
    func names(tool: String, action: String, service: String?) {
        let summary = ToolActionSummary(toolName: tool, toolInput: nil)
        #expect(summary.action == action)
        #expect(summary.service == service)
        #expect(summary.isEmpty)
    }

    @Test(
        "input it can't read, or doesn't recognise, leaves only the full details",
        arguments: ["not json", "[1, 2]", #"{"labelIds": ["x"]}"#])
    func unreadable(input: String) {
        #expect(ToolActionSummary(toolName: "label_message", toolInput: input).isEmpty)
    }

    @Test("a long body is clipped, and a long line too")
    func clipped() {
        let long = String(repeating: "a", count: 5_000)
        let summary = ToolActionSummary(toolName: "send", toolInput: #"{"subject": "\#(long)", "body": "\#(long)"}"#)
        #expect(summary.body?.count == 4_000)
        #expect(summary.body?.hasSuffix("…") == true)
        guard case .text(let subject) = summary.lines.first?.value else {
            Issue.record("No subject line")
            return
        }
        #expect(subject.count == 200)
    }
}
