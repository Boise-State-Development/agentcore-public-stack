import Foundation

// Answering a paused task card from Today (docs/specs/chief-of-staff-thread.md §9.4,
// "ST.9 (iOS) answer path"). A task runs headlessly in its own conversation with
// `run_mode: "task"`, where every write asks first. When it pauses, its wait is an
// `agent_needs_*` inbox row whose `sessionId` is the task's conversation, and it is
// answered exactly as any waiting run is: `GET /notifications/{id}/prompts`, then
// `POST /notifications/{id}/respond` (docs/specs/answer-from-inbox.md §3.4–3.5).
// Nothing here is a second answer path; it finds the row and reads the prompt.

/// A task card waiting on the user, and the inbox row that answers it.
public struct TaskWait: Sendable, Equatable, Identifiable {
    public let card: TaskCard
    public let item: InboxItem

    public var id: String { item.id }

    public init(card: TaskCard, item: InboxItem) {
        self.card = card
        self.item = item
    }
}

extension InboxModel {
    /// The wait a task card's Answer answers: the open row for the task's own
    /// conversation that the app can answer. Looks through the loaded rows, then
    /// reads the inbox once more, since the pause may be newer than the page.
    /// `nil` when there is none, or the wait needs something only the
    /// conversation does (a sign-in), and then Answer opens the conversation.
    public func wait(forTask card: TaskCard, now: Date = .now) async -> TaskWait? {
        guard let conversationId = card.targetSessionId else { return nil }
        if let item = answerableWait(in: conversationId, now: now) {
            return TaskWait(card: card, item: item)
        }
        await refresh()
        return answerableWait(in: conversationId, now: now).map { TaskWait(card: card, item: $0) }
    }

    private func answerableWait(in conversationId: String, now: Date) -> InboxItem? {
        items.first { $0.conversationId == conversationId && $0.needsUser?.canAnswerHere(now: now) == true }
    }
}

extension InboxReviewModel {
    /// Every prompt is a tool approval, so one tap answers them all.
    public var isApprovalsOnly: Bool {
        !prompts.isEmpty
            && prompts.allSatisfy {
                if case .toolApproval = $0.kind { return true }
                return false
            }
    }

    /// Approve or decline every approval at once and send. Only when every
    /// prompt is an approval: anything else is answered one by one.
    public func decideAll(approve: Bool) async {
        guard phase == .answering, isApprovalsOnly else { return }
        for prompt in prompts {
            drafts[prompt.id] = .approval(approve)
        }
        await send()
    }
}

/// What a tool approval would send or change, in a few labelled lines: a
/// message's recipients and subject, an event's title and time. Read from the
/// call's own input, as the conversation's card shows it, so it says nothing
/// the call doesn't. Anything it doesn't recognise stays in the full details.
public struct ToolActionSummary: Sendable, Equatable {
    public enum Value: Sendable, Equatable {
        case text(String)
        /// A moment, shown in the user's time zone.
        case date(Date)
        /// A whole day (an all-day event), with no time.
        case day(DateComponents)
    }

    public struct Line: Sendable, Equatable, Identifiable {
        public let label: String
        public let value: Value

        public var id: String { label }

        public init(label: String, value: Value) {
            self.label = label
            self.value = value
        }
    }

    /// The tool's action in words: `send_message` → "Send message".
    public let action: String
    /// The connected service, from a gateway tool's `<target>___<tool>` name: "Gmail".
    public let service: String?
    /// The short fields, in a fixed order.
    public let lines: [Line]
    /// The text it would send or write: a message's body, an event's description.
    public let body: String?

    /// Whether the input gave anything to show beyond the tool's name.
    public var isEmpty: Bool { lines.isEmpty && body == nil }

    public init(action: String, service: String?, lines: [Line], body: String?) {
        self.action = action
        self.service = service
        self.lines = lines
        self.body = body
    }

