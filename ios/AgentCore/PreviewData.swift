import AgentCoreKit
import Foundation
import UIKit

/// Example data for `#Preview`s. Example values only, and no network: the
/// transport answers every request from the bodies below.
enum PreviewData {
    static let user = SessionUser(userId: "u-1", email: "user@example.edu", name: "A Member", roles: [])

    @MainActor
    static func session() -> SessionModel {
        let bundleIdentifier = "org.example.agentcore.preview"
        return SessionModel(
            serverStore: UserDefaultsServerStore(),
            sessionStore: KeychainSessionStore(service: "\(bundleIdentifier).session"),
            redirect: NativeRedirect(bundleIdentifier: bundleIdentifier),
            device: DeviceDescription(model: "iPhone", appVersion: "0.0.0")
        )
    }

    @MainActor
    static func list(body: String = sessions) -> ConversationListModel {
        let client = AgentCoreClient(
            server: server,
            transport: PreviewTransport(sessions: body, messages: messages)
        )
        return ConversationListModel(source: SignedInAPI(client: client, sealed: "preview") {})
    }

    /// A conversation to write in, with the example transcript.
    @MainActor
    static func chat() -> ChatModel {
        list().chat(for: "c-3", title: "Plan the field trip")
    }

    /// Every picture is the same drawn gradient.
    @MainActor
    static func pictures() -> PictureLoader {
        let client = AgentCoreClient(
            server: server, transport: PreviewTransport(sessions: sessions, messages: messages))
        return PictureLoader(api: SignedInAPI(client: client, sealed: "preview") {})
    }

    fileprivate static let picture = UIGraphicsImageRenderer(size: CGSize(width: 400, height: 300)).pngData { context in
        let colors = [UIColor.systemTeal.cgColor, UIColor.systemIndigo.cgColor] as CFArray
        if let gradient = CGGradient(colorsSpace: nil, colors: colors, locations: nil) {
            context.cgContext.drawLinearGradient(
                gradient, start: .zero, end: CGPoint(x: 400, y: 300), options: [])
        }
    }

    /// One file that uploads and one the server doesn't take.
    @MainActor
    static func attachments() -> AttachmentList {
        let client = AgentCoreClient(
            server: server, transport: PreviewTransport(sessions: sessions, messages: messages))
        let attachments = AttachmentList(api: SignedInAPI(client: client, sealed: "preview") {})
        attachments.add(filename: "Syllabus.pdf") { Data("example".utf8) }
        attachments.add(filename: "Archive.zip") { Data("example".utf8) }
        return attachments
    }

    /// A conversation not started yet.
    @MainActor
    static func newChat() -> ChatModel {
        list().newChat()
    }

    /// A standing thread with a brief, a finding, a reply and a waiting run;
    /// `threads: "[]"` for a user with no thread yet.
    @MainActor
    static func today(threads: String = threads) -> TodayModel {
        let client = AgentCoreClient(
            server: server,
            transport: PreviewTransport(sessions: sessions, messages: threadMessages, threads: threads)
        )
        return TodayModel(api: SignedInAPI(client: client, sealed: "preview") {})
    }

    /// A thread's notes with two open loops; Done on either answers with the first one closed.
    @MainActor
    static func threadNotes() -> ThreadNotesModel {
        let client = AgentCoreClient(
            server: server, transport: PreviewTransport(sessions: sessions, messages: threadMessages))
        return ThreadNotesModel(scope: "default", api: SignedInAPI(client: client, sealed: "preview") {})
    }

    private static let loopReply = """
        {"id": "loop-0123456789ab", "text": "Reply to Sam about the deadline extension",
         "ref": {"source": "mail", "kind": "mail_thread", "id": "m-1"}, "waitingOn": "user", "since": "2026-11-30"}
        """
    private static let loopRoom = """
        {"id": "loop-ba9876543210", "text": "Jordan to confirm the room booking",
         "ref": {"source": "mail", "kind": "mail_thread", "id": "m-2"}, "waitingOn": "other",
         "since": "2026-12-01", "due": "2026-12-05"}
        """

