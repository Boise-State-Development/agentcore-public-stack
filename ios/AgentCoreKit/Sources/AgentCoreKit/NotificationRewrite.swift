import Foundation
import os

private let logger = Logger(subsystem: "AgentCoreKit", category: "notification-service")

/// The text a notification service extension shows instead of the push's own
/// (docs/specs/push-notifications.md §5.5).
public struct NotificationText: Sendable, Equatable {
    /// `nil` keeps the push's own title, which is already the label or "Scheduled run".
    public let title: String?
    public let body: String

    public init(title: String?, body: String) {
        self.title = title
        self.body = body
    }
}

/// Which pushes get their text from the row, and what that text is.
///
/// The push itself carries only the schedule's label and a fixed phrase, so a
/// model-written title never passes through Apple (§2). On the phone, the row is
/// read over the signed-in API and its title replaces "Found something new".
public enum NotificationRewrite {
    /// Only a watcher's finding. Every other kind keeps the push's own text.
    public static let rewrittenKinds: Set<String> = ["agent_item"]
    /// The server cuts a label at the same length (`LABEL_MAX_CHARS` in `apis/shared/push/rules.py`).
    public static let titleMaxCharacters = 60
    public static let bodyMaxCharacters = 180

    /// The row to read for this push, or `nil` when the push keeps its own text.
    /// `payload` is the push's custom keys as strings (`notificationId`, `kind`, …).
    public static func notificationId(payload: [String: String]) -> String? {
        guard let kind = payload["kind"], rewrittenKinds.contains(kind),
            let id = payload["notificationId"], !id.isEmpty
        else { return nil }
        return id
    }

    /// The schedule's label over the finding's title, or `nil` to keep the
    /// push's text: a row of another kind, or one with no title. A row already
    /// read is rewritten too; iOS shows the notification either way.
    public static func text(for item: InboxItem) -> NotificationText? {
        guard case .watcherFound(let label, let title) = item.kind,
            let body = clipped(title, to: bodyMaxCharacters)
        else { return nil }
        return NotificationText(title: clipped(label, to: titleMaxCharacters), body: body)
    }

    /// Whitespace collapsed, and cut with "…" past `limit` characters; `nil` when empty.
    static func clipped(_ value: String?, to limit: Int) -> String? {
        guard let value else { return nil }
        let text = value.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        guard !text.isEmpty else { return nil }
        guard text.count > limit else { return text }
        let cut = text.prefix(limit - 1).trimmingCharacters(in: .whitespaces)
        return cut + "…"
    }
}

/// Reads a finding's row as the signed-in user and returns its text, or `nil`
/// for the push to keep its own. Every failure is `nil`: no session (signed
/// out, or a phone not unlocked since it restarted), a `401`, a row that's gone,
/// offline, a body that doesn't decode, or no answer before `deadline`.
///
/// It only reads: it never writes, moves or deletes the session, and never marks
/// the row read.
public struct NotificationEnricher: Sendable {
    /// The one request's own timeout.
    public static let requestTimeout: TimeInterval = 10
    /// The whole rewrite, well inside the ~30 seconds iOS gives the extension.
    public static let defaultDeadline: Duration = .seconds(20)

    private let session: @Sendable () -> (server: ServerConfiguration, sealed: String)?
    private let makeClient: @Sendable (ServerConfiguration) -> AgentCoreClient
    private let deadline: Duration

    public init(
        session: @escaping @Sendable () -> (server: ServerConfiguration, sealed: String)?,
        makeClient: @escaping @Sendable (ServerConfiguration) -> AgentCoreClient = { AgentCoreClient(server: $0) },
        deadline: Duration = NotificationEnricher.defaultDeadline
    ) {
        self.session = session
        self.makeClient = makeClient
        self.deadline = deadline
    }

    /// The extension's enricher: the session from the shared Keychain group the
    /// app's Info.plist (or the extension's) names. `nil` when it names none.
    public static func shared(info: [String: Any]) -> NotificationEnricher? {
        guard let configuration = SessionKeychainConfiguration(info: info), configuration.accessGroup != nil else {
            return nil
        }
        let store = configuration.store
        return NotificationEnricher(session: { store.sharedSession() })
    }

    public func text(for payload: [String: String]) async -> NotificationText? {
        guard let notificationId = NotificationRewrite.notificationId(payload: payload) else { return nil }
        guard let (server, sealed) = session() else {
            logger.info("No shared session; keeping the notification's text")
            return nil
        }
        let client = makeClient(server)
        let deadline = deadline
        return await withTaskGroup(of: NotificationText?.self) { group in
            group.addTask {
                do {
                    let item = try await client.inboxItem(
                        session: sealed, notificationId: notificationId, timeout: Self.requestTimeout)
                    return NotificationRewrite.text(for: item)
                } catch {
                    logger.info("Couldn't read the row: \(String(describing: error), privacy: .public)")
                    return nil
                }
            }
            group.addTask {
                try? await Task.sleep(for: deadline)
                return nil
            }
            // Whichever finishes first: the read, or the deadline with nothing.
            let first = await group.next() ?? nil
            group.cancelAll()
            return first
        }
    }
}
