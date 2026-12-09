import Foundation
import Synchronization
import Testing

@testable import AgentCoreKit

@MainActor
@Suite("PersonalAssistantModel")
struct PersonalAssistantModelTests {
    private final class EndedCounter {
        var count = 0
    }

    nonisolated static let offered = """
        {"offer": \(PersonalAssistantTests.offerJSON), "schedules": [], "missingSchedules": [], "unknown": true}
        """

    nonisolated static let created = """
        {"assistant": \(PersonalAssistantTests.assistantJSON), "schedules": [\(PersonalAssistantTests.scheduleJSON)],
         "scheduledRunsEnabled": false, "missingSchedules": [],
         "access": {"modelAvailable": true, "unavailableTools": [],
                    "signIns": [{"providerId": "google-calendar", "toolIds": ["calendar"]}]}}
        """

    nonisolated static let withNotice = """
        {"assistant": \(PersonalAssistantTests.assistantJSON),
         "notice": {"fromVersion": 2, "toVersion": 3, "removedSources": ["gmail"]},
         "schedules": [], "missingSchedules": [\(PersonalAssistantTests.briefJSON)]}
        """

    private static func model(
        _ transport: StubTransport, ended: EndedCounter = EndedCounter()
    ) throws -> PersonalAssistantModel {
        let api = SignedInAPI(
            client: AgentCoreClient(server: try Fixtures.server, transport: transport), sealed: "sealed-value"
        ) {
            ended.count += 1
        }
        return PersonalAssistantModel(api: api)
    }