    static let notes = """
        {"notes": {"forTheBrief": ["Room booking on Tuesday"], "talkedThrough": ["Wed Dec 2: the budget email"],
                   "whatLands": ["Thu Dec 3: approved the deploy"], "aboutUser": ["Prefers the brief before 8"],
                   "requests": ["No bot PRs"], "openLoops": [\(loopReply), \(loopRoom)]},
         "notesVersion": 3}
        """

    static let notesAfterDone = """
        {"notes": {"forTheBrief": ["Room booking on Tuesday"], "talkedThrough": ["Wed Dec 2: the budget email"],
                   "whatLands": ["Thu Dec 3: approved the deploy",
                                 "Fri Dec 4: Marked done: Reply to Sam about the deadline extension"],
                   "aboutUser": ["Prefers the brief before 8"], "requests": ["No bot PRs"],
                   "openLoops": [\(loopRoom)]},
         "notesVersion": 4}
        """

    /// Connectors with Drive and Calendar connected.
    @MainActor
    static func connectors() -> ConnectorsModel {
        let client = AgentCoreClient(
            server: server, transport: PreviewTransport(sessions: sessions, messages: messages))
        return ConnectorsModel(
            api: SignedInAPI(client: client, sealed: "preview") {},
            consent: ConnectorConsentCallback(
                server: server, redirect: NativeRedirect(bundleIdentifier: "org.example.agentcore.preview")))
    }

    static let connectorList = """
        {"connectors": [
          {"provider_id": "google-drive", "display_name": "Google Drive", "provider_type": "google"},
          {"provider_id": "google-gmail", "display_name": "Gmail", "provider_type": "google"},
          {"provider_id": "google-calendar", "display_name": "Google Calendar", "provider_type": "google"},
          {"provider_id": "slack", "display_name": "Slack", "provider_type": "slack"},
          {"provider_id": "github", "display_name": "GitHub", "provider_type": "github"}
        ]}
        """

    /// Tools behind the access screen, which never shows them: Calendar's are
    /// off, so it reads as connected but turned off, and Drive's are on.
    static let toolList = """
        {"tools": [
          {"toolId": "drive_search", "displayName": "Search Drive", "isEnabled": true,
           "requiresOauthProvider": "google-drive", "status": "active"},
          {"toolId": "campus_files", "displayName": "Campus files", "isEnabled": true, "alwaysOn": true,
           "requiresOauthProvider": "google-drive", "status": "active"},
          {"toolId": "calendar_read", "displayName": "Read calendar", "isEnabled": false,
           "requiresOauthProvider": "google-calendar", "status": "active"},
          {"toolId": "calendar_events", "displayName": "Create events", "isEnabled": false,
           "requiresOauthProvider": "google-calendar", "status": "active"},
          {"toolId": "gmail", "displayName": "Gmail", "isEnabled": false,
           "requiresOauthProvider": "google-gmail", "status": "active"},
          {"toolId": "web_search", "displayName": "Web search", "isEnabled": true, "status": "active"}
        ], "categories": [], "appRolesApplied": []}
        """

    static let threadPost = ThreadPost(
        postId: "post-1", postedAt: .now.addingTimeInterval(-3_600), runSessionId: "headless-3",
        label: "Grant watch", kind: .finding,
        text: "Two new calls for proposals match your interests. The first closes on March 3.",
        items: [
            ThreadPost.Item(key: "k1", title: "Early-career research award"),
            ThreadPost.Item(key: "k2", title: "Teaching innovation grant"),
        ])

