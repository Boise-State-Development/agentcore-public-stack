import Foundation
import Observation
import os

private let logger = Logger(subsystem: "AgentCoreKit", category: "today")

extension SignedInAPI {
    func threads() async throws(AgentCoreClientError) -> [StandingThread] {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.threads(session: sealed)
        }
    }

    func threadLink(of conversationId: String) async throws(AgentCoreClientError) -> ThreadSessionLink {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.conversationSettings(session: sealed, conversationId: conversationId).thread
        }
    }

    func markConversationRead(_ conversationId: String) async throws(AgentCoreClientError) {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.markConversationRead(session: sealed, conversationId: conversationId)
        }
    }
}

/// A task card as the app last knew it, over the thread's replay.
struct TaskOverride: Sendable, Equatable {
    let card: TaskCard
    /// Set by the user's own Not now or Run, before the server's replay shows it.
    let optimistic: Bool
}

/// An earlier day of a thread: its own session, read-only.
public struct ThreadDay: Sendable, Equatable, Identifiable {
    public let sessionId: String
    public let transcript: Transcript

    public var id: String { sessionId }

    public init(sessionId: String, transcript: Transcript) {
        self.sessionId = sessionId
        self.transcript = transcript
    }
}

/// The Today tab: the user's standing thread as one text conversation
/// (docs/specs/chief-of-staff-thread.md §5.2, §5.5).
///
/// The server decides whether there is one: `GET /threads` lists the user's
/// threads, and is empty (or 404s) on a deployment without them, so the tab
/// shows only while it lists one. The thread's current day session is a
/// `ChatModel` the user writes in; earlier days are read through each day
/// session's `previousSessionId` as the user scrolls up.
@MainActor
@Observable
public final class TodayModel {
    /// How many earlier days a jump to a post looks through.
    public static let maxDaysBack = 7

    public private(set) var threads: [StandingThread] = []
    public private(set) var hasLoaded = false
    public private(set) var selectedScope: String?
    /// The thread's current day, to read and write in.
    public private(set) var chat: ChatModel?
    /// Earlier days, oldest first.
    public private(set) var earlierDays: [ThreadDay] = []
    public private(set) var isLoadingEarlier = false
    /// There may be an earlier day: unknown days count as possible until read.
    public private(set) var canLoadEarlier = true
    public private(set) var loadEarlierFailed = false
    /// A post to scroll to, set by a push or inbox tap; the view clears it.
    public var focusPostId: String?
    /// Posts that arrived while the thread was open, to animate in.
    public private(set) var arrivedPostIds: Set<String> = []
    /// Bumped once per refresh that brought new posts, for the arrival haptic.
    public private(set) var arrivals = 0

    public let api: SignedInAPI
    private var previousByDay: [String: String?] = [:]
    /// Task cards as the user just changed them or as last read one by one,
    /// over the thread's replay until the next full read (`TaskOverride`).
    private var taskOverrides: [String: TaskOverride] = [:]
    /// Mentionable Agents, read once for the first Start or Run sheet.
    public private(set) var agents: [MentionableAgent]?
    /// Why a card's Start didn't take, shown on the card until the next try.
    public private(set) var taskProblems: [String: TaskRunProblem] = [:]

    public init(api: SignedInAPI) {
        self.api = api
    }

    public var thread: StandingThread? {
        threads.first { $0.scope == selectedScope } ?? threads.first
    }

    /// Threads with something unposted-to the user hasn't opened, for the tab's badge.
    public var unreadCount: Int {
        threads.filter(\.unread).count
    }

    /// Every post loaded, earlier days first.
    public var posts: [ThreadPost] {
        earlierDays.flatMap(\.transcript.threadPosts) + (chat?.transcript?.threadPosts ?? [])
    }

    /// The whole loaded thread in time order: earlier days, then today with the
    /// message being sent and its answer.
    public var entries: [ThreadEntry] {
        let earlier = earlierDays.flatMap {
            ThreadTimeline.entries(messages: $0.transcript.shownMessages, posts: $0.transcript.threadPosts)
        }
        let today = ThreadTimeline.entries(
            messages: chat?.messages ?? [], posts: chat?.transcript?.threadPosts ?? [])
        return earlier + today
    }

    public func sections(calendar: Calendar = .current, now: Date = .now) -> [ThreadDaySection] {
        ThreadTimeline.sections(entries, calendar: calendar, now: now)
    }

