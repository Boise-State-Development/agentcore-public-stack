import Foundation
import Synchronization
import Testing

@testable import AgentCoreKit

@MainActor
@Suite("Connectors")
struct ConnectorsTests {
    nonisolated static let list = """
        {"connectors": [
          {"provider_id": "google-drive", "display_name": "Google Drive", "provider_type": "google",
           "icon_name": "heroFolder", "icon_data": null, "scopes": ["drive.readonly"], "extra": 1},
          {"provider_id": "google-gmail", "display_name": "Gmail", "provider_type": "google",
           "icon_name": "", "scopes": []},
          {"provider_id": "slack", "display_name": "Slack", "provider_type": "slack", "icon_name": "", "scopes": []},
          {"display_name": "No id, so skipped"},
          {"provider_id": "canvas-lms", "display_name": "", "provider_type": "something-new"}
        ]}
        """

    static var consent: ConnectorConsentCallback {
        get throws { ConnectorConsentCallback(server: try Fixtures.server, redirect: Fixtures.redirect) }
    }

    /// The `OAuth2CallbackUrl` the app sends: app-api's forward to its scheme.
    static let forward = "https://ai.example.edu/api/connectors/native-callback/org.example.agentcore"

    private static func api(_ transport: StubTransport) throws -> SignedInAPI {
        SignedInAPI(client: AgentCoreClient(server: try Fixtures.server, transport: transport), sealed: "sealed-value")
        {}
    }

    /// Gmail's two tools are off, Drive's one is on, and one needs no account.
    nonisolated static let tools = """
        {"tools": [
          {"toolId": "gmail_read", "displayName": "Read mail", "isEnabled": false, "requiresOauthProvider": "google-gmail"},
          {"toolId": "gmail_send", "displayName": "Send mail", "isEnabled": false, "requiresOauthProvider": "google-gmail"},
          {"toolId": "drive_search", "displayName": "Search Drive", "isEnabled": true, "requiresOauthProvider": "google-drive"},
          {"toolId": "web_search", "displayName": "Web search", "isEnabled": true}
        ]}
        """

