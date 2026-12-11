import Foundation
import Observation
import os

private let logger = Logger(subsystem: "AgentCoreKit", category: "push")

/// `GET`/`PUT /auth/devices/current/push` (docs/specs/push-notifications.md §3.1).
public struct PushStatus: Sendable, Equatable, Decodable {
    /// Push is on for this server and APNs is configured.
    public let available: Bool
    /// This phone has a token on file.
    public let registered: Bool

    public init(available: Bool, registered: Bool) {
        self.available = available
        self.registered = registered
    }
}

/// The APNs host a device token belongs to. A Debug build registers with the
/// sandbox, a Release (TestFlight, App Store) build with production, so the
/// app says which; the server sends each token to its own host.
public enum PushEnvironment: String, Sendable {
    case sandbox
    case production
}

/// What the user told iOS about notifications. The app reads it from
/// `UNUserNotificationCenter`, which the package doesn't import.
public enum PushAuthorization: Sendable, Equatable {
    case notDetermined
    case denied
    case authorized
}

/// Where a tapped notification takes the user (§5.2). Built from the push
/// payload's own keys, which carry ids only, never text.
public enum PushRoute: Sendable, Equatable {
    /// A waiting run: its review, or the row when it can't be answered here.
    case inboxItem(notificationId: String)
    /// Anything else with a conversation behind it.
    case conversation(conversationId: String, notificationId: String)
    /// Just the inbox.
    case inbox(notificationId: String)

    public var notificationId: String {
        switch self {
        case .inboxItem(let id), .conversation(_, let id), .inbox(let id): id
        }
    }

    /// `payload` is the notification's custom keys as strings (`notificationId`,
    /// `kind`, `sessionId`). `nil` when it isn't one of ours.
    public init?(payload: [String: String]) {
        guard let notificationId = payload["notificationId"], !notificationId.isEmpty else { return nil }
        let kind = payload["kind"] ?? ""
        if kind.hasPrefix("agent_needs_") {
            self = .inboxItem(notificationId: notificationId)
        } else if let conversationId = payload["sessionId"], !conversationId.isEmpty {
            self = .conversation(conversationId: conversationId, notificationId: notificationId)
        } else {
            self = .inbox(notificationId: notificationId)
        }
    }
}

/// The push's own string keys (`notificationId`, `kind`, `sessionId`), from a
/// notification's `userInfo`. Everything else (`aps`) is iOS's.
public enum PushPayload {
    public static let keys = ["notificationId", "kind", "sessionId"]

    public static func strings(from userInfo: [AnyHashable: Any]) -> [String: String] {
        var payload: [String: String] = [:]
        for key in keys {
            if let value = userInfo[key] as? String {
                payload[key] = value
            }
        }
        return payload
    }
}

extension Data {
    /// An APNs device token as the lower-case hex the server stores.
    public var apnsTokenString: String {
        map { String(format: "%02x", $0) }.joined()
    }
}

extension SignedInAPI {
    func pushStatus() async throws(AgentCoreClientError) -> PushStatus {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.pushStatus(session: sealed)
        }
    }

    func registerPush(token: String, environment: PushEnvironment) async throws(AgentCoreClientError) -> PushStatus {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.registerPush(session: sealed, token: token, environment: environment)
        }
    }

    func unregisterPush() async throws(AgentCoreClientError) {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.unregisterPush(session: sealed)
        }
    }
}

/// Push for whoever is signed in: whether the server offers it, whether this
/// phone is registered, and the one place the system prompt is offered from.
///
/// The app owns the iOS side (asking for permission, `registerForRemoteNotifications`,
/// the delegate) and hands this the results: `authorization` and each token.
@MainActor
@Observable
public final class PushModel {
    /// The server sends push here. `false` until the first status read, and on a
    /// server without push.
    public private(set) var available = false
    public private(set) var registered = false
    public private(set) var hasLoaded = false
    public var authorization: PushAuthorization = .notDetermined

    /// The user turned notifications off for this server in the app. Remembered on
    /// the phone, so the next launch doesn't register the token again.
    public private(set) var turnedOffHere: Bool

    /// Show "Turn on notifications": the server sends them and the user hasn't been asked.
    public var offersTurnOn: Bool { available && authorization == .notDetermined }

    private let api: SignedInAPI
    private let environment: PushEnvironment
    private let server: ServerConfiguration
    private let preferences: any PushPreferenceStore
    private var lastRegistered: String?

    public init(
        api: SignedInAPI,
        environment: PushEnvironment,
        server: ServerConfiguration,
        preferences: any PushPreferenceStore
    ) {
        self.api = api
        self.environment = environment
        self.server = server
        self.preferences = preferences
        self.turnedOffHere = preferences.isTurnedOff(for: server)
    }

    public func refreshStatus() async {
        do {
            let status = try await api.pushStatus()
            available = status.available
            registered = status.registered
            // Turned off, but the server still has the token: the last turn-off's
            // request didn't get through. Send it again.
            if turnedOffHere && registered {
                await unregister()
            }
        } catch .notSupported {
            available = false
            registered = false
        } catch {
            logger.info("Couldn't read the push status: \(String(describing: error), privacy: .public)")
        }
        hasLoaded = true
    }

    /// Hand the server this launch's token. Sent once per token per sign-in, and
    /// never while the user has turned notifications off here.
    public func register(deviceToken: Data) async {
        let token = deviceToken.apnsTokenString
        guard !turnedOffHere, token != lastRegistered else { return }
        do {
            let status = try await api.registerPush(token: token, environment: environment)
            available = status.available
            registered = status.registered
            lastRegistered = token
        } catch .notSupported {
            available = false
            registered = false
        } catch {
            logger.error("Couldn't register for push: \(String(describing: error), privacy: .public)")
        }
    }

    /// Stop notifications to this phone. Remembered at once, so a failed request is
    /// sent again on the next status read rather than the phone registering again.
    public func turnOff() async {
        turnedOffHere = true
        preferences.setTurnedOff(true, for: server)
        await unregister()
    }

    /// Start them again. With no token yet, the next one iOS hands over registers.
    public func turnOn(deviceToken: Data?) async {
        turnedOffHere = false
        preferences.setTurnedOff(false, for: server)
        lastRegistered = nil
        if let deviceToken {
            await register(deviceToken: deviceToken)
        }
    }

    private func unregister() async {
        do {
            try await api.unregisterPush()
            registered = false
            lastRegistered = nil
        } catch {
            logger.error("Couldn't turn push off: \(String(describing: error), privacy: .public)")
        }
    }
}

extension SessionModel {
    /// Push for whoever is signed in, or `nil` when nobody is.
    public func makePush(
        environment: PushEnvironment,
        preferences: any PushPreferenceStore = UserDefaultsPushPreferences()
    ) -> PushModel? {
        guard case .signedIn = phase, let server, let api = signedInAPI() else { return nil }
        return PushModel(api: api, environment: environment, server: server, preferences: preferences)
    }
}

extension InboxModel {
    /// The loaded row a notification names, if it's on the first pages.
    public func item(id: String) -> InboxItem? {
        items.first { $0.id == id }
    }
}
