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

    static let consent = ConnectorConsentCallback(redirect: Fixtures.redirect)

    private static func api(_ transport: StubTransport) throws -> SignedInAPI {
        SignedInAPI(client: AgentCoreClient(server: try Fixtures.server, transport: transport), sealed: "sealed-value")
        {}
    }

    /// A server with the list above, where only Drive is connected.
    private static func server(completeStatus: Int = 200) -> StubTransport {
        StubTransport { request in
            switch (request.httpMethod ?? "GET", request.path) {
            case ("GET", "/api/connectors/"):
                return (200, list)
            case ("GET", "/api/connectors/google-drive/status"):
                return (200, #"{"connected": true}"#)
            case ("GET", "/api/connectors/slack/status"):
                return (503, #"{"detail": "no workload"}"#)
            case ("GET", _) where request.path.hasSuffix("/status"):
                return (200, #"{"connected": false}"#)
            case ("POST", "/api/connectors/google-gmail/initiate-consent"):
                return (200, #"{"connected": false, "authorization_url": "https://consent.example.edu/authorize?x=1"}"#)
            case ("POST", "/api/connectors/complete-consent"):
                return (completeStatus, #"{"ok": true}"#)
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
        let model = ConnectorsModel(api: try Self.api(Self.server()), consent: Self.consent)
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
        let model = ConnectorsModel(api: try Self.api(transport), consent: Self.consent)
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
        #expect(status.value(forHTTPHeaderField: "OAuth2CallbackUrl") == "org.example.agentcore://oauth-complete")
    }

    @Test("searches by name")
    func search() async throws {
        let model = ConnectorsModel(api: try Self.api(Self.server()), consent: Self.consent)
        await model.refresh()
        #expect(model.search("gma").map(\.providerId) == ["google-gmail"])
        #expect(model.search("  ").count == 4)
    }

    // MARK: - Consent callback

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
        let model = ConnectorsModel(api: try Self.api(transport), consent: Self.consent)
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
        #expect(start.value(forHTTPHeaderField: "OAuth2CallbackUrl") == "org.example.agentcore://oauth-complete")
        let complete = try #require(transport.requests.first { $0.path == "/api/connectors/complete-consent" })
        #expect(complete.jsonBody == ["session_uri": "urn-1", "provider_id": "google-gmail"])
    }

    @Test("closing the sheet is not a problem and finishes nothing")
    func cancelled() async throws {
        let transport = Self.server()
        let model = ConnectorsModel(api: try Self.api(transport), consent: Self.consent)
        await model.refresh()
        let gmail = try #require(model.connectors.first { $0.providerId == "google-gmail" })

        await model.connect(gmail) { _, _, _ in throw WebAuthenticationCancelled() }

        #expect(model.state(of: gmail) == .notConnected)
        #expect(model.actionProblem == nil)
        #expect(!transport.requests.contains { $0.path == "/api/connectors/complete-consent" })
    }

    @Test("a declined consent and a refused completion each say so")
    func failures() async throws {
        let model = ConnectorsModel(api: try Self.api(Self.server(completeStatus: 502)), consent: Self.consent)
        await model.refresh()
        let gmail = try #require(model.connectors.first { $0.providerId == "google-gmail" })

        await model.connect(gmail) { _, _, _ in
            try #require(URL(string: "org.example.agentcore://oauth-complete?error=access_denied"))
        }
        #expect(model.actionProblem == .declined(name: "Gmail"))

        model.actionProblem = nil
        await model.connect(gmail) { _, _, _ in
            try #require(URL(string: "org.example.agentcore://oauth-complete?session_id=urn-1"))
        }
        #expect(model.actionProblem == .failed(name: "Gmail"))
        #expect(model.state(of: gmail) == .notConnected)
    }

    @Test("disconnects")
    func disconnect() async throws {
        let transport = Self.server()
        let model = ConnectorsModel(api: try Self.api(transport), consent: Self.consent)
        await model.refresh()
        let drive = try #require(model.connectors.first { $0.providerId == "google-drive" })

        await model.disconnect(drive)

        #expect(model.state(of: drive) == .notConnected)
        #expect(transport.requests.contains { $0.httpMethod == "DELETE" && $0.path.hasSuffix("/connection") })
    }
}
