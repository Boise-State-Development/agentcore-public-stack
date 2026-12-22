import Testing

@testable import AgentCoreKit

@Suite("LiveTurn")
struct LiveTurnTests {
    private static func fold(_ body: String) -> LiveTurn {
        var decoder = ServerSentEventDecoder()
        var turn = LiveTurn()
        for line in body.split(separator: "\n", omittingEmptySubsequences: false) {
            if let event = decoder.feed(String(line)) {
                turn.apply(ChatEvent.parse(event))
            }
        }
        if let event = decoder.flush() { turn.apply(ChatEvent.parse(event)) }
        return turn
    }

    @Test("text and tool rows in the order they happened, without the passthrough copy")
    func toolTurn() {
        let turn = Self.fold(ChatFixtures.toolTurn)
        #expect(
            turn.items == [
                .text("Let me check."),
                .tool(name: "read_calendar", outcome: .succeeded),
                .text("Tuesday is free."),
            ])
        #expect(turn.title == "Field trip")
        #expect(turn.isDone)
        #expect(turn.unknownEvents.isEmpty)
    }

    @Test("the loading line names the call still running, and nothing once it ends")
    func runningTool() {
        var turn = LiveTurn()
        turn.apply(.toolStarted(id: "t-1", name: "read_calendar"))
        #expect(turn.runningTool == "read_calendar")
        turn.apply(.toolStarted(id: "t-2", name: "search_mail"))
        #expect(turn.runningTool == "search_mail")
        turn.apply(.toolFinished(id: "t-2", failed: false))
        #expect(turn.runningTool == "read_calendar")
        turn.apply(.toolFinished(id: "t-1", failed: true))
        #expect(turn.runningTool == nil)
    }

    @Test("a pause marks its tool waiting and carries the card")
    func paused() {
        let turn = Self.fold(ChatFixtures.pausedTurn)
        #expect(turn.items == [.text("I'll send it."), .tool(name: "send_email", outcome: .waiting)])
        #expect(
            turn.prompts == [PendingPrompt(id: "i-1", kind: .toolApproval(toolName: "send_email", message: "Send it?"))]
        )
    }

    @Test("a stream_error the server also streamed as text isn't shown twice")
    func failureShownOnce() {
        let turn = Self.fold(ChatFixtures.failedTurn)
        #expect(turn.failure == "The model is unavailable right now.")
        #expect(turn.failureNotInText == nil)

        var bare = LiveTurn()
        bare.apply(.failure("Limit reached"))
        #expect(bare.failureNotInText == "Limit reached")
        #expect(!bare.isEmpty)
    }

    @Test("a call still running when the stream is cut has no result")
    func cutOff() {
        var turn = Self.fold(ChatFixtures.cutOff)
        #expect(turn.items == [.text("Half an"), .tool(name: "web_search", outcome: .running)])
        #expect(!turn.isDone)
        turn.settleRunningTools()
        #expect(turn.items.last == .tool(name: "web_search", outcome: .noResult))
    }

    @Test("the same call again keeps one row, and fills in a name it lacked")
    func repeatedToolStart() {
        var turn = LiveTurn()
        turn.apply(.toolStarted(id: "t-1", name: ""))
        turn.apply(.toolStarted(id: "t-1", name: "search"))
        turn.apply(.toolStarted(id: "t-1", name: "search"))
        #expect(turn.items == [.tool(name: "search", outcome: .running)])
    }
}
