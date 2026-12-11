import Foundation
import Observation
import os

private let logger = Logger(subsystem: "AgentCoreKit", category: "assistant")

extension SignedInAPI {
    func assistantState() async throws(AgentCoreClientError) -> AssistantState {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.assistantState(session: sealed)
        }
    }

    func assistantSources() async throws(AgentCoreClientError) -> AssistantSources {
        try await call { client, sealed throws(AgentCoreClientError) in
            try await client.assistantSources(session: sealed)
        }
    }

    /// An `/assistant` write, ending the session on a `401` like every other call.
    func assistantWrite<T>(
        _ body: (AgentCoreClient, String) async throws(AssistantProblem) -> T
    ) async throws(AssistantProblem) -> T {
        do {
            return try await body(client, sealed)
        } catch {
            if error == .signedOut { onSessionEnded() }
            throw error
        }
    }
}

/// The user's personal assistant (docs/specs/personal-assistants.md §8, §8.1):
/// the offer the Today tab turns into Create a personal assistant, the
/// onboarding and what this phone remembers of it, and the settings (name,
/// about you, sources, schedules, Delete).
///
/// `GET /assistant` 404s while the server has personal assistants off, which
/// reads as nothing offered, never as an error.
@MainActor
@Observable
public final class PersonalAssistantModel {
    public private(set) var state: AssistantState?
    /// False until the first read has answered, successfully or not.
    public private(set) var hasLoaded = false
    /// False when the server has personal assistants off (the routes 404).
    public private(set) var isAvailable = true
    /// The last read failed. What was shown stays.
    public private(set) var problem: LoadProblem?
    /// The Sources screen's list, read when a screen opens it.
    public private(set) var sources: AssistantSources?
    public private(set) var sourcesProblem: LoadProblem?
    /// An adoption the server reported, held until the user has seen it: the
    /// server sends it only once.
    public private(set) var notice: AdoptionNotice?
    /// The last answer about scheduled runs: `false` means they need turning on
    /// in the web app, `nil` that the server couldn't tell.
    public private(set) var scheduledRunsEnabled: Bool?
    /// Missing schedules with an Add it back in flight, by id.
    public private(set) var addingBack: Set<String> = []

    let api: SignedInAPI
    /// What this phone has shown this user; `nil` (a preview, a test) prompts nothing.
    private let memory: AssistantOnboardingMemory?

    public init(api: SignedInAPI, memory: AssistantOnboardingMemory? = nil) {
        self.api = api
        self.memory = memory
    }

    public var assistant: PersonalAssistant? { state?.assistant }
    public var offer: AssistantOffer? { state?.offer }

    /// Offer Set up your assistant: a blueprint is offered and there's no assistant yet.
    public var offersSetup: Bool { assistant == nil && offer != nil }

    public var hasAssistant: Bool { assistant != nil }

    /// What to show after sign-in (§8.1): the onboarding once per phone while a
    /// blueprint is offered, or device setup for an assistant made somewhere
    /// else. An assistant that needs nothing from the user here is recorded as
    /// set up on this phone and shows nothing.
    public func onboardingPrompt(
        offersNotifications: Bool, isSignedIn: (String) -> Bool, timeZone: TimeZone = .current
    ) -> AssistantOnboardingPrompt {
        guard hasLoaded, let memory else { return .none }
        let prompt = AssistantOnboarding.prompt(
            state: state, record: memory.record, offersNotifications: offersNotifications, isSignedIn: isSignedIn,
            timeZone: timeZone)
        if prompt == .none, hasAssistant {
            memory.update { $0.deviceSetUp = true }
        }
        return prompt
    }

    /// The onboarding was put in front of the user on this phone.
    public func onboardingShown() {
        memory?.update { $0.introShown = true }
    }

    /// The device-setup screen was shown, so it isn't again.
    public func deviceSetUp() {
        memory?.update { $0.deviceSetUp = true }
    }

    public func refresh() async {
        defer { hasLoaded = true }
        do {
            apply(try await api.assistantState())
            isAvailable = true
            problem = nil
        } catch .notSupported {
            isAvailable = false
            state = nil
            problem = nil
        } catch {
            logger.info("Couldn't read the assistant: \(String(describing: error), privacy: .public)")
            problem = error == .unreachable ? .unreachable : .serverError
        }
    }

    /// Read the Sources screen's list again.
    public func loadSources() async {
        do {
            sources = try await api.assistantSources()
            sourcesProblem = nil
        } catch .notSupported {
            sourcesProblem = .notFound
        } catch {
            sourcesProblem = error == .unreachable ? .unreachable : .serverError
        }
    }

    /// `POST /assistant`. The answer replaces the state, so the Today tab moves
    /// from the offer to the assistant.
    public func setUp(_ draft: AssistantSetupDraft) async throws(AssistantProblem) {
        guard let offer else { throw .notFound }
        let body = draft.body(for: offer)
        let answer = try await api.assistantWrite { client, sealed throws(AssistantProblem) in
            try await client.setUpAssistant(session: sealed, body: body)
        }
        apply(answer)
        // Setup's last screen is this phone's device setup.
        memory?.update {
            $0.introShown = true
            $0.deviceSetUp = true
        }
    }

