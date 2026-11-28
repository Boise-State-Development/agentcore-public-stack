import Foundation
import Synchronization
import Testing

@testable import AgentCoreKit

@MainActor
@Suite("Push")
struct PushTests {
    private final class EndedCounter {
        var count = 0
    }

    private static func model(
        _ transport: StubTransport,
        environment: PushEnvironment = .sandbox,
        ended: EndedCounter = EndedCounter(),
        preferences: MemoryPushPreferences = MemoryPushPreferences()
    ) throws -> PushModel {
        let api = SignedInAPI(
            client: AgentCoreClient(server: try Fixtures.server, transport: transport), sealed: "sealed-value"
        ) {
            ended.count += 1
        }
        return PushModel(
            api: api, environment: environment, server: try Fixtures.server, preferences: preferences)
    }

    private static let token = Data([0x0a, 0xff, 0x00, 0x7b] + Array(repeating: 0x11, count: 28))
    private static let tokenHex = "0aff007b" + String(repeating: "11", count: 28)

    @Test("A token is hex, lower case, two digits a byte")
    func tokenHex() {
        #expect(Self.token.apnsTokenString == Self.tokenHex)
        #expect(Self.token.apnsTokenString.count == 64)
    }

    @Test("The status says whether to offer Turn on notifications")
    func status() async throws {
        let transport = StubTransport { request in
            #expect(request.value(forHTTPHeaderField: "Authorization") == "BFF sealed-value")
            return (200, #"{"available": true, "registered": false}"#)
        }
        let push = try Self.model(transport)
        #expect(!push.offersTurnOn)

        await push.refreshStatus()

        #expect(transport.requests.first?.path == "/api/auth/devices/current/push")
        #expect(push.available && !push.registered && push.hasLoaded)
        #expect(push.offersTurnOn)
        push.authorization = .denied
        #expect(!push.offersTurnOn)
        push.authorization = .authorized
        #expect(!push.offersTurnOn)
    }

    @Test("A server without push offers nothing")
    func notSupported() async throws {
        let push = try Self.model(StubTransport { _ in (404, "{}") })
        await push.refreshStatus()
        #expect(!push.available && !push.offersTurnOn && push.hasLoaded)
    }

    @Test("Registering sends the token and the build's environment, once per token")
    func register() async throws {
        let transport = StubTransport { request in
            (200, #"{"available": true, "registered": true}"#)
        }
        let push = try Self.model(transport, environment: .production)

        await push.register(deviceToken: Self.token)
        await push.register(deviceToken: Self.token)

        let puts = transport.requests.filter { $0.httpMethod == "PUT" }
        #expect(puts.count == 1)
        let body = try #require(puts.first?.httpBody)
        let json = try #require(try JSONSerialization.jsonObject(with: body) as? [String: String])
        #expect(json == ["token": Self.tokenHex, "environment": "production"])
        #expect(push.registered)
    }

    @Test("A new token is sent again")
    func newToken() async throws {
        let transport = StubTransport { _ in (200, #"{"available": true, "registered": true}"#) }
        let push = try Self.model(transport)
        await push.register(deviceToken: Self.token)
        await push.register(deviceToken: Data(repeating: 0x22, count: 32))
        #expect(transport.requests.filter { $0.httpMethod == "PUT" }.count == 2)
    }

    @Test("A failed registration is tried again with the same token")
    func retryAfterFailure() async throws {
        let failures = Mutex(1)
        let transport = StubTransport { _ in
            let fail = failures.withLock { count in
                defer { count -= 1 }
                return count > 0
            }
            return fail ? (503, "{}") : (200, #"{"available": true, "registered": true}"#)
        }
        let push = try Self.model(transport)
        await push.register(deviceToken: Self.token)
        #expect(!push.registered)
        await push.register(deviceToken: Self.token)
        #expect(push.registered)
    }

    @Test("A 401 ends the session")
    func unauthorized() async throws {
        let ended = EndedCounter()
        let push = try Self.model(StubTransport { _ in (401, "{}") }, ended: ended)
        await push.register(deviceToken: Self.token)
        #expect(ended.count == 1)
    }

    @Test("Turning off deletes the registration")
    func turnOff() async throws {
        let transport = StubTransport { _ in (200, #"{"available": true, "registered": false}"#) }
        let push = try Self.model(transport)
        await push.register(deviceToken: Self.token)
        await push.turnOff()
        #expect(transport.requests.last?.httpMethod == "DELETE")
        #expect(!push.registered)
        // Off stays off: a token arriving later isn't sent.
        await push.register(deviceToken: Self.token)
        #expect(transport.requests.filter { $0.httpMethod == "PUT" }.count == 1)
    }

    @Test("Turning off is remembered, and the phone doesn't register again")
    func turnOffIsRemembered() async throws {
        let transport = StubTransport { _ in (200, #"{"available": true, "registered": false}"#) }
        let preferences = MemoryPushPreferences()
        let push = try Self.model(transport, preferences: preferences)

        await push.turnOff()

        #expect(push.turnedOffHere)
        #expect(transport.requests.last?.httpMethod == "DELETE")
        // The next launch reads it back and sends no token.
        let next = try Self.model(transport, preferences: preferences)
        #expect(next.turnedOffHere)
        await next.register(deviceToken: Self.token)
        #expect(!transport.requests.contains { $0.httpMethod == "PUT" })
    }

    @Test("A turn-off that didn't reach the server is sent again on the next status read")
    func turnOffRetried() async throws {
        let deleteFails = Mutex(true)
        let transport = StubTransport { request in
            switch request.httpMethod {
            case "DELETE":
                return deleteFails.withLock { $0 } ? (503, "{}") : (200, #"{"available": true, "registered": false}"#)
            default:
                return (200, #"{"available": true, "registered": true}"#)
            }
        }
        let preferences = MemoryPushPreferences()
        let push = try Self.model(transport, preferences: preferences)
        await push.turnOff()
        #expect(push.turnedOffHere)

        deleteFails.withLock { $0 = false }
        await push.refreshStatus()

        #expect(transport.requests.filter { $0.httpMethod == "DELETE" }.count == 2)
        #expect(!push.registered)
    }

    @Test("Turning back on registers this launch's token")
    func turnOn() async throws {
        let transport = StubTransport { _ in (200, #"{"available": true, "registered": true}"#) }
        let preferences = MemoryPushPreferences()
        let push = try Self.model(transport, preferences: preferences)
        await push.register(deviceToken: Self.token)
        await push.turnOff()

        await push.turnOn(deviceToken: Self.token)

        #expect(!push.turnedOffHere)
        #expect(preferences.turnedOff.isEmpty)
        #expect(transport.requests.filter { $0.httpMethod == "PUT" }.count == 2)
        #expect(push.registered)
    }

    @Test("Turning back on before iOS has a token waits for the token")
    func turnOnWithoutToken() async throws {
        let transport = StubTransport { _ in (200, #"{"available": true, "registered": true}"#) }
        let push = try Self.model(transport)
        await push.turnOff()
        await push.turnOn(deviceToken: nil)
        #expect(!push.turnedOffHere)
        #expect(!transport.requests.contains { $0.httpMethod == "PUT" })
        await push.register(deviceToken: Self.token)
        #expect(transport.requests.contains { $0.httpMethod == "PUT" })
    }

    @Test(
        "A tapped notification opens the right place",
        arguments: [
            (
                ["notificationId": "n-1", "kind": "agent_needs_approval", "sessionId": "s-1"],
                PushRoute.inboxItem(notificationId: "n-1")
            ),
            (["notificationId": "n-1", "kind": "agent_needs_input"], PushRoute.inboxItem(notificationId: "n-1")),
            (
                ["notificationId": "n-1", "kind": "agent_item", "sessionId": "s-1"],
                PushRoute.conversation(conversationId: "s-1", notificationId: "n-1")
            ),
            (["notificationId": "n-1", "kind": "schedule_paused"], PushRoute.inbox(notificationId: "n-1")),
        ]
    )
    func route(payload: [String: String], expected: PushRoute) {
        #expect(PushRoute(payload: payload) == expected)
    }

    @Test("A payload that isn't ours opens nothing")
    func notOurs() {
        #expect(PushRoute(payload: [:]) == nil)
        #expect(PushRoute(payload: ["notificationId": ""]) == nil)
        #expect(PushRoute(payload: ["kind": "agent_item"]) == nil)
    }
}
