import Testing

@testable import AgentCoreKit

@Suite("ServerSentEvents")
struct ServerSentEventsTests {
    private static func decode(_ lines: [String]) -> [ServerSentEvent] {
        var decoder = ServerSentEventDecoder()
        var events = lines.compactMap { decoder.feed($0) }
        if let last = decoder.flush() { events.append(last) }
        return events
    }

    @Test("an event is its name and data, dispatched at the blank line")
    func named() {
        let events = Self.decode(["event: message_start", #"data: {"role": "assistant"}"#, ""])
        #expect(events == [ServerSentEvent(name: "message_start", data: #"{"role": "assistant"}"#)])
    }

    @Test("several data lines join with a newline; comments and other fields are ignored")
    func multiLine() {
        let events = Self.decode([": keep-alive", "event: x", "id: 7", "data: one", "data:two", ""])
        #expect(events == [ServerSentEvent(name: "x", data: "one\ntwo")])
    }

    @Test("a bare data frame has no name, and blank lines alone dispatch nothing")
    func bare() {
        let events = Self.decode(["", "", #"data: {"type": "done"}"#, ""])
        #expect(events == [ServerSentEvent(name: "", data: #"{"type": "done"}"#)])
    }

    @Test("an event left open when the body ends is still delivered")
    func unterminated() {
        #expect(Self.decode(["event: done", "data: {}"]) == [ServerSentEvent(name: "done", data: "{}")])
    }
}
