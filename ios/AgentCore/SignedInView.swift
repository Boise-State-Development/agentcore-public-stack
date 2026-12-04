import AgentCoreKit
import SwiftUI

/// The signed-in app: Today (when the user has a standing thread),
/// Conversations and the Inbox as tabs, each with the account sheet (and Sign
/// out) one tap away.
struct SignedInView: View {
    let session: SessionModel
    let user: SessionUser
    let push: PushCenter
    @State private var list: ConversationListModel?
    @State private var inbox: InboxModel?
    @State private var pushModel: PushModel?
    @State private var today: TodayModel?
    @State private var schedules: SchedulesModel?
    @State private var connectors: ConnectorsModel?

    init(session: SessionModel, user: SessionUser, push: PushCenter) {
        self.session = session
        self.user = user
        self.push = push
        self._list = State(initialValue: session.makeConversationList())
        self._inbox = State(initialValue: session.makeInbox())
        self._pushModel = State(initialValue: session.makePush(environment: PushCenter.environment))
        self._today = State(initialValue: session.makeToday())
        self._schedules = State(initialValue: session.makeSchedules())
        self._connectors = State(initialValue: session.makeConnectors())
    }

    var body: some View {
        if let list, let inbox, let pushModel, let today, let schedules, let connectors {
            SignedInTabs(
                list: list, inbox: inbox, pushModel: pushModel, today: today, schedules: schedules,
                connectors: connectors, push: push, session: session, user: user)
        } else {
            // Signed in with no stored session can't last: the next check signs out.
            AccountView(session: session, user: user)
        }
    }
}

struct SignedInTabs: View {
    enum Section: Hashable {
        case today
        case conversations
        case inbox
        case schedules
    }

    let list: ConversationListModel
    let inbox: InboxModel
    let pushModel: PushModel
    let today: TodayModel
    let schedules: SchedulesModel
    /// The access screen's model, loaded in the background so the sparkle opens
    /// on the list.
    let connectors: ConnectorsModel
    let push: PushCenter
    let session: SessionModel
    let user: SessionUser
    @State private var selection: Section = .conversations
    @State private var dock = ComposerDock()
    @Environment(\.horizontalSizeClass) private var sizeClass

    var body: some View {
        TabView(selection: $selection) {
            // Shown only while the server lists a thread: no build flag, nothing per deployment.
            if !today.threads.isEmpty {
                Tab("Today", systemImage: "message", value: Section.today) {
                    TodayView(
                        today: today, inbox: inbox, connectors: connectors, pushModel: pushModel, push: push,
                        session: session, user: user)
                }
                .badge(today.unreadCount)
            }
            Tab("Conversations", systemImage: "bubble.left.and.bubble.right", value: Section.conversations) {
                ConversationsView(list: list, pushModel: pushModel, push: push, session: session, user: user)
            }
            Tab("Inbox", systemImage: "tray", value: Section.inbox) {
                InboxView(
                    inbox: inbox, pushModel: pushModel, push: push, session: session, user: user,
                    openThread: openThread)
            }
            .badge(inbox.unreadCount)
            // Hidden only when the server has scheduled runs off.
            if schedules.isAvailable {
                Tab("Schedules", systemImage: "calendar.badge.clock", value: Section.schedules) {
                    SchedulesView(
                        schedules: schedules, pushModel: pushModel, push: push, session: session, user: user)
                }
            }
        }
        // On a phone, the open chat's composer sits beside the tab bar, which
        // shrinks while the user scrolls down to read.
        .dockingComposer(dock, enabled: sizeClass == .compact)
        // The badge needs the count before the Inbox tab is ever opened.
        .task {
            if !inbox.hasLoaded {
                await inbox.refresh()
            }
        }
        // Whether there is a Today tab at all and, once there is, its access
        // screen's connectors, so the sparkle opens on them. Nobody without a
        // thread can open that screen, so they don't pay for the status reads.
        .task {
            await today.refreshThreads()
            if !today.threads.isEmpty {
                await connectors.refresh()
            }
        }
        // Whether there is a Schedules tab, and its list ready when it's opened.
        .task {
            await schedules.refresh()
        }
        .onChange(of: schedules.isAvailable) { _, available in
            if !available, selection == .schedules { selection = .conversations }
        }
        .onChange(of: today.threads.isEmpty) { _, empty in
            if empty, selection == .today { selection = .conversations }
        }
        // Push: what the server offers, and what the user already decided.
        .task {
            await pushModel.refreshStatus()
            await push.refreshAuthorization()
        }
        .onChange(of: push.authorization, initial: true) { _, authorization in
            pushModel.authorization = authorization
        }
        // Each launch's token, once the server sends push here and the user hasn't
        // turned it off in the app.
        .task(
            id: Registration(
                token: push.deviceToken, available: pushModel.available, turnedOff: pushModel.turnedOffHere)
        ) {
            guard pushModel.available, !pushModel.turnedOffHere, let token = push.deviceToken else { return }
            await pushModel.register(deviceToken: token)
        }
        .onChange(of: inbox.unreadCount, initial: true) { _, count in
            push.setBadge(count)
        }
        .onChange(of: push.arrivals) {
            Task {
                await inbox.refresh()
                if !push.todayOnScreen { await today.refreshThreads() }
            }
        }
        .onChange(of: push.pendingRoute, initial: true) { _, route in
            guard let route else { return }
            push.pendingRoute = nil
            Task { await follow(route) }
        }
    }

