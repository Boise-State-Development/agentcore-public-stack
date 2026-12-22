import Foundation
import Testing

@testable import AgentCoreKit

/// An onboarding store that lives for one test.
@MainActor
final class MemoryOnboardingStore: AssistantOnboardingStore {
    var records: [String: AssistantOnboardingRecord] = [:]

    func record(for server: ServerConfiguration, userId: String) -> AssistantOnboardingRecord {
        records["\(server.baseURL.absoluteString)|\(userId)"] ?? AssistantOnboardingRecord()
    }

    func save(_ record: AssistantOnboardingRecord, for server: ServerConfiguration, userId: String) {
        records["\(server.baseURL.absoluteString)|\(userId)"] = record
    }
}

@MainActor
@Suite("AssistantOnboarding")
struct AssistantOnboardingTests {
    private static let denver = TimeZone(identifier: "America/Denver") ?? .gmt

    private static func state(_ json: String) throws -> AssistantState {
        try JSONDecoder().decode(AssistantState.self, from: Data(json.utf8))
    }

    private static func prompt(
        _ json: String?, record: AssistantOnboardingRecord = AssistantOnboardingRecord(),
        offersNotifications: Bool = false, signedIn: Set<String> = [], timeZone: TimeZone = denver
    ) throws -> AssistantOnboardingPrompt {
        AssistantOnboarding.prompt(
            state: try json.map(Self.state), record: record, offersNotifications: offersNotifications,
            isSignedIn: signedIn.contains, timeZone: timeZone)
    }

    // MARK: The decision

    @Test func nothingIsShownBeforeTheServerAnswersOrWhenNothingIsOffered() throws {
        #expect(try Self.prompt(nil) == .none)
        #expect(try Self.prompt(#"{"schedules": [], "missingSchedules": []}"#) == .none)
    }

    @Test func anOfferOpensTheOnboardingOncePerPhone() throws {
        #expect(try Self.prompt(PersonalAssistantModelTests.offered) == .intro)
        let shown = AssistantOnboardingRecord(introShown: true)
        #expect(try Self.prompt(PersonalAssistantModelTests.offered, record: shown) == .none)
    }

    @Test func anAssistantMadeElsewhereGetsDeviceSetupForWhatNeedsTheUser() throws {
        let prompt = try Self.prompt(PersonalAssistantModelTests.created, offersNotifications: true)
        guard case .deviceSetup(let setup) = prompt else {
            Issue.record("expected device setup, got \(prompt)")
            return
        }
        #expect(setup.name == "Chief of staff")
        #expect(setup.offersNotifications)
        #expect(setup.signIns == ["google-calendar"])
        #expect(setup.scheduledRunsOff)
        #expect(setup.otherTimeZone == nil)
    }

    @Test func aBriefInAnotherTimeZoneIsNamedButNeverTheOnlyReason() throws {
        let tokyo = try #require(TimeZone(identifier: "Asia/Tokyo"))
        let setup = try #require(
            AssistantOnboarding.deviceSetup(
                state: try Self.state(PersonalAssistantModelTests.created), offersNotifications: false,
                isSignedIn: { _ in true }, timeZone: tokyo))
        #expect(setup.otherTimeZone == "America/Denver")
        let quiet = PersonalAssistantModelTests.created.replacingOccurrences(
            of: #""scheduledRunsEnabled": false"#, with: #""scheduledRunsEnabled": true"#)
        #expect(try Self.prompt(quiet, signedIn: ["google-calendar"], timeZone: tokyo) == .none)
    }

