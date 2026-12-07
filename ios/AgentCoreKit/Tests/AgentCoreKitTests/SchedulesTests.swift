import Foundation
import Testing

@testable import AgentCoreKit

@Suite("Schedules")
struct SchedulesTests {
    static let watchOn = ScheduleFeatures(watch: true, postToThread: true, defaultMaxCostPerDay: 0.5)
    static let denver = TimeZone(identifier: "America/Denver") ?? .gmt

    static func decode(_ json: String) throws -> Schedule {
        try JSONDecoder().decode(Schedule.self, from: Data(json.utf8))
    }

    static let watcherJSON = """
        {"scheduleId": "s-1", "label": "Morning brief", "promptText": "Check my calendar.",
         "cadence": "daily", "hourLocal": 7, "weekday": null, "intervalValue": null, "intervalUnit": null,
         "timezone": "America/Denver", "state": "active", "stateReason": null,
         "nextRunAt": "2026-12-03T14:00:00+00:00", "lastRunAt": "2026-12-02T14:00:01.5+00:00",
         "assistantId": "agent-1", "projectId": null, "mode": "watch", "modelId": null,
         "maxCostPerDay": 0.5, "spendToday": 0.04, "spendTodayDate": "2026-12-02",
         "standingInstructions": "Never newsletters.", "includeHeld": true, "postToThread": true,
         "enabledTools": ["calendar"], "createdAt": "x", "updatedAt": "y", "somethingNew": {"a": 1}}
        """

    static func watcher() throws -> Schedule { try decode(watcherJSON) }

    // MARK: Decoding

    @Test func decodesAWatcher() throws {
        let schedule = try Self.watcher()
        #expect(schedule.scheduleId == "s-1")
        #expect(schedule.cadence == .daily)
        #expect(schedule.mode == .watch)
        #expect(schedule.state == .active)
        #expect(schedule.nextRunAt != nil)
        #expect(schedule.lastRunAt != nil)
        #expect(schedule.maxCostPerDay == 0.5)
        #expect(schedule.includeHeld)
        #expect(schedule.postToThread)
        #expect(schedule.isEditableHere)
    }

