import CryptoKit
import Foundation

// The personal assistant's first run on a phone (docs/specs/personal-assistants.md
// §8.1). The server knows whether the user has an assistant; the phone remembers
// only what it has already shown, per server and per user, so nothing about the
// decision is kept on the server and a second phone gets its own device setup.

/// What this phone has already shown one user about their assistant.
public struct AssistantOnboardingRecord: Equatable, Sendable {
    /// The onboarding was offered here once, so it isn't put in front of the user again.
    public var introShown: Bool
    /// This phone was set up for the assistant: by the setup itself, or by the
    /// device-setup screen for an assistant made somewhere else.
    public var deviceSetUp: Bool

    public init(introShown: Bool = false, deviceSetUp: Bool = false) {
        self.introShown = introShown
        self.deviceSetUp = deviceSetUp
    }
}

@MainActor
public protocol AssistantOnboardingStore {
    func record(for server: ServerConfiguration, userId: String) -> AssistantOnboardingRecord
    /// A record with nothing set removes what was stored.
    func save(_ record: AssistantOnboardingRecord, for server: ServerConfiguration, userId: String)
}

/// `UserDefaults` (required-reason API CA92.1 in the app's privacy manifest).
/// The key carries a hash of the user id, never the id.
@MainActor
public struct UserDefaultsAssistantOnboardingStore: AssistantOnboardingStore {
    private let defaults: UserDefaults

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    public func record(for server: ServerConfiguration, userId: String) -> AssistantOnboardingRecord {
        let key = Self.key(for: server, userId: userId)
        return AssistantOnboardingRecord(
            introShown: defaults.bool(forKey: "\(key).introShown"),
            deviceSetUp: defaults.bool(forKey: "\(key).deviceSetUp"))
    }

    public func save(_ record: AssistantOnboardingRecord, for server: ServerConfiguration, userId: String) {
        let key = Self.key(for: server, userId: userId)
        set(record.introShown, forKey: "\(key).introShown")
        set(record.deviceSetUp, forKey: "\(key).deviceSetUp")
    }

    private func set(_ value: Bool, forKey key: String) {
        if value {
            defaults.set(true, forKey: key)
        } else {
            defaults.removeObject(forKey: key)
        }
    }

    /// `assistantOnboarding.<server URL>.<first 16 hex of sha256(user id)>`.
    static func key(for server: ServerConfiguration, userId: String) -> String {
        let digest = SHA256.hash(data: Data(userId.utf8))
        let hex = digest.prefix(8).map { String(format: "%02x", $0) }.joined()
        return "assistantOnboarding.\(server.baseURL.absoluteString).\(hex)"
    }
}

/// One user's record on one server, read once and written through.
@MainActor
public final class AssistantOnboardingMemory {
    public private(set) var record: AssistantOnboardingRecord
    private let store: any AssistantOnboardingStore
    private let server: ServerConfiguration
    private let userId: String

    public init(store: any AssistantOnboardingStore, server: ServerConfiguration, userId: String) {
        self.store = store
        self.server = server
        self.userId = userId
        self.record = store.record(for: server, userId: userId)
    }

    public func update(_ change: (inout AssistantOnboardingRecord) -> Void) {
        var next = record
        change(&next)
        guard next != record else { return }
        record = next
        store.save(next, for: server, userId: userId)
    }

    public func clear() {
        update { $0 = AssistantOnboardingRecord() }
    }
}

/// What the device-setup screen says about an assistant that was made somewhere else.
public struct AssistantDeviceSetup: Equatable, Sendable {
    public let name: String
    public let emoji: String
    /// The server sends push here and iOS hasn't asked the user yet.
    public let offersNotifications: Bool
    /// The connectors the assistant's sources need that aren't signed in.
    public let signIns: [String]
    /// The server said scheduled runs are off. Unknown counts as on.
    public let scheduledRunsOff: Bool
    /// The time zone the brief runs in, when it isn't the phone's.
    public let otherTimeZone: String?

    public init(
        name: String, emoji: String = "", offersNotifications: Bool = false, signIns: [String] = [],
        scheduledRunsOff: Bool = false, otherTimeZone: String? = nil
    ) {
        self.name = name
        self.emoji = emoji
        self.offersNotifications = offersNotifications
        self.signIns = signIns
        self.scheduledRunsOff = scheduledRunsOff
        self.otherTimeZone = otherTimeZone
    }

    /// Something here needs the user. A time zone alone doesn't: it is said
    /// only when the screen is shown for another reason.
    public var needsUser: Bool {
        offersNotifications || !signIns.isEmpty || scheduledRunsOff
    }
}

/// What to put in front of the user after sign-in.
public enum AssistantOnboardingPrompt: Equatable, Sendable {
    case none
    /// A blueprint is offered, there is no assistant, and this phone hasn't offered it yet.
    case intro
    /// The user has an assistant this phone hasn't been set up for, and something needs them.
    case deviceSetup(AssistantDeviceSetup)
}

public enum AssistantOnboarding {
    /// What the device-setup screen would say for `state`; `nil` without an assistant.
    public static func deviceSetup(
        state: AssistantState?, offersNotifications: Bool, isSignedIn: (String) -> Bool, timeZone: TimeZone
    ) -> AssistantDeviceSetup? {
        guard let state, let assistant = state.assistant else { return nil }
        let brief = state.schedules.first { $0.role == .brief } ?? state.schedules.first
        let zone = brief?.timezone
        return AssistantDeviceSetup(
            name: assistant.name,
            emoji: assistant.emoji,
            offersNotifications: offersNotifications,
            signIns: (state.access?.signIns ?? []).map(\.providerId).filter { !isSignedIn($0) },
            scheduledRunsOff: !state.schedules.isEmpty && state.scheduledRunsEnabled == false,
            otherTimeZone: zone.flatMap { $0 == timeZone.identifier ? nil : $0 })
    }

    /// The first-run decision, from what the server said and what this phone remembers.
    public static func prompt(
        state: AssistantState?, record: AssistantOnboardingRecord, offersNotifications: Bool,
        isSignedIn: (String) -> Bool, timeZone: TimeZone
    ) -> AssistantOnboardingPrompt {
        guard let state else { return .none }
        if state.assistant == nil {
            return state.offer != nil && !record.introShown ? .intro : .none
        }
        guard !record.deviceSetUp,
            let setup = deviceSetup(
                state: state, offersNotifications: offersNotifications, isSignedIn: isSignedIn, timeZone: timeZone),
            setup.needsUser
        else { return .none }
        return .deviceSetup(setup)
    }
}

extension AssistantState {
    /// When the assistant's brief next runs; `nil` without an active brief or a time for it.
    public var nextBrief: Date? {
        schedules.first { $0.role == .brief && $0.state == .active }?.nextRunAt
    }
}
