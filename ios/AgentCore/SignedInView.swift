import AgentCoreKit
import SwiftUI

/// The signed-in app: Today, Tasks and Schedules as tabs, each with the
/// account sheet (and Sign out) one tap away. The app is the user's one
/// standing thread, so it lists no other conversations.
struct SignedInView: View {
    let session: SessionModel
    let user: SessionUser
    let push: PushCenter
    @State private var inbox: InboxModel?
    @State private var pushModel: PushModel?
    @State private var today: TodayModel?
    @State private var tasks: TasksModel?
    @State private var schedules: SchedulesModel?
    @State private var connectors: ConnectorsModel?
    @State private var assistant: PersonalAssistantModel?
    @State private var pictures: PictureLoader?

    init(session: SessionModel, user: SessionUser, push: PushCenter) {
        self.session = session
        self.user = user
        self.push = push
        self._inbox = State(initialValue: session.makeInbox())
        self._pushModel = State(initialValue: session.makePush(environment: PushCenter.environment))
        let today = session.makeToday()
        self._today = State(initialValue: today)
        self._tasks = State(initialValue: today.flatMap { session.makeTasks(today: $0) })
        self._schedules = State(initialValue: session.makeSchedules())
        self._connectors = State(initialValue: session.makeConnectors())
        self._assistant = State(initialValue: session.makePersonalAssistant())
        self._pictures = State(initialValue: session.makePictures())
    }

    var body: some View {
        if let inbox, let pushModel, let today, let tasks, let schedules, let connectors, let assistant {
            SignedInTabs(
                inbox: inbox, pushModel: pushModel, today: today, tasks: tasks,
                schedules: schedules, connectors: connectors, assistant: assistant, push: push, session: session,
                user: user
            )
            .environment(\.pictureLoader, pictures)
        } else {
            // Signed in with no stored session can't last: the next check signs out.
            AccountView(session: session, user: user)
        }
    }
}

struct SignedInTabs: View {
    enum Section: Hashable {
        case today
        case tasks
        case schedules
    }

    let inbox: InboxModel
    let pushModel: PushModel
    let today: TodayModel
    let tasks: TasksModel
    let schedules: SchedulesModel
    /// The access screen's model, loaded in the background so it opens
    /// on the list.
    let connectors: ConnectorsModel
    /// The personal assistant: its onboarding while one is offered, and device
    /// setup for one made somewhere else (docs/specs/personal-assistants.md §8.1).
    let assistant: PersonalAssistantModel
    let push: PushCenter
    let session: SessionModel
    let user: SessionUser
    @State private var selection: Section = .today
    /// The assistant sheet that is up: the onboarding, or device setup.
    @State private var assistantFlow: AssistantFlow?
    /// The first-run check ran for this sign-in, so it never interrupts twice.
    @State private var checkedOnboarding = false
    @State private var dock = ComposerDock()
    @Environment(\.horizontalSizeClass) private var sizeClass