    nonisolated private static func body(_ request: URLRequest) throws -> [String: JSONValue] {
        try JSONDecoder().decode([String: JSONValue].self, from: try #require(request.httpBody))
    }

    @Test func anOfferOffersSetup() async throws {
        let transport = StubTransport { _ in (200, Self.offered) }
        let model = try Self.model(transport)
        await model.refresh()
        #expect(model.hasLoaded)
        #expect(model.isAvailable)
        #expect(model.offersSetup)
        #expect(!model.hasAssistant)
        let request = try #require(transport.requests.first)
        #expect(request.path == "/api/assistant")
        #expect(request.value(forHTTPHeaderField: "Authorization") == "BFF sealed-value")
    }

    @Test func aServerWithAssistantsOffOffersNothingAndIsNoError() async throws {
        let model = try Self.model(StubTransport { _ in (404, #"{"detail": "Not Found"}"#) })
        await model.refresh()
        #expect(!model.isAvailable)
        #expect(!model.offersSetup)
        #expect(model.problem == nil)
        #expect(model.hasLoaded)
    }

    @Test func nothingOfferedOffersNothing() async throws {
        let model = try Self.model(StubTransport { _ in (200, #"{"schedules": [], "missingSchedules": []}"#) })
        await model.refresh()
        #expect(model.isAvailable)
        #expect(!model.offersSetup)
        #expect(!model.hasAssistant)
    }

    @Test func aFailedReadIsAProblemAndKeepsWhatWasShown() async throws {
        let fail = Flag()
        let model = try Self.model(StubTransport { _ in fail.isSet ? (500, "") : (200, Self.offered) })
        await model.refresh()
        fail.set()
        await model.refresh()
        #expect(model.problem == .serverError)
        #expect(model.offersSetup)
    }

    @Test func aSignedOutReadEndsTheSession() async throws {
        let ended = EndedCounter()
        let model = try Self.model(StubTransport { _ in (401, "") }, ended: ended)
        await model.refresh()
        #expect(ended.count == 1)
    }

    @Test func setupPostsTheDraftAndTakesTheAnswer() async throws {
        let transport = StubTransport { request in
            request.httpMethod == "POST" ? (201, Self.created) : (200, Self.offered)
        }
        let model = try Self.model(transport)
        await model.refresh()
        let offer = try #require(model.offer)
        var draft = AssistantSetupDraft(offer: offer, timeZone: try #require(TimeZone(identifier: "America/Denver")))
        draft.aboutUser = "I teach two classes."
        try await model.setUp(draft)
        let request = try #require(transport.requests.last)
        #expect(request.httpMethod == "POST")
        #expect(request.path == "/api/assistant")
        let body = try Self.body(request)
        #expect(body["blueprintId"] == .string("bp-1"))
        #expect(body["timezone"] == .string("America/Denver"))
        #expect(body["brief"] == .object(["hourLocal": .number(8)]))
        #expect(model.hasAssistant)
        #expect(!model.offersSetup)
        #expect(model.scheduledRunsEnabled == false)
        #expect(model.state?.access?.signIns.map(\.providerId) == ["google-calendar"])
    }

    @Test func aRefusedSetupCarriesTheServersSentence() async throws {
        let transport = StubTransport { request in
            request.httpMethod == "POST"
                ? (400, #"{"detail": "Choose gmail's tools one by one."}"#) : (200, Self.offered)
        }
        let model = try Self.model(transport)
        await model.refresh()
        let offer = try #require(model.offer)
        await #expect(throws: AssistantProblem.refused("Choose gmail's tools one by one.")) {
            try await model.setUp(AssistantSetupDraft(offer: offer))
        }
        #expect(model.offersSetup)
    }

    @Test func sourcesLoad() async throws {
        let transport = StubTransport { request in
            request.path == "/api/assistant/sources" ? (200, PersonalAssistantTests.sourcesJSON) : (200, Self.offered)
        }
        let model = try Self.model(transport)
        await model.loadSources()
        #expect(model.sources?.sources.count == 5)
        #expect(model.sourcesProblem == nil)
    }

    @Test func anEditPatchesOnlyWhatChanged() async throws {
        let transport = StubTransport { _ in (200, Self.created) }
        let model = try Self.model(transport)
        await model.refresh()
        let assistant = try #require(model.assistant)
        var edit = AssistantEdit(assistant)
        let before = transport.requests.count
        try await model.save(edit)
        #expect(transport.requests.count == before)

        edit.name = "My assistant"
        try await model.save(edit)
        let request = try #require(transport.requests.last)
        #expect(request.httpMethod == "PATCH")
        #expect(request.path == "/api/assistant")
        #expect(try Self.body(request) == ["name": .string("My assistant")])
    }

    nonisolated static let openLoopsRefusal = """
        {"detail": "1 open loop depends on gmail. Without it your assistant can't check whether it's done.",
         "code": "open_loops",
         "openLoops": [{"id": "loop-1", "text": "Reply to the budget email", "source": "gmail"}]}
        """

    @Test func aSourcesSaveThatOpenLoopsDependOnIsRefusedUntilConfirmed() async throws {
        let transport = StubTransport { request in
            guard request.httpMethod == "PATCH" else { return (200, Self.created) }
            let confirmed = (try? Self.body(request))?["confirmOpenLoops"] == .bool(true)
            return confirmed ? (200, Self.created) : (409, Self.openLoopsRefusal)
        }
        let model = try Self.model(transport)
        await model.refresh()
        var edit = AssistantEdit(try #require(model.assistant))
        edit.name = "My assistant"
        let loop = DependentOpenLoop(id: "loop-1", text: "Reply to the budget email", source: "gmail")
        await #expect(
            throws: AssistantProblem.openLoops(
                "1 open loop depends on gmail. Without it your assistant can't check whether it's done.", [loop])
        ) {
            try await model.save(edit)
        }
        try await model.save(edit, confirmOpenLoops: true)
        let request = try #require(transport.requests.last)
        #expect(try Self.body(request)["confirmOpenLoops"] == .bool(true))
    }

    @Test func aPlain409IsStillARefusal() async throws {
        let transport = StubTransport { request in
            request.httpMethod == "PATCH" ? (409, #"{"detail": "Busy."}"#) : (200, Self.created)
        }
        let model = try Self.model(transport)
        await model.refresh()
        var edit = AssistantEdit(try #require(model.assistant))
        edit.name = "My assistant"
        await #expect(throws: AssistantProblem.refused("Busy.")) { try await model.save(edit) }
    }

    @Test func aNoticeIsHeldUntilDismissedThoughTheServerSendsItOnce() async throws {
        let once = Flag()
        let transport = StubTransport { _ in
            if once.isSet { return (200, Self.created) }
            once.set()
            return (200, Self.withNotice)
        }
        let model = try Self.model(transport)
        await model.refresh()
        await model.refresh()
        #expect(model.notice?.removedSources == ["gmail"])
        model.dismissNotice()
        #expect(model.notice == nil)
    }

    @Test func addBackPostsTheScheduleWithTheZoneAndTheBriefsHour() async throws {
        let transport = StubTransport { request in
            request.httpMethod == "POST" ? (201, Self.created) : (200, Self.withNotice)
        }
        let model = try Self.model(transport)
        await model.refresh()
        let missing = try #require(model.state?.missingSchedules.first)
        try await model.addBack(missing, timeZone: try #require(TimeZone(identifier: "Europe/Paris")), hourLocal: 6)
        let request = try #require(transport.requests.last)
        #expect(request.path == "/api/assistant/schedules")
        #expect(
            try Self.body(request) == [
                "blueprintScheduleId": .string("s-0a1b2c3d"), "timezone": .string("Europe/Paris"),
                "hourLocal": .number(6),
            ])
        #expect(model.state?.missingSchedules.isEmpty == true)
        #expect(model.addingBack.isEmpty)
    }

    @Test func addingBackAWatcherSendsNoHour() async throws {
        let transport = StubTransport { _ in (201, Self.created) }
        let model = try Self.model(transport)
        let watch = try PersonalAssistantTests.decode(BlueprintScheduleSummary.self, PersonalAssistantTests.watchJSON)
        try await model.addBack(watch, timeZone: try #require(TimeZone(identifier: "UTC")))
        #expect(try Self.body(try #require(transport.requests.last))["hourLocal"] == nil)
    }

    @Test func deleteSendsDeleteThenReadsTheOfferAgain() async throws {
        let deleted = Flag()
        let transport = StubTransport { request in
            if request.httpMethod == "DELETE" {
                deleted.set()
                return (204, "")
            }
            return (200, deleted.isSet ? Self.offered : Self.created)
        }
        let model = try Self.model(transport)
        await model.refresh()
        #expect(model.hasAssistant)
        try await model.delete()
        #expect(transport.requests.contains { $0.httpMethod == "DELETE" && $0.path == "/api/assistant" })
        #expect(!model.hasAssistant)
        #expect(model.offersSetup)
    }

    @Test func theMemoryExportIsSavedAsAZip() async throws {
        let transport = StubTransport { request in
            request.path.hasSuffix("/export") ? (200, "PK-zip-bytes") : (200, Self.created)
        }
        let model = try Self.model(transport)
        await model.refresh()
        let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let file = try #require(try await model.exportMemory(directory: directory))
        #expect(transport.requests.last?.path == "/api/memory/spaces/ms-1/export")
        #expect(file.lastPathComponent == "Chief of staff memory.zip")
        #expect(try Data(contentsOf: file) == Data("PK-zip-bytes".utf8))
    }

    @Test func noMemorySpaceMeansNoExport() async throws {
        let json = Self.created.replacingOccurrences(of: #""personalSpaceId": "ms-1","#, with: "")
        let model = try Self.model(StubTransport { _ in (200, json) })
        await model.refresh()
        #expect(try await model.exportMemory() == nil)
    }

    @Test func signInsResolveToConnectorsEvenWhenUnlisted() async throws {
        let transport = StubTransport { request in
            request.path.hasSuffix("/connectors/")
                ? (200, #"{"connectors": [{"provider_id": "google-calendar", "display_name": "Calendar"}]}"#)
                : (200, #"{"connected": false}"#)
        }
        let api = SignedInAPI(
            client: AgentCoreClient(server: try Fixtures.server, transport: transport), sealed: "sealed-value"
        ) {}
        let connectors = ConnectorsModel(
            api: api, consent: ConnectorConsentCallback(server: try Fixtures.server, redirect: Fixtures.redirect))
        await connectors.refresh()
        let found = connectors.connectors(for: ["google-calendar", "example-lms"])
        #expect(found.map(\.displayName) == ["Calendar", "Example Lms"])
    }
}