    @Test(arguments: [
        ("active", Schedule.State.active), ("paused", .paused), ("paused_error", .stopped),
        ("archived", .other("archived")),
    ])
    func decodesStates(raw: String, state: Schedule.State) throws {
        let schedule = try Self.decode(#"{"scheduleId": "s", "label": "L", "state": "\#(raw)"}"#)
        #expect(schedule.state == state)
    }

    @Test func aBareScheduleTakesDefaults() throws {
        let schedule = try Self.decode(#"{"scheduleId": "s", "label": "L"}"#)
        #expect(schedule.mode == .standard)
        #expect(schedule.cadence == nil)
        #expect(!schedule.isEditableHere)
        #expect(schedule.spendToday == 0)
    }

    @Test func aProjectScheduleIsNotEditedHere() throws {
        let schedule = try Self.decode(
            #"{"scheduleId": "s", "label": "L", "cadence": "daily", "projectId": "p-1"}"#)
        #expect(schedule.isProject)
        #expect(!schedule.isEditableHere)
    }

    @Test func oneBadScheduleCostsOnlyItself() throws {
        let json = """
            {"schedules": [{"scheduleId": "a", "label": "A"}, {"label": "no id"}, {"scheduleId": "c", "label": "C"}],
             "features": {"watch": true, "postToThread": false, "defaultMaxCostPerDay": 0.5}}
            """
        let list = try JSONDecoder().decode(ScheduleList.self, from: Data(json.utf8))
        #expect(list.schedules.map(\.scheduleId) == ["a", "c"])
        #expect(list.features == ScheduleFeatures(watch: true, postToThread: false, defaultMaxCostPerDay: 0.5))
    }

    @Test func anOlderServerOffersNoWatchFields() throws {
        let list = try JSONDecoder().decode(ScheduleList.self, from: Data(#"{"schedules": []}"#.utf8))
        #expect(list.features == ScheduleFeatures())
    }

    // MARK: The new form

    @Test func aNewFormIsAWatcherWhereOffered() {
        let draft = ScheduleDraft(features: Self.watchOn, timeZone: Self.denver)
        #expect(draft.mode == .watch)
        #expect(draft.postToThread)
        #expect(draft.timezone == "America/Denver")
        #expect(ScheduleDraft(features: ScheduleFeatures(), timeZone: Self.denver).mode == .standard)
    }

    @Test func createSendsAWatcher() {
        var draft = ScheduleDraft(features: Self.watchOn, timeZone: Self.denver)
        draft.label = "  Inbox watcher "
        draft.promptText = "Anything urgent?\n"
        draft.cadence = .interval
        draft.intervalValue = 30
        draft.standingInstructions = " Never newsletters. "
        draft.includeHeld = true
        draft.budgetText = "$0.75"
        draft.assistantId = "agent-1"
        #expect(
            draft.createBody(features: Self.watchOn) == [
                "label": .string("Inbox watcher"), "promptText": .string("Anything urgent?"),
                "cadence": .string("interval"), "hourLocal": .number(8), "timezone": .string("America/Denver"),
                "intervalValue": .number(30), "intervalUnit": .string("minutes"),
                "assistantId": .string("agent-1"), "mode": .string("watch"), "maxCostPerDay": .number(0.75),
                "standingInstructions": .string("Never newsletters."), "includeHeld": .bool(true),
                "postToThread": .bool(true),
            ])
    }

    @Test func createLeavesOutWhatTheServerDoesNotOffer() {
        let features = ScheduleFeatures()
        var draft = ScheduleDraft(features: Self.watchOn, timeZone: Self.denver)
        draft.label = "Weekly"
        draft.promptText = "Summarize."
        draft.cadence = .weekly
        draft.weekday = 4
        draft.standingInstructions = "x"
        draft.budgetText = "1"
        #expect(
            draft.createBody(features: features) == [
                "label": .string("Weekly"), "promptText": .string("Summarize."), "cadence": .string("weekly"),
                "hourLocal": .number(8), "timezone": .string("America/Denver"), "weekday": .number(4),
            ])
    }

    @Test func aStandardScheduleSendsNoWatcherSwitches() {
        var draft = ScheduleDraft(features: Self.watchOn, timeZone: Self.denver)
        draft.label = "Daily"
        draft.promptText = "Go."
        draft.mode = .standard
        draft.includeHeld = true
        let body = draft.createBody(features: Self.watchOn)
        #expect(body["mode"] == .string("standard"))
        #expect(body["includeHeld"] == nil)
        #expect(body["postToThread"] == nil)
        #expect(body["maxCostPerDay"] == nil)
    }

    // MARK: Run window

    static let windowedJSON = """
        {"scheduleId": "s-2", "label": "Inbox watcher", "promptText": "Anything urgent?",
         "cadence": "interval", "hourLocal": 0, "intervalValue": 30, "intervalUnit": "minutes",
         "timezone": "America/Denver", "activeHours": {"start": "07:00", "end": "22:00"}}
        """

    @Test func decodesARunWindow() throws {
        let schedule = try Self.decode(Self.windowedJSON)
        #expect(schedule.activeHours == Schedule.ActiveHours(start: "07:00", end: "22:00"))
        #expect(ScheduleWording.cadence(of: schedule) == "Every 30 minutes, 7:00 AM–10:00 PM")
        let malformed = try Self.decode(#"{"scheduleId": "s", "label": "L", "activeHours": {"start": "7"}}"#)
        #expect(malformed.activeHours == nil)
    }

    @Test func createSendsTheWindowOnlyWhenOn() {
        var draft = ScheduleDraft(features: ScheduleFeatures(), timeZone: Self.denver)
        draft.label = "Watch"
        draft.promptText = "Go."
        draft.cadence = .interval
        #expect(draft.createBody(features: ScheduleFeatures())["activeHours"] == nil)
        draft.onlyBetween = true
        draft.activeStart = 8 * 60
        draft.activeEnd = 20 * 60 + 30
        #expect(
            draft.createBody(features: ScheduleFeatures())["activeHours"]
                == .object(["start": .string("08:00"), "end": .string("20:30")]))
        draft.cadence = .daily
        #expect(draft.createBody(features: ScheduleFeatures())["activeHours"] == nil)
    }

    @Test func aWindowThatOpensAndClosesAtOnceIsRefused() {
        var draft = ScheduleDraft(features: ScheduleFeatures(), timeZone: Self.denver)
        draft.cadence = .interval
        draft.onlyBetween = true
        draft.activeEnd = draft.activeStart
        #expect(draft.issues(features: ScheduleFeatures()).contains(.windowEmpty))
    }

    @Test func anEditKeepsChangesAndClearsTheWindow() throws {
        let schedule = try Self.decode(Self.windowedJSON)
        var draft = ScheduleDraft(editing: schedule)
        #expect(draft.onlyBetween)
        #expect(draft.editBody(from: schedule, features: ScheduleFeatures()).isEmpty)
        draft.activeEnd = 21 * 60
        #expect(
            draft.editBody(from: schedule, features: ScheduleFeatures())
                == ["activeHours": .object(["start": .string("07:00"), "end": .string("21:00")])])
        draft.onlyBetween = false
        #expect(draft.editBody(from: schedule, features: ScheduleFeatures()) == ["activeHours": .null])
    }

    // MARK: Editing

    @Test func anUntouchedEditSendsNothing() throws {
        let schedule = try Self.watcher()
        #expect(ScheduleDraft(editing: schedule).editBody(from: schedule, features: Self.watchOn).isEmpty)
    }

    @Test func anEditSendsOnlyWhatChanged() throws {
        let schedule = try Self.watcher()
        var draft = ScheduleDraft(editing: schedule)
        draft.label = "Brief"
        draft.includeHeld = false
        #expect(
            draft.editBody(from: schedule, features: Self.watchOn) == [
                "label": .string("Brief"), "includeHeld": .bool(false),
            ])
    }

    @Test func aCadenceChangeSendsTheWholeCadence() throws {
        let schedule = try Self.watcher()
        var draft = ScheduleDraft(editing: schedule)
        draft.hourLocal = 6
        #expect(
            draft.editBody(from: schedule, features: Self.watchOn) == [
                "cadence": .string("daily"), "hourLocal": .number(6), "timezone": .string("America/Denver"),
            ])
    }

