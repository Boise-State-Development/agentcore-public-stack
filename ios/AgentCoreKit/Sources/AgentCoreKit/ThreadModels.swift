import Foundation

// A user's standing threads (docs/specs/chief-of-staff-thread.md): one ongoing
// conversation per scope that the user's watchers post into. `GET /threads`
// lists them (`ThreadSummary` in apis/shared/threads/models.py), and a thread
// session's `GET /sessions/{id}/messages` replays its posts as `threadPosts`
// (`ThreadPostStore.list_for_session`). Both decode leniently: unknown fields
// are ignored, and a field the app reads is optional to the app.

/// One row of `GET /threads`.
public struct StandingThread: Sendable, Equatable, Identifiable, Decodable {
    /// An Agent's id, or `default`.
    public let scope: String
    /// The Agent's or project's own name.
    public let title: String
    /// The day session posts go to now.
    public let currentSessionId: String
    /// `yyyy-mm-dd`, the local day `currentSessionId` belongs to.
    public let day: String?
    public let lastPostAt: Date?
    /// Something was posted the user hasn't opened yet.
    public let unread: Bool

    public var id: String { scope }

    public init(
        scope: String,
        title: String,
        currentSessionId: String,
        day: String? = nil,
        lastPostAt: Date? = nil,
        unread: Bool = false
    ) {
        self.scope = scope
        self.title = title
        self.currentSessionId = currentSessionId
        self.day = day
        self.lastPostAt = lastPostAt
        self.unread = unread
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        // Without these two a row leads nowhere.
        self.scope = try container.decode(String.self, forKey: .scope)
        self.currentSessionId = try container.decode(String.self, forKey: .currentSessionId)
        self.title = container.lenient(String.self, forKey: .title) ?? ""
        self.day = container.lenient(String.self, forKey: .day)
        self.lastPostAt = ServerTimestamp.parse(container.lenient(String.self, forKey: .lastPostAt))
        self.unread = container.lenient(Bool.self, forKey: .unread) ?? false
    }

    enum CodingKeys: String, CodingKey {
        case scope
        case title
        case currentSessionId
        case day
        case lastPostAt
        case unread
    }
}

/// `GET /threads`: a bare array, most recently posted to first.
struct ThreadList: Decodable {
    let threads: [StandingThread]

    init(from decoder: any Decoder) throws {
        threads = try LenientList<StandingThread>(from: decoder).elements.compactMap(\.self)
    }
}

/// One post a watcher made into a thread: a `TPOST#` row, replayed as `threadPosts`.
public struct ThreadPost: Sendable, Equatable, Identifiable, Decodable {
    public enum Kind: Sendable, Equatable {
        case finding
        /// A morning brief; its `parts` arrive as one burst.
        case brief
        /// A run waiting on the user: one "Waiting for you" line per prompt.
        case waiting
        /// "I've started.": a task card's run began (§9.10). Names its card in `taskIds`.
        case taskStarted
        case taskResult
        /// A kind this build doesn't know, shown as a finding.
        case other(String)

        init(wireValue: String) {
            switch wireValue {
            case "finding": self = .finding
            case "brief": self = .brief
            case "waiting": self = .waiting
            case "task_started": self = .taskStarted
            case "task_result": self = .taskResult
            default: self = .other(wireValue)
            }
        }
    }

    /// One thing the run reported: `{key, title, urgency, source, notificationId}`.
    public struct Item: Sendable, Equatable, Decodable {
        public let key: String?
        public let title: String
        public let urgency: String?
        public let source: String?
        /// The `agent_item` inbox row the item wrote, for its feedback. Absent on
        /// posts from before the server sent it, or when the inbox write failed.
        public let notificationId: String?

        public init(
            key: String? = nil, title: String, urgency: String? = nil, source: String? = nil,
            notificationId: String? = nil
        ) {
            self.key = key
            self.title = title
            self.urgency = urgency
            self.source = source
            self.notificationId = notificationId
        }

        public init(from decoder: any Decoder) throws {
            let container = try decoder.container(keyedBy: CodingKeys.self)
            self.title = try container.decode(String.self, forKey: .title)
            self.key = container.lenient(String.self, forKey: .key)
            self.urgency = container.lenient(String.self, forKey: .urgency)
            self.source = container.lenient(String.self, forKey: .source)
            self.notificationId = container.lenient(String.self, forKey: .notificationId)
                .flatMap { $0.isEmpty ? nil : $0 }
        }

        enum CodingKeys: String, CodingKey {
            case key
            case title
            case urgency
            case source
            case notificationId
        }
    }

    public let postId: String
    public let postedAt: Date?
    public let scheduleId: String?
    public let runId: String?
    /// The run's own conversation: "How I found this".
    public let runSessionId: String?
    /// The schedule's label, like "Morning brief".
    public let label: String?
    public let kind: Kind
    public let text: String
    /// A brief's text split on its paragraphs, at most four bubbles.
    public let parts: [String]
    public let items: [Item]
    /// When the user's next message carried it to the model.
    public let deliveredAt: Date?
    /// The task cards this post offers (§9.3), or, on a `task_started` or
    /// `task_result`, the card it reports.
    public let taskIds: [String]