    /// A card in each state the Today tab draws.
    static let taskCards = [
        TaskCard(
            handoffId: "h-1", sessionId: "t-today", title: "Decline the two meetings you'll miss?",
            tldr: "Your time off now runs through Tuesday, and you're still down for both.", kind: .calendar,
            proposal: """
                Decline: Security review, Mon 10:00
                Decline: Planning session, Tue 14:00
                Each with a note that you're out and will catch up Wednesday.
                """),
        TaskCard(
            handoffId: "h-5", sessionId: "t-today", title: "Send this reply about the budget numbers?",
            tldr: "The office asked for numbers by Friday, and last month's are in the shared sheet.", kind: .reply,
            proposal: """
                Hi Sam,

                Here are the numbers you asked for. Travel came in at 4,200 and supplies at 1,150, both \
                under plan. I've put the full sheet in the shared folder.

                Let me know if you need the breakdown by month.
                """,
            agentHint: "Writing helper"),
        TaskCard(
            handoffId: "h-6", sessionId: "t-today", title: "Draft the report answers",
            tldr: "They're due on the 18th and you're out the week before."),
        TaskCard(
            handoffId: "h-2", sessionId: "t-today", title: "Book a room for Thursday's review", status: "running",
            targetSessionId: "c-9"),
        TaskCard(
            handoffId: "h-3", sessionId: "t-today", title: "Send the agenda", status: "needs_input",
            targetSessionId: "c-8"),
        TaskCard(
            handoffId: "h-4", sessionId: "t-today", title: "Summarise the proposal", status: "done",
            targetSessionId: "c-7"),
    ]

    /// One of `taskList`'s cards as `/tasks/{id}/done` and `/tasks/{id}/reopen` answer it.
    static func changedTask(path: String) -> String {
        let parts = path.split(separator: "/").map(String.init)
        guard let list = try? JSONSerialization.jsonObject(with: Data(taskList.utf8)) as? [String: Any],
            let cards = list["tasks"] as? [[String: Any]],
            var card = cards.first(where: { parts.contains($0["handoffId"] as? String ?? "") })
        else { return "{}" }
        card["resolvedAt"] = path.hasSuffix("/done") ? Date.now.ISO8601Format() : nil
        guard let data = try? JSONSerialization.data(withJSONObject: card) else { return "{}" }
        return String(decoding: data, as: UTF8.self)
    }

    /// One card read on its own, which has the instructions the replay leaves out.
    fileprivate static let taskWithInstructions = """
        {"handoffId": "h-1", "sessionId": "t-today", "kind": "suggested", "status": "open", "taskKind": "calendar",
         "title": "Decline the two meetings you'll miss?", "agentHint": "Writing helper",
         "tldr": "Your time off now runs through Tuesday, and you're still down for both.",
         "proposal": "Decline: Security review, Mon 10:00\\nDecline: Planning session, Tue 14:00",
         "createdAt": "\(iso(-3_000))", "expiresAt": "\(iso(86_400 * 5))",
         "origin": {"source": "watch", "itemKey": "k1"},
         "request": "Decline Security review on Monday and Planning session on Tuesday, each with a short note."}
        """

    /// The user's tasks across their threads: one waiting, one finished, one working, two suggested, one done.
    @MainActor
    static func tasks(today: TodayModel) -> TasksModel {
        let client = AgentCoreClient(
            server: server, transport: PreviewTransport(sessions: sessions, messages: threadMessages))
        return TasksModel(api: SignedInAPI(client: client, sealed: "preview") {}, today: today)
    }

    fileprivate static let taskList = """
        {"tasks": [
          {"handoffId": "h-3", "sessionId": "t-today", "kind": "suggested", "status": "needs_input",
           "title": "Send the agenda", "targetSessionId": "c-8", "updatedAt": "\(iso(-600))"},
          {"handoffId": "h-2", "sessionId": "t-today", "kind": "suggested", "status": "running",
           "title": "Book a room for Thursday's review", "targetSessionId": "c-9", "updatedAt": "\(iso(-60))"},
          {"handoffId": "h-4", "sessionId": "t-today", "kind": "suggested", "status": "done",
           "title": "Summarise the proposal", "targetSessionId": "c-7", "updatedAt": "\(iso(-86_400))"},
          {"handoffId": "h-1", "sessionId": "t-today", "kind": "suggested", "status": "open", "taskKind": "calendar",
           "title": "Decline the two meetings you'll miss?", "expiresAt": "\(iso(86_400 * 5))",
           "tldr": "Your time off now runs through Tuesday, and you're still down for both.",
           "proposal": "Decline: Security review, Mon 10:00"},
          {"handoffId": "h-6", "sessionId": "t-today", "kind": "suggested", "status": "open",
           "title": "Draft the report answers", "expiresAt": "\(iso(86_400 * 5))",
           "tldr": "They're due on the 18th and you're out the week before."},
          {"handoffId": "h-7", "sessionId": "t-older", "kind": "suggested", "status": "done",
           "title": "Find a date for the lab visit", "targetSessionId": "c-6", "resolvedAt": "\(iso(-86_400 * 2))"}
        ]}
        """

