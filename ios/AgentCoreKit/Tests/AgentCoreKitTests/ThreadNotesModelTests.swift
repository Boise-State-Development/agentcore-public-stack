import Foundation
import Testing

@testable import AgentCoreKit

@MainActor
@Suite("ThreadNotesModel")
struct ThreadNotesModelTests {
    nonisolated static let loopA = """
        {"id": "loop-0123456789ab", "text": "Reply to Sam about the deadline extension",
         "ref": {"source": "gmail", "kind": "mail_thread", "id": "18c2a"},
         "waitingOn": "user", "since": "2026-11-30", "somethingNew": true}
        """
    nonisolated static let loopB = """
        {"id": "loop-ba9876543210", "text": "Jordan owes the room booking",
         "ref": {"source": "gmail", "kind": "mail_thread", "id": "9f0b1"},
         "waitingOn": "other", "since": "2026-12-01", "due": "2026-12-05"}
        """
    nonisolated static let before = """
        {"notes": {"whatLands": ["Thu Dec 3: approved the deploy"], "openLoops": [\(loopA), \(loopB), {"text": "no id"}]},
         "notesVersion": 3, "notesUpdatedAt": null}
        """
    nonisolated static let after = """
        {"notes": {"whatLands": ["Thu Dec 3: approved the deploy",
                                 "Fri Dec 4: Marked done: Reply to Sam about the deadline extension"],
                   "openLoops": [\(loopB)]},
         "notesVersion": 4}
        """

    private func model(done: @escaping @Sendable () -> (Int, String)) throws -> (ThreadNotesModel, StubTransport) {
        let stub = StubTransport { request in
            switch (request.httpMethod ?? "GET", request.path) {
            case ("GET", "/api/threads/default/notes"): return (200, Self.before)
            case ("POST", "/api/threads/default/loops/loop-0123456789ab/done"):
                let (status, body) = done()
                return (status, body)
            default: return (404, "{}")
            }
        }
        let api = SignedInAPI(client: AgentCoreClient(server: try Fixtures.server, transport: stub), sealed: "s") {}
        return (ThreadNotesModel(scope: "default", api: api), stub)
    }

    @Test("notes decode leniently, and a loop without an id is skipped")
    func decodesTheNotesLenientlyAndSkipsALoopItCantClose() async throws {
        let (notes, _) = try model { (200, Self.after) }
        await notes.load()
        #expect(notes.openLoops.map(\.id) == ["loop-0123456789ab", "loop-ba9876543210"])
        #expect(notes.openLoops[1].waitingOn == .other)
        #expect(notes.openLoops[1].due == "2026-12-05")
        #expect(notes.notes?.whatLands == ["Thu Dec 3: approved the deploy"])
    }

    @Test("Done posts the loop's id and takes the notes the server answers with")
    func doneSendsTheLoopsIdAndTakesTheServersNotes() async throws {
        let (notes, stub) = try model { (200, Self.after) }
        await notes.load()
        let loop = try #require(notes.openLoops.first)
        let took = await notes.markDone(loop)
        #expect(took)
        let post = try #require(stub.requests.last)
        #expect(post.httpMethod == "POST")
        #expect(post.path == "/api/threads/default/loops/loop-0123456789ab/done")
        #expect(post.value(forHTTPHeaderField: "Authorization") == "BFF s")
        #expect(notes.openLoops.map(\.id) == ["loop-ba9876543210"])
        #expect(notes.notes?.whatLands.last == "Fri Dec 4: Marked done: Reply to Sam about the deadline extension")
        #expect(notes.closedCount == 1 && notes.doneFailed == nil)
    }

    @Test("a refused Done puts the loop back where it was and says so") func aRefusedDonePutsTheLoopBackWhereItWas()
        async throws
    {
        let (notes, _) = try model { (503, #"{"detail": "Threads are unavailable. Try again."}"#) }
        await notes.load()
        let loop = try #require(notes.openLoops.first)
        let took = await notes.markDone(loop)
        #expect(!took)
        #expect(notes.openLoops.map(\.id) == ["loop-0123456789ab", "loop-ba9876543210"])
        #expect(notes.doneFailed == loop)
        #expect(notes.closedCount == 0)
    }
}