    /// Read the thread list. A thread whose current day moved on (the first post
    /// of a new day rotates it) keeps the day on screen as an earlier day.
    public func refreshThreads() async {
        do {
            threads = try await api.threads()
        } catch {
            logger.info("Couldn't read the threads: \(String(describing: error), privacy: .public)")
            hasLoaded = true
            return
        }
        hasLoaded = true
        guard let thread else {
            chat = nil
            earlierDays = []
            return
        }
        selectedScope = thread.scope
        guard let chat else {
            open(thread)
            return
        }
        if chat.conversationId != thread.currentSessionId {
            if let closed = chat.conversationId, let transcript = chat.transcript {
                earlierDays.append(ThreadDay(sessionId: closed, transcript: transcript))
                previousByDay[thread.currentSessionId] = .some(closed)
            }
            self.chat = makeChat(thread)
        }
    }

    /// Show another of the user's threads.
    public func select(scope: String) {
        guard scope != thread?.scope, let next = threads.first(where: { $0.scope == scope }) else { return }
        selectedScope = scope
        open(next)
    }

    /// Read today again; a post that wasn't there before animates in.
    public func refresh() async {
        let before = Set(posts.map(\.postId))
        await refreshThreads()
        guard let chat else { return }
        if chat.transcript == nil {
            await chat.load()
        } else if !chat.isAnswering {
            await chat.refresh()
        }
        settleTaskOverrides()
        let new = Set(posts.map(\.postId)).subtracting(before)
        if !before.isEmpty, !new.isEmpty {
            arrivedPostIds.formUnion(new)
            arrivals += 1
        }
    }

    /// Load the day before the earliest one shown.
    public func loadEarlier() async {
        guard canLoadEarlier, !isLoadingEarlier,
            let oldest = earlierDays.first?.sessionId ?? chat?.conversationId
        else { return }
        isLoadingEarlier = true
        defer { isLoadingEarlier = false }
        do {
            guard let previous = try await previousDay(of: oldest) else {
                canLoadEarlier = false
                return
            }
            let transcript = try await api.transcript(of: previous)
            // A cycle in the links would load forever.
            guard !earlierDays.contains(where: { $0.sessionId == previous }) else {
                canLoadEarlier = false
                return
            }
            earlierDays.insert(ThreadDay(sessionId: previous, transcript: transcript), at: 0)
            loadEarlierFailed = false
        } catch {
            loadEarlierFailed = true
            logger.info("Couldn't load an earlier day: \(String(describing: error), privacy: .public)")
        }
    }

    /// Show a post a push or an inbox row named: its thread, and its day, loaded
    /// back through the earlier days when it isn't today.
    /// - Returns: Whether the post's day is on screen.
    @discardableResult
    public func show(postId: String, inSession sessionId: String) async -> Bool {
        if threads.isEmpty || !hasLoaded {
            await refreshThreads()
        }
        await refresh()
        // The post's day may belong to another of the user's threads.
        if !isLoaded(sessionId), let owner = try? await api.threadLink(of: sessionId).threadScope,
            owner != thread?.scope, threads.contains(where: { $0.scope == owner })
        {
            select(scope: owner)
            await chat?.load()
        }
        var tries = 0
        while !isLoaded(sessionId), canLoadEarlier, tries < Self.maxDaysBack {
            tries += 1
            await loadEarlier()
            if loadEarlierFailed { break }
        }
        if !isLoaded(sessionId), let transcript = try? await api.transcript(of: sessionId) {
            // Not reachable by scrolling up (no links back yet): show its day on its own.
            earlierDays.insert(ThreadDay(sessionId: sessionId, transcript: transcript), at: 0)
        }
        focusPostId = postId
        return isLoaded(sessionId)
    }

    /// The user is looking at the thread: clear its unread dot.
    public func markRead() async {
        guard let thread, thread.unread else { return }
        threads = threads.map {
            $0.scope == thread.scope
                ? StandingThread(
                    scope: $0.scope, title: $0.title, currentSessionId: $0.currentSessionId, day: $0.day,
                    lastPostAt: $0.lastPostAt, unread: false)
                : $0
        }
        do {
            try await api.markConversationRead(thread.currentSessionId)
        } catch {
            logger.info("Couldn't mark the thread read: \(String(describing: error), privacy: .public)")
        }
    }

    /// The run behind a post, read-only: "How I found this".
    public func runTranscript(for post: ThreadPost) -> TranscriptModel? {
        post.runSessionId.map { TranscriptModel(conversationId: $0, source: api) }
    }

    // MARK: - Task cards

    /// Every task card loaded, as the user last saw it change.
    public var taskCards: [TaskCard] {
        let replayed = earlierDays.flatMap(\.transcript.taskCards) + (chat?.transcript?.taskCards ?? [])
        return replayed.map { taskOverrides[$0.handoffId]?.card ?? $0 }
    }

