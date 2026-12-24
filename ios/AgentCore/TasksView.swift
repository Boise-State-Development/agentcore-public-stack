import AgentCoreKit
import SwiftUI

/// Where the Tasks tab can go: the inbox behind its bell, a run's conversation
/// to read, or a task's own to write in.
enum TasksRoute: Hashable {
    case inbox
    case conversation(String)
    case task(TaskCard)
}

/// The Tasks tab (docs/specs/chief-of-staff-thread.md §9.11): add a task, start
/// one the assistant suggests, answer or open one that's under way, mark one
/// done, delete one. The bell opens the inbox, which has everything else.
struct TasksView: View {
    let tasks: TasksModel
    let today: TodayModel
    let inbox: InboxModel
    let schedules: SchedulesModel
    let pushModel: PushModel
    let push: PushCenter
    let session: SessionModel
    let user: SessionUser
    /// Opens a finding's post in the Today tab; `false` when there is no thread to open.
    var openThread: (InboxItem) -> Bool = { _ in false }
    /// Shows the Schedules tab.
    var openSchedules: () -> Void = {}
    @State private var path: [TasksRoute] = []
    @State private var filter = Filter.all
    @State private var showsResolved = false
    @State private var editing: TaskCard?
    @State private var answering: TaskWait?
    @State private var showingAccount = false
    @State private var failure: LocalizedStringResource?
    /// Bumped when a task starts or is marked done, for the haptic.
    @State private var succeeded = 0
    @Environment(\.scenePhase) private var scenePhase

    enum Filter: Hashable, CaseIterable {
        case all, suggested, scheduled

        var title: LocalizedStringResource {
            switch self {
            case .all: "All"
            case .suggested: "Suggested"
            case .scheduled: "Scheduled"
            }
        }
    }