    /// A tapped notification: a finding posted to a thread opens Today at its
    /// post; anything else goes to the Inbox, as before. The push carries ids
    /// only, so the row is read to learn where it was posted.
    private func follow(_ route: PushRoute) async {
        if case .conversation = route, !today.hasLoaded {
            await today.refreshThreads()
        }
        if case .conversation = route, let item = await inbox.fetch(id: route.notificationId),
            item.thread != nil, openThread(item)
        {
            Task { await inbox.markRead(item) }
            return
        }
        selection = .inbox
        push.inboxRoute = route
    }

    /// Show a finding's post in Today. `false` when the user has no thread to show it in.
    private func openThread(_ item: InboxItem) -> Bool {
        guard let link = item.thread, !today.threads.isEmpty else { return false }
        selection = .today
        Task { await today.show(postId: link.postId, inSession: link.sessionId) }
        return true
    }

    private struct Registration: Equatable {
        let token: Data?
        let available: Bool
        let turnedOff: Bool
    }
}

struct ConversationsView: View {
    let list: ConversationListModel
    let pushModel: PushModel
    let push: PushCenter
    let session: SessionModel
    let user: SessionUser
    @State private var selection: String?
    @State private var showingAccount = false

    /// The detail's selection while a new conversation is open. Not a server id.
    static let newConversation = "new-conversation"

    var body: some View {
        NavigationSplitView {
            ConversationListView(list: list, selection: $selection)
                .navigationTitle("Conversations")
                .toolbar {
                    AccountButton(showingAccount: $showingAccount, user: user)
                    ToolbarItem(placement: .topBarTrailing) {
                        Button {
                            selection = Self.newConversation
                        } label: {
                            Label("New conversation", systemImage: "square.and.pencil")
                        }
                    }
                }
        } detail: {
            if selection == Self.newConversation {
                ChatView(model: list.newChat())
                    .id(Self.newConversation)
            } else if let selection {
                ChatView(
                    model: list.chat(for: selection, title: list.conversations.first { $0.id == selection }?.title)
                )
                .id(selection)
            } else {
                ContentUnavailableView(
                    "Choose a conversation",
                    systemImage: "bubble.left.and.bubble.right",
                    description: Text("Pick one from the list, or start a new one.")
                )
            }
        }
        .sheet(isPresented: $showingAccount) {
            AccountView(
                session: session, user: user, showsDone: true,
                notifications: AccountNotifications(model: pushModel, center: push))
        }
    }
}

/// Opens the account sheet: the signed-in user's initial, in a circle.
struct AccountButton: ToolbarContent {
    @Binding var showingAccount: Bool
    let user: SessionUser

