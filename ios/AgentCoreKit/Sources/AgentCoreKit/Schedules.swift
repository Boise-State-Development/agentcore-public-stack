import Foundation

/// One of the user's schedules, as `GET /schedules` lists it (camelCase).
///
/// Only `scheduleId` and `label` are required. Every other field is read
/// leniently, so a schedule from a newer server still shows, and one whose
/// cadence this build doesn't know is shown but not edited here.
public struct Schedule: Decodable, Sendable, Equatable, Identifiable {
    public enum Cadence: String, Sendable, CaseIterable {
        case daily
        case weekday
        case weekly
        case interval
    }

    public enum IntervalUnit: String, Sendable, CaseIterable {
        case minutes
        case hours
    }

    public enum State: Equatable, Sendable {
        case active
        case paused
        /// The platform stopped it (`paused_error`), with `stateReason` saying why.
        case stopped
        case other(String)

        /// The server's `state` string; one this build doesn't know is kept as `other`.
        init(wire: String?) {
            switch wire {
            case "active": self = .active
            case "paused": self = .paused
            case "paused_error": self = .stopped
            case let other: self = .other(other ?? "")
            }
        }
    }

    public enum Mode: String, Sendable {
        case standard
        case watch
    }

    /// A run window (`activeHours`): an interval schedule runs only between these
    /// local times, in its `timezone`. `"HH:MM"`, `start` inclusive and `end`
    /// exclusive; an `end` before `start` runs overnight.
    public struct ActiveHours: Sendable, Equatable, Decodable {
        public let start: String
        public let end: String

        public init(start: String, end: String) {
            self.start = start
            self.end = end
        }

        /// Minutes past midnight for `"HH:MM"`, or `nil`.
        public static func minutes(_ hhmm: String) -> Int? {
            let parts = hhmm.split(separator: ":")
            guard parts.count == 2, parts[0].count == 2, parts[1].count == 2,
                let hour = Int(parts[0]), let minute = Int(parts[1]), (0..<24).contains(hour), (0..<60).contains(minute)
            else { return nil }
            return hour * 60 + minute
        }

        /// `"HH:MM"` for minutes past midnight.
        public static func clock(_ minutes: Int) -> String {
            let wrapped = ((minutes % 1440) + 1440) % 1440
            return String(format: "%02d:%02d", wrapped / 60, wrapped % 60)
        }
    }

    public let scheduleId: String
    public let label: String
    public let promptText: String
    /// `nil` for a cadence this build doesn't know.
    public let cadence: Cadence?
    public let hourLocal: Int
    /// 0 is Monday, as the server counts.
    public let weekday: Int?
    public let intervalValue: Int?
    public let intervalUnit: IntervalUnit?
    public let timezone: String
    /// The run window; `nil` runs around the clock. Read only on an interval cadence.
    public let activeHours: ActiveHours?
    public let state: State
    public let stateReason: String?
    public let nextRunAt: Date?
    public let lastRunAt: Date?
    public let lastRunStatus: String?
    public let lastError: String?
    public let assistantId: String?
    /// Set for a schedule that runs in a Shared Project, which is changed from the project.
    public let projectId: String?
    public let mode: Mode
    public let modelId: String?
    public let maxCostPerDay: Double?
    public let spendToday: Double
    public let spendTodayDate: String?
    public let budgetHoldUntil: Date?
    public let standingInstructions: String?
    public let includeHeld: Bool
    public let postToThread: Bool

    public var id: String { scheduleId }

    /// A schedule in a project: paused or deleted here, changed from the project.
    public var isProject: Bool { !(projectId ?? "").isEmpty }

    /// Whether the phone's form can edit it: a personal schedule with a cadence this build knows.
    public var isEditableHere: Bool { !isProject && cadence != nil }

