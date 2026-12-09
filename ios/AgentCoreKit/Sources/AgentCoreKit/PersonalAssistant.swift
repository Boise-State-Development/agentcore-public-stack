import Foundation

// The `/assistant` routes as the app reads them (docs/specs/personal-assistants.md
// §4.4, §5.2, §7, §8). camelCase, Pydantic aliases. Every field but the ids is
// read leniently: unknown fields are ignored, and one list element that doesn't
// decode costs that element, never the screen.

/// The user's own copy of an assistant blueprint (`assistant` on every answer).
public struct PersonalAssistant: Decodable, Sendable, Equatable {
    public let assistantId: String
    public let blueprintId: String
    public let blueprintVersion: Int
    public let name: String
    public let emoji: String
    public let description: String
    public let aboutUser: String
    /// The blueprint's question about the user, for the settings' own "about you".
    public let aboutPrompt: String
    /// The user's own picks, in their order. Required tools are never among them.
    public let sources: [String]
    public let requiredTools: [String]
    public let modelId: String?
    /// The assistant's Memory Space, for the export offered before Delete.
    public let personalSpaceId: String?
    public let createdAt: Date?
    public let updatedAt: Date?

    public init(
        assistantId: String, blueprintId: String, blueprintVersion: Int = 1, name: String, emoji: String = "",
        description: String = "", aboutUser: String = "", aboutPrompt: String = "", sources: [String] = [],
        requiredTools: [String] = [], modelId: String? = nil, personalSpaceId: String? = nil, createdAt: Date? = nil,
        updatedAt: Date? = nil
    ) {
        self.assistantId = assistantId
        self.blueprintId = blueprintId
        self.blueprintVersion = blueprintVersion
        self.name = name
        self.emoji = emoji
        self.description = description
        self.aboutUser = aboutUser
        self.aboutPrompt = aboutPrompt
        self.sources = sources
        self.requiredTools = requiredTools
        self.modelId = modelId
        self.personalSpaceId = personalSpaceId
        self.createdAt = createdAt
        self.updatedAt = updatedAt
    }

    private enum CodingKeys: String, CodingKey {
        case assistantId, blueprintId, blueprintVersion, name, emoji, description, aboutUser, aboutPrompt, sources
        case requiredTools, modelId, personalSpaceId, createdAt, updatedAt
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        assistantId = try c.decode(String.self, forKey: .assistantId)
        blueprintId = c.lenient(String.self, forKey: .blueprintId) ?? ""
        blueprintVersion = c.lenient(Int.self, forKey: .blueprintVersion) ?? 0
        name = c.lenient(String.self, forKey: .name) ?? ""
        emoji = c.lenient(String.self, forKey: .emoji) ?? ""
        description = c.lenient(String.self, forKey: .description) ?? ""
        aboutUser = c.lenient(String.self, forKey: .aboutUser) ?? ""
        aboutPrompt = c.lenient(String.self, forKey: .aboutPrompt) ?? ""
        sources = c.lenientList(String.self, forKey: .sources).elements.compactMap(\.self)
        requiredTools = c.lenientList(String.self, forKey: .requiredTools).elements.compactMap(\.self)
        modelId = c.lenient(String.self, forKey: .modelId)
        personalSpaceId = c.lenient(String.self, forKey: .personalSpaceId).flatMap { $0.isEmpty ? nil : $0 }
        createdAt = ServerTimestamp.parse(c.lenient(String.self, forKey: .createdAt))
        updatedAt = ServerTimestamp.parse(c.lenient(String.self, forKey: .updatedAt))
    }
}

/// One of a blueprint's schedules, as an offer or a `missingSchedules` entry lists it.
public struct BlueprintScheduleSummary: Decodable, Sendable, Equatable, Identifiable {
    public enum Role: Equatable, Sendable {
        case brief
        case watch
        case other(String)

        init(wire: String?) {
            switch wire {
            case "brief": self = .brief
            case "watch": self = .watch
            case let other: self = .other(other ?? "")
            }
        }
    }

    /// The blueprint's stable schedule id (`s-` and 8 hex); `nil` on a version saved before ids.
    public let scheduleId: String?
    public let role: Role
    public let label: String
    public let cadence: Schedule.Cadence?
    public let hourLocal: Int?
    public let weekday: Int?
    public let intervalValue: Int?
    public let intervalUnit: Schedule.IntervalUnit?
    public let activeHours: Schedule.ActiveHours?

