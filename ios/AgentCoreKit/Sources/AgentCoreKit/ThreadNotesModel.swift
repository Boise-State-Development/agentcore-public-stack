import Foundation
import Observation
import os

private let logger = Logger(subsystem: "AgentCoreKit", category: "thread-notes")

extension SignedInAPI {
    func threadNotes(scope: String) async throws(AgentCoreClientError) -> ThreadNotesSnapshot {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.threadNotes(session: sealed, scope: scope)
        }
    }

    func markLoopDone(scope: String, loopId: String) async throws(AgentCoreClientError) -> ThreadNotesSnapshot {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.markLoopDone(session: sealed, scope: scope, loopId: loopId)
        }
    }
}

/// A thread's notes on the phone (chief-of-staff-thread.md §7.4): read-only,
/// except that an open loop can be marked done (personal-assistants.md §6.4
/// step 3). A Done is optimistic: the loop leaves at once, and comes back where
/// it was, with `doneFailed` set, if the server doesn't take it.
@MainActor
@Observable
public final class ThreadNotesModel: Identifiable {
    public let scope: String
    public private(set) var notes: ThreadNotes?
    public private(set) var isLoading = false
    public private(set) var loadFailed = false
    /// The loop whose Done the server refused, to say so; the view clears it.
    public var doneFailed: OpenLoop?
    /// Bumped when the server took a Done, for the haptic.
    public private(set) var closedCount = 0

    private let api: SignedInAPI
    private var version = -1
    /// Loops marked done whose request hasn't answered, kept out of what is shown.
    private var pending: Set<String> = []

    public init(scope: String, api: SignedInAPI) {
        self.scope = scope
        self.api = api
    }

    /// The open loops as shown: without the ones being marked done.
    public var openLoops: [OpenLoop] {
        notes?.openLoops ?? []
    }

    public func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            apply(try await api.threadNotes(scope: scope), force: true)
            loadFailed = false
        } catch {
            loadFailed = notes == nil
            logger.info("Couldn't read the thread's notes: \(String(describing: error), privacy: .public)")
        }
    }

    /// Mark a loop done.
    /// - Returns: Whether the server took it.
    @discardableResult
    public func markDone(_ loop: OpenLoop) async -> Bool {
        guard let current = notes, !pending.contains(loop.id),
            let index = current.openLoops.firstIndex(where: { $0.id == loop.id })
        else { return false }
        pending.insert(loop.id)
        doneFailed = nil
        notes = current.without(loops: [loop.id])
        do {
            let answer = try await api.markLoopDone(scope: scope, loopId: loop.id)
            pending.remove(loop.id)
            apply(answer, force: false)
            closedCount += 1
            return true
        } catch {
            pending.remove(loop.id)
            logger.info("Couldn't mark a loop done: \(String(describing: error), privacy: .public)")
            if let shown = notes, !shown.openLoops.contains(where: { $0.id == loop.id }) {
                var loops = shown.openLoops
                loops.insert(loop, at: min(index, loops.count))
                notes = ThreadNotes(
                    forTheBrief: shown.forTheBrief, talkedThrough: shown.talkedThrough, whatLands: shown.whatLands,
                    aboutUser: shown.aboutUser, requests: shown.requests, openLoops: loops)
            }
            doneFailed = loop
            return false
        }
    }

    /// The server's notes, unless an older copy than the one shown; a loop still
    /// being marked done stays out.
    private func apply(_ snapshot: ThreadNotesSnapshot, force: Bool) {
        guard force || snapshot.notesVersion >= version else { return }
        version = snapshot.notesVersion
        notes = snapshot.notes.without(loops: pending)
    }
}

extension TodayModel {
    /// The notes of the thread on screen, or `nil` when there is none.
    public func notesModel() -> ThreadNotesModel? {
        thread.map { ThreadNotesModel(scope: $0.scope, api: api) }
    }
}