    public init(
        scheduleId: String,
        label: String,
        promptText: String = "",
        cadence: Cadence? = .daily,
        hourLocal: Int = 8,
        weekday: Int? = nil,
        intervalValue: Int? = nil,
        intervalUnit: IntervalUnit? = nil,
        timezone: String = "UTC",
        activeHours: ActiveHours? = nil,
        state: State = .active,
        stateReason: String? = nil,
        nextRunAt: Date? = nil,
        lastRunAt: Date? = nil,
        lastRunStatus: String? = nil,
        lastError: String? = nil,
        assistantId: String? = nil,
        projectId: String? = nil,
        mode: Mode = .standard,
        modelId: String? = nil,
        maxCostPerDay: Double? = nil,
        spendToday: Double = 0,
        spendTodayDate: String? = nil,
        budgetHoldUntil: Date? = nil,
        standingInstructions: String? = nil,
        includeHeld: Bool = false,
        postToThread: Bool = false
    ) {
        self.scheduleId = scheduleId
        self.label = label
        self.promptText = promptText
        self.cadence = cadence
        self.hourLocal = hourLocal
        self.weekday = weekday
        self.intervalValue = intervalValue
        self.intervalUnit = intervalUnit
        self.timezone = timezone
        self.activeHours = activeHours
        self.state = state
        self.stateReason = stateReason
        self.nextRunAt = nextRunAt
        self.lastRunAt = lastRunAt
        self.lastRunStatus = lastRunStatus
        self.lastError = lastError
        self.assistantId = assistantId
        self.projectId = projectId
        self.mode = mode
        self.modelId = modelId
        self.maxCostPerDay = maxCostPerDay
        self.spendToday = spendToday
        self.spendTodayDate = spendTodayDate
        self.budgetHoldUntil = budgetHoldUntil
        self.standingInstructions = standingInstructions
        self.includeHeld = includeHeld
        self.postToThread = postToThread
    }

    private enum CodingKeys: String, CodingKey {
        case scheduleId, label, promptText, cadence, hourLocal, weekday, intervalValue, intervalUnit, timezone
        case state, stateReason, nextRunAt, lastRunAt, lastRunStatus, lastError, assistantId, projectId, mode
        case modelId, maxCostPerDay, spendToday, spendTodayDate, budgetHoldUntil, standingInstructions
        case includeHeld, postToThread, activeHours
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        scheduleId = try c.decode(String.self, forKey: .scheduleId)
        label = try c.decode(String.self, forKey: .label)
        promptText = c.lenient(String.self, forKey: .promptText) ?? ""
        cadence = c.lenient(String.self, forKey: .cadence).flatMap(Cadence.init(rawValue:))
        hourLocal = c.lenient(Int.self, forKey: .hourLocal) ?? 0
        weekday = c.lenient(Int.self, forKey: .weekday)
        intervalValue = c.lenient(Int.self, forKey: .intervalValue)
        intervalUnit = c.lenient(String.self, forKey: .intervalUnit).flatMap(IntervalUnit.init(rawValue:))
        timezone = c.lenient(String.self, forKey: .timezone) ?? "UTC"
        activeHours = c.lenient(ActiveHours.self, forKey: .activeHours).flatMap { window in
            ActiveHours.minutes(window.start) != nil && ActiveHours.minutes(window.end) != nil ? window : nil
        }
        state = State(wire: c.lenient(String.self, forKey: .state))
        stateReason = c.lenient(String.self, forKey: .stateReason)
        nextRunAt = ServerTimestamp.parse(c.lenient(String.self, forKey: .nextRunAt))
        lastRunAt = ServerTimestamp.parse(c.lenient(String.self, forKey: .lastRunAt))
        lastRunStatus = c.lenient(String.self, forKey: .lastRunStatus)
        lastError = c.lenient(String.self, forKey: .lastError)
        assistantId = c.lenient(String.self, forKey: .assistantId)
        projectId = c.lenient(String.self, forKey: .projectId)
        mode = c.lenient(String.self, forKey: .mode).flatMap(Mode.init(rawValue:)) ?? .standard
        modelId = c.lenient(String.self, forKey: .modelId)
        maxCostPerDay = c.lenient(Double.self, forKey: .maxCostPerDay)
        spendToday = c.lenient(Double.self, forKey: .spendToday) ?? 0
        spendTodayDate = c.lenient(String.self, forKey: .spendTodayDate)
        budgetHoldUntil = ServerTimestamp.parse(c.lenient(String.self, forKey: .budgetHoldUntil))
        standingInstructions = c.lenient(String.self, forKey: .standingInstructions)
        includeHeld = c.lenient(Bool.self, forKey: .includeHeld) ?? false
        postToThread = c.lenient(Bool.self, forKey: .postToThread) ?? false
    }
}

