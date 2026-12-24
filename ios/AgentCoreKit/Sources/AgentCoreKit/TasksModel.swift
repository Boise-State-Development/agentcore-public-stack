import Foundation
import Observation
import os

private let logger = Logger(subsystem: "AgentCoreKit", category: "tasks")

extension SignedInAPI {
    func tasks() async throws(AgentCoreClientError) -> [TaskCard] {
        try await call { client, sealed throws(AgentCoreClientError) in try await client.tasks(session: sealed) }
    }

    func addTask(
        prompt: String, scope: String, agentId: String?, fileUploadIds: [String]
    ) async throws(TaskRunProblem) -> TaskCard {
        do {
            return try await client.addTask(
                session: sealed, prompt: prompt, scope: scope, agentId: agentId, fileUploadIds: fileUploadIds)
        } catch {
            if error == .signedOut { onSessionEnded() }
            throw error
        }
    }

    func setTaskDone(_ handoffId: String, _ done: Bool) async throws(AgentCoreClientError) -> TaskCard {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.setTaskDone(session: sealed, handoffId: handoffId, done: done)
        }
    }

    func deleteTask(_ handoffId: String) async throws(AgentCoreClientError) {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.deleteTask(session: sealed, handoffId: handoffId)
        }
    }
}

/// `GET /tasks`, keeping the rows that decode.
struct TaskList: Decodable {
    let tasks: [TaskCard]

    init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        tasks = container.lenientList(TaskCard.self, forKey: .tasks).elements.compactMap(\.self)
    }

    enum CodingKeys: String, CodingKey { case tasks }
}

/// The user's tasks as the list groups them (chief-of-staff-thread.md §9.11).
public struct TaskGroups: Sendable, Equatable {
    /// Started and not marked done: what needs the user first, then what is still working.
    public private(set) var active: [TaskCard] = []
    public private(set) var suggested: [TaskCard] = []
    public private(set) var resolved: [TaskCard] = []

    public init(_ cards: [TaskCard], now: Date = .now) {
        var waiting: [TaskCard] = []
        var ended: [TaskCard] = []
        var moving: [TaskCard] = []
        for card in cards {
            // A suggestion marked done was also put away, so this comes first.
            if card.resolvedAt != nil {
                resolved.append(card)
                continue
            }
            switch card.state(now: now) {
            case .offered: suggested.append(card)
            case .waitingForYou: waiting.append(card)
            case .starting, .working: moving.append(card)
            case .done, .stopped, .other: ended.append(card)
            case .expired, .dismissed: break
            }
        }
        active = waiting + ended + moving
    }
}

/// The Tasks tab: every task across the user's threads, whichever day offered it.
///
/// A task is a thread's task card, so starting one and answering one stay
/// `TodayModel`'s, and what changes here is shown on the thread's card too.
@MainActor
@Observable
public final class TasksModel {
    public private(set) var tasks: [TaskCard] = []
    /// False until the first refresh has answered, successfully or not.
    public private(set) var hasLoaded = false
    /// False when the server has no task list (the route 404s).
    public private(set) var isAvailable = true
    /// The last refresh failed. Tasks already shown stay.
    public private(set) var problem: LoadProblem?
    /// Tasks with a start, done or delete in flight.
    public private(set) var busy: Set<String> = []
    public private(set) var isAdding = false
    public private(set) var addProblem: TaskRunProblem?
    /// The Agents a task can be given to, for a thread with none of its own.
    public private(set) var agents: [MentionableAgent] = []

    /// The files on the task being written.
    public let attachments: AttachmentList

    /// Bumped by every change made here, so a read that began before it is dropped.
    private var revision = 0
    private let api: SignedInAPI
    private let today: TodayModel

    public init(api: SignedInAPI, today: TodayModel) {
        self.api = api
        self.today = today
        self.attachments = AttachmentList(api: api)
    }

    public var hasTasksInFlight: Bool {
        tasks.contains { $0.resolvedAt == nil && $0.state().isInFlight }
    }

    /// The thread a new task goes to: the one Today shows.
    public var thread: StandingThread? { today.thread }

