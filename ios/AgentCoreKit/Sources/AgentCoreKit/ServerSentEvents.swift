import Foundation

/// One server-sent event: its name and its `data`, before any JSON is read.
public struct ServerSentEvent: Sendable, Equatable {
    /// The `event:` line, or empty when there was none (a bare `data:` frame
    /// names itself in its JSON `type`).
    public let name: String
    public let data: String

    public init(name: String, data: String) {
        self.name = name
        self.data = data
    }
}

/// Turns the lines of an SSE body into events, as app-api writes them:
/// `event: <name>`, one or more `data: <json>` lines, then a blank line.
///
/// The same rules as the server's own reader (`apis/shared/harness/sse.py`):
/// several `data:` lines join with a newline, comments (`:`) and other fields
/// are ignored, and an event is dispatched only at its blank line.
struct ServerSentEventDecoder {
    private var name: String?
    private var data: [String] = []

    /// Feed one line. Returns the event it completes, if any.
    mutating func feed(_ line: String) -> ServerSentEvent? {
        if line.isEmpty {
            return flush()
        }
        if line.hasPrefix("event:") {
            name = Self.value(of: line, after: "event:")
        } else if line.hasPrefix("data:") {
            data.append(Self.value(of: line, after: "data:"))
        }
        return nil
    }

    /// The event still open when the body ended without its blank line.
    mutating func flush() -> ServerSentEvent? {
        defer {
            name = nil
            data = []
        }
        guard name != nil || !data.isEmpty else { return nil }
        return ServerSentEvent(name: name ?? "", data: data.joined(separator: "\n"))
    }

    private static func value(of line: String, after field: String) -> String {
        let value = line.dropFirst(field.count)
        return String(value.first == " " ? value.dropFirst() : value)
    }
}
