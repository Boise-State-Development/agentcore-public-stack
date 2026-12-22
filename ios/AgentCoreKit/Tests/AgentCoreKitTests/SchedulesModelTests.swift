import Foundation
import Synchronization
import Testing

@testable import AgentCoreKit

@MainActor
@Suite("SchedulesModel")
struct SchedulesModelTests {
    private final class EndedCounter {
        var count = 0
    }

    nonisolated static let list = """
        {"schedules": [
          \(SchedulesTests.watcherJSON),
          {"scheduleId": "s-2", "label": "Lab summary", "cadence": "weekly", "weekday": 4, "hourLocal": 16,
           "timezone": "America/Denver", "state": "active", "projectId": "p-1"}
        ], "features": {"watch": true, "postToThread": true, "defaultMaxCostPerDay": 0.5}}
        """

    private static func model(
        _ transport: StubTransport, ended: EndedCounter = EndedCounter()
    ) throws
        -> SchedulesModel
    {
        let api = SignedInAPI(
            client: AgentCoreClient(server: try Fixtures.server, transport: transport), sealed: "sealed-value"
        ) {
            ended.count += 1
        }
        return SchedulesModel(api: api)
    }

    private static func body(_ request: URLRequest) throws -> [String: JSONValue] {
        try JSONDecoder().decode([String: JSONValue].self, from: try #require(request.httpBody))
    }

    /// A server with the list, the grant, and each write answering `status`.
    private static func server(grant: String = #"{"enabled": true}"#, writeStatus: Int = 200) -> StubTransport {
        StubTransport { request in
            switch (request.httpMethod ?? "GET", request.path) {
            case ("GET", "/api/schedules"): return (200, list)
            case ("GET", "/api/runs/grant"): return (200, grant)
            case ("DELETE", _): return (writeStatus == 200 ? 204 : writeStatus, "")
            default:
                guard writeStatus == 200 else {
                    return (writeStatus, #"{"detail": "interval must be at least 15 minutes"}"#)
                }
                let paused = request.path.hasSuffix("/pause")
                return (
                    200,
                    SchedulesTests.watcherJSON.replacingOccurrences(
                        of: #""state": "active""#, with: paused ? #""state": "paused""# : #""state": "active""#)
                )
            }
        }
    }

    @Test func refreshReadsTheListFeaturesAndGrant() async throws {
        let model = try Self.model(Self.server())
        await model.refresh()
        #expect(model.hasLoaded)
        #expect(model.isAvailable)
        #expect(model.personal.map(\.scheduleId) == ["s-1"])
        #expect(model.inProjects.map(\.scheduleId) == ["s-2"])
        #expect(model.features.watch)
        #expect(model.scheduledRunsOn == true)
    }

    @Test func noGrantSaysScheduledRunsAreOff() async throws {
        let model = try Self.model(Self.server(grant: #"{"enabled": false}"#))
        await model.refresh()
        #expect(model.scheduledRunsOn == false)
    }

    @Test func anUnreadableGrantNeverSaysOff() async throws {
        let transport = StubTransport { request in
            request.path == "/api/runs/grant" ? (500, "") : (200, Self.list)
        }
        let model = try Self.model(transport)
        await model.refresh()
        #expect(model.scheduledRunsOn == nil)
    }

    @Test func aServerWithoutSchedulesHidesTheTab() async throws {
        let model = try Self.model(StubTransport { _ in (404, #"{"detail": "Not found"}"#) })
        await model.refresh()
        #expect(!model.isAvailable)
        #expect(model.problem == nil)
    }

    @Test func createPostsTheFormAndListsTheAnswer() async throws {
        let transport = StubTransport { request in
            request.httpMethod == "POST" ? (201, SchedulesTests.watcherJSON) : (200, #"{"schedules": []}"#)
        }
        let model = try Self.model(transport)
        await model.refresh()
        var draft = SchedulesTests.filled()
        draft.cadence = .daily
        let saved = try await model.save(draft)
        let request = try #require(transport.requests.last)
        #expect(request.httpMethod == "POST")
        #expect(request.path == "/api/schedules")
        #expect(request.value(forHTTPHeaderField: "Authorization") == "BFF sealed-value")
        #expect(try Self.body(request)["label"] == .string("Watcher"))
        #expect(model.schedules == [saved])
    }

    @Test func anEditPatchesOnlyWhatChanged() async throws {
        let transport = Self.server()
        let model = try Self.model(transport)
        await model.refresh()
        let schedule = try #require(model.personal.first)
        var draft = ScheduleDraft(editing: schedule)
        draft.label = "Brief"
        try await model.save(draft, editing: schedule)
        let request = try #require(transport.requests.last)
        #expect(request.httpMethod == "PATCH")
        #expect(request.path == "/api/schedules/s-1")
        #expect(try Self.body(request) == ["label": .string("Brief")])
    }

    @Test func anUnchangedEditSendsNothing() async throws {
        let transport = Self.server()
        let model = try Self.model(transport)
        await model.refresh()
        let schedule = try #require(model.personal.first)
        let count = transport.requests.count
        try await model.save(ScheduleDraft(editing: schedule), editing: schedule)
        #expect(transport.requests.count == count)
    }

    @Test func aRefusalCarriesTheServerSentence() async throws {
        let model = try Self.model(Self.server(writeStatus: 422))
        await model.refresh()
        await #expect(throws: ScheduleProblem.refused("interval must be at least 15 minutes")) {
            try await model.save(SchedulesTests.filled())
        }
    }

    @Test func pauseTakesTheServerAnswer() async throws {
        let transport = Self.server()
        let model = try Self.model(transport)
        await model.refresh()
        let schedule = try #require(model.personal.first)
        let problem = await model.setPaused(schedule, true)
        #expect(problem == nil)
        #expect(transport.requests.last?.path == "/api/schedules/s-1/pause")
        #expect(model.personal.first?.state == .paused)
        #expect(model.busy.isEmpty)
    }

    @Test func deleteRemovesTheRow() async throws {
        let transport = Self.server()
        let model = try Self.model(transport)
        await model.refresh()
        let schedule = try #require(model.personal.first)
        #expect(await model.delete(schedule) == nil)
        #expect(transport.requests.last?.httpMethod == "DELETE")
        #expect(model.personal.isEmpty)
    }

    @Test func aScheduleAlreadyGoneLeavesTheList() async throws {
        let model = try Self.model(Self.server(writeStatus: 404))
        await model.refresh()
        let schedule = try #require(model.personal.first)
        #expect(await model.delete(schedule) == nil)
        #expect(model.personal.isEmpty)
    }

    @Test func aSignedOutWriteEndsTheSession() async throws {
        let ended = EndedCounter()
        let model = try Self.model(Self.server(writeStatus: 401), ended: ended)
        await model.refresh()
        let schedule = try #require(model.personal.first)
        #expect(await model.setPaused(schedule, true) == .signedOut)
        #expect(ended.count == 1)
    }
}
