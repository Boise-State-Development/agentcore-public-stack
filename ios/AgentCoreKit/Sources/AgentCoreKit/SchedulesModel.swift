import Foundation
import Observation
import os

private let logger = Logger(subsystem: "AgentCoreKit", category: "schedules")

extension SignedInAPI {
    func schedules() async throws(AgentCoreClientError) -> (schedules: [Schedule], features: ScheduleFeatures) {
        try await call { client, sealed throws(AgentCoreClientError) in try await client.schedules(session: sealed) }
    }

    func scheduledRunsOn() async throws(AgentCoreClientError) -> Bool {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.scheduledRunsOn(session: sealed)
        }
    }

    func agents() async throws(AgentCoreClientError) -> [MentionableAgent] {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.mentionableAgents(session: sealed)
        }
    }

    /// A schedule write, ending the session on a `401` like every other call.
    func scheduleWrite<T>(
        _ body: (AgentCoreClient, String) async throws(ScheduleProblem) -> T
    ) async throws(ScheduleProblem) -> T {
        do {
            return try await body(client, sealed)
        } catch {
            if error == .signedOut { onSessionEnded() }
            throw error
        }
    }
}

/// The Schedules tab: the user's schedules, whether their scheduled runs are
/// on, and the changes the phone can make (pause, resume, delete, create, edit).
///
/// The phone never turns scheduled runs on: only a browser session becomes the
/// headless grant's pin (`_resolve_grant`), so with no grant the tab says the
/// web app turns them on, and still lets the user set schedules up.
@MainActor
@Observable
public final class SchedulesModel {
    public private(set) var schedules: [Schedule] = []
    public private(set) var features = ScheduleFeatures()
    /// `nil` until known; `false` when the account has no headless grant.
    public private(set) var scheduledRunsOn: Bool?
    /// False until the first refresh has answered, successfully or not.
    public private(set) var hasLoaded = false
    /// False when the server has scheduled runs off (the routes 404), so the tab hides.
    public private(set) var isAvailable = true
    public private(set) var isRefreshing = false
    /// The last refresh failed. Rows already shown stay.
    public private(set) var problem: LoadProblem?
    /// Schedules with a pause, resume or delete in flight.
    public private(set) var busy: Set<String> = []
    /// The Agents a schedule can run on: the user's own and their pins.
    public private(set) var agents: [MentionableAgent] = []

    let api: SignedInAPI

    public init(api: SignedInAPI) {
        self.api = api
    }

    /// Personal schedules first, then project ones; each group as the server lists it.
    public var personal: [Schedule] { schedules.filter { !$0.isProject } }
    public var inProjects: [Schedule] { schedules.filter(\.isProject) }

    public func refresh() async {
        isRefreshing = true
        defer {
            isRefreshing = false
            hasLoaded = true
        }
        async let grant = grantState()
        do {
            let list = try await api.schedules()
            schedules = list.schedules
            features = list.features
            isAvailable = true
            problem = nil
        } catch .notSupported {
            isAvailable = false
            schedules = []
        } catch {
            logger.error("Schedules didn't load: \(String(describing: error), privacy: .public)")
            problem = Self.problem(error)
        }
        if let known = await grant { scheduledRunsOn = known }
    }

    /// The Agents the form offers, read once per sign-in. Empty on a server without Agents.
    public func loadAgents() async {
        guard agents.isEmpty else { return }
        agents = (try? await api.agents()) ?? []
    }

    /// The form for a new schedule, in the phone's time zone.
    public func newDraft(timeZone: TimeZone = .current) -> ScheduleDraft {
        ScheduleDraft(features: features, timeZone: timeZone)
    }

    /// Create a schedule, or edit `schedule` with only what changed. The list
    /// takes the server's answer, so what it shows is what was saved.
    @discardableResult
    public func save(
        _ draft: ScheduleDraft, editing schedule: Schedule? = nil
    ) async throws(ScheduleProblem)
        -> Schedule
    {
        let features = features
        let saved: Schedule
        if let schedule {
            let body = draft.editBody(from: schedule, features: features)
            guard !body.isEmpty else { return schedule }
            saved = try await api.scheduleWrite { client, sealed throws(ScheduleProblem) in
                try await client.updateSchedule(session: sealed, id: schedule.scheduleId, body: body)
            }
        } else {
            let body = draft.createBody(features: features)
            saved = try await api.scheduleWrite { client, sealed throws(ScheduleProblem) in
                try await client.createSchedule(session: sealed, body: body)
            }
        }
        replace(saved)
        return saved
    }

    /// Pause or resume. `nil` when it went through; the problem otherwise.
    public func setPaused(_ schedule: Schedule, _ paused: Bool) async -> ScheduleProblem? {
        await act(on: schedule) { [api] () async throws(ScheduleProblem) in
            let updated = try await api.scheduleWrite { client, sealed throws(ScheduleProblem) in
                try await client.setSchedulePaused(session: sealed, id: schedule.scheduleId, paused: paused)
            }
            self.replace(updated)
        }
    }

    /// Delete the schedule and its timer. `nil` when it went through (or was already gone).
    public func delete(_ schedule: Schedule) async -> ScheduleProblem? {
        await act(on: schedule) { [api] () async throws(ScheduleProblem) in
            do throws(ScheduleProblem) {
                try await api.scheduleWrite { client, sealed throws(ScheduleProblem) in
                    try await client.deleteSchedule(session: sealed, id: schedule.scheduleId)
                }
            } catch .notFound {
                // Already gone: the list catches up either way.
            }
            self.schedules.removeAll { $0.scheduleId == schedule.scheduleId }
        }
    }

    private func act(
        on schedule: Schedule, _ body: () async throws(ScheduleProblem) -> Void
    ) async -> ScheduleProblem? {
        guard !busy.contains(schedule.scheduleId) else { return nil }
        busy.insert(schedule.scheduleId)
        defer { busy.remove(schedule.scheduleId) }
        do {
            try await body()
            return nil
        } catch {
            if error == .notFound { schedules.removeAll { $0.scheduleId == schedule.scheduleId } }
            return error
        }
    }

    private func replace(_ schedule: Schedule) {
        if let index = schedules.firstIndex(where: { $0.scheduleId == schedule.scheduleId }) {
            schedules[index] = schedule
        } else {
            schedules.insert(schedule, at: 0)
        }
    }

    /// Whether scheduled runs are on; `nil` when that couldn't be read, so a
    /// failed read never shows the "off" banner.
    private func grantState() async -> Bool? {
        do {
            return try await api.scheduledRunsOn()
        } catch {
            return nil
        }
    }

    private static func problem(_ error: AgentCoreClientError) -> LoadProblem {
        switch error {
        case .unreachable: .unreachable
        default: .serverError
        }
    }
}

extension SessionModel {
    /// The Schedules tab's model for the signed-in session; `nil` when signed out.
    public func makeSchedules() -> SchedulesModel? {
        guard case .signedIn = phase, let api = signedInAPI() else { return nil }
        return SchedulesModel(api: api)
    }
}