    var body: some View {
        NavigationStack(path: $path) {
            list
                .navigationTitle("Tasks")
                .toolbar {
                    ToolbarItem(placement: .topBarTrailing) { bell }
                    AccountButton(showingAccount: $showingAccount, user: user)
                }
                .navigationDestination(for: TasksRoute.self) { route in
                    switch route {
                    case .inbox:
                        InboxView(inbox: inbox, pushModel: pushModel, push: push, path: $path, openThread: openThread)
                    case .conversation(let conversationId):
                        TranscriptView(model: inbox.transcript(for: conversationId), title: nil)
                    case .task(let card):
                        if let model = today.taskChat(for: card) {
                            ChatView(model: model)
                        }
                    }
                }
        }
        .task { await tasks.refresh() }
        .task(id: tasks.hasTasksInFlight) { await tasks.follow() }
        .onChange(of: push.arrivals) { Task { await tasks.refresh() } }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { Task { await tasks.refresh() } }
        }
        // A tapped notification: the inbox opens it once it is on screen.
        .onChange(of: push.inboxRoute, initial: true) { _, route in
            if route != nil, path.first != .inbox { path = [.inbox] }
        }
        .sheet(item: $editing) { card in
            TaskOfferSheet(
                today: today, card: card, thread: tasks.thread, inbox: inbox,
                ran: { tasks.moved(card) }, notNow: { dismiss(card) })
        }
        .sheet(item: $answering, onDismiss: { Task { await inbox.refresh() } }) { wait in
            TaskAnswerView(
                model: inbox.review(wait.item), card: wait.card,
                answered: {
                    today.answered(wait.card)
                    tasks.moved(wait.card)
                }
            ) {
                answering = nil
                path.append(.task(wait.card))
            }
        }
        .attachmentPickers(for: tasks.attachments)
        .sheet(isPresented: $showingAccount) {
            AccountView(
                session: session, user: user, showsDone: true,
                notifications: AccountNotifications(model: pushModel, center: push))
        }
        .alert(
            "That didn’t go through", isPresented: Binding(get: { failure != nil }, set: { if !$0 { failure = nil } }),
            presenting: failure
        ) { _ in
            Button("OK", role: .cancel) {}
        } message: { message in
            Text(message)
        }
        .sensoryFeedback(.success, trigger: succeeded)
    }

    private var bell: some View {
        Button {
            path = [.inbox]
        } label: {
            Label("Inbox", systemImage: inbox.unreadCount > 0 ? "bell.badge" : "bell")
        }
        .accessibilityValue(inbox.unreadCount > 0 ? Text("\(inbox.unreadCount) unread") : Text(""))
    }

    private var list: some View {
        List {
            Section {
                Picker("Show", selection: $filter) {
                    ForEach(Filter.allCases, id: \.self) { Text($0.title).tag($0) }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .listRowBackground(Color.clear)
                .listRowInsets(EdgeInsets())
            }
            if filter == .scheduled {
                scheduled
            } else {
                taskSections
            }
        }
        .refreshable {
            if filter == .scheduled {
                await schedules.refresh()
            } else {
                await tasks.refresh()
            }
        }
        .animation(.default, value: tasks.tasks)
    }

    // MARK: Tasks

    /// Not now, from a suggestion's sheet.
    private func dismiss(_ card: TaskCard) {
        Task {
            if await today.dismiss(card) {
                await tasks.refresh()
            } else {
                failure = "Couldn't put that task away. Try again."
            }
        }
    }

    @ViewBuilder
    private var taskSections: some View {
        let groups = TaskGroups(tasks.tasks)
        if tasks.isAvailable, let thread = tasks.thread {
            AddTaskSection(tasks: tasks, thread: thread)
        }
        if let problem = tasks.problem {
            Section {
                LoadProblemText(problem: problem)
                    .font(.footnote)
                Button("Try again") { Task { await tasks.refresh() } }
            }
        }
        if filter == .all, !groups.active.isEmpty {
            section("Active", groups.active)
        }
        if !groups.suggested.isEmpty {
            section("Suggested", groups.suggested)
        }
        if filter == .all, !groups.resolved.isEmpty {
            Section(isExpanded: $showsResolved) {
                ForEach(groups.resolved) { row($0) }
            } header: {
                Button {
                    withAnimation { showsResolved.toggle() }
                } label: {
                    HStack {
                        Text("Resolved · \(groups.resolved.count)")
                        Image(systemName: "chevron.right")
                            .font(.caption.weight(.semibold))
                            .rotationEffect(.degrees(showsResolved ? 90 : 0))
                            .accessibilityHidden(true)
                    }
                    .contentShape(.rect)
                }
                .buttonStyle(.plain)
                .accessibilityValue(showsResolved ? Text("Expanded") : Text("Collapsed"))
            }
        }
        if groups.suggested.isEmpty, filter == .suggested || (groups.active.isEmpty && groups.resolved.isEmpty) {
            emptySection
        }
    }

    private func section(_ title: LocalizedStringKey, _ cards: [TaskCard]) -> some View {
        Section {
            ForEach(cards) { row($0) }
        } header: {
            HStack(spacing: 4) {
                Text(title)
                Text(verbatim: "· \(cards.count)")
            }
        }
    }

    @ViewBuilder
    private var emptySection: some View {
        if !tasks.hasLoaded {
            Section {
                ProgressView()
                    .frame(maxWidth: .infinity)
                    .listRowBackground(Color.clear)
            }
        } else if tasks.problem == nil {
            ContentUnavailableView {
                Label(filter == .suggested ? "Nothing suggested" : "No tasks yet", systemImage: "checklist")
            } description: {
                if !tasks.isAvailable {
                    Text("Tasks aren't available on this server.")
                } else if filter == .suggested {
                    Text("Your check-ins add tasks here when they find something.")
                } else {
                    Text("Add one, or start one your check-ins suggest.")
                }
            }
            .listRowBackground(Color.clear)
        }
    }

    private func row(_ card: TaskCard) -> some View {
        let done = card.resolvedAt != nil
        let moving = !done && card.state().isInFlight
        return TaskRow(
            card: card, busy: tasks.busy.contains(card.handoffId),
            toggleDone: { setDone(card, !done) }, start: { start(card) }, open: { open(card) }
        )
        .swipeActions(edge: .leading) {
            if !moving { doneButton(card, done).tint(.accentFill) }
        }
        .swipeActions(edge: .trailing) {
            if !moving { deleteButton(card) }
        }
        .contextMenu {
            if !done, card.state().isOffered {
                Button("Start", systemImage: "play") { start(card) }
                Button("Edit instructions", systemImage: "pencil") { editing = card }
            }
            if card.targetSessionId != nil {
                Button("Open task", systemImage: "bubble.left.and.text.bubble.right") { path.append(.task(card)) }
            }
            if !moving {
                doneButton(card, done)
                deleteButton(card)
            }
        }
    }

    private func doneButton(_ card: TaskCard, _ done: Bool) -> some View {
        Button(done ? "Reopen" : "Mark done", systemImage: done ? "arrow.uturn.backward" : "checkmark") {
            setDone(card, !done)
        }
    }

    private func deleteButton(_ card: TaskCard) -> some View {
        Button("Delete", systemImage: "trash", role: .destructive) {
            Task {
                if await !tasks.delete(card) { failure = "Couldn't delete that task. Try again." }
            }
        }
    }

    private func setDone(_ card: TaskCard, _ done: Bool) {
        Task {
            if await tasks.setDone(card, done) {
                succeeded += 1
            } else {
                failure = "Couldn't change that task. Try again."
            }
        }
    }

    private func start(_ card: TaskCard) {
        Task {
            if let problem = await tasks.start(card) {
                failure = "\(problem.message)"
            } else {
                succeeded += 1
            }
        }
    }

    /// A suggestion opens its instructions; a task waiting on the user is
    /// answered here when the phone can; any other opens its conversation.
    private func open(_ card: TaskCard) {
        if card.resolvedAt == nil, card.state().isOffered {
            editing = card
        } else if card.resolvedAt == nil, card.state() == .waitingForYou {
            Task {
                if let wait = await inbox.wait(forTask: card) {
                    answering = wait
                } else {
                    path.append(.task(card))
                }
            }
        } else if card.targetSessionId != nil {
            path.append(.task(card))
        }
    }

    // MARK: Scheduled

    @ViewBuilder
    private var scheduled: some View {
        if !schedules.schedules.isEmpty {
            Section {
                ForEach(schedules.personal + schedules.inProjects) { schedule in
                    Button(action: openSchedules) {
                        ScheduleRow(schedule: schedule, busy: schedules.busy.contains(schedule.scheduleId))
                    }
                    .buttonStyle(.plain)
                    .accessibilityHint("Opens Schedules")
                }
            }
        }
        if let problem = schedules.problem {
            Section {
                LoadProblemText(problem: problem)
                    .font(.footnote)
                Button("Try again") { Task { await schedules.refresh() } }
            }
        } else if !schedules.hasLoaded {
            ProgressView()
                .frame(maxWidth: .infinity)
                .listRowBackground(Color.clear)
        } else if !schedules.isAvailable {
            ContentUnavailableView("Schedules aren't available on this server.", systemImage: "clock")
                .listRowBackground(Color.clear)
        } else {
            Section {
                Button(schedules.schedules.isEmpty ? "New schedule" : "Manage schedules", action: openSchedules)
            }
        }
    }
}