    var body: some View {
        TabView(selection: $selection) {
            // Always here: with no thread yet, Today offers Create a personal assistant
            // when a blueprint is offered, and otherwise says so and waits for one.
            Tab(value: Section.today) {
                TodayView(
                    today: today, inbox: inbox, connectors: connectors, assistant: assistant,
                    createAssistant: startOnboarding, pushModel: pushModel,
                    push: push, session: session, user: user)
            } label: {
                TabIcon(title: "Today", symbol: "message", selected: selection == .today, width: tabIconWidth)
            }
            .badge(today.unreadCount)
            // The inbox is behind this tab's bell, so its count is the tab's badge.
            Tab(value: Section.tasks) {
                TasksView(
                    tasks: tasks, today: today, inbox: inbox, schedules: schedules, pushModel: pushModel,
                    push: push, session: session, user: user, openThread: openThread,
                    openSchedules: { selection = .schedules })
            } label: {
                TabIcon(title: "Tasks", symbol: "checklist", selected: selection == .tasks, width: tabIconWidth)
            }
            .badge(inbox.unreadCount)
            // Hidden only when the server has scheduled runs off.
            if schedules.isAvailable {
                Tab(value: Section.schedules) {
                    SchedulesView(
                        schedules: schedules, pushModel: pushModel, push: push, session: session, user: user)
                } label: {
                    TabIcon(title: "Schedules", symbol: "clock", selected: selection == .schedules, width: tabIconWidth)
                }
            }
        }
        // On a phone, the open chat's composer sits beside the tab bar, which
        // shrinks while the user scrolls down to read.
        .dockingComposer(dock, enabled: sizeClass == .compact)
        // The badge needs the count before the inbox is ever opened.
        .task {
            if !inbox.hasLoaded {
                await inbox.refresh()
            }
        }
        // Whether the user has a thread or an assistant and, once they do, the
        // access screen's connectors, so Connected accounts opens on them. Someone with
        // neither has nothing to connect for, so they don't pay for the status reads.
        .task {
            async let threads: Void = today.refreshThreads()
            async let personal: Void = assistant.refresh()
            _ = await (threads, personal)
            if !today.threads.isEmpty || assistant.hasAssistant {
                await connectors.refresh()
            }
            checkOnboarding()
        }
        // Whether there is a Schedules tab, and its list ready when it's opened.
        .task {
            await schedules.refresh()
        }
        .onChange(of: schedules.isAvailable) { _, available in
            if !available, selection == .schedules { selection = .today }
        }
        // Push: what the server offers, and what the user already decided.
        .task {
            await pushModel.refreshStatus()
            await push.refreshAuthorization()
            checkOnboarding()
        }
        .sheet(item: $assistantFlow, onDismiss: { Task { await today.refresh() } }) { flow in
            switch flow {
            case .onboarding(let offer):
                AssistantSetupView(
                    model: assistant, offer: offer, connectors: connectors, pushModel: pushModel, push: push)
            case .deviceSetup(let setup):
                AssistantDeviceSetupView(setup: setup, connectors: connectors, pushModel: pushModel, push: push) {
                    assistantFlow = nil
                }
            }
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

    /// The first run after sign-in (§8.1), once the assistant, push and (for an
    /// assistant) the connectors have answered: the onboarding the first time a
    /// blueprint is offered on this phone, or device setup for an assistant made
    /// somewhere else. Each is remembered when shown. A tapped notification goes
    /// first; the check then waits for the next launch.
    private func checkOnboarding() {
        guard !checkedOnboarding, assistant.hasLoaded, pushModel.hasLoaded else { return }
        if assistant.hasAssistant, !connectors.hasLoaded { return }
        checkedOnboarding = true
        guard assistantFlow == nil, push.pendingRoute == nil else { return }
        let prompt = assistant.onboardingPrompt(
            offersNotifications: pushModel.available && push.authorization == .notDetermined,
            isSignedIn: { provider in
                connectors.connectors(for: [provider]).allSatisfy { connectors.state(of: $0) == .connected }
            })
        switch prompt {
        case .none:
            break
        case .intro:
            assistant.onboardingShown()
            startOnboarding()
        case .deviceSetup(let setup):
            assistant.deviceSetUp()
            assistantFlow = .deviceSetup(setup)
        }
    }

    /// Open the onboarding for the assistant on offer. The sheet keeps the offer it
    /// opened with: once the assistant is made the server stops sending one, and the
    /// sheet still has its last screen to show.
    private func startOnboarding() {
        guard let offer = assistant.offer else { return }
        assistantFlow = .onboarding(offer)
    }

    /// How wide each tab's icon is drawn, so that on a phone the floating tab bar
    /// (iOS 26 and later) spans the screen on every tab, as it does on Today while
    /// the composer is docked beside it. The bar sizes itself to its items, so a few
    /// bare icons leave it a narrow capsule. 360 points across the tabs is more than
    /// the widest phone's bar holds, and the bar caps anything wider at its full
    /// width. `nil` keeps the system's own icons: on iOS 18's full-width bar, on an
    /// iPad, and while the docked composer already stretches the bar.
    private var tabIconWidth: CGFloat? {
        guard #available(iOS 26.0, *), sizeClass == .compact, !dock.showsAccessory else { return nil }
        return 360 / CGFloat(schedules.isAvailable ? 3 : 2)
    }

    /// A tapped notification: a finding posted to a thread opens Today at its
    /// post; anything else opens the inbox, in the Tasks tab. The push carries ids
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
        selection = .tasks
        push.inboxRoute = route
    }

    /// Show a finding's post in Today. `false` when the user has no thread to show it in.
    private func openThread(_ item: InboxItem) -> Bool {
        guard let link = item.thread, !today.threads.isEmpty else { return false }
        selection = .today
        Task { await today.show(postId: link.postId, inSession: link.sessionId) }
        return true
    }

    private enum AssistantFlow: Identifiable {
        case onboarding(AssistantOffer)
        case deviceSetup(AssistantDeviceSetup)

        var id: String {
            switch self {
            case .onboarding: "onboarding"
            case .deviceSetup: "deviceSetup"
            }
        }
    }

    private struct Registration: Equatable {
        let token: Data?
        let available: Bool
        let turnedOff: Bool
    }
}

/// A tab's icon with no title under it: outlined until it is the selected tab,
/// then filled, or bolder for a symbol with no filled form. The tab bar would
/// fill every icon, so the variant is set here.
/// The title is still what VoiceOver reads.
private struct TabIcon: View {
    let title: LocalizedStringResource
    let symbol: String
    let selected: Bool
    /// Draw the icon on a canvas this wide, to widen its tab; `nil` for the system's own.
    var width: CGFloat?
    @Environment(\.legibilityWeight) private var legibilityWeight