    @Test func anAssistantThatNeedsNothingHereShowsNothing() throws {
        let ready = PersonalAssistantModelTests.created.replacingOccurrences(
            of: #""scheduledRunsEnabled": false"#, with: #""scheduledRunsEnabled": null"#)
        #expect(try Self.prompt(ready, signedIn: ["google-calendar"]) == .none)
    }

    @Test func aPhoneAlreadySetUpShowsNothing() throws {
        let done = AssistantOnboardingRecord(introShown: true, deviceSetUp: true)
        #expect(try Self.prompt(PersonalAssistantModelTests.created, record: done, offersNotifications: true) == .none)
    }

    @Test func theNextBriefIsTheActiveBriefsNextRun() throws {
        let state = try Self.state(PersonalAssistantModelTests.created)
        #expect(state.nextBrief == ServerTimestamp.parse("2026-12-09T14:00:00+00:00"))
        let paused = PersonalAssistantModelTests.created.replacingOccurrences(
            of: #""state": "active""#, with: #""state": "paused""#)
        #expect(try Self.state(paused).nextBrief == nil)
    }

    // MARK: What the phone remembers

    @Test func theStoreKeepsARecordPerServerAndUserUnderAHashedKey() throws {
        let suite = "AssistantOnboardingTests.\(UUID().uuidString)"
        let defaults = try #require(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = UserDefaultsAssistantOnboardingStore(defaults: defaults)
        let server = try Fixtures.server
        #expect(store.record(for: server, userId: "user-1") == AssistantOnboardingRecord())

        store.save(AssistantOnboardingRecord(introShown: true), for: server, userId: "user-1")
        #expect(store.record(for: server, userId: "user-1") == AssistantOnboardingRecord(introShown: true))
        #expect(store.record(for: server, userId: "user-2") == AssistantOnboardingRecord())

        let key = UserDefaultsAssistantOnboardingStore.key(for: server, userId: "user-1")
        #expect(key.hasPrefix("assistantOnboarding.\(server.baseURL.absoluteString)."))
        #expect(!key.contains("user-1"))
        #expect(key.split(separator: ".").last?.count == 16)

        store.save(AssistantOnboardingRecord(), for: server, userId: "user-1")
        #expect(defaults.dictionaryRepresentation().keys.allSatisfy { !$0.hasPrefix("assistantOnboarding.") })
    }

    // MARK: The model

    private static func model(
        _ transport: StubTransport, store: MemoryOnboardingStore
    ) throws -> PersonalAssistantModel {
        let server = try Fixtures.server
        let api = SignedInAPI(client: AgentCoreClient(server: server, transport: transport), sealed: "sealed-value") {}
        return PersonalAssistantModel(
            api: api, memory: AssistantOnboardingMemory(store: store, server: server, userId: "user-1"))
    }

    @Test func theModelPromptsNothingBeforeItsFirstRead() throws {
        let model = try Self.model(StubTransport { _ in (200, PersonalAssistantModelTests.offered) }, store: .init())
        #expect(model.onboardingPrompt(offersNotifications: true, isSignedIn: { _ in false }) == .none)
    }

    @Test func showingTheOnboardingIsRemembered() async throws {
        let store = MemoryOnboardingStore()
        let model = try Self.model(StubTransport { _ in (200, PersonalAssistantModelTests.offered) }, store: store)
        await model.refresh()
        #expect(model.onboardingPrompt(offersNotifications: false, isSignedIn: { _ in false }) == .intro)
        model.onboardingShown()
        #expect(model.onboardingPrompt(offersNotifications: false, isSignedIn: { _ in false }) == .none)
        #expect(store.records.values.first == AssistantOnboardingRecord(introShown: true))
    }

    @Test func settingUpOnThePhoneIsItsDeviceSetup() async throws {
        let store = MemoryOnboardingStore()
        let transport = StubTransport { request in
            request.httpMethod == "POST"
                ? (201, PersonalAssistantModelTests.created) : (200, PersonalAssistantModelTests.offered)
        }
        let model = try Self.model(transport, store: store)
        await model.refresh()
        try await model.setUp(AssistantSetupDraft(offer: try #require(model.offer)))
        #expect(store.records.values.first == AssistantOnboardingRecord(introShown: true, deviceSetUp: true))
        #expect(model.onboardingPrompt(offersNotifications: true, isSignedIn: { _ in false }) == .none)
    }

    @Test func anAssistantNeedingNothingIsRecordedWithoutAScreen() async throws {
        let store = MemoryOnboardingStore()
        let ready = PersonalAssistantModelTests.created.replacingOccurrences(
            of: #""scheduledRunsEnabled": false"#, with: #""scheduledRunsEnabled": true"#)
        let model = try Self.model(StubTransport { _ in (200, ready) }, store: store)
        await model.refresh()
        #expect(model.scheduledRunsEnabled == true)
        #expect(model.onboardingPrompt(offersNotifications: false, isSignedIn: { _ in true }) == .none)
        #expect(store.records.values.first?.deviceSetUp == true)
    }

    @Test func deviceSetupShowsOnceThenIsRemembered() async throws {
        let store = MemoryOnboardingStore()
        let model = try Self.model(StubTransport { _ in (200, PersonalAssistantModelTests.created) }, store: store)
        await model.refresh()
        // Every read says whether scheduled runs are on, not only setup's.
        #expect(model.scheduledRunsEnabled == false)
        guard case .deviceSetup = model.onboardingPrompt(offersNotifications: true, isSignedIn: { _ in false }) else {
            Issue.record("expected device setup")
            return
        }
        #expect(store.records.isEmpty)
        model.deviceSetUp()
        #expect(model.onboardingPrompt(offersNotifications: true, isSignedIn: { _ in false }) == .none)
    }

    @Test func deletingForgetsSoANewAssistantIsOnboardedAgain() async throws {
        let store = MemoryOnboardingStore()
        let deleted = Flag()
        let transport = StubTransport { request in
            if request.httpMethod == "DELETE" {
                deleted.set()
                return (204, "")
            }
            return (200, deleted.isSet ? PersonalAssistantModelTests.offered : PersonalAssistantModelTests.created)
        }
        let model = try Self.model(transport, store: store)
        await model.refresh()
        model.onboardingShown()
        model.deviceSetUp()
        try await model.delete()
        #expect(store.records.values.first == AssistantOnboardingRecord())
        #expect(model.onboardingPrompt(offersNotifications: false, isSignedIn: { _ in false }) == .intro)
    }
}
