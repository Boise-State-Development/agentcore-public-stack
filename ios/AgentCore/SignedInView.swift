import AgentCoreKit
import SwiftUI

/// The signed-in app: Conversations and the Inbox as tabs, each with the
/// account sheet (and Sign out) one tap away.
struct SignedInView: View {
    let session: SessionModel
    let user: SessionUser
    let push: PushCenter
    @State private var list: ConversationListModel?
    @State private var inbox: InboxModel?
    @State private var pushModel: PushModel?

    init(session: SessionModel, user: SessionUser, push: PushCenter) {
        self.session = session
        self.user = user
        self.push = push
        self._list = State(initialValue: session.makeConversationList())
        self._inbox = State(initialValue: session.makeInbox())
        self._pushModel = State(initialValue: session.makePush(environment: PushCenter.environment))
    }

    var body: some View {
        if let list, let inbox, let pushModel {
            SignedInTabs(list: list, inbox: inbox, pushModel: pushModel, push: push, session: session, user: user)
        } else {
            // Signed in with no stored session can't last: the next check signs out.
            AccountView(session: session, user: user)
        }
    }
}

struct SignedInTabs: View {
    enum Section: Hashable {
        case conversations
        case inbox
    }

    let list: ConversationListModel
    let inbox: InboxModel
    let pushModel: PushModel
    let push: PushCenter
    let session: SessionModel
    let user: SessionUser
    @State private var selection: Section = .conversations

    var body: some View {
        TabView(selection: $selection) {
            Tab("Conversations", systemImage: "bubble.left.and.bubble.right", value: Section.conversations) {
                ConversationsView(list: list, pushModel: pushModel, push: push, session: session, user: user)
            }
            Tab("Inbox", systemImage: "tray", value: Section.inbox) {
                InboxView(inbox: inbox, pushModel: pushModel, push: push, session: session, user: user)
            }
            .badge(inbox.unreadCount)
        }
        // The badge needs the count before the Inbox tab is ever opened.
        .task {
            if !inbox.hasLoaded {
                await inbox.refresh()
            }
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
            Task { await inbox.refresh() }
        }
        .onChange(of: push.pendingRoute, initial: true) { _, route in
            if route != nil {
                selection = .inbox
            }
        }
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
                    AccountButton(showingAccount: $showingAccount)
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

/// Opens the account sheet.
struct AccountButton: ToolbarContent {
    @Binding var showingAccount: Bool

    var body: some ToolbarContent {
        ToolbarItem(placement: .topBarTrailing) {
            Button {
                showingAccount = true
            } label: {
                Label("Account", systemImage: "person.crop.circle")
            }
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
        list: PreviewData.list(), inbox: PreviewData.inbox(), pushModel: PreviewData.pushModel(), push: PushCenter(),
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