    /// The cards a post offers, in its order, without the ones the user waved off.
    /// A post about a task's run names the card it reports, which is shown on its offer.
    /// A card named by more than one post (its offer, then a wait on its run) shows once,
    /// under the newest of them, where the user is reading and can act on it.
    public func taskCards(for post: ThreadPost, now: Date = .now) -> [TaskCard] {
        guard !post.reportsTask else { return [] }
        let posts = posts
        let later = posts.firstIndex { $0.postId == post.postId }.map { posts[($0 + 1)...] } ?? []
        let namedLater = Set(later.filter { !$0.reportsTask }.flatMap(\.taskIds))
        let cards = taskCards
        return post.taskIds.filter { !namedLater.contains($0) }
            .compactMap { id in cards.first { $0.handoffId == id } }
            .filter { $0.state(now: now) != .dismissed }
    }

    /// The card a `task_started` or `task_result` post is about, when its day is loaded.
    public func reportedTask(for post: ThreadPost) -> TaskCard? {
        guard post.reportsTask, let id = post.taskIds.first else { return nil }
        return taskCards.first { $0.handoffId == id }
    }

    /// A task is starting or working, so its card is worth reading again soon.
    public var hasTasksInFlight: Bool {
        taskCards.contains { $0.state().isInFlight }
    }

    /// Not now: the card goes at once, and comes back if the server refuses.
    /// - Returns: Whether the server took it.
    @discardableResult
    public func dismiss(_ card: TaskCard) async -> Bool {
        let previous = taskOverrides[card.handoffId]
        taskOverrides[card.handoffId] = TaskOverride(card: card.with(status: "dismissed"), optimistic: true)
        do {
            try await api.dismissTaskCard(card.handoffId, in: card.sessionId)
            return true
        } catch {
            logger.info("Couldn't dismiss a task card: \(String(describing: error), privacy: .public)")
            taskOverrides[card.handoffId] = previous
            return false
        }
    }

    /// The post that offered a card, for what the task is about. A day that isn't
    /// loaded is read for it.
    public func offer(of card: TaskCard) async -> ThreadPost? {
        func offering(_ posts: [ThreadPost]) -> ThreadPost? {
            posts.first { !$0.reportsTask && $0.taskIds.contains(card.handoffId) }
        }
        if let post = offering(posts) { return post }
        guard !card.isUsersOwn, !isLoaded(card.sessionId) else { return nil }
        return (try? await api.transcript(of: card.sessionId)).flatMap { offering($0.threadPosts) }
    }

    /// The Run sheet for a card: its full instructions (the replay leaves them
    /// out) and the Agent its hint names, if one matches.
    public func draft(for card: TaskCard) async throws(AgentCoreClientError) -> TaskRunDraft {
        let full = try await api.taskCard(card.handoffId, in: card.sessionId)
        if agents == nil {
            agents = (try? await api.mentionableAgents()) ?? []
        }
        let agent = MentionableAgent.match(hint: full.agentHint, in: agents ?? [])
        return TaskRunDraft(card: full, prompt: full.request, agent: agent)
    }

    /// Run: the card shows Starting at once and follows the server from there.
    /// `agentId` is the Agent the user picked when the hint named none, `note` goes after
    /// the instructions, and `fileUploadIds` are the files on the task's first message.
    public func run(
        _ draft: TaskRunDraft, prompt edited: String, agentId: String? = nil, note: String = "",
        fileUploadIds: [String] = []
    ) async throws(TaskRunProblem) {
        let started = try await api.runTaskCard(
            draft.card.handoffId, in: draft.card.sessionId, agentId: draft.agent?.agentId ?? agentId,
            prompt: draft.promptToSend(edited, note: note), fileUploadIds: fileUploadIds)
        taskProblems[draft.card.handoffId] = nil
        taskOverrides[draft.card.handoffId] = TaskOverride(
            card: draft.card.with(status: "open", runClaimedAt: .now, targetSessionId: started.targetSessionId),
            optimistic: true)
    }