    var body: some View {
        icon
            .accessibilityLabel(Text(title))
    }

    @ViewBuilder
    private var icon: some View {
        if let width,
            let image = selected
                ? WideTabSymbol.image(named: "\(symbol).fill", width: width, bold: legibilityWeight == .bold)
                    ?? WideTabSymbol.image(named: symbol, width: width, bold: true)
                : WideTabSymbol.image(named: symbol, width: width, bold: legibilityWeight == .bold)
        {
            Image(uiImage: image)
        } else {
            Image(systemName: symbol)
                .environment(\.symbolVariants, selected ? .fill : .none)
        }
    }
}

/// An SF Symbol at the tab bar's icon size, on a wider transparent canvas. The
/// floating tab bar sizes each item to its image, so the canvas widens the item.
/// The extra width is all on the leading side and outside the image's alignment
/// rect, so the bar still centres the symbol in its slot (and in the minimized
/// bar's button) and pins the badge to the symbol's corner, not the canvas's.
private enum WideTabSymbol {
    static func image(named name: String, width: CGFloat, bold: Bool) -> UIImage? {
        // The size the tab bar draws its own symbol icons at, measured on iOS 27.
        let configuration = UIImage.SymbolConfiguration(
            pointSize: 18, weight: bold ? .semibold : .regular, scale: .large)
        guard let symbol = UIImage(systemName: name, withConfiguration: configuration) else { return nil }
        let pad = max(0, width - symbol.size.width)
        let canvas = CGSize(width: symbol.size.width + pad, height: symbol.size.height)
        let wide = UIGraphicsImageRenderer(size: canvas).image { _ in
            symbol.draw(at: CGPoint(x: pad, y: 0))
        }
        let centred = wide.withAlignmentRectInsets(UIEdgeInsets(top: 0, left: pad, bottom: 0, right: 0))
        return centred.withRenderingMode(.alwaysTemplate)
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
    let today = PreviewData.today()
    SignedInTabs(
        inbox: PreviewData.inbox(), pushModel: PreviewData.pushModel(),
        today: today, tasks: PreviewData.tasks(today: today), schedules: PreviewData.schedules(),
        connectors: PreviewData.connectors(),
        assistant: PreviewData.personalAssistant(state: PreviewData.assistantCreated), push: PushCenter(),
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
