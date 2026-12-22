import Foundation
import Security

/// Where the sealed session lives between launches, one per server.
public protocol SessionStore: Sendable {
    func load(for server: ServerConfiguration) -> String?
    func save(_ sealed: String, for server: ServerConfiguration) throws
    func delete(for server: ServerConfiguration)
}

/// The Keychain, readable only after the first unlock and only on this device:
/// no iCloud Keychain sync and no restore onto another phone.
///
/// With an `accessGroup`, the session lives in a Keychain access group the app
/// shares with its notification service extension (docs/specs/push-notifications.md
/// §5.5), so the extension can read a notification's row as the signed-in user.
/// An install from before the group kept its item in the app's default group;
/// reading moves it into the shared group, copying first and deleting the old
/// item only once the copy is in, so the move never signs anyone out.
public struct KeychainSessionStore: SessionStore {
    private let service: String
    private let accessGroup: String?
    private let keychain: any KeychainItems

    public init(service: String, accessGroup: String? = nil) {
        self.init(service: service, accessGroup: accessGroup, keychain: SystemKeychain())
    }

    init(service: String, accessGroup: String?, keychain: any KeychainItems) {
        self.service = service
        self.accessGroup = accessGroup
        self.keychain = keychain
    }

    public func load(for server: ServerConfiguration) -> String? {
        let account = server.baseURL.absoluteString
        guard let accessGroup else {
            return keychain.find(service: service, account: account, group: nil).first?.text
        }
        if let shared = keychain.find(service: service, account: account, group: accessGroup).first {
            return shared.text
        }
        // Not in the shared group yet: an item saved before the group existed, or by a
        // build without the entitlement.
        guard
            let earlier = keychain.find(service: service, account: account, group: nil)
                .first(where: { $0.group != accessGroup })
        else { return nil }
        if keychain.add(service: service, account: account, group: accessGroup, data: earlier.data) == errSecSuccess,
            let earlierGroup = earlier.group
        {
            keychain.delete(service: service, account: account, group: earlierGroup)
        }
        return earlier.text
    }

    public func save(_ sealed: String, for server: ServerConfiguration) throws {
        delete(for: server)
        let account = server.baseURL.absoluteString
        let data = Data(sealed.utf8)
        var status = keychain.add(service: service, account: account, group: accessGroup, data: data)
        if status == errSecMissingEntitlement, accessGroup != nil {
            // A build signed without the shared group (a simulator build with no team):
            // keep the session in the app's own group, as before the group existed.
            status = keychain.add(service: service, account: account, group: nil, data: data)
        }
        guard status == errSecSuccess else {
            throw KeychainError(status: status)
        }
    }

    /// Removes the item from every group the app can reach: the shared one and any
    /// earlier copy in the app's own.
    public func delete(for server: ServerConfiguration) {
        keychain.delete(service: service, account: server.baseURL.absoluteString, group: nil)
    }

    /// The session in the shared group, and the server it belongs to: what the
    /// notification service extension reads with. Signing out and Change server
    /// delete the item, so there is normally one; with several, the newest wins.
    /// `nil` without a shared group, before the app has moved its item, or while
    /// the phone hasn't been unlocked since it restarted.
    public func sharedSession() -> (server: ServerConfiguration, sealed: String)? {
        guard let accessGroup else { return nil }
        let items = keychain.find(service: service, account: nil, group: accessGroup)
            .sorted { ($0.modified ?? .distantPast) > ($1.modified ?? .distantPast) }
        for item in items {
            guard let sealed = item.text, !sealed.isEmpty,
                let server = try? ServerConfiguration(validating: item.account)
            else { continue }
            return (server, sealed)
        }
        return nil
    }
}

/// Where the app and its extension find the shared session: the app's bundle id
/// names the item's service, and the group is the one both targets' entitlements
/// list. Both come from the Info.plist, which the build fills in from the
/// xcconfig (`AGENTCORE_KEYCHAIN_GROUP`), because neither the team prefix nor
/// the app's id (in the extension) is known any other way at run time.
public struct SessionKeychainConfiguration: Sendable, Equatable {
    public static let appBundleIdentifierKey = "AgentCoreAppBundleIdentifier"
    public static let accessGroupKey = "AgentCoreKeychainGroup"

    public let service: String
    public let accessGroup: String?

    public init(appBundleIdentifier: String, accessGroup: String?) {
        self.service = "\(appBundleIdentifier).session"
        self.accessGroup = accessGroup
    }

    /// `nil` when the Info.plist doesn't name the app. A missing or empty group
    /// means no shared group: the session stays in the app's own.
    public init?(info: [String: Any]) {
        guard let app = Self.value(info[Self.appBundleIdentifierKey]) else { return nil }
        self.init(appBundleIdentifier: app, accessGroup: Self.value(info[Self.accessGroupKey]))
    }