/// What this deployment's schedules offer (`features` on `GET /schedules`).
///
/// The web app knows these at build time; this app is built once for every
/// deployment, so it reads them from the list. A server older than the field
/// offers neither, which keeps the form to what every deployment accepts.
public struct ScheduleFeatures: Decodable, Sendable, Equatable {
    /// Watch mode, standing instructions, the morning brief and a daily budget.
    public let watch: Bool
    /// Post to my thread.
    public let postToThread: Bool
    /// What a schedule under 60 minutes gets when it names no budget.
    public let defaultMaxCostPerDay: Double?

    public init(watch: Bool = false, postToThread: Bool = false, defaultMaxCostPerDay: Double? = nil) {
        self.watch = watch
        self.postToThread = postToThread
        self.defaultMaxCostPerDay = defaultMaxCostPerDay
    }

    private enum CodingKeys: String, CodingKey { case watch, postToThread, defaultMaxCostPerDay }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        watch = c.lenient(Bool.self, forKey: .watch) ?? false
        postToThread = c.lenient(Bool.self, forKey: .postToThread) ?? false
        defaultMaxCostPerDay = c.lenient(Double.self, forKey: .defaultMaxCostPerDay)
    }
}

/// `GET /schedules`.
struct ScheduleList: Decodable {
    let schedules: [Schedule]
    let features: ScheduleFeatures

    private enum CodingKeys: String, CodingKey { case schedules, features }

    init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        schedules = c.lenientList(Schedule.self, forKey: .schedules).elements.compactMap { $0 }
        features = c.lenient(ScheduleFeatures.self, forKey: .features) ?? ScheduleFeatures()
    }
}

/// `GET /runs/grant`: whether the account's scheduled runs are on. Only the web
/// app turns them on (a phone's session never becomes the grant's pin).
struct GrantStatus: Decodable {
    let enabled: Bool
}

/// Why a schedule change didn't go through. `refused` carries the server's own
/// sentence ("interval must be at least 15 minutes"), which the form shows as is.
public enum ScheduleProblem: Error, Equatable, Sendable {
    case refused(String)
    case notFound
    case unreachable
    case signedOut
    case failed
}

// MARK: - The form

/// The phone's schedule form: its fields, the checks the server would make,
/// and the request bodies for create and edit.
///
/// The limits are the server's (`apis/app_api/schedules/models.py`,
/// `scheduled_prompts/service.py`), so the server never refuses what the form
/// lets through, and a refusal it sends anyway is shown in its own words.
public struct ScheduleDraft: Equatable, Sendable {
    public static let maxLabel = 200
    public static let maxPrompt = 20_000
    public static let maxInstructions = 2_000
    public static let minIntervalMinutes = 15
    /// An interval under this many minutes needs a daily budget.
    public static let shortIntervalMinutes = 60
    public static let maxBudget: Decimal = 1000

    public enum Issue: Error, Equatable, Sendable {
        case labelMissing
        case labelTooLong
        case promptMissing
        case promptTooLong
        case intervalTooShort
        case instructionsTooLong
        case budgetUnreadable
        case budgetTooLarge
        /// Clearing the budget of a schedule that runs more often than hourly.
        case budgetRequired
        /// A run window that opens and closes at the same time.
        case windowEmpty
    }