    @MainActor
    static func inbox() -> InboxModel {
        let client = AgentCoreClient(
            server: server,
            transport: PreviewTransport(sessions: sessions, messages: messages)
        )
        return InboxModel(api: SignedInAPI(client: client, sealed: "preview") {})
    }

    @MainActor
    static func schedules() -> SchedulesModel {
        let client = AgentCoreClient(
            server: server,
            transport: PreviewTransport(sessions: sessions, messages: messages)
        )
        return SchedulesModel(api: SignedInAPI(client: client, sealed: "preview") {})
    }

    static let watcher = Schedule(
        scheduleId: "sched-1", label: "Morning brief",
        promptText: "Check my calendar for anything that needs me today.",
        cadence: .daily, hourLocal: 7, timezone: "America/Denver", nextRunAt: .now.addingTimeInterval(5 * 3600),
        mode: .watch, maxCostPerDay: 0.5, spendToday: 0.04, spendTodayDate: nil,
        standingInstructions: "Never tell me about newsletters.", includeHeld: true, postToThread: true)

    static let windowedWatcher = Schedule(
        scheduleId: "sched-2", label: "Inbox watcher", promptText: "Anything urgent?",
        cadence: .interval, hourLocal: 0, intervalValue: 30, intervalUnit: .minutes, timezone: "America/Denver",
        activeHours: Schedule.ActiveHours(start: "07:00", end: "22:00"), mode: .watch, maxCostPerDay: 0.5)

    static let pausedSchedule = Schedule(
        scheduleId: "sched-2", label: "Grant deadlines", promptText: "List grant deadlines in the next two weeks.",
        cadence: .weekly, hourLocal: 9, weekday: 0, timezone: "America/Denver", state: .paused,
        stateReason: "Paused by user")

    static let schedulesList = """
        {"schedules": [
          {"scheduleId": "sched-1", "label": "Morning brief", "promptText": "Check my calendar.",
           "cadence": "daily", "hourLocal": 7, "timezone": "America/Denver", "state": "active",
           "nextRunAt": "\(iso(5 * 3600))", "mode": "watch", "maxCostPerDay": 0.5, "spendToday": 0.04,
           "includeHeld": true, "postToThread": true},
          {"scheduleId": "sched-2", "label": "Inbox watcher", "promptText": "Anything urgent?",
           "cadence": "interval", "intervalValue": 30, "intervalUnit": "minutes", "hourLocal": 0,
           "timezone": "America/Denver", "state": "active", "nextRunAt": "\(iso(1200))", "mode": "watch",
           "maxCostPerDay": 0.5, "activeHours": {"start": "07:00", "end": "22:00"}},
          {"scheduleId": "sched-3", "label": "Grant deadlines", "promptText": "List deadlines.",
           "cadence": "weekly", "weekday": 0, "hourLocal": 9, "timezone": "America/Denver",
           "state": "paused", "stateReason": "Paused by user"},
          {"scheduleId": "sched-4", "label": "Lab weekly summary", "promptText": "Summarize the week.",
           "cadence": "weekly", "weekday": 4, "hourLocal": 16, "timezone": "America/Denver",
           "state": "active", "nextRunAt": "\(iso(3 * 86400))", "projectId": "proj-1"}
        ],
        "features": {"watch": true, "postToThread": true, "defaultMaxCostPerDay": 0.5}}
        """

    // MARK: Personal assistant

    /// The personal assistant's model, answering `GET /assistant` with `state`:
    /// an offer by default, `assistantCreated` or `assistantWithNotice` for one set up.
    @MainActor
    static func personalAssistant(state: String = assistantOffered) -> PersonalAssistantModel {
        let client = AgentCoreClient(
            server: server, transport: PreviewTransport(sessions: sessions, messages: messages, assistant: state))
        return PersonalAssistantModel(api: SignedInAPI(client: client, sealed: "preview") {})
    }