    public var store: KeychainSessionStore {
        KeychainSessionStore(service: service, accessGroup: accessGroup)
    }

    /// A value the build filled in; an empty or unexpanded `$(…)` one counts as missing.
    private static func value(_ raw: Any?) -> String? {
        guard let text = (raw as? String)?.trimmingCharacters(in: .whitespaces), !text.isEmpty,
            !text.contains("$(")
        else { return nil }
        return text
    }
}

/// One generic-password item as the store sees it.
struct KeychainItem: Sendable, Equatable {
    var account: String
    var group: String?
    var data: Data
    var modified: Date?

    var text: String? { String(data: data, encoding: .utf8) }
}

/// The three Keychain calls the store makes, so the move between groups can be
/// tested without a Keychain. `group: nil` means every group the caller can reach
/// (for `find` and `delete`) or the caller's default group (for `add`).
protocol KeychainItems: Sendable {
    func find(service: String, account: String?, group: String?) -> [KeychainItem]
    func add(service: String, account: String, group: String?, data: Data) -> OSStatus
    @discardableResult
    func delete(service: String, account: String, group: String?) -> OSStatus
}

/// The real Keychain.
struct SystemKeychain: KeychainItems {
    func find(service: String, account: String?, group: String?) -> [KeychainItem] {
        var query = Self.query(service: service, account: account, group: group)
        query[kSecReturnData as String] = true
        query[kSecReturnAttributes as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitAll
        var result: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
            let rows = result as? [[String: Any]]
        else { return [] }
        return rows.compactMap { row in
            guard let account = row[kSecAttrAccount as String] as? String,
                let data = row[kSecValueData as String] as? Data
            else { return nil }
            return KeychainItem(
                account: account,
                group: row[kSecAttrAccessGroup as String] as? String,
                data: data,
                modified: row[kSecAttrModificationDate as String] as? Date
            )
        }
    }

    func add(service: String, account: String, group: String?, data: Data) -> OSStatus {
        var item = Self.query(service: service, account: account, group: group)
        item[kSecValueData as String] = data
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(item as CFDictionary, nil)
    }

    @discardableResult
    func delete(service: String, account: String, group: String?) -> OSStatus {
        SecItemDelete(Self.query(service: service, account: account, group: group) as CFDictionary)
    }

    private static func query(service: String, account: String?, group: String?) -> [String: Any] {
        var query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrSynchronizable as String: false,
        ]
        if let account {
            query[kSecAttrAccount as String] = account
        }
        if let group {
            query[kSecAttrAccessGroup as String] = group
        }
        return query
    }
}

public struct KeychainError: Error, Equatable, Sendable {
    public let status: OSStatus
}

/// Where the chosen server's address lives. Not a secret.
@MainActor
public protocol ServerStore {
    func load() -> ServerConfiguration?
    func save(_ server: ServerConfiguration)
    func clear()
}

/// `UserDefaults` (required-reason API CA92.1 in the app's privacy manifest).
@MainActor
public struct UserDefaultsServerStore: ServerStore {
    private static let key = "serverBaseURL"
    private let defaults: UserDefaults

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    public func load() -> ServerConfiguration? {
        guard let raw = defaults.string(forKey: Self.key) else { return nil }
        return try? ServerConfiguration(validating: raw)
    }

    public func save(_ server: ServerConfiguration) {
        defaults.set(server.baseURL.absoluteString, forKey: Self.key)
    }

    public func clear() {
        defaults.removeObject(forKey: Self.key)
    }
}

/// Whether the user turned notifications off for a server on this phone. Kept
/// on the phone, per server, so a turned-off phone doesn't register its token
/// again on the next launch.
@MainActor
public protocol PushPreferenceStore {
    func isTurnedOff(for server: ServerConfiguration) -> Bool
    func setTurnedOff(_ turnedOff: Bool, for server: ServerConfiguration)
}

/// `UserDefaults` (required-reason API CA92.1 in the app's privacy manifest).
@MainActor
public struct UserDefaultsPushPreferences: PushPreferenceStore {
    private let defaults: UserDefaults

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    public func isTurnedOff(for server: ServerConfiguration) -> Bool {
        defaults.bool(forKey: Self.key(for: server))
    }

    public func setTurnedOff(_ turnedOff: Bool, for server: ServerConfiguration) {
        if turnedOff {
            defaults.set(true, forKey: Self.key(for: server))
        } else {
            defaults.removeObject(forKey: Self.key(for: server))
        }
    }

    private static func key(for server: ServerConfiguration) -> String {
        "pushTurnedOff.\(server.baseURL.absoluteString)"
    }
}