    public var id: String { scheduleId ?? "\(label)#\(hourLocal ?? -1)" }

    public init(
        scheduleId: String?, role: Role, label: String, cadence: Schedule.Cadence?, hourLocal: Int? = nil,
        weekday: Int? = nil, intervalValue: Int? = nil, intervalUnit: Schedule.IntervalUnit? = nil,
        activeHours: Schedule.ActiveHours? = nil
    ) {
        self.scheduleId = scheduleId
        self.role = role
        self.label = label
        self.cadence = cadence
        self.hourLocal = hourLocal
        self.weekday = weekday
        self.intervalValue = intervalValue
        self.intervalUnit = intervalUnit
        self.activeHours = activeHours
    }

    private enum CodingKeys: String, CodingKey {
        case id, role, label, cadence, hourLocal, weekday, intervalValue, intervalUnit, activeHours
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        scheduleId = c.lenient(String.self, forKey: .id)
        role = Role(wire: c.lenient(String.self, forKey: .role))
        label = c.lenient(String.self, forKey: .label) ?? ""
        cadence = c.lenient(String.self, forKey: .cadence).flatMap(Schedule.Cadence.init(rawValue:))
        hourLocal = c.lenient(Int.self, forKey: .hourLocal)
        weekday = c.lenient(Int.self, forKey: .weekday)
        intervalValue = c.lenient(Int.self, forKey: .intervalValue)
        intervalUnit = c.lenient(String.self, forKey: .intervalUnit).flatMap(Schedule.IntervalUnit.init(rawValue:))
        activeHours = c.lenient(Schedule.ActiveHours.self, forKey: .activeHours).flatMap { window in
            Schedule.ActiveHours.minutes(window.start) != nil && Schedule.ActiveHours.minutes(window.end) != nil
                ? window : nil
        }
    }

    /// "Every day at 7:00 AM", "Every 30 minutes, 7:00 AM–10:00 PM".
    public var cadenceText: String {
        let every = ScheduleWording.cadence(
            cadence, hourLocal: hourLocal ?? 0, weekday: weekday, intervalValue: intervalValue,
            intervalUnit: intervalUnit)
        guard cadence == .interval, let window = activeHours else { return every }
        return "\(every), \(ScheduleWording.clock(window.start))–\(ScheduleWording.clock(window.end))"
    }
}

/// The blueprint a user without an assistant is offered (`offer`).
public struct AssistantOffer: Decodable, Sendable, Equatable {
    public let blueprintId: String
    public let version: Int
    public let name: String
    public let emoji: String
    public let description: String
    /// The question the setup asks before "about you".
    public let aboutPrompt: String
    public let modelId: String?
    public let requiredTools: [String]
    public let recommendedTools: [String]
    public let forbiddenTools: [String]
    public let schedules: [BlueprintScheduleSummary]

    public init(
        blueprintId: String, version: Int = 1, name: String, emoji: String = "", description: String = "",
        aboutPrompt: String = "", modelId: String? = nil, requiredTools: [String] = [],
        recommendedTools: [String] = [], forbiddenTools: [String] = [], schedules: [BlueprintScheduleSummary] = []
    ) {
        self.blueprintId = blueprintId
        self.version = version
        self.name = name
        self.emoji = emoji
        self.description = description
        self.aboutPrompt = aboutPrompt
        self.modelId = modelId
        self.requiredTools = requiredTools
        self.recommendedTools = recommendedTools
        self.forbiddenTools = forbiddenTools
        self.schedules = schedules
    }

    private enum CodingKeys: String, CodingKey {
        case blueprintId, version, name, emoji, description, aboutPrompt, modelId, requiredTools
        case recommendedTools, forbiddenTools, schedules
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        blueprintId = try c.decode(String.self, forKey: .blueprintId)
        version = c.lenient(Int.self, forKey: .version) ?? 0
        name = c.lenient(String.self, forKey: .name) ?? ""
        emoji = c.lenient(String.self, forKey: .emoji) ?? ""
        description = c.lenient(String.self, forKey: .description) ?? ""
        aboutPrompt = c.lenient(String.self, forKey: .aboutPrompt) ?? ""
        modelId = c.lenient(String.self, forKey: .modelId)
        requiredTools = c.lenientList(String.self, forKey: .requiredTools).elements.compactMap(\.self)
        recommendedTools = c.lenientList(String.self, forKey: .recommendedTools).elements.compactMap(\.self)
        forbiddenTools = c.lenientList(String.self, forKey: .forbiddenTools).elements.compactMap(\.self)
        schedules = c.lenientList(BlueprintScheduleSummary.self, forKey: .schedules).elements.compactMap(\.self)
    }