    static let offer = AssistantOffer(
        blueprintId: "bp-1", version: 3, name: "Chief of staff", emoji: "🗂️",
        description: "A morning brief, check-ins during the day, and a memory of your people and priorities.",
        aboutPrompt: "What should your assistant know about your work?", requiredTools: ["web_search"],
        recommendedTools: ["google_calendar"],
        schedules: [
            BlueprintScheduleSummary(
                scheduleId: "s-0a1b2c3d", role: .brief, label: "Morning brief", cadence: .weekday, hourLocal: 7),
            BlueprintScheduleSummary(
                scheduleId: "s-4e5f6a7b", role: .watch, label: "Check-in", cadence: .interval, intervalValue: 2,
                intervalUnit: .hours, activeHours: Schedule.ActiveHours(start: "08:00", end: "18:00")),
        ])

    private static let offerJSON = """
        {"blueprintId": "bp-1", "version": 3, "name": "Chief of staff", "emoji": "🗂️",
         "description": "A morning brief, check-ins during the day, and a memory of your people and priorities.",
         "aboutPrompt": "What should your assistant know about your work?",
         "requiredTools": ["web_search"], "recommendedTools": ["google_calendar"], "forbiddenTools": ["gmail::send"],
         "schedules": [
           {"id": "s-0a1b2c3d", "role": "brief", "label": "Morning brief", "cadence": "weekday", "hourLocal": 7},
           {"id": "s-4e5f6a7b", "role": "watch", "label": "Check-in", "cadence": "interval", "intervalValue": 2,
            "intervalUnit": "hours", "activeHours": {"start": "08:00", "end": "18:00"}}]}
        """

    static let assistantOffered = """
        {"offer": \(offerJSON), "schedules": [], "missingSchedules": []}
        """

    private static let assistantJSON = """
        {"assistantId": "ast-1", "blueprintId": "bp-1", "blueprintVersion": 3, "name": "Chief of staff",
         "emoji": "🗂️", "description": "A morning brief, check-ins during the day, and a memory of your people.",
         "aboutUser": "I teach two classes and run a small lab.",
         "aboutPrompt": "What should your assistant know about your work?",
         "sources": ["google_calendar", "gmail::read"],
         "requiredTools": ["web_search"], "personalSpaceId": "ms-1",
         "createdAt": "2026-12-01T08:00:00Z", "updatedAt": "2026-12-02T08:00:00Z"}
        """

    private static let assistantSchedulesJSON = """
        [{"scheduleId": "sp-1", "label": "Chief of staff: brief", "role": "brief", "cadence": "weekday",
          "hourLocal": 7, "timezone": "America/Denver", "state": "active", "nextRunAt": "\(iso(14 * 3600))",
          "customized": true, "followsBlueprint": true},
         {"scheduleId": "sp-2", "label": "Chief of staff: check-in", "role": "watch", "cadence": "interval",
          "intervalValue": 2, "intervalUnit": "hours", "timezone": "America/Denver", "state": "paused",
          "customized": false, "followsBlueprint": false}]
        """

    static let assistantCreated = """
        {"assistant": \(assistantJSON), "schedules": \(assistantSchedulesJSON), "missingSchedules": [],
         "scheduledRunsEnabled": false,
         "access": {"modelAvailable": true, "unavailableTools": [],
                    "signIns": [{"providerId": "google-calendar", "toolIds": ["google_calendar"]},
                                {"providerId": "google-gmail", "toolIds": ["gmail"]}]}}
        """

    static let assistantWithNotice = """
        {"assistant": \(assistantJSON), "schedules": \(assistantSchedulesJSON),
         "notice": {"fromVersion": 2, "toVersion": 3, "removedSources": ["github"]},
         "missingSchedules": [
           {"id": "s-9c8d7e6f", "role": "watch", "label": "Evening wrap-up", "cadence": "weekday", "hourLocal": 17}]}
        """

    /// Device setup for an assistant made on the web: everything it can say.
    static let deviceSetup = AssistantDeviceSetup(
        name: "Chief of staff", emoji: "🗂️", offersNotifications: true,
        signIns: ["google-calendar", "google-gmail"], scheduledRunsOff: true, otherTimeZone: "America/Denver")