    var body: some ToolbarContent {
        ToolbarItem(placement: .topBarTrailing) {
            Button {
                showingAccount = true
            } label: {
                Monogram(user: user)
            }
            .accessibilityLabel("Account")
        }
    }
}

/// The push half of the account sheet, when there is a signed-in push model.
struct AccountNotifications {
    let model: PushModel
    let center: PushCenter
}

/// Who is signed in, where, notifications, and the way out.
struct AccountView: View {
    let session: SessionModel
    let user: SessionUser
    var showsDone = false
    var notifications: AccountNotifications?
    @State private var confirmingSignOut = false
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List {
                Section("Signed in as") {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(user.name ?? user.email ?? user.userId)
                            .font(.headline)
                        if let email = user.email, user.name != nil {
                            Text(email)
                                .foregroundStyle(.secondary)
                        }
                    }
                    .padding(.vertical, 4)
                }

                if let host = session.server?.baseURL.host() {
                    Section("Server") {
                        Text(host)
                    }
                }

                if let notifications, notifications.model.available {
                    NotificationsSection(model: notifications.model, center: notifications.center)
                }

                Section {
                    Button("Sign out", role: .destructive) {
                        confirmingSignOut = true
                    }
                    // On the button, so the dialog points at what was tapped.
                    .confirmationDialog(
                        "Sign out of AgentCore?",
                        isPresented: $confirmingSignOut,
                        titleVisibility: .visible
                    ) {
                        Button("Sign out", role: .destructive) {
                            Task { await session.signOut() }
                        }
                    } message: {
                        Text("You'll need to sign in again to use the app.")
                    }
                }
            }
            .navigationTitle("Account")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if showsDone {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Done") { dismiss() }
                    }
                }
            }
        }
    }
}

/// Turn this phone's notifications off and on, without leaving the app
/// (docs/specs/push-notifications.md §5.1). Off is remembered on the phone and
/// removes the token from the server, so nothing more is sent here.
struct NotificationsSection: View {
    let model: PushModel
    let center: PushCenter
    @State private var working = false

    var body: some View {
        Section {
            switch center.authorization {
            case .authorized:
                Toggle("On this phone", isOn: isOn)
                    .disabled(working)
            case .denied:
                Button("Open notification settings") {
                    if let url = URL(string: UIApplication.openNotificationSettingsURLString) {
                        UIApplication.shared.open(url)
                    }
                }
            case .notDetermined:
                Button("Turn on notifications") {
                    Task { await center.requestAuthorization() }
                }
            }
        } header: {
            Text("Notifications")
        } footer: {
            Text(footer)
        }
    }

    private var isOn: Binding<Bool> {
        Binding(
            get: { !model.turnedOffHere },
            set: { on in
                working = true
                Task {
                    if on {
                        await model.turnOn(deviceToken: center.deviceToken)
                    } else {
                        await model.turnOff()
                    }
                    working = false
                }
            }
        )
    }

    private var footer: String {
        switch center.authorization {
        case .denied:
            String(localized: "Notifications for this app are off in iOS Settings.")
        case .notDetermined:
            String(localized: "Get notified when a scheduled run needs you, or a watcher finds something.")
        case .authorized:
            model.turnedOffHere
                ? String(
                    localized: "This phone gets no notifications from this server. The inbox still has everything.")
                : String(localized: "Scheduled runs that need you, and other updates, reach this phone.")
        }
    }
}

#Preview("Signed in") {
    SignedInTabs(
        list: PreviewData.list(), inbox: PreviewData.inbox(), pushModel: PreviewData.pushModel(),
        today: PreviewData.today(), schedules: PreviewData.schedules(), connectors: PreviewData.connectors(),
        push: PushCenter(),
        session: PreviewData.session(), user: PreviewData.user)
}

#Preview("Account") {
    AccountView(session: PreviewData.session(), user: PreviewData.user, showsDone: true)
}

#Preview("Notifications") {
    List {
        NotificationsSection(model: PreviewData.pushModel(), center: PushCenter())
    }
}