/// The box a task is typed in. Return is a new line; the arrow sends it.
private struct AddTaskSection: View {
    let tasks: TasksModel
    let thread: StandingThread
    @State private var draft = ""
    @State private var agentId = ""
    @FocusState private var focused: Bool

    private var canAdd: Bool {
        !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !tasks.isAdding
            && !tasks.attachments.isUploading && (thread.hasOwnAgent || !agentId.isEmpty)
    }

    var body: some View {
        Section {
            AttachmentTray(attachments: tasks.attachments)
            HStack(alignment: .bottom, spacing: 10) {
                AttachButton(attachments: tasks.attachments)
                    .buttonStyle(.borderless)
                TextField("Add a task and it starts right away", text: $draft, axis: .vertical)
                    .lineLimit(1...6)
                    .focused($focused)
                    .padding(.vertical, 4)
                    .onChange(of: draft) { tasks.clearAddProblem() }
                Button {
                    Task { await add() }
                } label: {
                    if tasks.isAdding {
                        ProgressView()
                    } else {
                        Image(systemName: "arrow.up.circle.fill")
                            .font(.title2)
                    }
                }
                .buttonStyle(.borderless)
                .disabled(!canAdd)
                .accessibilityLabel("Add and start")
            }
            if !thread.hasOwnAgent {
                Picker("Who does it", selection: $agentId) {
                    Text("Choose an Agent").tag("")
                    ForEach(tasks.agents) { Text($0.name).tag($0.agentId) }
                }
                .task { await tasks.loadAgents() }
            }
            if let problem = tasks.addProblem {
                Text(problem.message)
                    .font(.footnote)
                    .foregroundStyle(.statusDanger)
            }
        } footer: {
            Text("It asks you before it sends or changes anything.")
        }
    }