    /// The blueprint's brief, whose hour the user picks at setup.
    public var brief: BlueprintScheduleSummary? {
        schedules.first { $0.role == .brief }
    }

    /// The hour the setup offers for the brief: the blueprint's, else 7.
    public var defaultBriefHour: Int {
        brief?.hourLocal ?? 7
    }
}

/// An adoption the user hasn't been told about (`notice`). The server sends it once.
public struct AdoptionNotice: Decodable, Sendable, Equatable {
    public let fromVersion: Int
    public let toVersion: Int
    /// Sources the new version no longer allows, which the assistant stopped using.
    public let removedSources: [String]
    public let at: Date?

    public init(fromVersion: Int, toVersion: Int, removedSources: [String] = [], at: Date? = nil) {
        self.fromVersion = fromVersion
        self.toVersion = toVersion
        self.removedSources = removedSources
        self.at = at
    }

    private enum CodingKeys: String, CodingKey { case fromVersion, toVersion, removedSources, at }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        fromVersion = c.lenient(Int.self, forKey: .fromVersion) ?? 0
        toVersion = c.lenient(Int.self, forKey: .toVersion) ?? 0
        removedSources = c.lenientList(String.self, forKey: .removedSources).elements.compactMap(\.self)
        at = ServerTimestamp.parse(c.lenient(String.self, forKey: .at))
    }
}

/// An OAuth connector the assistant's sources need the user signed in to.
public struct SourceSignIn: Decodable, Sendable, Equatable, Identifiable {
    public let providerId: String
    public let toolIds: [String]

    public var id: String { providerId }

    public init(providerId: String, toolIds: [String] = []) {
        self.providerId = providerId
        self.toolIds = toolIds
    }

    private enum CodingKeys: String, CodingKey { case providerId, toolIds }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        providerId = try c.decode(String.self, forKey: .providerId)
        toolIds = c.lenientList(String.self, forKey: .toolIds).elements.compactMap(\.self)
    }
}

/// What a turn of the assistant will leave out for this user (`access`).
public struct AssistantAccess: Decodable, Sendable, Equatable {
    public let modelAvailable: Bool
    public let unavailableTools: [String]
    public let signIns: [SourceSignIn]

    public init(modelAvailable: Bool = true, unavailableTools: [String] = [], signIns: [SourceSignIn] = []) {
        self.modelAvailable = modelAvailable
        self.unavailableTools = unavailableTools
        self.signIns = signIns
    }

    private enum CodingKeys: String, CodingKey { case modelAvailable, unavailableTools, signIns }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        modelAvailable = c.lenient(Bool.self, forKey: .modelAvailable) ?? true
        unavailableTools = c.lenientList(String.self, forKey: .unavailableTools).elements.compactMap(\.self)
        signIns = c.lenientList(SourceSignIn.self, forKey: .signIns).elements.compactMap(\.self)
    }
}

/// One of the assistant's schedules (`schedules[]`): an ordinary personal
/// schedule, with whether it still follows the blueprint.
public struct AssistantSchedule: Decodable, Sendable, Equatable, Identifiable {
    public let scheduleId: String
    public let label: String
    public let role: BlueprintScheduleSummary.Role?
    public let cadence: Schedule.Cadence?
    public let hourLocal: Int?
    public let intervalValue: Int?
    public let intervalUnit: Schedule.IntervalUnit?
    public let timezone: String
    public let state: Schedule.State
    public let nextRunAt: Date?
    /// The user edited its prompt or instructions, so a new version keeps their text.
    public let customized: Bool
    /// False once the blueprint dropped it, or for one made before ids: the admin no longer updates it.
    public let followsBlueprint: Bool

    public var id: String { scheduleId }