    /// "Only run between"'s first offer: waking hours.
    public static let defaultWindow = Schedule.ActiveHours(start: "07:00", end: "22:00")

    public var label: String
    public var promptText: String
    public var cadence: Schedule.Cadence
    public var hourLocal: Int
    public var weekday: Int
    public var intervalValue: Int
    public var intervalUnit: Schedule.IntervalUnit
    public var timezone: String
    public var mode: Schedule.Mode
    public var standingInstructions: String
    public var includeHeld: Bool
    public var postToThread: Bool
    /// "Only run between" (`activeHours`), on an interval cadence.
    public var onlyBetween: Bool
    /// The window's opening and closing, in minutes past local midnight.
    public var activeStart: Int
    public var activeEnd: Int
    /// Dollars a day as typed; empty is none (or, on a new schedule under an
    /// hour, the deployment's default).
    public var budgetText: String
    /// `nil` runs on the default agent.
    public var assistantId: String?

    /// A new schedule: a watcher where the server offers watch mode, else a
    /// plain schedule, every day at 8 AM in the phone's time zone.
    public init(features: ScheduleFeatures, timeZone: TimeZone = .current) {
        label = ""
        promptText = ""
        cadence = .daily
        hourLocal = 8
        weekday = 0
        intervalValue = 30
        intervalUnit = .minutes
        timezone = timeZone.identifier
        mode = features.watch ? .watch : .standard
        standingInstructions = ""
        includeHeld = false
        postToThread = features.postToThread
        onlyBetween = false
        activeStart = Schedule.ActiveHours.minutes(Self.defaultWindow.start) ?? 420
        activeEnd = Schedule.ActiveHours.minutes(Self.defaultWindow.end) ?? 1320
        budgetText = ""
        assistantId = nil
    }

    /// The form for an existing schedule, holding what it has now.
    public init(editing schedule: Schedule) {
        label = schedule.label
        promptText = schedule.promptText
        cadence = schedule.cadence ?? .daily
        hourLocal = schedule.hourLocal
        weekday = schedule.weekday ?? 0
        intervalValue = schedule.intervalValue ?? 30
        intervalUnit = schedule.intervalUnit ?? .minutes
        timezone = schedule.timezone
        mode = schedule.mode
        standingInstructions = schedule.standingInstructions ?? ""
        includeHeld = schedule.includeHeld
        postToThread = schedule.postToThread
        let window = schedule.cadence == .interval ? schedule.activeHours : nil
        onlyBetween = window != nil
        activeStart = Schedule.ActiveHours.minutes((window ?? Self.defaultWindow).start) ?? 420
        activeEnd = Schedule.ActiveHours.minutes((window ?? Self.defaultWindow).end) ?? 1320
        budgetText = schedule.maxCostPerDay.map(Self.dollars) ?? ""
        assistantId = schedule.assistantId
    }

    /// How often it runs, in minutes, for an interval; `nil` otherwise.
    public var intervalMinutes: Int? {
        guard cadence == .interval else { return nil }
        return intervalUnit == .hours ? intervalValue * 60 : intervalValue
    }

    /// The run window the form would save: `nil` when it is off or the cadence isn't an interval.
    public var activeHours: Schedule.ActiveHours? {
        guard cadence == .interval, onlyBetween else { return nil }
        return Schedule.ActiveHours(
            start: Schedule.ActiveHours.clock(activeStart), end: Schedule.ActiveHours.clock(activeEnd))
    }

    /// Whether it runs more often than hourly, so it always has a daily budget.
    public var needsBudget: Bool {
        guard let minutes = intervalMinutes else { return false }
        return minutes < Self.shortIntervalMinutes
    }

