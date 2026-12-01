import Foundation
import Security
import Synchronization
import Testing

@testable import AgentCoreKit

/// A Keychain in memory that knows about access groups: `nil` on `find` and
/// `delete` reaches every group, `nil` on `add` is the caller's default group,
/// and a group the build isn't entitled to refuses with `errSecMissingEntitlement`.
final class FakeKeychain: KeychainItems {
    struct Stored: Equatable {
        var service: String
        var item: KeychainItem
    }

    let defaultGroup: String
    let entitled: Set<String>
    private let state: Mutex<(items: [Stored], log: [String], clock: Double)>

    init(defaultGroup: String = "ABCDE12345.org.example.agentcore", entitled: Set<String>, items: [Stored] = []) {
        self.defaultGroup = defaultGroup
        self.entitled = entitled.union([defaultGroup])
        self.state = Mutex((items, [], 0))
    }

    var items: [Stored] { state.withLock { $0.items } }
    var log: [String] { state.withLock { $0.log } }

    func groups(service: String, account: String) -> [String?] {
        items.filter { $0.service == service && $0.item.account == account }.map(\.item.group)
    }

    func find(service: String, account: String?, group: String?) -> [KeychainItem] {
        state.withLock { state in
            state.log.append("find \(group ?? "*")")
            return state.items
                .filter { $0.service == service && (account == nil || $0.item.account == account) }
                .filter { group == nil || $0.item.group == group }
                .map(\.item)
        }
    }

    func add(service: String, account: String, group: String?, data: Data) -> OSStatus {
        let target = group ?? defaultGroup
        return state.withLock { state in
            state.log.append("add \(target)")
            guard entitled.contains(target) else { return errSecMissingEntitlement }
            if state.items.contains(where: {
                $0.service == service && $0.item.account == account && $0.item.group == target
            }) {
                return errSecDuplicateItem
            }
            state.clock += 1
            let item = KeychainItem(
                account: account, group: target, data: data, modified: Date(timeIntervalSince1970: state.clock))
            state.items.append(Stored(service: service, item: item))
            return errSecSuccess
        }
    }

    func delete(service: String, account: String, group: String?) -> OSStatus {
        state.withLock { state in
            state.log.append("delete \(group ?? "*")")
            let before = state.items.count
            state.items.removeAll {
                $0.service == service && $0.item.account == account && (group == nil || $0.item.group == group)
            }
            return state.items.count == before ? errSecItemNotFound : errSecSuccess
        }
    }
}

@Suite("KeychainSessionStore")
struct KeychainSessionStoreTests {
    static let service = "org.example.agentcore.session"
    static let appGroup = "ABCDE12345.org.example.agentcore"
    static let shared = "ABCDE12345.org.example.agentcore.shared"

    static func earlier(_ sealed: String = "sealed-value", account: String = Fixtures.base) -> FakeKeychain.Stored {
        FakeKeychain.Stored(
            service: service,
            item: KeychainItem(account: account, group: appGroup, data: Data(sealed.utf8), modified: nil))
    }

    static func store(_ keychain: FakeKeychain, group: String? = shared) -> KeychainSessionStore {
        KeychainSessionStore(service: service, accessGroup: group, keychain: keychain)
    }

    @Test("An install's earlier item moves to the shared group: copied first, then deleted")
    func moves() throws {
        let keychain = FakeKeychain(entitled: [Self.shared], items: [Self.earlier()])
        let server = try Fixtures.server

        #expect(Self.store(keychain).load(for: server) == "sealed-value")

        #expect(keychain.groups(service: Self.service, account: Fixtures.base) == [Self.shared])
        #expect(keychain.log == ["find \(Self.shared)", "find *", "add \(Self.shared)", "delete \(Self.appGroup)"])
        // Moved once: the next read finds it in the shared group and does nothing else.
        #expect(Self.store(keychain).load(for: server) == "sealed-value")
        #expect(keychain.log.suffix(1) == ["find \(Self.shared)"])
    }

    @Test("A move that can't copy keeps the earlier item and still signs in")
    func moveRefused() throws {
        let keychain = FakeKeychain(entitled: [], items: [Self.earlier()])

        #expect(Self.store(keychain).load(for: try Fixtures.server) == "sealed-value")

        #expect(keychain.groups(service: Self.service, account: Fixtures.base) == [Self.appGroup])
        #expect(!keychain.log.contains { $0.hasPrefix("delete") })
    }