    public init(
        scheduleId: String, label: String, role: BlueprintScheduleSummary.Role? = nil, cadence: Schedule.Cadence?,
        hourLocal: Int? = nil, intervalValue: Int? = nil, intervalUnit: Schedule.IntervalUnit? = nil,
        timezone: String = "UTC", state: Schedule.State = .active, nextRunAt: Date? = nil, customized: Bool = false,
        followsBlueprint: Bool = true
    ) {
        self.scheduleId = scheduleId
        self.label = label
        self.role = role
        self.cadence = cadence
        self.hourLocal = hourLocal
        self.intervalValue = intervalValue
        self.intervalUnit = intervalUnit
        self.timezone = timezone
        self.state = state
        self.nextRunAt = nextRunAt
        self.customized = customized
        self.followsBlueprint = followsBlueprint
    }

    private enum CodingKeys: String, CodingKey {
        case scheduleId, label, role, cadence, hourLocal, intervalValue, intervalUnit, timezone, state, nextRunAt
        case customized, followsBlueprint
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        scheduleId = try c.decode(String.self, forKey: .scheduleId)
        label = c.lenient(String.self, forKey: .label) ?? ""
        role = c.lenient(String.self, forKey: .role).map(BlueprintScheduleSummary.Role.init(wire:))
        cadence = c.lenient(String.self, forKey: .cadence).flatMap(Schedule.Cadence.init(rawValue:))
        hourLocal = c.lenient(Int.self, forKey: .hourLocal)
        intervalValue = c.lenient(Int.self, forKey: .intervalValue)
        intervalUnit = c.lenient(String.self, forKey: .intervalUnit).flatMap(Schedule.IntervalUnit.init(rawValue:))
        timezone = c.lenient(String.self, forKey: .timezone) ?? "UTC"
        state = Schedule.State(wire: c.lenient(String.self, forKey: .state))
        nextRunAt = ServerTimestamp.parse(c.lenient(String.self, forKey: .nextRunAt))
        customized = c.lenient(Bool.self, forKey: .customized) ?? false
        followsBlueprint = c.lenient(Bool.self, forKey: .followsBlueprint) ?? false
    }

    /// "Every day at 7:00 AM", "Every 30 minutes".
    public var cadenceText: String {
        ScheduleWording.cadence(
            cadence, hourLocal: hourLocal ?? 0, weekday: nil, intervalValue: intervalValue, intervalUnit: intervalUnit)
    }
}

/// Every `/assistant` answer (`GET`, `POST`, `PATCH`, `POST /assistant/schedules`).
///
/// Neither `assistant` nor `offer`: nothing is offered, and the app shows nothing.
public struct AssistantState: Decodable, Sendable, Equatable {
    public let assistant: PersonalAssistant?
    public let offer: AssistantOffer?
    public let notice: AdoptionNotice?
    public let access: AssistantAccess?
    public let schedules: [AssistantSchedule]
    /// `false` when the schedules exist but scheduled runs need turning on,
    /// which only the web app does; `nil` when the server couldn't tell.
    public let scheduledRunsEnabled: Bool?
    /// The blueprint's schedules the user doesn't have, each one Add it back.
    public let missingSchedules: [BlueprintScheduleSummary]

    public init(
        assistant: PersonalAssistant? = nil, offer: AssistantOffer? = nil, notice: AdoptionNotice? = nil,
        access: AssistantAccess? = nil, schedules: [AssistantSchedule] = [], scheduledRunsEnabled: Bool? = nil,
        missingSchedules: [BlueprintScheduleSummary] = []
    ) {
        self.assistant = assistant
        self.offer = offer
        self.notice = notice
        self.access = access
        self.schedules = schedules
        self.scheduledRunsEnabled = scheduledRunsEnabled
        self.missingSchedules = missingSchedules
    }

    private enum CodingKeys: String, CodingKey {
        case assistant, offer, notice, access, schedules, scheduledRunsEnabled, missingSchedules
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        assistant = c.lenient(PersonalAssistant.self, forKey: .assistant)
        offer = c.lenient(AssistantOffer.self, forKey: .offer)
        notice = c.lenient(AdoptionNotice.self, forKey: .notice)
        access = c.lenient(AssistantAccess.self, forKey: .access)
        schedules = c.lenientList(AssistantSchedule.self, forKey: .schedules).elements.compactMap(\.self)
        scheduledRunsEnabled = c.lenient(Bool.self, forKey: .scheduledRunsEnabled)
        missingSchedules =
            c.lenientList(BlueprintScheduleSummary.self, forKey: .missingSchedules).elements.compactMap(\.self)
    }
}