    /// `PATCH /assistant` with only what changed; nothing at all when nothing did.
    /// `confirmOpenLoops` goes ahead with a sources change that a first save was
    /// refused for (`AssistantProblem.openLoops`).
    public func save(_ edit: AssistantEdit, confirmOpenLoops: Bool = false) async throws(AssistantProblem) {
        guard let assistant else { throw .notFound }
        var body = edit.body(from: assistant)
        guard !body.isEmpty else { return }
        if confirmOpenLoops { body["confirmOpenLoops"] = .bool(true) }
        let answer = try await api.assistantWrite { client, sealed throws(AssistantProblem) in
            try await client.updateAssistant(session: sealed, body: body)
        }
        apply(answer)
        if body["sources"] != nil { sources = nil }
    }

    /// Add one of the blueprint's schedules back, in the phone's time zone; a
    /// brief at `hourLocal` (its blueprint hour when not given).
    public func addBack(
        _ schedule: BlueprintScheduleSummary, timeZone: TimeZone = .current, hourLocal: Int? = nil
    ) async throws(AssistantProblem) {
        guard let id = schedule.scheduleId else { throw .notFound }
        guard !addingBack.contains(id) else { return }
        addingBack.insert(id)
        defer { addingBack.remove(id) }
        var body: [String: JSONValue] = [
            "blueprintScheduleId": .string(id),
            "timezone": .string(timeZone.identifier),
        ]
        if schedule.role == .brief, let hour = hourLocal ?? schedule.hourLocal {
            body["hourLocal"] = .number(Double(hour))
        }
        let answer = try await api.assistantWrite { client, sealed throws(AssistantProblem) in
            try await client.addAssistantSchedule(session: sealed, body: body)
        }
        apply(answer)
    }

    /// `DELETE /assistant`, then read again: the offer comes back, so the user
    /// can set one up anew.
    public func delete() async throws(AssistantProblem) {
        do throws(AssistantProblem) {
            try await api.assistantWrite { client, sealed throws(AssistantProblem) in
                try await client.deleteAssistant(session: sealed)
            }
        } catch .notFound {
            // Already gone.
        }
        state = nil
        sources = nil
        notice = nil
        scheduledRunsEnabled = nil
        // A new assistant gets its own onboarding.
        memory?.clear()
        await refresh()
    }

    /// The assistant's memory as a zip file the share sheet can hand on.
    /// `nil` when the assistant has no memory space.
    public func exportMemory(
        directory: URL = FileManager.default.temporaryDirectory
    ) async throws(AssistantProblem)
        -> URL?
    {
        guard let spaceId = assistant?.personalSpaceId else { return nil }
        let data = try await api.assistantWrite { client, sealed throws(AssistantProblem) in
            try await client.exportMemorySpace(session: sealed, spaceId: spaceId)
        }
        let folder = directory.appending(path: UUID().uuidString, directoryHint: .isDirectory)
        let file = folder.appending(path: Self.exportFileName(for: assistant?.name), directoryHint: .notDirectory)
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try data.write(to: file, options: .atomic)
        } catch {
            logger.error("Couldn't save the memory export")
            throw .failed
        }
        return file
    }

    /// The user has seen the adoption notice.
    public func dismissNotice() {
        notice = nil
    }

    /// "Chief of staff memory.zip"; letters, digits, spaces and dashes only.
    nonisolated static func exportFileName(for name: String?) -> String {
        let kept = (name ?? "").unicodeScalars.filter {
            CharacterSet.alphanumerics.contains($0) || $0 == " " || $0 == "-"
        }
        let base = String(String.UnicodeScalarView(kept)).trimmingCharacters(in: .whitespaces)
        return base.isEmpty ? "Assistant memory.zip" : "\(base.prefix(60)) memory.zip"
    }

    private func apply(_ answer: AssistantState) {
        state = answer
        scheduledRunsEnabled = answer.scheduledRunsEnabled
        if let notice = answer.notice { self.notice = notice }
    }
}

extension ConnectorsModel {
    /// The connectors behind `providerIds`, in that order: the listed one where
    /// the user can see it, else one named from its id, so a sign-in the
    /// assistant needs is never silently left out.
    public func connectors(for providerIds: [String]) -> [Connector] {
        providerIds.map { id in
            connectors.first { $0.providerId == id }
                ?? Connector(providerId: id, displayName: Connector.titleCased(id), providerType: "custom")
        }
    }
}

extension SessionModel {
    /// The personal assistant's model for the signed-in session; `nil` when signed out.
    public func makePersonalAssistant(
        onboarding: any AssistantOnboardingStore = UserDefaultsAssistantOnboardingStore()
    ) -> PersonalAssistantModel? {
        guard case .signedIn(let user) = phase, let server, let api = signedInAPI() else { return nil }
        return PersonalAssistantModel(
            api: api, memory: AssistantOnboardingMemory(store: onboarding, server: server, userId: user.userId))
    }
}