    /// The budget as typed, read as dollars. `nil` for none; `.failure` when unreadable.
    public var budget: Result<Decimal?, Issue> {
        var text = budgetText.trimmingCharacters(in: .whitespaces)
        if text.hasPrefix("$") { text.removeFirst() }
        text = text.trimmingCharacters(in: .whitespaces)
        if text.isEmpty { return .success(nil) }
        guard text.allSatisfy({ $0.isNumber || $0 == "." }),
            let value = Decimal(string: text, locale: Locale(identifier: "en_US_POSIX")), value > 0
        else { return .failure(.budgetUnreadable) }
        return value > Self.maxBudget ? .failure(.budgetTooLarge) : .success(value)
    }

    /// What the server would refuse.
    ///
    /// - Parameters:
    ///   - features: what the deployment offers; a budget is checked only where it does.
    ///   - editing: the schedule being edited. Clearing its budget is refused on
    ///     a schedule that runs more often than hourly; on a new one an empty
    ///     budget gets the deployment's default.
    /// - Returns: the problems in the order the form shows them; empty when it can be saved.
    public func issues(features: ScheduleFeatures, editing: Schedule? = nil) -> [Issue] {
        var issues: [Issue] = []
        let label = label.trimmingCharacters(in: .whitespacesAndNewlines)
        if label.isEmpty { issues.append(.labelMissing) }
        if label.count > Self.maxLabel { issues.append(.labelTooLong) }
        let prompt = promptText.trimmingCharacters(in: .whitespacesAndNewlines)
        if prompt.isEmpty { issues.append(.promptMissing) }
        if prompt.count > Self.maxPrompt { issues.append(.promptTooLong) }
        if let minutes = intervalMinutes, minutes < Self.minIntervalMinutes { issues.append(.intervalTooShort) }
        if let window = activeHours, window.start == window.end { issues.append(.windowEmpty) }
        if features.watch, mode == .watch,
            standingInstructions.trimmingCharacters(in: .whitespacesAndNewlines).count > Self.maxInstructions
        {
            issues.append(.instructionsTooLong)
        }
        if features.watch {
            switch budget {
            case .failure(let issue): issues.append(issue)
            case .success(nil) where needsBudget && editing?.maxCostPerDay != nil:
                issues.append(.budgetRequired)
            case .success: break
            }
        }
        return issues
    }

    /// `POST /schedules`. Fields the deployment doesn't offer are left out, so
    /// the request is one every server accepts.
    public func createBody(features: ScheduleFeatures) -> [String: JSONValue] {
        var body: [String: JSONValue] = [
            "label": .string(label.trimmingCharacters(in: .whitespacesAndNewlines)),
            "promptText": .string(promptText.trimmingCharacters(in: .whitespacesAndNewlines)),
        ]
        body.merge(cadenceFields) { _, new in new }
        if let window = activeHours { body["activeHours"] = Self.json(window) }
        if let assistantId { body["assistantId"] = .string(assistantId) }
        guard features.watch else { return body }
        body["mode"] = .string(mode.rawValue)
        if case .success(let value?) = budget { body["maxCostPerDay"] = .number(Self.number(value)) }
        guard mode == .watch else { return body }
        let instructions = standingInstructions.trimmingCharacters(in: .whitespacesAndNewlines)
        if !instructions.isEmpty { body["standingInstructions"] = .string(instructions) }
        if includeHeld { body["includeHeld"] = .bool(true) }
        if features.postToThread, postToThread { body["postToThread"] = .bool(true) }
        return body
    }