// MARK: - Sources

/// One tool of a server the user picks tool by tool (`wholeServer: false`).
public struct SourceServerTool: Decodable, Sendable, Equatable, Identifiable {
    public let name: String
    /// What the app sends: `toolId::mcpToolName`.
    public let ref: String
    public let description: String
    public let required: Bool
    public let recommended: Bool
    public let selected: Bool

    public var id: String { ref }

    public init(
        name: String, ref: String, description: String = "", required: Bool = false, recommended: Bool = false,
        selected: Bool = false
    ) {
        self.name = name
        self.ref = ref
        self.description = description
        self.required = required
        self.recommended = recommended
        self.selected = selected
    }

    private enum CodingKeys: String, CodingKey { case name, ref, description, required, recommended, selected }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        ref = try c.decode(String.self, forKey: .ref)
        let name = c.lenient(String.self, forKey: .name) ?? ""
        self.name = name.isEmpty ? ref : name
        description = c.lenient(String.self, forKey: .description) ?? ""
        required = c.lenient(Bool.self, forKey: .required) ?? false
        recommended = c.lenient(Bool.self, forKey: .recommended) ?? false
        selected = c.lenient(Bool.self, forKey: .selected) ?? false
    }
}

/// One catalog tool the Sources screen lists. Forbidden ones never arrive.
public struct SourceOption: Decodable, Sendable, Equatable, Identifiable {
    public let toolId: String
    public let displayName: String
    public let description: String
    public let category: String
    public let requiresOauthProvider: String?
    public let required: Bool
    public let recommended: Bool
    public let selected: Bool
    /// False when one of the server's tools is forbidden, so it is picked tool by tool.
    public let wholeServer: Bool
    public let serverTools: [SourceServerTool]

    public var id: String { toolId }

    public init(
        toolId: String, displayName: String, description: String = "", category: String = "",
        requiresOauthProvider: String? = nil, required: Bool = false, recommended: Bool = false,
        selected: Bool = false, wholeServer: Bool = true, serverTools: [SourceServerTool] = []
    ) {
        self.toolId = toolId
        self.displayName = displayName
        self.description = description
        self.category = category
        self.requiresOauthProvider = requiresOauthProvider
        self.required = required
        self.recommended = recommended
        self.selected = selected
        self.wholeServer = wholeServer
        self.serverTools = serverTools
    }

    private enum CodingKeys: String, CodingKey {
        case toolId, displayName, description, category, requiresOauthProvider, required, recommended, selected
        case wholeServer, serverTools
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        toolId = try c.decode(String.self, forKey: .toolId)
        let name = c.lenient(String.self, forKey: .displayName) ?? ""
        displayName = name.isEmpty ? toolId : name
        description = c.lenient(String.self, forKey: .description) ?? ""
        category = c.lenient(String.self, forKey: .category) ?? ""
        requiresOauthProvider = c.lenient(String.self, forKey: .requiresOauthProvider).flatMap {
            $0.isEmpty ? nil : $0
        }
        required = c.lenient(Bool.self, forKey: .required) ?? false
        recommended = c.lenient(Bool.self, forKey: .recommended) ?? false
        selected = c.lenient(Bool.self, forKey: .selected) ?? false
        wholeServer = c.lenient(Bool.self, forKey: .wholeServer) ?? true
        serverTools = c.lenientList(SourceServerTool.self, forKey: .serverTools).elements.compactMap(\.self)
    }
}

/// `GET /assistant/sources`: what the Sources screen offers.
public struct AssistantSources: Decodable, Sendable, Equatable {
    public let blueprintId: String
    public let version: Int
    public let sources: [SourceOption]
    /// Required tools the user's role doesn't grant, which a turn will leave out.
    public let unavailableRequired: [String]

    public init(blueprintId: String, version: Int = 1, sources: [SourceOption], unavailableRequired: [String] = []) {
        self.blueprintId = blueprintId
        self.version = version
        self.sources = sources
        self.unavailableRequired = unavailableRequired
    }