    /// Start, in one tap (§9.9): the card as it was offered, on the Agent its hint
    /// names or the thread's own. It shows Starting at once; a refusal puts the
    /// offer back with why, in `taskProblems`.
    /// - Returns: Whether the task was started.
    @discardableResult
    public func start(_ card: TaskCard) async -> Bool {
        let previous = taskOverrides[card.handoffId]
        taskProblems[card.handoffId] = nil
        taskOverrides[card.handoffId] = TaskOverride(
            card: card.with(status: "open", runClaimedAt: .now), optimistic: true)
        do throws(TaskRunProblem) {
            let draft: TaskRunDraft
            do {
                draft = try await self.draft(for: card)
            } catch {
                throw Self.problem(reading: error)
            }
            try await run(draft, prompt: draft.prompt)
            return true
        } catch {
            taskOverrides[card.handoffId] = previous
            taskProblems[card.handoffId] = error
            return false
        }
    }

    /// Read again each card whose task is still moving. Once one has moved on
    /// (started working, paused or finished), read the thread too: its
    /// "I've started." and its result are posts.
    public func refreshTasksInFlight() async {
        var moved = false
        for card in taskCards where card.state().isInFlight {
            guard let fresh = try? await api.taskCard(card.handoffId, in: card.sessionId) else { continue }
            // A row that still shows `open` hasn't caught up with this Run yet.
            if fresh.status == "open" && fresh.runClaimedAt == nil { continue }
            moved = moved || fresh.state() != card.state()
            taskOverrides[card.handoffId] = TaskOverride(card: fresh, optimistic: false)
        }
        if moved {
            await refresh()
        }
    }

    /// Follow moving tasks while the caller lives, until none is moving: soon at
    /// first (a task just started says so within seconds), easing out to every `interval`.
    public func followTasks(first: Duration = .seconds(3), every interval: Duration = .seconds(10)) async {
        var wait = min(first, interval)
        while hasTasksInFlight, !Task.isCancelled {
            try? await Task.sleep(for: wait)
            guard !Task.isCancelled else { return }
            await refreshTasksInFlight()
            wait = min(interval, wait + .seconds(2))
        }
    }

    /// Why a card couldn't be read for Start, in the Run route's terms.
    private static func problem(reading error: AgentCoreClientError) -> TaskRunProblem {
        switch error {
        case .unreachable: .unreachable
        case .unauthorized: .signedOut
        case .notSupported, .rejected: .unavailable
        default: .failed
        }
    }

    /// The task's own conversation, to read and write in.
    public func taskChat(for card: TaskCard) -> ChatModel? {
        card.targetSessionId.map { ChatModel(conversationId: $0, title: card.title, source: api) }
    }

    /// An answer was sent for a waiting task: its card shows Working at once, and
    /// the follow loop reads where the task went from there.
    public func answered(_ card: TaskCard) {
        taskOverrides[card.handoffId] = TaskOverride(card: card.with(status: "running"), optimistic: true)
    }

    /// A card changed in the task list, which reads the same rows: show it here too.
    func learned(_ card: TaskCard) {
        taskOverrides[card.handoffId] = TaskOverride(card: card, optimistic: false)
    }

    /// After a full read, keep only what the replay hasn't caught up with: the
    /// user's own change while today's row still reads as it did when they acted
    /// (offered, or waiting on them), and anything learned about a card from an
    /// earlier day, whose replay is never read again.
    private func settleTaskOverrides() {
        let today = chat?.transcript?.taskCards ?? []
        taskOverrides = taskOverrides.filter { id, override in
            guard let row = today.first(where: { $0.handoffId == id }) else { return true }
            guard override.optimistic else { return false }
            return row.state() == .offered || row.state() == .waitingForYou
        }
    }

    // MARK: - Private

    private func open(_ thread: StandingThread) {
        earlierDays = []
        taskOverrides = [:]
        canLoadEarlier = true
        loadEarlierFailed = false
        arrivedPostIds = []
        chat = makeChat(thread)
    }

    private func makeChat(_ thread: StandingThread) -> ChatModel {
        ChatModel(conversationId: thread.currentSessionId, title: thread.title, source: api)
    }

    private func isLoaded(_ sessionId: String) -> Bool {
        chat?.conversationId == sessionId || earlierDays.contains { $0.sessionId == sessionId }
    }

    /// The day before `sessionId`, from its metadata; remembered once read.
    private func previousDay(of sessionId: String) async throws(AgentCoreClientError) -> String? {
        if let known = previousByDay[sessionId] { return known }
        let previous: String?
        do {
            previous = try await api.threadLink(of: sessionId).previousSessionId
        } catch .notSupported {
            previous = nil
        }
        previousByDay[sessionId] = .some(previous)
        return previous
    }
}

extension SessionModel {
    /// The Today tab's model for whoever is signed in, or `nil` when nobody is.
    public func makeToday() -> TodayModel? {
        guard case .signedIn = phase, let api = signedInAPI() else { return nil }
        return TodayModel(api: api)
    }
}