    static let assistantSchedules = [
        AssistantSchedule(
            scheduleId: "sp-1", label: "Chief of staff: brief", role: .brief, cadence: .weekday, hourLocal: 7,
            timezone: "America/Denver", nextRunAt: .now.addingTimeInterval(14 * 3600), customized: true),
        AssistantSchedule(
            scheduleId: "sp-2", label: "Chief of staff: check-in", role: .watch, cadence: .interval,
            intervalValue: 2, intervalUnit: .hours, timezone: "America/Denver", state: .paused,
            followsBlueprint: false),
    ]

    static let assistantSources = """
        {"blueprintId": "bp-1", "version": 3, "unavailableRequired": [],
         "sources": [
           {"toolId": "web_search", "displayName": "Web search", "description": "Search the public web.",
            "required": true, "selected": true, "wholeServer": true, "serverTools": []},
           {"toolId": "google_calendar", "displayName": "Calendar", "description": "Your events and invitations.",
            "requiresOauthProvider": "google-calendar", "recommended": true, "selected": true, "wholeServer": true,
            "serverTools": []},
           {"toolId": "gmail", "displayName": "Gmail", "requiresOauthProvider": "google-gmail",
            "wholeServer": false, "serverTools": [
              {"name": "Read mail", "ref": "gmail::read", "recommended": true, "selected": true},
              {"name": "Search mail", "ref": "gmail::search", "recommended": false, "selected": false}]},
           {"toolId": "drive", "displayName": "Drive", "description": "Files shared with you.",
            "requiresOauthProvider": "google-drive", "wholeServer": true, "serverTools": []}
         ]}
        """

    @MainActor
    static func pushModel() -> PushModel {
        let client = AgentCoreClient(
            server: server,
            transport: PreviewTransport(sessions: sessions, messages: messages)
        )
        return PushModel(
            api: SignedInAPI(client: client, sealed: "preview") {}, environment: .sandbox, server: server,
            preferences: PreviewPushPreferences())
    }

    /// Push preferences that never touch the device's real defaults.
    final class PreviewPushPreferences: PushPreferenceStore {
        private var turnedOff = false
        func isTurnedOff(for server: ServerConfiguration) -> Bool { turnedOff }
        func setTurnedOff(_ value: Bool, for server: ServerConfiguration) { turnedOff = value }
    }

    static let inboxItems = [
        InboxItem(
            id: "1795800000000-aaaaaaaaaaaa",
            kind: .needsUser(
                NeedsUser(
                    label: "Morning grant check",
                    prompts: [
                        .init(interruptId: "i-1", kind: "tool_approval", toolName: "send_email"),
                        .init(interruptId: "i-2", kind: "user_question", headline: "Which term?"),
                    ],
                    expiresAt: .now.addingTimeInterval(86_400 * 3), answerable: true, state: .waiting)),
            createdAt: .now.addingTimeInterval(-900), conversationId: "headless-1"),
        InboxItem(
            id: "1795700000000-bbbbbbbbbbbb",
            kind: .needsUser(
                NeedsUser(
                    label: "Weekly digest", prompts: [], expiresAt: nil, answerable: true,
                    state: .answered(decision: "approved"))),
            createdAt: .now.addingTimeInterval(-86_400), isRead: true),
        InboxItem(
            id: "1795600000000-cccccccccccc",
            kind: .watcherFound(label: "Grant watch", title: "A new call for proposals"),
            createdAt: .now.addingTimeInterval(-86_400 * 2), conversationId: "headless-3"),
        InboxItem(
            id: "1795400000000-eeeeeeeeeeee", kind: .project("project_invited"),
            createdAt: .now.addingTimeInterval(-86_400 * 9), isRead: true, projectName: "Example Project",
            actorName: "A Colleague"),
    ]

    static let transcript = Transcript(messages: [
        TranscriptMessage(
            id: "m-0", role: .user,
            items: [
                .text("Plan a field trip for the first week of March."), .attachment(.document, name: "agenda.pdf"),
            ]
        ),
        TranscriptMessage(
            id: "m-1", role: .assistant,
            items: [
                .text("I'll check the calendar first."),
                .tool(name: "read_calendar", outcome: .succeeded),
                .tool(name: "web_search", outcome: .failed),
                .text(
                    """
                    ## Options
                    - **Tuesday**: the museum is open late
                    - **Thursday**: buses are cheaper

                    Want me to book one?
                    """),
                .notShown,
            ]
        ),
        TranscriptMessage(
            id: "m-2", role: .assistant,
            items: [.tool(name: "send_email", outcome: .waiting)],
            prompts: [
                PendingPrompt(
                    id: "i-1", kind: .toolApproval(toolName: "send_email", message: "Send the booking email?"))
            ]
        ),
    ])