    /// `PATCH /schedules/{id}`: only what the user changed, so an edit never
    /// touches what the phone doesn't show (tools, the model, Act without asking).
    /// Empty when nothing changed.
    public func editBody(from schedule: Schedule, features: ScheduleFeatures) -> [String: JSONValue] {
        var body: [String: JSONValue] = [:]
        let label = label.trimmingCharacters(in: .whitespacesAndNewlines)
        if label != schedule.label { body["label"] = .string(label) }
        let prompt = promptText.trimmingCharacters(in: .whitespacesAndNewlines)
        if prompt != schedule.promptText { body["promptText"] = .string(prompt) }
        if cadenceChanged(from: schedule) { body.merge(cadenceFields) { _, new in new } }
        // Sent only when it changed; leaving the interval cadence clears it on the server.
        let storedWindow = schedule.cadence == .interval ? schedule.activeHours : nil
        if cadence == .interval, activeHours != storedWindow {
            body["activeHours"] = activeHours.map(Self.json) ?? .null
        }
        if assistantId != schedule.assistantId {
            if let assistantId {
                body["assistantId"] = .string(assistantId)
            } else {
                body["clearAssistant"] = .bool(true)
            }
        }
        guard features.watch else { return body }
        if mode != schedule.mode { body["mode"] = .string(mode.rawValue) }
        if case .success(let value) = budget, !Self.sameMoney(value, schedule.maxCostPerDay) {
            body["maxCostPerDay"] = value.map { .number(Self.number($0)) } ?? .null
        }
        // Leaving watch mode clears the watcher's switches on the server.
        guard mode == .watch else { return body }
        let instructions = standingInstructions.trimmingCharacters(in: .whitespacesAndNewlines)
        if instructions != (schedule.standingInstructions ?? "") {
            body["standingInstructions"] = .string(instructions)
        }
        if includeHeld != schedule.includeHeld { body["includeHeld"] = .bool(includeHeld) }
        if features.postToThread, postToThread != schedule.postToThread {
            body["postToThread"] = .bool(postToThread)
        }
        return body
    }

    private var cadenceFields: [String: JSONValue] {
        var fields: [String: JSONValue] = [
            "cadence": .string(cadence.rawValue),
            "hourLocal": .number(Double(hourLocal)),
            "timezone": .string(timezone),
        ]
        if cadence == .weekly { fields["weekday"] = .number(Double(weekday)) }
        if cadence == .interval {
            fields["intervalValue"] = .number(Double(intervalValue))
            fields["intervalUnit"] = .string(intervalUnit.rawValue)
        }
        return fields
    }

    private func cadenceChanged(from schedule: Schedule) -> Bool {
        if cadence != schedule.cadence || timezone != schedule.timezone { return true }
        // An interval runs from when it was set, not at an hour, so its hour isn't the user's.
        if cadence != .interval, hourLocal != schedule.hourLocal { return true }
        if cadence == .weekly, weekday != schedule.weekday { return true }
        if cadence == .interval, intervalValue != schedule.intervalValue || intervalUnit != schedule.intervalUnit {
            return true
        }
        return false
    }

    private static func json(_ window: Schedule.ActiveHours) -> JSONValue {
        .object(["start": .string(window.start), "end": .string(window.end)])
    }

    /// "0.50", "12.00": what a budget reads as in the field.
    public static func dollars(_ value: Double) -> String {
        String(format: "%.2f", locale: Locale(identifier: "en_US_POSIX"), value)
    }

    private static func number(_ value: Decimal) -> Double {
        NSDecimalNumber(decimal: value).doubleValue
    }

    /// Equal to the cent: the server answers a budget as a float.
    private static func sameMoney(_ value: Decimal?, _ other: Double?) -> Bool {
        switch (value, other) {
        case (nil, nil): return true
        case (let value?, let other?): return (number(value) * 100).rounded() == (other * 100).rounded()
        default: return false
        }
    }
}

// MARK: - Wording

/// The schedule list's words, kept to the web app's (`schedule-wording.ts`).
public enum ScheduleWording {
    /// 0 is Monday, as the server counts.
    public static let weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

    /// "7:00 AM", "12:00 PM".
    public static func hour(_ hour: Int) -> String {
        switch hour {
        case 0: return "12:00 AM"
        case 1..<12: return "\(hour):00 AM"
        case 12: return "12:00 PM"
        default: return "\(hour - 12):00 PM"
        }
    }