    /// The summary of a call to `toolName` with `toolInput` (its JSON, as the prompt carries it).
    public init(toolName: String, toolInput: String?, calendar: Calendar = .current) {
        let (service, tool) = Self.split(toolName)
        self.service = service
        self.action = Self.words(tool).capitalizedFirst
        let input = toolInput.flatMap { try? JSONDecoder().decode(JSONValue.self, from: Data($0.utf8)) }
        guard let input, input.objectValue != nil else {
            self.lines = []
            self.body = nil
            return
        }
        self.lines = Self.fields.compactMap { field in
            Self.find(field.keys, in: input) { field.read($0, calendar) }.map { Line(label: field.label, value: $0) }
        }
        self.body = Self.find(Self.bodyKeys, in: input, read: Self.text).map { Self.clip($0, to: Self.maxBody) }
    }

    // MARK: - Fields

    private struct Field: Sendable {
        let label: String
        let keys: [String]
        let read: @Sendable (JSONValue, Calendar) -> Value?
    }

    private static let maxLine = 200
    private static let maxBody = 4_000

    /// Recognised fields, in the order they're shown. Keys are matched without
    /// case, `_` or `-`, so `start_time`, `startTime` and `StartTime` are one key.
    private static let fields: [Field] = [
        Field(label: String(localized: "To"), keys: ["to", "recipients", "recipient", "torecipients"]) { value, _ in
            people(value).map(Value.text)
        },
        Field(label: String(localized: "Cc"), keys: ["cc", "ccrecipients"]) { value, _ in people(value).map(Value.text)
        },
        Field(label: String(localized: "Bcc"), keys: ["bcc", "bccrecipients"]) { value, _ in
            people(value).map(Value.text)
        },
        Field(label: String(localized: "Subject"), keys: ["subject"]) { value, _ in line(value) },
        Field(label: String(localized: "Title"), keys: ["summary", "title", "eventtitle"]) { value, _ in line(value) },
        Field(label: String(localized: "Starts"), keys: ["start", "starttime", "startdatetime", "startdate"]) {
            value, calendar in when(value, calendar)
        },
        Field(label: String(localized: "Ends"), keys: ["end", "endtime", "enddatetime", "enddate"]) {
            value, calendar in when(value, calendar)
        },
        Field(label: String(localized: "Where"), keys: ["location", "where"]) { value, _ in
            line(value["displayName"] ?? value)
        },
        Field(label: String(localized: "Guests"), keys: ["attendees", "invitees", "guests"]) { value, _ in
            people(value).map(Value.text)
        },
        Field(label: String(localized: "Reply"), keys: ["response", "responsestatus", "rsvp"]) { value, _ in
            line(value)
        },
    ]

    private static let bodyKeys = ["body", "text", "content", "message", "description", "comment", "note"]

    /// The first of `keys` in the input that `read` can show, or one level down
    /// in an object it wraps (`{message: {subject, body}}`, `{event: {…}}`).
    /// Keys are tried in `keys` order, so `to` wins over `recipients`.
    private static func find<T>(_ keys: [String], in input: JSONValue, read: (JSONValue) -> T?) -> T? {
        guard let object = input.objectValue else { return nil }
        if let found = first(keys, in: object, read: read) { return found }
        for key in object.keys.sorted() {
            if let nested = object[key]?.objectValue, let found = first(keys, in: nested, read: read) {
                return found
            }
        }
        return nil
    }

    private static func first<T>(_ keys: [String], in object: [String: JSONValue], read: (JSONValue) -> T?) -> T? {
        let byKey = Dictionary(object.map { (normalized($0.key), $0.value) }, uniquingKeysWith: { first, _ in first })
        for key in keys {
            if let value = byKey[key], value != .null, let found = read(value) { return found }
        }
        return nil
    }

    private static func normalized(_ key: String) -> String {
        key.lowercased().filter { $0 != "_" && $0 != "-" }
    }

    // MARK: - Reading values

    private static func line(_ value: JSONValue) -> Value? {
        guard let text = text(value) else { return nil }
        return .text(clip(text.split(whereSeparator: \.isNewline).joined(separator: " "), to: maxLine))
    }