    @Test("Nothing saved reads nothing and writes nothing")
    func empty() throws {
        let keychain = FakeKeychain(entitled: [Self.shared])
        #expect(Self.store(keychain).load(for: try Fixtures.server) == nil)
        #expect(keychain.items.isEmpty)
    }

    @Test("Save writes to the shared group and replaces every earlier copy")
    func save() throws {
        let keychain = FakeKeychain(entitled: [Self.shared], items: [Self.earlier("old")])
        try Self.store(keychain).save("new", for: try Fixtures.server)

        #expect(keychain.items.map(\.item.group) == [Self.shared])
        #expect(keychain.items.first?.item.text == "new")
    }

    @Test("A build without the entitlement saves in its own group")
    func saveWithoutEntitlement() throws {
        let keychain = FakeKeychain(entitled: [])
        try Self.store(keychain).save("sealed-value", for: try Fixtures.server)

        #expect(keychain.items.map(\.item.group) == [Self.appGroup])
        #expect(Self.store(keychain).load(for: try Fixtures.server) == "sealed-value")
    }

    @Test("Delete removes the session from every group")
    func delete() throws {
        let keychain = FakeKeychain(entitled: [Self.shared], items: [Self.earlier()])
        _ = Self.store(keychain).load(for: try Fixtures.server)
        Self.store(keychain).delete(for: try Fixtures.server)
        #expect(keychain.items.isEmpty)
    }

    @Test("Without a group the store is the app's own, as before")
    func noGroup() throws {
        let keychain = FakeKeychain(entitled: [Self.shared], items: [Self.earlier()])
        let store = Self.store(keychain, group: nil)

        #expect(store.load(for: try Fixtures.server) == "sealed-value")
        #expect(keychain.groups(service: Self.service, account: Fixtures.base) == [Self.appGroup])
        #expect(store.sharedSession() == nil)
    }

    @Test("The extension's session is the newest in the shared group, with its server")
    func sharedSession() throws {
        let keychain = FakeKeychain(entitled: [Self.shared])
        let store = Self.store(keychain)
        #expect(store.sharedSession() == nil)

        try store.save("first", for: try ServerConfiguration(validating: "https://old.example.edu/api"))
        try store.save("second", for: try Fixtures.server)

        let found = try #require(store.sharedSession())
        #expect(found.server == (try Fixtures.server))
        #expect(found.sealed == "second")
    }

    @Test("The extension never reads an item outside the shared group, or one with a bad address")
    func sharedSessionIgnores() {
        let bad = FakeKeychain.Stored(
            service: Self.service,
            item: KeychainItem(account: "not a url", group: Self.shared, data: Data("x".utf8), modified: nil))
        let keychain = FakeKeychain(entitled: [Self.shared], items: [Self.earlier(), bad])
        #expect(Self.store(keychain).sharedSession() == nil)
    }
}

@Suite("SessionKeychainConfiguration")
struct SessionKeychainConfigurationTests {
    static let app = SessionKeychainConfiguration.appBundleIdentifierKey
    static let group = SessionKeychainConfiguration.accessGroupKey

    @Test("Reads the app's id and the group from the Info.plist")
    func reads() throws {
        let configuration = try #require(
            SessionKeychainConfiguration(info: [
                Self.app: "org.example.agentcore", Self.group: "ABCDE12345.org.example.agentcore.shared",
            ]))
        #expect(configuration.service == "org.example.agentcore.session")
        #expect(configuration.accessGroup == "ABCDE12345.org.example.agentcore.shared")
    }

    @Test("A missing, empty or unexpanded group means none", arguments: ["", "  ", "$(AppIdentifierPrefix)x"])
    func noGroup(value: String) throws {
        let configuration = try #require(
            SessionKeychainConfiguration(info: [Self.app: "org.example.agentcore", Self.group: value]))
        #expect(configuration.accessGroup == nil)
        #expect(SessionKeychainConfiguration(info: [Self.app: "org.example.agentcore"])?.accessGroup == nil)
    }

    @Test("No app id means no configuration")
    func noApp() {
        #expect(SessionKeychainConfiguration(info: [:]) == nil)
        #expect(SessionKeychainConfiguration(info: [Self.app: "$(AGENTCORE_APP_BUNDLE_IDENTIFIER)"]) == nil)
    }
}