    /// "Every day at 7:00 AM", "Every Monday at 9:00 AM", "Every 30 minutes", "Every hour".
    public static func cadence(
        _ cadence: Schedule.Cadence?, hourLocal: Int, weekday: Int?, intervalValue: Int?,
        intervalUnit: Schedule.IntervalUnit?
    ) -> String {
        let time = hour(hourLocal)
        switch cadence {
        case .daily: return "Every day at \(time)"
        case .weekday: return "Every weekday at \(time)"
        case .weekly:
            let day = weekday.flatMap { weekdays.indices.contains($0) ? weekdays[$0] : nil } ?? "week"
            return "Every \(day) at \(time)"
        case .interval:
            let value = intervalValue ?? 0
            let unit = (intervalUnit ?? .hours).rawValue
            return value == 1 ? "Every \(unit.dropLast())" : "Every \(value) \(unit)"
        case nil: return time
        }
    }

    public static func cadence(of schedule: Schedule) -> String {
        let every = cadence(
            schedule.cadence, hourLocal: schedule.hourLocal, weekday: schedule.weekday,
            intervalValue: schedule.intervalValue, intervalUnit: schedule.intervalUnit)
        guard schedule.cadence == .interval, let window = schedule.activeHours else { return every }
        return "\(every), \(clock(window.start))–\(clock(window.end))"
    }

    /// "07:00" → "7:00 AM", "22:15" → "10:15 PM"; the input unchanged when it isn't `HH:MM`.
    public static func clock(_ hhmm: String) -> String {
        guard let minutes = Schedule.ActiveHours.minutes(hhmm) else { return hhmm }
        let hour = minutes / 60
        let twelve = hour % 12 == 0 ? 12 : hour % 12
        return "\(twelve):" + String(format: "%02d", minutes % 60) + (hour < 12 ? " AM" : " PM")
    }

    /// Why the platform stopped a schedule, as a sentence, or `nil` for a
    /// reason this build doesn't know (the server's `lastError` is shown instead).
    public static func stop(reason: String?) -> String? {
        let stops: [String: String] = [
            "member_removed": "because you’re no longer a member",
            "not_editor": "because you’re no longer an editor",
            "project_archived": "because the project was archived",
            "project_deleted": "because the project was deleted",
            "projects_disabled": "because Projects is switched off",
            "repeated_failures": "after failing several times in a row",
            "reauth_required": "until you turn scheduled runs back on in the web app",
            "oauth_required": "until you reconnect a tool it uses",
            "max_runs_per_day_exceeded": "after reaching its daily run limit",
            "budget": "after reaching its daily budget three days in a row",
        ]
        guard let reason else { return nil }
        if reason == "paused_by_editor" { return "An editor paused your schedule." }
        return stops[reason].map { "Stopped \($0)." }
    }

    /// "$0.12 of $0.50 today", or `nil` with no budget and nothing spent today.
    public static func spend(of schedule: Schedule, today: String) -> String? {
        let spent = schedule.spendTodayDate == today ? schedule.spendToday : 0
        if let budget = schedule.maxCostPerDay {
            return "\(money(spent)) of \(money(budget)) today"
        }
        return spent > 0 ? "\(money(spent)) today" : nil
    }

    /// The schedule's own local day, as the server writes `spendTodayDate`.
    public static func localDay(of schedule: Schedule, now: Date = .now) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: schedule.timezone) ?? .gmt
        let parts = calendar.dateComponents([.year, .month, .day], from: now)
        return String(format: "%04d-%02d-%02d", parts.year ?? 0, parts.month ?? 0, parts.day ?? 0)
    }

    /// "$0.50".
    public static func money(_ value: Double) -> String {
        "$" + ScheduleDraft.dollars(value)
    }
}