    /// A string, or the text of an object that holds one (`{content: "…"}`).
    private static func text(_ value: JSONValue) -> String? {
        switch value {
        case .string(let string):
            let trimmed = string.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? nil : trimmed
        case .number(let number):
            return number.rounded() == number && abs(number) < 1e15 ? String(Int64(number)) : String(number)
        case .bool(let flag):
            return flag ? String(localized: "Yes") : String(localized: "No")
        case .object:
            return value.string("content", "text", "value").flatMap { text(.string($0)) }
        default:
            return nil
        }
    }

    /// People as a list: addresses, names, or `{email}` / `{emailAddress: {address}}` objects.
    private static func people(_ value: JSONValue) -> String? {
        let entries = value.arrayValue ?? [value]
        let names: [String] = entries.compactMap { entry in
            if case .string(let string) = entry { return string.trimmingCharacters(in: .whitespaces) }
            return entry.string("email", "address", "name", "displayName")
                ?? entry["emailAddress"]?.string("address", "name")
        }
        .flatMap { $0.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) } }
        .filter { !$0.isEmpty }
        guard !names.isEmpty else { return nil }
        return clip(names.joined(separator: ", "), to: maxLine)
    }

    /// A time: an ISO 8601 string, a date alone, or `{dateTime}` / `{date}`.
    private static func when(_ value: JSONValue, _ calendar: Calendar) -> Value? {
        if let dateTime = value.string("dateTime", "date_time") {
            return when(.string(dateTime), calendar)
        }
        if let date = value.string("date") {
            return when(.string(date), calendar)
        }
        guard case .string(let raw) = value else { return line(value) }
        let string = raw.trimmingCharacters(in: .whitespaces)
        if let day = Self.day(string) { return .day(day) }
        for options: ISO8601DateFormatter.Options in [
            [.withInternetDateTime], [.withInternetDateTime, .withFractionalSeconds],
        ] {
            let formatter = ISO8601DateFormatter()
            formatter.formatOptions = options
            if let date = formatter.date(from: string) { return .date(date) }
        }
        // No zone (`2026-12-04T15:00:00`): shown as written rather than guessed.
        return line(value)
    }

    /// `YYYY-MM-DD` as a day, with no time or zone.
    private static func day(_ string: String) -> DateComponents? {
        let parts = string.split(separator: "-")
        guard string.count == 10, parts.count == 3, let year = Int(parts[0]), let month = Int(parts[1]),
            let day = Int(parts[2]), (1...12).contains(month), (1...31).contains(day)
        else { return nil }
        return DateComponents(year: year, month: month, day: day)
    }

    private static func clip(_ text: String, to limit: Int) -> String {
        text.count <= limit ? text : String(text.prefix(limit - 1)).trimmingCharacters(in: .whitespaces) + "…"
    }

    // MARK: - Names

    /// `gmail___send_message` → ("Gmail", "send_message"); a bare name has no service.
    private static func split(_ toolName: String) -> (service: String?, tool: String) {
        guard let range = toolName.range(of: "___") else { return (nil, toolName) }
        let service = words(String(toolName[..<range.lowerBound])).capitalizedWords
        let tool = String(toolName[range.upperBound...])
        return (service.isEmpty ? nil : service, tool.isEmpty ? toolName : tool)
    }

    /// `send_message`, `send-message` and `sendMessage` all read "send message".
    static func words(_ name: String) -> String {
        var result = ""
        var previous: Character?
        for character in name {
            if character == "_" || character == "-" || character == "." {
                result.append(" ")
            } else {
                if character.isUppercase, let previous, previous.isLowercase || previous.isNumber {
                    result.append(" ")
                }
                result.append(contentsOf: character.lowercased())
            }
            previous = character
        }
        return result.split(separator: " ").joined(separator: " ")
    }
}

extension String {
    fileprivate var capitalizedFirst: String {
        guard let first else { return self }
        return first.uppercased() + dropFirst()
    }

    fileprivate var capitalizedWords: String {
        split(separator: " ").map { String($0).capitalizedFirst }.joined(separator: " ")
    }
}
