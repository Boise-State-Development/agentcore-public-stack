import Foundation

/// The answer to one message as it streams in, folded from `ChatEvent`s into
/// the same items a stored transcript shows: text, then one row per tool call,
/// in the order they happened, and any prompt the turn paused on.
public struct LiveTurn: Sendable, Equatable {
    public private(set) var items: [TranscriptItem] = []
    public private(set) var prompts: [PendingPrompt] = []
    /// What the server said went wrong, if it did.
    public private(set) var failure: String?
    /// The title the server gave a new conversation.
    public private(set) var title: String?
    /// The server sent `done`.
    public private(set) var isDone = false
    /// Unknown event names seen this turn, each once.
    public private(set) var unknownEvents: [String] = []

    private var toolRows: [String: Int] = [:]
    private var startsNewText = false

    public init() {}

    /// Nothing to show yet: no text, no tool row, no prompt, no failure.
    public var isEmpty: Bool {
        items.isEmpty && prompts.isEmpty && failure == nil
    }

    public mutating func apply(_ event: ChatEvent) {
        switch event {
        case .messageStart:
            startsNewText = true
        case .text(let chunk):
            appendText(chunk)
        case .toolStarted(let id, let name):
            if let row = toolRows[id] {
                // The same call again while its arguments stream: keep the row, fill in the name.
                if case .tool(let known, let outcome) = items[row], known.isEmpty, !name.isEmpty {
                    items[row] = .tool(name: name, outcome: outcome)
                }
                return
            }
            toolRows[id] = items.count
            items.append(.tool(name: name, outcome: .running))
            startsNewText = true
        case .toolFinished(let id, let failed):
            set(id, to: failed ? .failed : .succeeded)
        case .prompt(let prompt, let toolUseId):
            if let toolUseId {
                set(toolUseId, to: .waiting)
            }
            if !prompts.contains(where: { $0.id == prompt.id }) {
                prompts.append(prompt)
            }
        case .failure(let message):
            failure = message
        case .title(let title):
            self.title = title
        case .done:
            isDone = true
            settleRunningTools()
        case .ignored:
            break
        case .unknown(let name):
            if !unknownEvents.contains(name) {
                unknownEvents.append(name)
            }
        }
    }

    /// The stream ended without `done` (stopped, or the connection dropped):
    /// a call still running has no result now.
    public mutating func settleRunningTools() {
        for (id, row) in toolRows {
            if case .tool(_, .running) = items[row] {
                set(id, to: .noResult)
            }
        }
    }

    /// The name of the latest tool call still running, for the loading line.
    /// `""` when the stream hasn't named it yet.
    public var runningTool: String? {
        for item in items.reversed() {
            if case .tool(let name, .running) = item { return name }
        }
        return nil
    }

    /// The failure, unless the server also streamed it as text, which it does
    /// for `stream_error` (its message is persisted as the assistant's answer).
    public var failureNotInText: String? {
        guard let failure else { return nil }
        let shown = items.contains { item in
            if case .text(let text) = item { return text.contains(failure) }
            return false
        }
        return shown ? nil : failure
    }

    private mutating func appendText(_ chunk: String) {
        guard !chunk.isEmpty else { return }
        if !startsNewText, case .text(let current)? = items.last {
            items[items.count - 1] = .text(current + chunk)
        } else {
            items.append(.text(chunk))
        }
        startsNewText = false
    }

    private mutating func set(_ toolUseId: String, to outcome: ToolOutcome) {
        guard let row = toolRows[toolUseId], case .tool(let name, _) = items[row] else { return }
        items[row] = .tool(name: name, outcome: outcome)
    }
}
