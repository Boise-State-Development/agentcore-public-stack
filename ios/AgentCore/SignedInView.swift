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
                ConversationsView(list: list, session: session, user: user)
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
        // Each launch's token, once the server sends push here.
        .task(id: Registration(token: push.deviceToken, available: pushModel.available)) {
            guard pushModel.available, let token = push.deviceToken else { return }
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
    }
}

struct ConversationsView: View {
    let list: ConversationListModel
    let session: SessionModel
    let user: SessionUser
    @State private var selection: String?
    @State private var showingAccount = false

    var body: some View {
        NavigationSplitView {
            ConversationListView(list: list, selection: $selection)
                .navigationTitle("Conversations")
                .toolbar { AccountButton(showingAccount: $showingAccount) }
        } detail: {
            if let selection {
                TranscriptView(
                    model: list.transcript(for: selection),
                    title: list.conversations.first { $0.id == selection }?.title
                )
                .id(selection)
            } else {
                ContentUnavailableView(
                    "Choose a conversation",
                    systemImage: "bubble.left.and.bubble.right",
                    description: Text("Pick one from the list to read it.")
                )
            }
        }
        .sheet(isPresented: $showingAccount) {
            AccountView(session: session, user: user, showsDone: true)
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

/// Who is signed in, where, and the way out.
struct AccountView: View {
    let session: SessionModel
    let user: SessionUser
    var showsDone = false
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

#Preview("Signed in") {
    SignedInTabs(
        list: PreviewData.list(), inbox: PreviewData.inbox(), pushModel: PreviewData.pushModel(), push: PushCenter(),
        session: PreviewData.session(), user: PreviewData.user)
}

#Preview("Account") {
    AccountView(session: PreviewData.session(), user: PreviewData.user, showsDone: true)
}