    private enum CodingKeys: String, CodingKey { case blueprintId, version, sources, unavailableRequired }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        blueprintId = c.lenient(String.self, forKey: .blueprintId) ?? ""
        version = c.lenient(Int.self, forKey: .version) ?? 0
        sources = c.lenientList(SourceOption.self, forKey: .sources).elements.compactMap(\.self)
        unavailableRequired = c.lenientList(String.self, forKey: .unavailableRequired).elements.compactMap(\.self)
    }

    /// A ref's name as the user knows it: `gmail::send` → "Gmail: Send email".
    public func displayName(of ref: String) -> String {
        for option in sources {
            if option.toolId == ref { return option.displayName }
            if let tool = option.serverTools.first(where: { $0.ref == ref }) {
                return "\(option.displayName): \(tool.name)"
            }
        }
        return ref
    }
}

/// The ticks on the Sources screen, and the `sources` a write sends.
///
/// Setup pre-ticks what's recommended; settings ticks what's selected.
/// Required tools show ticked and locked and are never sent (the server binds
/// them anyway). A server picked tool by tool sends each tool's `ref`.
public struct SourceSelection: Sendable, Equatable {
    public enum Start: Sendable {
        /// Setup: what the blueprint recommends.
        case recommended
        /// Settings: what the assistant uses now.
        case selected
    }

    public static let maxSources = 50

    public let options: [SourceOption]
    private var picked: Set<String>
    private let initial: Set<String>

    public init(_ sources: AssistantSources, start: Start) {
        options = sources.sources
        var picked: Set<String> = []
        for option in sources.sources where !option.required {
            let on = start == .recommended ? option.recommended : option.selected
            if option.wholeServer && on {
                picked.insert(option.toolId)
                continue
            }
            for tool in option.serverTools where !tool.required {
                // On a whole-server option this keeps a pick of single tools
                // (a scoped recommendation, or one the user made on the web).
                let toolOn = start == .recommended ? tool.recommended : tool.selected
                if toolOn { picked.insert(tool.ref) }
            }
        }
        self.picked = picked
        self.initial = picked
    }

    public func isOn(_ option: SourceOption) -> Bool {
        option.required || picked.contains(option.toolId)
    }

    public func isOn(_ tool: SourceServerTool, of option: SourceOption) -> Bool {
        option.required || tool.required || picked.contains(tool.ref)
    }

    /// A whole-server option with some of its tools picked one by one (on the web).
    public func isPartial(_ option: SourceOption) -> Bool {
        option.wholeServer && !isOn(option) && option.serverTools.contains { picked.contains($0.ref) }
    }

    public mutating func set(_ option: SourceOption, on: Bool) {
        guard !option.required else { return }
        for tool in option.serverTools { picked.remove(tool.ref) }
        if on { picked.insert(option.toolId) } else { picked.remove(option.toolId) }
    }

    public mutating func set(_ tool: SourceServerTool, of option: SourceOption, on: Bool) {
        guard !option.required, !tool.required else { return }
        if on { picked.insert(tool.ref) } else { picked.remove(tool.ref) }
    }

    /// What a write sends, in the server's order. Never a required ref.
    public var refs: [String] {
        var refs: [String] = []
        for option in options where !option.required {
            if option.wholeServer, picked.contains(option.toolId) {
                refs.append(option.toolId)
                continue
            }
            for tool in option.serverTools where !tool.required && picked.contains(tool.ref) {
                refs.append(tool.ref)
            }
        }
        return refs
    }

    /// The user changed a tick since the screen opened.
    public var isChanged: Bool { picked != initial }

    /// The OAuth connectors the ticked sources need, each once, in order.
    public var providerIds: [String] {
        var ids: [String] = []
        for option in options where isOn(option) || option.serverTools.contains(where: { isOn($0, of: option) }) {
            if let provider = option.requiresOauthProvider, !ids.contains(provider) { ids.append(provider) }
        }
        return ids
    }
}

// MARK: - Writes

/// Why an `/assistant` write didn't go through. `refused` carries the server's
/// own sentence (`{detail: "…"}`), which the screen shows as is.
public enum AssistantProblem: Error, Equatable, Sendable {
    case refused(String)
    /// A sources change would leave these open loops with nothing to check
    /// them (409, `code: "open_loops"`, spec §6.4). Save again with
    /// `confirmOpenLoops` to go ahead.
    case openLoops(String, [DependentOpenLoop])
    /// No assistant here any more, or nothing offered (404).
    case notFound
    case unreachable
    case signedOut
    case failed
}

