import Foundation
import Testing

@testable import AgentCoreKit

@Suite("PersonalAssistant")
struct PersonalAssistantTests {
    static let briefJSON = """
        {"id": "s-0a1b2c3d", "role": "brief", "label": "Morning brief", "cadence": "daily", "hourLocal": 8,
         "futureField": {"nested": true}}
        """

    static let watchJSON = """
        {"id": "s-4e5f6a7b", "role": "watch", "label": "Check-in", "cadence": "interval", "intervalValue": 2,
         "intervalUnit": "hours", "activeHours": {"start": "08:00", "end": "18:00"}}
        """

    static let offerJSON = """
        {"blueprintId": "bp-1", "version": 3, "name": "Chief of staff", "emoji": "🗂️",
         "description": "Keeps your week in order.", "aboutPrompt": "What should it know about your work?",
         "modelId": "example.model-v1", "requiredTools": ["web_search"], "recommendedTools": ["calendar"],
         "forbiddenTools": ["gmail::send"], "schedules": [\(briefJSON), \(watchJSON), 7], "colour": "teal"}
        """

    static let assistantJSON = """
        {"assistantId": "ast-1", "blueprintId": "bp-1", "blueprintVersion": 3, "name": "Chief of staff",
         "emoji": "🗂️", "description": "Keeps your week in order.", "aboutUser": "I teach two classes.",
         "aboutPrompt": "What should it know about your work?", "sources": ["calendar", "gmail::read"], "requiredTools": ["web_search"], "modelId": null,
         "personalSpaceId": "ms-1", "createdAt": "2026-12-01T08:00:00+00:00",
         "updatedAt": "2026-12-02T08:00:00.123456+00:00", "kind": "personal"}
        """

    static let scheduleJSON = """
        {"scheduleId": "sp-1", "label": "Chief of staff: brief", "role": "brief", "cadence": "daily",
         "hourLocal": 7, "timezone": "America/Denver", "state": "active",
         "nextRunAt": "2026-12-09T14:00:00+00:00", "customized": true, "followsBlueprint": true, "extra": 1}
        """

    static let stateJSON = """
        {"assistant": \(assistantJSON),
         "notice": {"fromVersion": 2, "toVersion": 3, "removedSources": ["gmail"], "at": "2026-12-02T08:00:00Z"},
         "access": {"modelAvailable": false, "unavailableTools": ["web_search"],
                    "signIns": [{"providerId": "google-calendar", "toolIds": ["calendar"]}, {"toolIds": []}]},
         "schedules": [\(scheduleJSON),
           {"scheduleId": "sp-2", "label": "Chief of staff: check-in", "role": "watch", "cadence": "interval",
            "intervalValue": 30, "intervalUnit": "minutes", "timezone": "America/Denver", "state": "paused_error",
            "customized": false, "followsBlueprint": false},
           {"label": "no id"}],
         "missingSchedules": [\(watchJSON)],
         "somethingNew": [1, 2, 3]}
        """

    static let sourcesJSON = """
        {"blueprintId": "bp-1", "version": 3, "unavailableRequired": [],
         "sources": [
           {"toolId": "web_search", "displayName": "Web search", "required": true, "selected": true,
            "wholeServer": true, "serverTools": []},
           {"toolId": "calendar", "displayName": "Calendar", "requiresOauthProvider": "google-calendar",
            "recommended": true, "selected": false, "wholeServer": true, "serverTools": []},
           {"toolId": "drive", "displayName": "Drive", "requiresOauthProvider": "google-drive",
            "recommended": false, "selected": true, "wholeServer": true, "serverTools": []},
           {"toolId": "gmail", "displayName": "Gmail", "requiresOauthProvider": "google-gmail",
            "wholeServer": false, "selected": false,
            "serverTools": [
              {"name": "Read mail", "ref": "gmail::read", "recommended": true, "selected": true},
              {"name": "Search mail", "ref": "gmail::search", "selected": false},
              {"name": "broken"}
            ]},
           {"displayName": "No id"},
           {"toolId": "github", "displayName": "GitHub", "wholeServer": true, "selected": false,
            "serverTools": [{"name": "List issues", "ref": "github::list_issues", "selected": true}]}
         ],
         "pageInfo": {"next": null}}
        """

