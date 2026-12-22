import Foundation
import os

private let logger = Logger(subsystem: "AgentCoreKit", category: "push")

/// Approve or Decline a waiting run from its notification (docs/specs/push-notifications.md §5.3).
///
/// iOS runs the action in the background once the user has unlocked the phone
/// (both actions are `.authenticationRequired`), with no screen and no
/// `SessionModel`. So this reads the saved server and session itself, then does
/// what the Inbox's review does for one approval: reads the live prompts and
/// posts the same answer through `POST /notifications/{id}/respond`. The server
/// checks the row, its claim and the live pause again, so a stale or spoofed
/// action fails the way a second tap in the Inbox does.
public struct LockScreenAnswer: Sendable {
    public enum Decision: Sendable {
        case approve
        case decline
    }

    public enum Outcome: Sendable, Equatable {
        /// The run continues. Nothing to tell the user: a run that pauses again pushes again.
        case sent
        case alreadyAnswered
        case expired
        /// Not a single tool approval any more, or the server won't take it from here.
        case openApp
        case signedOut
        case scheduledRunsOff
        /// Offline, or the server failed. The run is still waiting.
        case failed
    }

    private let client: AgentCoreClient
    private let sealed: String

    public init(client: AgentCoreClient, sealed: String) {
        self.client = client
        self.sealed = sealed
    }

    /// The app's saved server and session, or `nil` when it has none to answer with.
    @MainActor
    public static func saved(
        serverStore: any ServerStore,
        sessionStore: any SessionStore,
        makeClient: (ServerConfiguration) -> AgentCoreClient = { AgentCoreClient(server: $0) }
    ) -> LockScreenAnswer? {
        guard let server = serverStore.load(), let sealed = sessionStore.load(for: server) else { return nil }
        return LockScreenAnswer(client: makeClient(server), sealed: sealed)
    }

    public func answer(notificationId: String, _ decision: Decision) async -> Outcome {
        let prompts: [InboxPrompt]
        do {
            prompts = try await client.inboxPrompts(session: sealed, notificationId: notificationId)
        } catch {
            return Self.outcome(for: error)
        }
        // The notification offered the actions for exactly one approval; anything else
        // since then needs the review.
        guard prompts.count == 1, let prompt = prompts.first, case .toolApproval = prompt.kind,
            let response = prompt.response(from: .approval(decision == .approve))
        else { return .openApp }

        do {
            _ = try await client.respond(
                session: sealed, notificationId: notificationId, answers: [(prompt.id, response)])
            return .sent
        } catch {
            return Self.outcome(for: error)
        }
    }

    static func outcome(for error: AgentCoreClientError) -> Outcome {
        switch error {
        case .serverError(status: 409):
            return .alreadyAnswered
        case .serverError(status: 410):
            return .expired
        case .scheduledRunsOff:
            return .scheduledRunsOff
        case .unauthorized:
            return .signedOut
        case .notSupported, .rejected, .serverError(status: 422):
            return .openApp
        default:
            logger.error("Couldn't answer from the notification: \(String(describing: error), privacy: .public)")
            return .failed
        }
    }
}