    public func refresh() async {
        let began = revision
        defer { hasLoaded = true }
        do {
            let read = try await api.tasks()
            isAvailable = true
            problem = nil
            if began == revision { tasks = read }
        } catch .notSupported {
            isAvailable = false
            tasks = []
        } catch {
            logger.error("Tasks didn't load: \(String(describing: error), privacy: .public)")
            problem = error == .unreachable ? .unreachable : .serverError
        }
    }

    /// Read the list again while the caller lives, until no task is moving.
    public func follow(every interval: Duration = .seconds(5)) async {
        while hasTasksInFlight, !Task.isCancelled {
            try? await Task.sleep(for: interval)
            guard !Task.isCancelled else { return }
            await refresh()
        }
    }

    public func loadAgents() async {
        guard agents.isEmpty else { return }
        agents = (try? await api.mentionableAgents()) ?? []
    }

    /// Add a task in the user's own words; it starts at once.
    /// - Returns: Whether the server took it; `addProblem` says why it didn't.
    public func add(_ prompt: String, agentId: String? = nil) async -> Bool {
        let text = prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !isAdding, !attachments.isUploading, let thread else { return false }
        isAdding = true
        addProblem = nil
        defer { isAdding = false }
        do {
            let card = try await api.addTask(
                prompt: String(text.prefix(TaskRunDraft.maxPromptLength)), scope: thread.scope, agentId: agentId,
                fileUploadIds: attachments.uploadIds)
            attachments.clear()
            revision += 1
            tasks.removeAll { $0.handoffId == card.handoffId }
            tasks.insert(card, at: 0)
            return true
        } catch {
            addProblem = error
            return false
        }
    }

    public func clearAddProblem() {
        addProblem = nil
    }

    /// Start a suggested task as it was offered.
    /// - Returns: `nil` once it started, else why it didn't.
    public func start(_ card: TaskCard) async -> TaskRunProblem? {
        guard busy.insert(card.handoffId).inserted else { return nil }
        defer { busy.remove(card.handoffId) }
        replace(card.with(status: "open", runClaimedAt: .now))
        guard await today.start(card) else {
            replace(card)
            let problem = today.taskProblems[card.handoffId] ?? .failed
            if problem == .alreadyHandled { await refresh() }
            return problem
        }
        return nil
    }

    /// Run was accepted from the instructions sheet, or an answer was sent: the
    /// task is moving, and `follow` reads where it goes.
    public func moved(_ card: TaskCard) {
        replace(card.state() == .offered ? card.with(status: "open", runClaimedAt: .now) : card.with(status: "running"))
    }

    /// Mark a task done, or undo it.
    /// - Returns: Whether the server took it.
    @discardableResult
    public func setDone(_ card: TaskCard, _ done: Bool) async -> Bool {
        guard busy.insert(card.handoffId).inserted else { return false }
        defer { busy.remove(card.handoffId) }
        do {
            let updated = try await api.setTaskDone(card.handoffId, done)
            replace(updated)
            today.learned(updated)
            return true
        } catch {
            logger.info("Couldn't change a task: \(String(describing: error), privacy: .public)")
            // It moved on somewhere else, or it's gone: show where it stands.
            await refresh()
            return false
        }
    }

    /// Take a task off the list. Its conversation stays; a suggestion is also
    /// put away in its thread.
    /// - Returns: Whether it is gone.
    @discardableResult
    public func delete(_ card: TaskCard) async -> Bool {
        guard busy.insert(card.handoffId).inserted else { return false }
        defer { busy.remove(card.handoffId) }
        do {
            try await api.deleteTask(card.handoffId)
        } catch .notSupported {
            // Already deleted somewhere else.
        } catch {
            logger.info("Couldn't delete a task: \(String(describing: error), privacy: .public)")
            await refresh()
            return false
        }
        revision += 1
        tasks.removeAll { $0.handoffId == card.handoffId }
        if card.state().isOffered { today.learned(card.with(status: "dismissed")) }
        return true
    }

    private func replace(_ card: TaskCard) {
        revision += 1
        guard let index = tasks.firstIndex(where: { $0.handoffId == card.handoffId }) else { return }
        tasks[index] = card
    }
}

extension SessionModel {
    /// The Tasks tab's model for the signed-in session; `nil` when signed out.
    public func makeTasks(today: TodayModel) -> TasksModel? {
        guard case .signedIn = phase, let api = signedInAPI() else { return nil }
        return TasksModel(api: api, today: today)
    }
}