    static let markdownSample = """
        ## Room options

        Three rooms are free on **Tuesday**; the ~~library~~ is booked.

        | Room | Seats | Projector | Notes |
        |:-----|------:|:---------:|:------|
        | A-101 | 12 | Yes | Next to the elevator, quiet in the afternoon |
        | B-204 | 30 | Yes | Needs a key from the front desk |
        | C-002 | 8 | No | |

        - [x] Check availability
        - [ ] Book the room
          1. Pick a time
          2. Send the invite

        > Rooms book up fast, so reserve today.

        ```python
        print("booked")
        ```

        More at https://example.edu/rooms.

        | Room | Mon | Tue | Wed | Thu | Fri | Building |
        |------|-----|-----|-----|-----|-----|----------|
        | A-101 | Free | Booked | Free | Free | Booked | Administration |
        """

    private static var server: ServerConfiguration {
        do {
            return try ServerConfiguration(validating: "https://ai.example.edu/api")
        } catch {
            preconditionFailure("The example address is valid")
        }
    }

    private static let sessions = """
        {"sessions": [
          {"sessionId": "c-3", "title": "Plan the field trip", "lastMessageAt": "\(iso(-600))",
           "messageCount": 6, "unread": true},
          {"sessionId": "c-2", "title": "Weekly watch: new grants", "lastMessageAt": "\(iso(-86_400 * 2))",
           "messageCount": 2, "awaitingInput": "tool_approval"},
          {"sessionId": "c-1", "title": "Draft the welcome email", "lastMessageAt": "\(iso(-86_400 * 30))",
           "messageCount": 4}
        ]}
        """

    private static let messages = """
        {"messages": [
          {"id": "m-0", "role": "user", "content": [{"type": "text", "text": "Plan a field trip."}]},
          {"id": "m-1", "role": "assistant", "content": [{"type": "text", "text": "Here are **two** options."}]}
        ]}
        """

    static let threads = """
        [{"scope": "default", "title": "Chief of staff", "currentSessionId": "t-today", "day": "2026-12-01",
          "lastPostAt": "\(iso(-1_800))", "unread": true},
         {"scope": "ast-2", "title": "Research office", "currentSessionId": "t-other", "day": "2026-12-01"}]
        """

    private static let threadMessages = """
        {"messages": [
          {"id": "m-0", "role": "user", "createdAt": "\(iso(-2_400))",
           "content": [{"type": "text", "text": "<check_ins>\\n[]\\n</check_ins>\\n\\n> Two new calls for proposals\\n\\nWhich one fits my schedule?"}]},
          {"id": "m-1", "role": "assistant", "createdAt": "\(iso(-2_380))",
           "content": [{"type": "text", "text": "The **teaching grant**: it closes in April, after your deadline."}]}
        ],
         "threadPosts": [
          {"postId": "post-0", "postedAt": "\(iso(-7_200))", "label": "Morning brief", "kind": "brief",
           "runSessionId": "headless-1",
           "text": "Good morning.\\n\\nThree meetings today.",
           "parts": ["Good morning. Three meetings today, the first at 9.", "Your proposal draft is due Friday."]},
          {"postId": "post-1", "postedAt": "\(iso(-3_000))", "label": "Grant watch", "kind": "finding",
           "runSessionId": "headless-3", "taskIds": ["h-1"],
           "text": "Two new calls for proposals match your interests.",
           "items": [{"key": "k1", "title": "Early-career award"}, {"key": "k2", "title": "Teaching grant"}]},
          {"postId": "post-2", "postedAt": "\(iso(-900))", "label": "Morning grant check", "kind": "waiting",
           "runSessionId": "headless-1", "text": "Waiting for you: Allow send_email to run?"}
         ],
         "handoffs": [
          {"handoffId": "h-1", "sessionId": "t-today", "kind": "suggested", "status": "open",
           "title": "Draft a note to the program officer", "tldr": "The early-career call closes March 3.",
           "agentHint": "Writing helper", "request": ""}
         ]}
        """