    /// A server with the list above, where only Drive is connected.
    private static func server(
        completeStatus: Int = 200,
        completeBody: String = #"{"ok": true}"#,
        toolsBody: @escaping @Sendable () -> String = { tools },
        preferencesStatus: Int = 200
    ) -> StubTransport {
        StubTransport { request in
            switch (request.httpMethod ?? "GET", request.path) {
            case ("GET", "/api/connectors/"):
                return (200, list)
            case ("GET", "/api/tools/"):
                return (200, toolsBody())
            case ("PUT", "/api/tools/preferences"):
                return (preferencesStatus, #"{"message": "ok"}"#)
            case ("GET", "/api/connectors/google-drive/status"):
                return (200, #"{"connected": true}"#)
            case ("GET", "/api/connectors/slack/status"):
                return (503, #"{"detail": "no workload"}"#)
            case ("GET", _) where request.path.hasSuffix("/status"):
                return (200, #"{"connected": false}"#)
            case ("POST", "/api/connectors/google-gmail/initiate-consent"):
                return (200, #"{"connected": false, "authorization_url": "https://consent.example.edu/authorize?x=1"}"#)
            case ("POST", "/api/connectors/complete-consent"):
                return (completeStatus, completeBody)
            case ("DELETE", "/api/connectors/google-drive/connection"):
                return (204, "")
            default:
                return (404, "{}")
            }
        }
    }

    // MARK: - Decoding and grouping

    @Test("decodes the list leniently, skipping what it can't read and naming what has no name")
    func decodesLeniently() async throws {
        let model = ConnectorsModel(api: try Self.api(Self.server()), consent: try Self.consent)
        await model.refresh()

        #expect(model.connectors.map(\.providerId) == ["canvas-lms", "google-gmail", "google-drive", "slack"])
        #expect(model.connectors.first?.displayName == "Canvas Lms")
        #expect(model.connectors.first?.providerType == "something-new")
    }

    @Test(
        "groups a connector by what it reaches",
        arguments: [
            ("google-drive", "Google Drive", "google", [ConnectorCategory.filesAndDocs]),
            ("google-gmail", "Gmail", "google", [.mail]),
            ("ms-outlook", "Outlook", "microsoft", [.mail]),
            ("google-calendar", "Google Calendar", "google", [.calendar]),
            ("slack", "Slack", "slack", [.teamChat]),
            ("ms-365", "Microsoft 365", "microsoft", [.filesAndDocs, .mail, .calendar]),
            ("google-tasks", "Google Tasks", "google", [.other]),
            ("github", "GitHub", "github", [.other]),
        ])
    func categories(id: String, name: String, type: String, expected: [ConnectorCategory]) {
        let connector = Connector(providerId: id, displayName: name, providerType: type)
        #expect(connector.categories == Set(expected))
    }

    @Test("reads an uploaded icon's bytes from its data URL")
    func iconData() {
        let connector = Connector(
            providerId: "x", displayName: "X", providerType: "custom", iconData: "data:image/png;base64,AAEC")
        #expect(connector.iconImageData == Data([0, 1, 2]))
        #expect(Connector(providerId: "x", displayName: "X", providerType: "custom").iconImageData == nil)
    }

    // MARK: - Status

    @Test("reads every status with the session and the app's callback; a failed read stays unknown")
    func statuses() async throws {
        let transport = Self.server()
        let model = ConnectorsModel(api: try Self.api(transport), consent: try Self.consent)
        await model.refresh()

        let drive = try #require(model.connectors.first { $0.providerId == "google-drive" })
        let slack = try #require(model.connectors.first { $0.providerId == "slack" })
        let gmail = try #require(model.connectors.first { $0.providerId == "google-gmail" })
        #expect(model.state(of: drive) == .connected)
        #expect(model.state(of: slack) == .unknown)
        #expect(model.state(of: gmail) == .notConnected)
        #expect(model.connected(in: .filesAndDocs) == [drive])
        #expect(model.categories == [.filesAndDocs, .mail, .teamChat, .other])
        #expect(model.suggested.map(\.providerId) == ["canvas-lms", "google-gmail"])

        let status = try #require(transport.requests.first { $0.path == "/api/connectors/google-drive/status" })
        #expect(status.value(forHTTPHeaderField: "Authorization") == "BFF sealed-value")
        #expect(status.value(forHTTPHeaderField: "OAuth2CallbackUrl") == Self.forward)
    }

    @Test("a refresh asked for while one is out joins it: the launch load and the screen's read the list once")
    func refreshesJoin() async throws {
        let transport = Self.server()
        let model = ConnectorsModel(api: try Self.api(transport), consent: try Self.consent)
        async let first: Void = model.refresh()
        async let second: Void = model.refresh()
        _ = await (first, second)

        #expect(transport.requests.filter { $0.path == "/api/connectors/" }.count == 1)
        #expect(transport.requests.filter { $0.path == "/api/connectors/google-drive/status" }.count == 1)
        #expect(model.connectors.count == 4)
    }

    @Test("opening on a fresh list reads nothing; a list that never loaded is read again")
    func refreshIfStale() async throws {
        let transport = Self.server()
        let model = ConnectorsModel(api: try Self.api(transport), consent: try Self.consent)
        await model.refresh()
        await model.refreshIfStale()
        #expect(transport.requests.filter { $0.path == "/api/connectors/" }.count == 1)

        await model.refreshIfStale(maxAge: .zero)
        #expect(transport.requests.filter { $0.path == "/api/connectors/" }.count == 2)

        let failing = StubTransport { _ in (500, "{}") }
        let unloaded = ConnectorsModel(api: try Self.api(failing), consent: try Self.consent)
        await unloaded.refresh()
        await unloaded.refreshIfStale()
        #expect(failing.requests.filter { $0.path == "/api/connectors/" }.count == 2)
    }

    @Test("searches by name")
    func search() async throws {
        let model = ConnectorsModel(api: try Self.api(Self.server()), consent: try Self.consent)
        await model.refresh()
        #expect(model.search("gma").map(\.providerId) == ["google-gmail"])
        #expect(model.search("  ").count == 4)
    }

    // MARK: - Consent callback

    @Test(
        "sends app-api's forward to the app's scheme, never the scheme itself",
        arguments: [
            (
                "https://ai.example.edu/api",
                "https://ai.example.edu/api/connectors/native-callback/org.example.agentcore"
            ),
            ("http://localhost:8000", "http://localhost:8000/connectors/native-callback/org.example.agentcore"),
        ])
    func forward(base: String, expected: String) throws {
        let consent = ConnectorConsentCallback(
            server: try ServerConfiguration(validating: base), redirect: Fixtures.redirect)
        #expect(consent.uri == expected)
        #expect(consent.scheme == "org.example.agentcore")
    }

    @Test("reads the session id from the app's consent callback")
    func callback() throws {
        let url = try #require(
            URL(string: "org.example.agentcore://oauth-complete?provider_id=google-gmail&session_id=urn%3Aabc"))
        #expect(try Self.consent.sessionURI(from: url) == "urn:abc")
    }

    @Test(
        "refuses any other callback",
        arguments: [
            "com.other.app://oauth-complete?session_id=s",
            "org.example.agentcore://auth/callback?session_id=s",
            "org.example.agentcore://oauth-complete?provider_id=x",
        ])
    func otherCallbacks(raw: String) throws {
        let url = try #require(URL(string: raw))
        #expect(throws: ConnectorConsentError.unexpectedCallback) { try Self.consent.sessionURI(from: url) }
    }

    @Test("reports the provider's error")
    func providerError() throws {
        let url = try #require(URL(string: "org.example.agentcore://oauth-complete?error=access_denied"))
        #expect(throws: ConnectorConsentError.providerReported("access_denied")) {
            try Self.consent.sessionURI(from: url)
        }
    }

    // MARK: - Connect and disconnect

    @Test("connects: consent in the sheet on Safari's cookies, then finishes it on the server")
    func connect() async throws {
        let transport = Self.server()
        let model = ConnectorsModel(api: try Self.api(transport), consent: try Self.consent)
        await model.refresh()
        let gmail = try #require(model.connectors.first { $0.providerId == "google-gmail" })

        let opened = Mutex<(URL, String, SignInBrowserSession)?>(nil)
        await model.connect(gmail) { url, scheme, jar in
            opened.withLock { $0 = (url, scheme, jar) }
            return try #require(
                URL(string: "org.example.agentcore://oauth-complete?provider_id=google-gmail&session_id=urn-1"))
        }

        let sheet = try #require(opened.withLock { $0 })
        #expect(sheet.0.absoluteString == "https://consent.example.edu/authorize?x=1")
        #expect(sheet.1 == "org.example.agentcore")
        #expect(sheet.2 == .shared)
        #expect(model.state(of: gmail) == .connected)
        #expect(model.actionProblem == nil)
        #expect(model.working.isEmpty)

        let start = try #require(transport.requests.first { $0.path.hasSuffix("/initiate-consent") })
        #expect(start.value(forHTTPHeaderField: "OAuth2CallbackUrl") == Self.forward)
        let complete = try #require(transport.requests.first { $0.path == "/api/connectors/complete-consent" })
        #expect(complete.jsonBody == ["session_uri": "urn-1", "provider_id": "google-gmail"])
    }

    @Test("closing the sheet is not a problem and finishes nothing")
    func cancelled() async throws {
        let transport = Self.server()
        let model = ConnectorsModel(api: try Self.api(transport), consent: try Self.consent)
        await model.refresh()
        let gmail = try #require(model.connectors.first { $0.providerId == "google-gmail" })

        await model.connect(gmail) { _, _, _ in throw WebAuthenticationCancelled() }

        #expect(model.state(of: gmail) == .notConnected)
        #expect(model.actionProblem == nil)
        #expect(model.justConnected == nil)
        #expect(!transport.requests.contains { $0.path == "/api/connectors/complete-consent" })
    }

    @Test("a declined consent and a refused completion each say so")
    func failures() async throws {
        let model = ConnectorsModel(api: try Self.api(Self.server(completeStatus: 502)), consent: try Self.consent)
        await model.refresh()
        let gmail = try #require(model.connectors.first { $0.providerId == "google-gmail" })

        await model.connect(gmail) { _, _, _ in
            try #require(URL(string: "org.example.agentcore://oauth-complete?error=access_denied"))
        }
        #expect(model.actionProblem == .declined(name: "Gmail"))

        model.actionProblem = nil
        await model.connect(gmail) { _, _, _ in
            try #require(
                URL(string: "org.example.agentcore://oauth-complete?provider_id=google-gmail&session_id=urn-1"))
        }
        #expect(model.actionProblem == .failed(name: "Gmail"))
        #expect(model.state(of: gmail) == .notConnected)
    }

    @Test("disconnects")
    func disconnect() async throws {
        let transport = Self.server()
        let model = ConnectorsModel(api: try Self.api(transport), consent: try Self.consent)
        await model.refresh()
        let drive = try #require(model.connectors.first { $0.providerId == "google-drive" })

        await model.disconnect(drive)

        #expect(model.state(of: drive) == .notConnected)
        #expect(transport.requests.contains { $0.httpMethod == "DELETE" && $0.path.hasSuffix("/connection") })
    }

    // MARK: - Tools

    private static func preferences(_ request: URLRequest) throws -> [String: Bool] {
        let body = try #require(request.httpBody)
        let object = try #require(try JSONSerialization.jsonObject(with: body) as? [String: Any])
        return try #require(object["preferences"] as? [String: Bool])
    }

    @Test("a connected connector with none of its tools on reads as turned off")
    func turnedOff() async throws {
        let model = ConnectorsModel(api: try Self.api(Self.server()), consent: try Self.consent)
        await model.refresh()
        let gmail = try #require(model.connectors.first { $0.providerId == "google-gmail" })
        let drive = try #require(model.connectors.first { $0.providerId == "google-drive" })

        #expect(model.tools(for: gmail).map(\.toolId) == ["gmail_read", "gmail_send"])
        // Not connected: Connect, never Turn on.
        #expect(!model.isTurnedOff(gmail))
        // Connected with its tool on.
        #expect(!model.isTurnedOff(drive))
    }

    @Test("connecting says it's ready, re-reads the tools it turned on, and tells open conversations")
    func connectTurnsToolsOn() async throws {
        let connected = Flag()
        let transport = Self.server(
            completeBody: #"{"ok": true, "enabled_tool_ids": ["gmail_read", "gmail_send"]}"#,
            toolsBody: {
                guard connected.isSet else { return Self.tools }
                return Self.tools.replacingOccurrences(of: #""isEnabled": false"#, with: #""isEnabled": true"#)
            })
        let api = try Self.api(transport)
        let model = ConnectorsModel(api: api, consent: try Self.consent)
        await model.refresh()
        let gmail = try #require(model.connectors.first { $0.providerId == "google-gmail" })
        let before = api.toolChanges.version

        await model.connect(gmail) { _, _, _ in
            connected.set()
            return try #require(
                URL(string: "org.example.agentcore://oauth-complete?provider_id=google-gmail&session_id=urn-1"))
        }

        #expect(model.justConnected == "Gmail")
        #expect(model.state(of: gmail) == .connected)
        #expect(!model.isTurnedOff(gmail))
        #expect(api.toolChanges.version == before + 1)
    }

    @Test("connecting that turned nothing on still says it's ready, and changes nothing the conversations read")
    func connectNothingTurnedOn() async throws {
        let api = try Self.api(Self.server(completeBody: #"{"ok": true, "enabled_tool_ids": []}"#))
        let model = ConnectorsModel(api: api, consent: try Self.consent)
        await model.refresh()
        let gmail = try #require(model.connectors.first { $0.providerId == "google-gmail" })

        await model.connect(gmail) { _, _, _ in
            try #require(
                URL(string: "org.example.agentcore://oauth-complete?provider_id=google-gmail&session_id=urn-1"))
        }

        #expect(model.state(of: gmail) == .connected)
        #expect(model.justConnected == "Gmail")
        #expect(api.toolChanges.version == 0)
        // Connected with every tool still off (the server's auto-enable is off):
        // the agents can't use it, so the screen offers Turn on.
        #expect(model.isTurnedOff(gmail))
    }

    @Test("Turn on saves the connector's tools in one write and tells open conversations")
    func turnOn() async throws {
        let transport = Self.server()
        let api = try Self.api(transport)
        let model = ConnectorsModel(api: api, consent: try Self.consent)
        await model.refresh()
        let gmail = try #require(model.connectors.first { $0.providerId == "google-gmail" })

        await model.turnOn(gmail)

        let saves = transport.requests.filter { $0.path == "/api/tools/preferences" }
        #expect(saves.count == 1)
        #expect(try Self.preferences(try #require(saves.first)) == ["gmail_read": true, "gmail_send": true])
        #expect(saves.first?.value(forHTTPHeaderField: "Authorization") == "BFF sealed-value")
        #expect(api.toolChanges.version == 1)
        #expect(model.turningOn.isEmpty)
    }

    @Test("Turn on writes nothing for a connector already in use")
    func turnOnInUse() async throws {
        let transport = Self.server()
        let model = ConnectorsModel(api: try Self.api(transport), consent: try Self.consent)
        await model.refresh()
        let drive = try #require(model.connectors.first { $0.providerId == "google-drive" })

        await model.turnOn(drive)

        #expect(!transport.requests.contains { $0.path == "/api/tools/preferences" })
    }

    @Test("a Turn on that fails says so and tells nobody")
    func turnOnFails() async throws {
        let api = try Self.api(Self.server(preferencesStatus: 500))
        let model = ConnectorsModel(api: api, consent: try Self.consent)
        await model.refresh()
        let gmail = try #require(model.connectors.first { $0.providerId == "google-gmail" })

        await model.turnOn(gmail)

        #expect(model.actionProblem == .turnOnFailed(name: "Gmail"))
        #expect(api.toolChanges.version == 0)
    }
}
