import Foundation
import Synchronization
import Testing

@testable import AgentCoreKit

@Suite("TaskGroups")
struct TaskGroupsTests {
    private static func card(
        _ id: String, _ status: String = "open", expires: Double = 60, resolved: Bool = false
    )
        -> TaskCard
    {
        let now = Date(timeIntervalSince1970: 1_796_166_000)
        return TaskCard(
            handoffId: id, sessionId: "s", title: id, status: status, expiresAt: now.addingTimeInterval(expires),
            resolvedAt: resolved ? now : nil)
    }

    @Test("what needs the user comes first, and what they put away isn't listed")
    func groups() {
        let groups = TaskGroups(
            [
                Self.card("working", "running"), Self.card("new-done", "done"), Self.card("offered"),
                Self.card("waiting", "needs_input"), Self.card("old-done", "done"),
                Self.card("not-now", "dismissed"), Self.card("expired", expires: -60),
                // A suggestion marked done is dismissed too, and still counts as resolved.
                Self.card("resolved", "dismissed", resolved: true),
            ], now: Date(timeIntervalSince1970: 1_796_166_000))
        #expect(groups.active.map(\.handoffId) == ["waiting", "new-done", "old-done", "working"])
        #expect(groups.suggested.map(\.handoffId) == ["offered"])
        #expect(groups.resolved.map(\.handoffId) == ["resolved"])
    }
}

@MainActor
@Suite("TasksModel")
struct TasksModelTests {
    nonisolated private static func row(_ id: String, _ status: String = "open", extra: String = "") -> String {
        """
        {"handoffId": "\(id)", "sessionId": "t-today", "kind": "suggested", "status": "\(status)", "title": "\(id)",
         "origin": {"source": "user"}\(extra)}
        """
    }