/// An open loop a sources change would leave unchecked, as a `PATCH /assistant`
/// 409 names it.
public struct DependentOpenLoop: Equatable, Sendable, Identifiable {
    public let id: String
    public let text: String
    public let source: String

    public init(id: String, text: String, source: String) {
        self.id = id
        self.text = text
        self.source = source
    }

    /// The loops in a refusal's body, or `nil` when it isn't an open-loops refusal.
    static func refusal(in data: Data) -> [DependentOpenLoop]? {
        guard let body = try? JSONDecoder().decode([String: JSONValue].self, from: data),
            body["code"]?.stringValue == "open_loops",
            let loops = body["openLoops"]?.arrayValue
        else { return nil }
        let parsed = loops.compactMap { value -> DependentOpenLoop? in
            guard let object = value.objectValue, let id = object["id"]?.stringValue,
                let text = object["text"]?.stringValue, let source = object["source"]?.stringValue
            else { return nil }
            return DependentOpenLoop(id: id, text: text, source: source)
        }
        return parsed.isEmpty ? nil : parsed
    }
}

/// The setup form (spec §4.4): name, about you, sources, the brief's hour and
/// the phone's time zone.
public struct AssistantSetupDraft: Equatable, Sendable {
    public static let maxName = 100
    public static let maxAbout = 2_000

    public enum Issue: Error, Equatable, Sendable {
        case nameTooLong
        case aboutTooLong
        case tooManySources
    }

    public var name: String
    public var aboutUser: String
    public var selection: SourceSelection?
    public var briefHour: Int
    public var timeZone: String

    public init(offer: AssistantOffer, timeZone: TimeZone = .current) {
        name = offer.name
        aboutUser = ""
        selection = nil
        briefHour = offer.defaultBriefHour
        self.timeZone = timeZone.identifier
    }

    public var issues: [Issue] {
        var issues: [Issue] = []
        if name.trimmingCharacters(in: .whitespacesAndNewlines).count > Self.maxName { issues.append(.nameTooLong) }
        if aboutUser.count > Self.maxAbout { issues.append(.aboutTooLong) }
        if (selection?.refs.count ?? 0) > SourceSelection.maxSources { issues.append(.tooManySources) }
        return issues
    }

    /// `POST /assistant`'s body. A blank name keeps the blueprint's; the brief's
    /// hour goes only when the blueprint has a brief.
    public func body(for offer: AssistantOffer) -> [String: JSONValue] {
        var body: [String: JSONValue] = [
            "blueprintId": .string(offer.blueprintId),
            "aboutUser": .string(aboutUser.trimmingCharacters(in: .whitespacesAndNewlines)),
            "sources": .array((selection?.refs ?? []).map(JSONValue.string)),
            "timezone": .string(timeZone),
        ]
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty { body["name"] = .string(trimmed) }
        if offer.brief != nil {
            body["brief"] = .object(["hourLocal": .number(Double(briefHour))])
        }
        return body
    }
}

/// The settings form: name, about you and sources, sent only when changed.
public struct AssistantEdit: Equatable, Sendable {
    public enum Issue: Error, Equatable, Sendable {
        case nameMissing
        case nameTooLong
        case aboutTooLong
        case tooManySources
    }

    public var name: String
    public var aboutUser: String
    public var selection: SourceSelection?

    public init(_ assistant: PersonalAssistant) {
        name = assistant.name
        aboutUser = assistant.aboutUser
        selection = nil
    }

    public var issues: [Issue] {
        var issues: [Issue] = []
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { issues.append(.nameMissing) }
        if trimmed.count > AssistantSetupDraft.maxName { issues.append(.nameTooLong) }
        if aboutUser.count > AssistantSetupDraft.maxAbout { issues.append(.aboutTooLong) }
        if (selection?.refs.count ?? 0) > SourceSelection.maxSources { issues.append(.tooManySources) }
        return issues
    }