    fileprivate static let notifications = """
        {"notifications": [
          {"notificationId": "1795800000000-aaaaaaaaaaaa", "kind": "agent_needs_input", "createdAt": "\(iso(-900))",
           "payload": {"sessionId": "headless-1", "label": "Morning grant check", "answerable": true,
             "expiresAt": "\(iso(86_400 * 3))",
             "prompts": [{"interruptId": "i-1", "kind": "tool_approval", "toolName": "send_email"},
                         {"interruptId": "i-2", "kind": "user_question", "headline": "Which term?"}]}},
          {"notificationId": "1795600000000-cccccccccccc", "kind": "agent_item", "createdAt": "\(iso(-86_400 * 2))",
           "readAt": "\(iso(-86_400))",
           "payload": {"sessionId": "headless-3", "label": "Grant watch", "title": "A new call for proposals"}}
        ], "unreadCount": 1}
        """

    fileprivate static let prompts = """
        {"prompts": [
          {"interruptId": "i-1", "kind": "tool_approval", "toolName": "send_email",
           "message": "Send the weekly summary?", "toolInput": "{\\"to\\": \\"user@example.edu\\"}"},
          {"interruptId": "i-2", "kind": "user_question",
           "questions": "[{\\"header\\": \\"Term\\", \\"question\\": \\"Which term?\\", \\"options\\": [{\\"label\\": \\"Spring\\"}, {\\"label\\": \\"Fall\\"}]}]"}
        ]}
        """

    private static func iso(_ offset: TimeInterval) -> String {
        Date.now.addingTimeInterval(offset).formatted(.iso8601)
    }
}

private struct PreviewTransport: HTTPTransport {
    let sessions: String
    let messages: String
    /// `GET /assistant`'s answer; setup and every write answer as one set up.
    var assistant: String = PreviewData.assistantOffered
    var threads: String = PreviewData.threads

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let url = request.url ?? URL(filePath: "/")
        let path = url.path()
        let body =
            if path.hasSuffix("/assistant/sources") {
                PreviewData.assistantSources
            } else if path.hasSuffix("/assistant") || path.hasSuffix("/assistant/schedules") {
                request.httpMethod == "GET" ? assistant : PreviewData.assistantCreated
            } else if path.hasSuffix("/connectors/") {
                PreviewData.connectorList
            } else if path.hasSuffix("/tools/") {
                PreviewData.toolList
            } else if path.hasSuffix("/status") {
                path.contains("google-drive") || path.contains("google-calendar")
                    ? #"{"connected": true}"# : #"{"connected": false}"#
            } else if path.hasSuffix("/schedules") {
                PreviewData.schedulesList
            } else if path.hasSuffix("/tasks") {
                PreviewData.taskList
            } else if path.contains("/tasks/") {
                PreviewData.changedTask(path: path)
            } else if path.hasSuffix("/runs/grant") {
                #"{"enabled": true}"#
            } else if path.hasSuffix("/threads") {
                threads
            } else if path.hasSuffix("/notes") {
                PreviewData.notes
            } else if path.hasSuffix("/done") {
                PreviewData.notesAfterDone
            } else if path.hasSuffix("/messages") {
                messages
            } else if path.hasSuffix("/files/presign") {
                #"{"uploadId": "up-1", "presignedUrl": "https://files.example.edu/up-1"}"#
            } else if path.hasSuffix("/preview-url") {
                #"{"url": "https://files.example.edu/up-1"}"#
            } else if path.contains("/handoffs/") {
                PreviewData.taskWithInstructions
            } else if path.hasSuffix("/prompts") {
                PreviewData.prompts
            } else if path.hasSuffix("/notifications") {
                PreviewData.notifications
            } else {
                sessions
            }
        guard let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil) else {
            throw URLError(.badServerResponse)
        }
        return (url.host() == "files.example.edu" ? PreviewData.picture : Data(body.utf8), response)
    }
}