    /// Whether the post is about a task's run, not an offer: it names its card and draws none.
    public var reportsTask: Bool { kind == .taskStarted || kind == .taskResult }

    public var id: String { postId }

    public init(
        postId: String,
        postedAt: Date?,
        scheduleId: String? = nil,
        runId: String? = nil,
        runSessionId: String? = nil,
        label: String? = nil,
        kind: Kind = .finding,
        text: String,
        parts: [String] = [],
        items: [Item] = [],
        deliveredAt: Date? = nil,
        taskIds: [String] = []
    ) {
        self.postId = postId
        self.postedAt = postedAt
        self.scheduleId = scheduleId
        self.runId = runId
        self.runSessionId = runSessionId
        self.label = label
        self.kind = kind
        self.text = text
        self.parts = parts
        self.items = items
        self.deliveredAt = deliveredAt
        self.taskIds = taskIds
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.postId = try container.decode(String.self, forKey: .postId)
        self.postedAt = ServerTimestamp.parse(container.lenient(String.self, forKey: .postedAt))
        self.scheduleId = container.lenient(String.self, forKey: .scheduleId)
        self.runId = container.lenient(String.self, forKey: .runId)
        self.runSessionId = container.lenient(String.self, forKey: .runSessionId).flatMap { $0.isEmpty ? nil : $0 }
        self.label = container.lenient(String.self, forKey: .label).flatMap { $0.isEmpty ? nil : $0 }
        self.kind = Kind(wireValue: container.lenient(String.self, forKey: .kind) ?? "")
        self.text = container.lenient(String.self, forKey: .text) ?? ""
        self.parts = container.lenientList(String.self, forKey: .parts).elements.compactMap(\.self)
            .filter { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
        self.items = container.lenientList(Item.self, forKey: .items).elements.compactMap(\.self)
        self.deliveredAt = ServerTimestamp.parse(container.lenient(String.self, forKey: .deliveredAt))
        self.taskIds = container.lenientList(String.self, forKey: .taskIds).elements.compactMap(\.self)
            .filter { !$0.isEmpty }
    }

    enum CodingKeys: String, CodingKey {
        case postId
        case postedAt
        case scheduleId
        case runId
        case runSessionId
        case label
        case kind
        case text
        case parts
        case items
        case deliveredAt
        case taskIds
    }

    /// The bubbles the post is shown as: a brief's parts, sent together, else its text.
    /// A waiting post with no text shows its items' titles instead.
    public var bubbles: [String] {
        if !parts.isEmpty { return parts }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty { return [trimmed] }
        let titles = items.map(\.title).joined(separator: "\n")
        return titles.isEmpty ? [] : [titles]
    }

    /// The post's point, for a reply's quote: the first line of what it said, plain.
    public var firstLine: String {
        ThreadReply.firstLine(of: bubbles.first ?? "")
    }
}

/// What a thread's day session says about the thread, from `GET /sessions/{id}/metadata`.
public struct ThreadSessionLink: Sendable, Equatable {
    /// The thread this session belongs to; `nil` for an ordinary conversation.
    public let threadScope: String?
    /// The day before this one, for scrolling up.
    public let previousSessionId: String?

    public init(threadScope: String? = nil, previousSessionId: String? = nil) {
        self.threadScope = threadScope
        self.previousSessionId = previousSessionId
    }
}

/// A reply to one post: the post's first line as a one-line quote ahead of the
/// user's own words, so the model knows which post "send it" means (§5.5). It
/// is part of the message the user sends, so it costs nothing new.
public enum ThreadReply {
    /// The longest quote kept, so a reply never carries a paragraph back.
    public static let maxQuoteLength = 140

    public static func compose(quote: String?, message: String) -> String {
        let message = message.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let quote else { return message }
        let line = firstLine(of: quote)
        guard !line.isEmpty else { return message }
        return "> \(line)\n\n\(message)"
    }

    /// The first non-empty line of `text`, without markdown's leading marks,
    /// and cut to `maxQuoteLength`.
    public static func firstLine(of text: String) -> String {
        for raw in text.split(whereSeparator: \.isNewline) {
            var line = raw.split(whereSeparator: \.isWhitespace).joined(separator: " ")
            while let first = line.first, "#*->•_ ".contains(first) {
                line.removeFirst()
            }
            line = line.replacing("**", with: "")
            guard !line.isEmpty else { continue }
            if line.count > maxQuoteLength {
                return String(line.prefix(maxQuoteLength - 1)).trimmingCharacters(in: .whitespaces) + "…"
            }
            return line
        }
        return ""
    }
}