    /// `PATCH /assistant`'s body: only what changed, so a save that changes
    /// nothing sends nothing and the cached prompt stays.
    public func body(from assistant: PersonalAssistant) -> [String: JSONValue] {
        var body: [String: JSONValue] = [:]
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed != assistant.name { body["name"] = .string(trimmed) }
        let about = aboutUser.trimmingCharacters(in: .whitespacesAndNewlines)
        if about != assistant.aboutUser.trimmingCharacters(in: .whitespacesAndNewlines) {
            body["aboutUser"] = .string(about)
        }
        if let selection, selection.isChanged {
            body["sources"] = .array(selection.refs.map(JSONValue.string))
        }
        return body
    }
}

// MARK: - Calls

extension AgentCoreClient {
    /// `GET /assistant`. `.notSupported` while the server has personal assistants off.
    public func assistantState(session: String) async throws(AgentCoreClientError) -> AssistantState {
        try await assistantRead(request(components: ["assistant"], session: session), as: AssistantState.self)
    }

    /// `GET /assistant/sources`. `.notSupported` when nothing is offered.
    public func assistantSources(session: String) async throws(AgentCoreClientError) -> AssistantSources {
        try await assistantRead(
            request(components: ["assistant", "sources"], session: session), as: AssistantSources.self)
    }

    /// `POST /assistant`: set the assistant up.
    public func setUpAssistant(
        session: String, body: [String: JSONValue]
    ) async throws(AssistantProblem) -> AssistantState {
        try await assistantWrite(["assistant"], method: "POST", body: body, session: session)
    }

    /// `PATCH /assistant` with only what changed.
    public func updateAssistant(
        session: String, body: [String: JSONValue]
    ) async throws(AssistantProblem) -> AssistantState {
        try await assistantWrite(["assistant"], method: "PATCH", body: body, session: session)
    }

    /// `POST /assistant/schedules`: add one of `missingSchedules` back.
    public func addAssistantSchedule(
        session: String, body: [String: JSONValue]
    ) async throws(AssistantProblem) -> AssistantState {
        try await assistantWrite(["assistant", "schedules"], method: "POST", body: body, session: session)
    }

    /// `DELETE /assistant`: the copy, its schedules and its thread pointer.
    public func deleteAssistant(session: String) async throws(AssistantProblem) {
        _ = try await assistantSend(request(components: ["assistant"], method: "DELETE", session: session))
    }

    /// `GET /memory/spaces/{id}/export`: the assistant's memory as a zip.
    public func exportMemorySpace(session: String, spaceId: String) async throws(AssistantProblem) -> Data {
        var request = request(components: ["memory", "spaces", spaceId, "export"], session: session)
        request.setValue("application/zip", forHTTPHeaderField: "Accept")
        request.timeoutInterval = 120
        return try await assistantSend(request)
    }

    private func assistantRead<T: Decodable>(
        _ request: URLRequest, as type: T.Type
    ) async throws(AgentCoreClientError) -> T {
        let (data, response) = try await sendUnchecked(request)
        switch response.statusCode {
        case 200..<300: break
        case 401: throw .unauthorized
        case 404: throw .notSupported
        default: throw .serverError(status: response.statusCode)
        }
        guard let value = try? JSONDecoder().decode(type, from: data) else { throw .unexpectedResponse }
        return value
    }

    private func assistantWrite(
        _ path: [String], method: String, body: [String: JSONValue], session: String
    ) async throws(AssistantProblem) -> AssistantState {
        var request = request(components: path, method: method, session: session)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        do {
            // Default keys: the body is already in the routes' camelCase aliases.
            request.httpBody = try JSONEncoder().encode(body)
        } catch {
            throw .failed
        }
        let data = try await assistantSend(request)
        guard let state = try? JSONDecoder().decode(AssistantState.self, from: data) else { throw .failed }
        return state
    }

    private func assistantSend(_ request: URLRequest) async throws(AssistantProblem) -> Data {
        let data: Data
        let response: HTTPURLResponse
        do {
            (data, response) = try await sendUnchecked(request)
        } catch {
            throw .unreachable
        }
        switch response.statusCode {
        case 200..<300: return data
        case 401: throw .signedOut
        case 404: throw .notFound
        default:
            if let sentence = RefusalDetail.sentence(in: data) {
                if response.statusCode == 409, let loops = DependentOpenLoop.refusal(in: data) {
                    throw .openLoops(sentence, loops)
                }
                throw .refused(sentence)
            }
            throw .failed
        }
    }
}