    private func add() async {
        let sent = draft
        // What was typed meanwhile is the next task.
        if await tasks.add(sent, agentId: agentId.isEmpty ? nil : agentId), draft == sent {
            draft = ""
            focused = false
        }
    }
}

/// One task: done or not, what it is, how it's getting on, and Start for a suggestion.
struct TaskRow: View {
    let card: TaskCard
    var busy = false
    var toggleDone: () -> Void = {}
    var start: () -> Void = {}
    var open: () -> Void = {}

    var body: some View {
        let done = card.resolvedAt != nil
        let state = card.state()
        HStack(spacing: 12) {
            if !done, state.isInFlight {
                ProgressView()
                    .frame(width: 26)
            } else {
                Button(action: toggleDone) {
                    Image(systemName: done ? "checkmark.circle.fill" : "circle")
                        .font(.title3)
                        .foregroundStyle(done ? AnyShapeStyle(.tint) : AnyShapeStyle(.secondary))
                        .frame(width: 26, height: 32)
                        .contentShape(.rect)
                }
                .buttonStyle(.borderless)
                .disabled(busy)
                .accessibilityLabel(done ? "Reopen \(card.title)" : "Mark \(card.title) done")
            }
            Button(action: open) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(card.title)
                        .font(.body.weight(done ? .regular : .medium))
                        .foregroundStyle(done ? .secondary : .primary)
                        .lineLimit(2)
                    detail(state, done: done)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(.rect)
            }
            .buttonStyle(.plain)
            if !done, state.isOffered {
                Button("Start", action: start)
                    .font(.footnote.weight(.semibold))
                    .buttonStyle(.bordered)
                    .buttonBorderShape(.capsule)
                    .controlSize(.small)
                    .disabled(busy)
                    .accessibilityLabel("Start \(card.title)")
            }
        }
        .padding(.vertical, 2)
    }

    @ViewBuilder
    private func detail(_ state: TaskCard.State, done: Bool) -> some View {
        if done {
            age
        } else {
            switch state {
            case .offered:
                if let why = card.tldr { Text(why) } else { age }
            case .starting: Text("Starting…")
            case .working: Text("Working…")
            case .waitingForYou: Text("Waiting for you").foregroundStyle(.statusWarning)
            case .done: Text("Ready for review").foregroundStyle(.statusSuccess)
            case .stopped: Text(card.statusLine ?? String(localized: "Stopped"))
            default: age
            }
        }
    }

    @ViewBuilder
    private var age: some View {
        if let date = card.resolvedAt ?? card.updatedAt ?? card.createdAt {
            Text(RowDate.text(for: date))
        }
    }
}

#Preview("Tasks") {
    let today = PreviewData.today()
    TasksView(
        tasks: PreviewData.tasks(today: today), today: today, inbox: PreviewData.inbox(),
        schedules: PreviewData.schedules(), pushModel: PreviewData.pushModel(), push: PushCenter(),
        session: PreviewData.session(), user: PreviewData.user
    )
    .task { await today.refreshThreads() }
}

#Preview("Task rows") {
    List {
        ForEach(PreviewData.taskCards) { TaskRow(card: $0) }
    }
}