    static func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try JSONDecoder().decode(type, from: Data(json.utf8))
    }

    static func sources() throws -> AssistantSources {
        try decode(AssistantSources.self, sourcesJSON)
    }

    static func offer() throws -> AssistantOffer {
        try decode(AssistantOffer.self, offerJSON)
    }

    @Test func anOfferDecodesWithItsSchedulesAndIgnoresUnknownFields() throws {
        let offer = try Self.offer()
        #expect(offer.blueprintId == "bp-1")
        #expect(offer.aboutPrompt == "What should it know about your work?")
        #expect(offer.forbiddenTools == ["gmail::send"])
        // The `7` costs only itself.
        #expect(offer.schedules.map(\.scheduleId) == ["s-0a1b2c3d", "s-4e5f6a7b"])
        #expect(offer.brief?.label == "Morning brief")
        #expect(offer.defaultBriefHour == 8)
        #expect(offer.schedules[1].cadenceText == "Every 2 hours, 8:00 AM–6:00 PM")
    }

    @Test func anOfferWithNoBriefDefaultsToSeven() throws {
        let offer = try Self.decode(AssistantOffer.self, #"{"blueprintId": "bp-2", "schedules": [\#(Self.watchJSON)]}"#)
        #expect(offer.brief == nil)
        #expect(offer.defaultBriefHour == 7)
        #expect(offer.name.isEmpty)
    }

    @Test func theStateDecodesEverySection() throws {
        let state = try Self.decode(AssistantState.self, Self.stateJSON)
        let assistant = try #require(state.assistant)
        #expect(assistant.sources == ["calendar", "gmail::read"])
        #expect(assistant.personalSpaceId == "ms-1")
        #expect(assistant.modelId == nil)
        #expect(assistant.updatedAt != nil)
        #expect(state.offer == nil)
        #expect(
            state.notice
                == AdoptionNotice(fromVersion: 2, toVersion: 3, removedSources: ["gmail"], at: state.notice?.at))
        #expect(state.notice?.at != nil)
        #expect(state.access?.modelAvailable == false)
        #expect(state.access?.signIns == [SourceSignIn(providerId: "google-calendar", toolIds: ["calendar"])])
        #expect(state.schedules.map(\.scheduleId) == ["sp-1", "sp-2"])
        #expect(state.schedules[0].customized)
        #expect(state.schedules[0].role == .brief)
        #expect(state.schedules[0].cadenceText == "Every day at 7:00 AM")
        #expect(state.schedules[1].state == .stopped)
        #expect(!state.schedules[1].followsBlueprint)
        #expect(state.missingSchedules.map(\.role) == [.watch])
        #expect(state.scheduledRunsEnabled == nil)
    }

    @Test func nothingOfferedIsAnEmptyState() throws {
        let state = try Self.decode(AssistantState.self, "{}")
        #expect(state.assistant == nil)
        #expect(state.offer == nil)
        #expect(state.schedules.isEmpty)
    }

    @Test func anAssistantWithoutAnIdIsDroppedNotTheState() throws {
        let state = try Self.decode(
            AssistantState.self,
            #"{"assistant": {"name": "x"}, "offer": \#(Self.offerJSON), "scheduledRunsEnabled": false}"#)
        #expect(state.assistant == nil)
        #expect(state.offer?.name == "Chief of staff")
        #expect(state.scheduledRunsEnabled == false)
    }

    @Test func sourcesDecodeAndSkipBrokenEntries() throws {
        let sources = try Self.sources()
        #expect(sources.sources.map(\.toolId) == ["web_search", "calendar", "drive", "gmail", "github"])
        let gmail = sources.sources[3]
        #expect(!gmail.wholeServer)
        #expect(gmail.serverTools.map(\.ref) == ["gmail::read", "gmail::search"])
        #expect(sources.displayName(of: "gmail::read") == "Gmail: Read mail")
        #expect(sources.displayName(of: "calendar") == "Calendar")
        #expect(sources.displayName(of: "unknown") == "unknown")
    }

    // MARK: - Selection

    @Test func setupPreTicksWhatIsRecommendedAndNeverSendsRequired() throws {
        let sources = try Self.sources()
        let selection = SourceSelection(sources, start: .recommended)
        #expect(selection.refs == ["calendar", "gmail::read"])
        #expect(selection.isOn(sources.sources[0]))
        #expect(!selection.isChanged)
    }

    @Test func settingsTicksWhatIsSelectedAndKeepsAWebPickOfOneTool() throws {
        let sources = try Self.sources()
        let selection = SourceSelection(sources, start: .selected)
        #expect(selection.refs == ["drive", "gmail::read", "github::list_issues"])
        #expect(selection.isPartial(sources.sources[4]))
        #expect(!selection.isOn(sources.sources[4]))
    }

    @Test func requiredCanNotBeUnticked() throws {
        let sources = try Self.sources()
        var selection = SourceSelection(sources, start: .selected)
        selection.set(sources.sources[0], on: false)
        #expect(selection.isOn(sources.sources[0]))
        #expect(!selection.isChanged)
    }

    @Test func tickingAWholeServerReplacesItsSingleTools() throws {
        let sources = try Self.sources()
        var selection = SourceSelection(sources, start: .selected)
        selection.set(sources.sources[4], on: true)
        #expect(selection.refs == ["drive", "gmail::read", "github"])
        #expect(selection.isChanged)
        selection.set(sources.sources[4], on: false)
        #expect(selection.refs == ["drive", "gmail::read"])
    }

    @Test func aServerPickedToolByToolSendsEachRef() throws {
        let sources = try Self.sources()
        let gmail = sources.sources[3]
        var selection = SourceSelection(sources, start: .recommended)
        selection.set(gmail.serverTools[1], of: gmail, on: true)
        #expect(selection.refs == ["calendar", "gmail::read", "gmail::search"])
        selection.set(gmail.serverTools[0], of: gmail, on: false)
        #expect(selection.refs == ["calendar", "gmail::search"])
    }

    @Test func providerIdsFollowTheTicks() throws {
        let sources = try Self.sources()
        var selection = SourceSelection(sources, start: .recommended)
        #expect(selection.providerIds == ["google-calendar", "google-gmail"])
        selection.set(sources.sources[1], on: false)
        #expect(selection.providerIds == ["google-gmail"])
    }

    // MARK: - Drafts

    @Test func theSetupBodyCarriesTheBriefAndTheZone() throws {
        let offer = try Self.offer()
        var draft = AssistantSetupDraft(offer: offer, timeZone: try #require(TimeZone(identifier: "America/Denver")))
        #expect(draft.briefHour == 8)
        draft.aboutUser = "  I teach two classes.  "
        draft.selection = SourceSelection(try Self.sources(), start: .recommended)
        draft.briefHour = 6
        let body = draft.body(for: offer)
        #expect(body["blueprintId"] == .string("bp-1"))
        #expect(body["name"] == .string("Chief of staff"))
        #expect(body["aboutUser"] == .string("I teach two classes."))
        #expect(body["sources"] == .array([.string("calendar"), .string("gmail::read")]))
        #expect(body["timezone"] == .string("America/Denver"))
        #expect(body["brief"] == .object(["hourLocal": .number(6)]))
    }

    @Test func aBlankNameKeepsTheBlueprintsAndNoBriefSendsNoHour() throws {
        let offer = try Self.decode(AssistantOffer.self, #"{"blueprintId": "bp-2", "name": "Helper"}"#)
        var draft = AssistantSetupDraft(offer: offer)
        draft.name = "   "
        let body = draft.body(for: offer)
        #expect(body["name"] == nil)
        #expect(body["brief"] == nil)
        #expect(body["sources"] == .array([]))
    }

    @Test func theSetupChecksTheServersLimits() throws {
        var draft = AssistantSetupDraft(offer: try Self.offer())
        draft.aboutUser = String(repeating: "a", count: 2_001)
        draft.name = String(repeating: "n", count: 101)
        #expect(draft.issues == [.nameTooLong, .aboutTooLong])
    }

    @Test func anEditSendsOnlyWhatChanged() throws {
        let assistant = try Self.decode(PersonalAssistant.self, Self.assistantJSON)
        var edit = AssistantEdit(assistant)
        #expect(edit.body(from: assistant).isEmpty)
        edit.aboutUser = "I teach three classes."
        #expect(edit.body(from: assistant) == ["aboutUser": .string("I teach three classes.")])
        edit.selection = SourceSelection(try Self.sources(), start: .selected)
        #expect(edit.body(from: assistant).count == 1)
        edit.selection?.set(try Self.sources().sources[1], on: true)
        #expect(edit.body(from: assistant)["sources"] != nil)
        edit.name = " Chief of staff "
        #expect(edit.body(from: assistant)["name"] == nil)
    }

    @Test func aBlankNameIsAnIssueOnEdit() throws {
        var edit = AssistantEdit(try Self.decode(PersonalAssistant.self, Self.assistantJSON))
        edit.name = " "
        #expect(edit.issues == [.nameMissing])
    }

    @Test(arguments: [
        ("Chief of staff", "Chief of staff memory.zip"),
        ("", "Assistant memory.zip"),
        ("../../etc", "etc memory.zip"),
    ])
    func exportFileNamesAreSafe(name: String, expected: String) {
        #expect(PersonalAssistantModel.exportFileName(for: name) == expected)
    }
}