    @Test func clearingTheAgentAndTheBudgetIsExplicit() throws {
        let schedule = try Self.watcher()
        var draft = ScheduleDraft(editing: schedule)
        draft.assistantId = nil
        draft.budgetText = ""
        #expect(
            draft.editBody(from: schedule, features: Self.watchOn) == [
                "clearAssistant": .bool(true), "maxCostPerDay": .null,
            ])
    }

    @Test func aBudgetSameToTheCentIsUnchanged() throws {
        let schedule = try Self.watcher()
        var draft = ScheduleDraft(editing: schedule)
        #expect(draft.budgetText == "0.50")
        draft.budgetText = "0.5"
        #expect(draft.editBody(from: schedule, features: Self.watchOn).isEmpty)
    }

    @Test func leavingWatchModeSendsOnlyTheMode() throws {
        let schedule = try Self.watcher()
        var draft = ScheduleDraft(editing: schedule)
        draft.mode = .standard
        draft.standingInstructions = ""
        #expect(draft.editBody(from: schedule, features: Self.watchOn) == ["mode": .string("standard")])
    }

    // MARK: Checks

    @Test func aNewFormNeedsANameAndAPrompt() {
        let draft = ScheduleDraft(features: Self.watchOn, timeZone: Self.denver)
        #expect(draft.issues(features: Self.watchOn) == [.labelMissing, .promptMissing])
    }

    @Test(arguments: [(10, Schedule.IntervalUnit.minutes, true), (15, .minutes, false), (1, .hours, false)])
    func theShortestInterval(value: Int, unit: Schedule.IntervalUnit, refused: Bool) {
        var draft = Self.filled()
        draft.cadence = .interval
        draft.intervalValue = value
        draft.intervalUnit = unit
        #expect(draft.issues(features: Self.watchOn).contains(.intervalTooShort) == refused)
    }

    @Test(arguments: [
        ("abc", ScheduleDraft.Issue.budgetUnreadable), ("0", .budgetUnreadable), ("-1", .budgetUnreadable),
        ("1001", .budgetTooLarge),
    ])
    func anUnusableBudget(text: String, issue: ScheduleDraft.Issue) {
        var draft = Self.filled()
        draft.budgetText = text
        #expect(draft.issues(features: Self.watchOn) == [issue])
        #expect(draft.issues(features: ScheduleFeatures()).isEmpty)
    }

    @Test func aShortIntervalCanBeCreatedWithoutABudgetButNotClearedOfOne() throws {
        var draft = Self.filled()
        draft.cadence = .interval
        draft.intervalValue = 30
        #expect(draft.needsBudget)
        #expect(draft.issues(features: Self.watchOn).isEmpty)
        let schedule = try Self.decode(
            """
            {"scheduleId": "s", "label": "L", "promptText": "P", "cadence": "interval", "intervalValue": 30,
             "intervalUnit": "minutes", "mode": "watch", "maxCostPerDay": 0.5}
            """)
        var edit = ScheduleDraft(editing: schedule)
        edit.budgetText = ""
        #expect(edit.issues(features: Self.watchOn, editing: schedule) == [.budgetRequired])
    }

    @Test func longInstructionsAreRefusedOnlyForAWatcher() {
        var draft = Self.filled()
        draft.standingInstructions = String(repeating: "a", count: ScheduleDraft.maxInstructions + 1)
        #expect(draft.issues(features: Self.watchOn) == [.instructionsTooLong])
        draft.mode = .standard
        #expect(draft.issues(features: Self.watchOn).isEmpty)
    }

    static func filled() -> ScheduleDraft {
        var draft = ScheduleDraft(features: watchOn, timeZone: denver)
        draft.label = "Watcher"
        draft.promptText = "Anything new?"
        return draft
    }

    // MARK: Wording and refusals

    @Test(arguments: [
        (Schedule.Cadence.daily, 7, nil as Int?, nil as Int?, nil as Schedule.IntervalUnit?, "Every day at 7:00 AM"),
        (.weekday, 12, nil, nil, nil, "Every weekday at 12:00 PM"),
        (.weekly, 0, 0, nil, nil, "Every Monday at 12:00 AM"),
        (.interval, 0, nil, 30, .minutes, "Every 30 minutes"),
        (.interval, 0, nil, 1, .hours, "Every hour"),
    ])
    func cadenceWording(
        cadence: Schedule.Cadence, hour: Int, weekday: Int?, value: Int?, unit: Schedule.IntervalUnit?,
        expected: String
    ) {
        #expect(
            ScheduleWording.cadence(
                cadence, hourLocal: hour, weekday: weekday, intervalValue: value, intervalUnit: unit)
                == expected)
    }

    @Test func spendCountsOnlyTheScheduleOwnDay() throws {
        let schedule = try Self.watcher()
        #expect(ScheduleWording.spend(of: schedule, today: "2026-12-02") == "$0.04 of $0.50 today")
        #expect(ScheduleWording.spend(of: schedule, today: "2026-12-03") == "$0.00 of $0.50 today")
    }

    @Test func stopReasons() {
        #expect(
            ScheduleWording.stop(reason: "budget") == "Stopped after reaching its daily budget three days in a row.")
        #expect(ScheduleWording.stop(reason: "Paused by user") == nil)
        #expect(ScheduleWording.stop(reason: nil) == nil)
    }

    @Test(arguments: [
        (
            #"{"detail": "This schedule runs in a project. Change or resume it from the project."}"#,
            "This schedule runs in a project. Change or resume it from the project."
        ),
        (
            #"{"detail": [{"type": "value_error", "msg": "Value error, interval must be at least 15 minutes"}]}"#,
            "Interval must be at least 15 minutes"
        ),
        (#"{"detail": []}"#, nil),
        ("not json", nil),
    ])
    func refusalSentences(body: String, expected: String?) {
        #expect(RefusalDetail.sentence(in: Data(body.utf8)) == expected)
    }
}