    /// A server with two tasks, where every write answers `writeStatus`.
    private static func model(
        scope: String = "ast-1", writeStatus: Int = 200, listStatus: Int = 200
    ) async throws -> (TasksModel, TodayModel, StubTransport) {
        let stub = StubTransport { request in
            let write = { (body: String) in (writeStatus, writeStatus < 300 ? body : #"{"detail": "no"}"#) }
            switch (request.httpMethod ?? "GET", request.path) {
            case ("GET", "/api/threads"):
                return (200, #"[{"scope": "\#(scope)", "title": "Chief of staff", "currentSessionId": "t-today"}]"#)
            case ("GET", "/api/tasks"):
                return (listStatus, #"{"tasks": [\#(row("hof-1")), \#(row("hof-2", "done")), {"kind": "suggested"}]}"#)
            case ("POST", "/api/tasks"):
                return write(row("hof-3", extra: #", "runClaimedAt": "2026-12-01T15:05:00Z""#))
            case ("POST", "/api/tasks/hof-2/done"):
                return write(row("hof-2", "done", extra: #", "resolvedAt": "2026-12-01T15:05:00Z""#))
            case ("POST", "/api/tasks/hof-2/reopen"):
                return write(row("hof-2", "done"))
            case ("DELETE", _):
                return write("")
            case ("GET", "/api/sessions/t-today/handoffs/hof-1"):
                return (200, row("hof-1", extra: #", "request": "Do it.""#))
            case ("POST", "/api/sessions/t-today/handoffs/hof-1/run"):
                return write(#"{"handoffId": "hof-1", "runId": "run-1", "targetSessionId": "c-9"}"#)
            default:
                return (404, "{}")
            }
        }
        let api = SignedInAPI(
            client: AgentCoreClient(server: try Fixtures.server, transport: stub), sealed: "sealed-value"
        ) {}
        let today = TodayModel(api: api)
        await today.refreshThreads()
        let model = TasksModel(api: api, today: today)
        await model.refresh()
        return (model, today, stub)
    }

    private static func writes(_ stub: StubTransport) -> [String] {
        stub.requests.filter { $0.httpMethod != "GET" }.map { "\($0.httpMethod ?? "") \($0.path)" }
    }

    @Test("the list keeps the rows that decode")
    func list() async throws {
        let (model, _, _) = try await Self.model()
        #expect(model.tasks.map(\.handoffId) == ["hof-1", "hof-2"])
        #expect(model.hasLoaded)
        #expect(model.isAvailable)
        #expect(!model.hasTasksInFlight)
    }

    @Test("a server without a task list says so, and one that failed is a problem")
    func unavailable() async throws {
        let (missing, _, _) = try await Self.model(listStatus: 404)
        #expect(!missing.isAvailable)
        #expect(missing.problem == nil)
        let (failed, _, _) = try await Self.model(listStatus: 503)
        #expect(failed.isAvailable)
        #expect(failed.problem == .serverError)
    }

    @Test("a new task goes to the thread Today shows, and is listed first and moving")
    func add() async throws {
        let (model, _, stub) = try await Self.model()
        #expect(await model.add("  Book a room\n"))
        #expect(model.tasks.map(\.handoffId) == ["hof-3", "hof-1", "hof-2"])
        #expect(model.hasTasksInFlight)
        let body = try #require(stub.requests.last?.httpBody)
        #expect(
            try JSONDecoder().decode([String: String].self, from: body) == ["prompt": "Book a room", "scope": "ast-1"])
    }

    @Test("a refused task says why and adds nothing")
    func addRefused() async throws {
        let (model, _, stub) = try await Self.model(scope: "default", writeStatus: 422)
        #expect(model.thread?.hasOwnAgent == false)
        #expect(await model.add("   ") == false)
        #expect(Self.writes(stub).isEmpty)
        #expect(await model.add("Book a room") == false)
        #expect(model.addProblem == .needsAgent)
        #expect(model.tasks.count == 2)
    }

    @Test("Start runs the card's own Run route, and a refusal puts the offer back")
    func start() async throws {
        let (model, _, stub) = try await Self.model()
        #expect(await model.start(model.tasks[0]) == nil)
        #expect(Self.writes(stub) == ["POST /api/sessions/t-today/handoffs/hof-1/run"])
        #expect(model.tasks[0].state() == .starting)

        let (refused, _, _) = try await Self.model(writeStatus: 500)
        #expect(await refused.start(refused.tasks[0]) == .failed)
        #expect(refused.tasks[0].state() == .offered)
        #expect(refused.busy.isEmpty)
    }

    @Test("done and undo take the server's row")
    func done() async throws {
        let (model, _, stub) = try await Self.model()
        #expect(await model.setDone(model.tasks[1], true))
        #expect(model.tasks[1].resolvedAt != nil)
        #expect(await model.setDone(model.tasks[1], false))
        #expect(model.tasks[1].resolvedAt == nil)
        #expect(Self.writes(stub) == ["POST /api/tasks/hof-2/done", "POST /api/tasks/hof-2/reopen"])
    }

    @Test("a refused change reads the list again")
    func doneRefused() async throws {
        let (model, _, stub) = try await Self.model(writeStatus: 409)
        #expect(await model.setDone(model.tasks[1], true) == false)
        #expect(model.tasks[1].resolvedAt == nil)
        #expect(stub.requests.last?.path == "/api/tasks")
    }

    @Test("delete takes the task off the list, also when it was already gone")
    func delete() async throws {
        let (model, _, stub) = try await Self.model()
        #expect(await model.delete(model.tasks[0]))
        #expect(model.tasks.map(\.handoffId) == ["hof-2"])
        #expect(Self.writes(stub) == ["DELETE /api/tasks/hof-1"])
        let (gone, _, _) = try await Self.model(writeStatus: 404)
        #expect(await gone.delete(gone.tasks[0]))
        #expect(gone.tasks.map(\.handoffId) == ["hof-2"])
        let (working, _, _) = try await Self.model(writeStatus: 409)
        #expect(await working.delete(working.tasks[0]) == false)
        #expect(working.tasks.count == 2)
    }
}
