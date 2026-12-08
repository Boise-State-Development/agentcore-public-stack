import AgentCoreKit
import SwiftUI
import UIKit

/// The Today tab: the user's standing thread, laid out like a text conversation
/// (docs/specs/chief-of-staff-thread.md §5.2, §5.5). The agent's posts and
/// answers on the left, the user's messages on the right, one endless thread
/// across days.
struct TodayView: View {
    let today: TodayModel
    let inbox: InboxModel
    let connectors: ConnectorsModel
    /// The user's personal assistant: Set up your assistant while one is offered,
    /// and its settings from the header once there is one.
    let assistant: PersonalAssistantModel
    let pushModel: PushModel
    let push: PushCenter
    let session: SessionModel
    let user: SessionUser
    @State private var path: [String] = []
    @State private var reviewing: InboxItem?
    @State private var showingAccount = false
    /// The task card whose Run sheet is open, to read or edit its instructions.
    @State private var editing: TaskCard?
    /// Bumped when a Start was accepted, for the haptic.
    @State private var tasksStarted = 0
    /// The task card whose conversation is open.
    @State private var openTask: TaskCard?
    /// A paused task being answered here, from its card's Answer.
    @State private var answering: TaskWait?
    /// Whether the access screen the sparkle opens is up: what the agent can reach.
    @State private var showingAccess = false
    /// The thread's notes, with its open loops to mark done.
    @State private var notes: ThreadNotesModel?
    /// The setup sheet, from Set up your assistant.
    @State private var settingUp = false
    /// The assistant's settings, from the header.
    @State private var showingAssistant = false
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        NavigationStack(path: $path) {
            content
                .navigationTitle(today.thread?.title ?? "")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    // The thread's mark in the middle, no title text: the
                    // thread is the whole screen, so the header stays out of it.
                    ToolbarItem(placement: .principal) {
                        ThreadMark(today: today) { showingAccess = true }
                    }
                    if today.thread != nil {
                        ToolbarItem(placement: .topBarLeading) {
                            Button {
                                notes = today.notesModel()
                            } label: {
                                Label("Notes", systemImage: "list.bullet.clipboard")
                            }
                        }
                    }
                    if assistant.hasAssistant {
                        ToolbarItem(placement: .topBarLeading) {
                            Button {
                                showingAssistant = true
                            } label: {
                                Label("Assistant settings", systemImage: "slider.horizontal.3")
                            }
                        }
                    }
                    AccountButton(showingAccount: $showingAccount, user: user)
                }
                // "How I found this": the run's own conversation, read-only.
                .navigationDestination(for: String.self) { runSessionId in
                    TranscriptView(
                        model: inbox.transcript(for: runSessionId), title: String(localized: "How I found this"))
                }
                // A task's own conversation, to follow it or answer what it asks.
                .navigationDestination(item: $openTask) { card in
                    if let model = today.taskChat(for: card) {
                        ChatView(model: model)
                    }
                }
        }
        .task {
            await today.refresh()
            await today.markRead()
        }
        .onAppear { push.todayOnScreen = true }
        .onDisappear { push.todayOnScreen = false }
        .onChange(of: push.arrivals) {
            Task {
                await today.refresh()
                if push.todayOnScreen { await today.markRead() }
            }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                Task {
                    await today.refresh()
                    await assistant.refresh()
                }
            }
        }
        .sheet(item: $reviewing, onDismiss: { Task { await inbox.refresh() } }) { item in
            InboxReviewView(model: inbox.review(item)) {
                reviewing = nil
                if let conversationId = item.conversationId {
                    path.append(conversationId)
                }
            }
        }
        .sheet(isPresented: $showingAccount) {
            AccountView(
                session: session, user: user, showsDone: true,
                notifications: AccountNotifications(model: pushModel, center: push))
        }
        .sheet(item: $editing) { card in
            RunTaskSheet(today: today, card: card, threadTitle: today.thread?.title)
        }
        .sheet(
            item: $answering,
            onDismiss: {
                Task {
                    await inbox.refresh()
                    await today.refresh()
                }
            }
        ) { wait in
            TaskAnswerView(
                model: inbox.review(wait.item), card: wait.card,
                answered: { today.answered(wait.card) }
            ) {
                answering = nil
                openTask = wait.card
            }
        }
        .sheet(item: $notes) { model in
            ThreadNotesSheet(model: model)
        }
        .sheet(isPresented: $showingAccess) {
            ConnectorsView(model: connectors, name: ThreadMark.title(of: today))
        }
        .sheet(isPresented: $settingUp, onDismiss: { Task { await today.refresh() } }) {
            if let offer = assistant.offer {
                AssistantSetupView(
                    model: assistant, offer: offer, connectors: connectors, pushModel: pushModel, push: push)
            }
        }
        .sheet(isPresented: $showingAssistant) {
            AssistantSettingsView(model: assistant)
        }
        .sensoryFeedback(.success, trigger: tasksStarted)
    }

    @ViewBuilder
    private var content: some View {
        if let chat = today.chat {
            ThreadConversation(
                today: today, chat: chat, inbox: inbox,
                review: review,
                showRun: { path.append($0) },
                tasks: TaskCardActions(
                    cards: { today.taskCards(for: $0) },
                    reported: { today.reportedTask(for: $0) },
                    start: { card in
                        Task {
                            if await today.start(card) { tasksStarted += 1 }
                        }
                    },
                    edit: { editing = $0 },
                    notNow: { card in Task { await today.dismiss(card) } },
                    open: show(task:),
                    problem: { today.taskProblems[$0.handoffId] }
                )
            )
            .id(chat.conversationId)
        } else if today.hasLoaded, assistant.offersSetup, let offer = assistant.offer {
            AssistantOfferView(offer: offer) { settingUp = true }
        } else if today.hasLoaded, assistant.hasAssistant {
            ContentUnavailableView(
                "Your assistant is ready",
                systemImage: "sparkles",
                description: Text("Its morning brief and check-ins post here.")
            )
        } else if today.hasLoaded, assistant.hasLoaded {
            ContentUnavailableView(
                "Nothing here yet",
                systemImage: "message",
                description: Text("When a watcher that posts here finds something, it shows up in this thread.")
            )
        } else {
            ProgressView()
        }
    }

    /// A task waiting on the user is answered here when the phone can answer
    /// what it asks; any other task, or one it can't, opens its conversation.
    private func show(task card: TaskCard) {
        guard card.state() == .waitingForYou else {
            openTask = card
            return
        }
        Task {
            if let wait = await inbox.wait(forTask: card) {
                answering = wait
            } else {
                openTask = card
            }
        }
    }

    /// Answer a waiting run here when the inbox can; otherwise open its conversation.
    private func review(_ item: InboxItem) {
        Task { await inbox.markRead(item) }
        if let needsUser = item.needsUser, needsUser.canAnswerHere() {
            reviewing = item
        } else if let conversationId = item.conversationId {
            path.append(conversationId)
        }
    }
}

/// The header's middle: a mark for the thread, on glass. A tap opens what the
/// thread's agent can reach (`ConnectorsView`). With more than one thread (two
/// chief-of-staff Agents, say) it opens the switcher, which offers the same.
struct ThreadMark: View {
    let today: TodayModel
    let openAccess: () -> Void

    var body: some View {
        if today.threads.count > 1 {
            ThreadSwitcher(today: today, openAccess: openAccess) {
                mark
            }
            .accessibilityLabel(Text("Switch thread, \(title)"))
        } else {
            Button(action: openAccess) {
                mark
            }
            .buttonStyle(.plain)
            .accessibilityLabel(Text(title))
            .accessibilityHint(Text("Shows the accounts it can reach"))
        }
    }

    private var title: String { Self.title(of: today) }

    /// The thread's name, or "Thread" while it has none.
    static func title(of today: TodayModel) -> String {
        let title = today.thread?.title ?? ""
        return title.isEmpty ? String(localized: "Thread") : title
    }

    @ViewBuilder
    private var mark: some View {
        let icon = Image(systemName: "sparkles")
            .font(.title3.weight(.semibold))
            .foregroundStyle(.tint)
            .frame(width: 48, height: 48)
        if #available(iOS 26.0, *) {
            icon.glassEffect(.regular.interactive(), in: .circle)
        } else {
            icon.background(.bar, in: .circle)
        }
    }
}

/// With more than one thread (two chief-of-staff Agents, say), switch between them.
struct ThreadSwitcher<Mark: View>: View {
    let today: TodayModel
    let openAccess: () -> Void
    @ViewBuilder let label: Mark

    var body: some View {
        Menu {
            Button("Connected accounts", systemImage: "link", action: openAccess)
            Picker(
                "Thread",
                selection: Binding(
                    get: { today.thread?.scope ?? "" },
                    set: { today.select(scope: $0) }
                )
            ) {
                ForEach(today.threads) { thread in
                    Label {
                        Text(thread.title.isEmpty ? String(localized: "Thread") : thread.title)
                    } icon: {
                        Image(systemName: thread.unread ? "circle.fill" : "circle")
                    }
                    .tag(thread.scope)
                }
            }
        } label: {
            label
        }
    }
}

/// One thread: the days, then the composer below.
struct ThreadConversation: View {
    let today: TodayModel
    @Bindable var chat: ChatModel
    let inbox: InboxModel
    let review: (InboxItem) -> Void
    let showRun: (String) -> Void
    let tasks: TaskCardActions
    @State private var highlighted: String?
    /// The thread opened at its newest message once its day had loaded.
    @State private var openedAtBottom = false

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                // Eager, not lazy: a LazyVStack kept a stale height estimate for rows of
                // very different heights and stopped scrolling partway down the day (dev
                // check, ST.9). A day is tens of rows, and earlier days load on demand.
                VStack(alignment: .leading, spacing: 6) {
                    EarlierDays(today: today)
                    ForEach(today.sections()) { section in
                        DaySeparator(name: section.name)
                        ForEach(section.bursts) { burst in
                            BurstView(
                                burst: burst, inbox: inbox, highlighted: highlighted,
                                arrived: today.arrivedPostIds,
                                reply: { chat.quote = $0.firstLine },
                                showRun: showRun, answer: answer(for:), tasks: tasks
                            )
                        }
                    }
                    ThreadTurnStatus(chat: chat)
                    Color.clear.frame(height: 1).id(Self.bottom)
                }
                .padding(.horizontal)
                .padding(.vertical, 8)
                .frame(maxWidth: 760)
                .frame(maxWidth: .infinity)
                .animation(.spring(duration: 0.35), value: today.arrivals)
            }
            .defaultScrollAnchor(.bottom, for: .initialOffset)
            .defaultScrollAnchor(.bottom, for: .sizeChanges)
            // Scrolling near the top loads the day before. A day loaded above keeps the
            // view where it was, since size changes anchor to the bottom.
            .onScrollGeometryChange(for: Bool.self) { geometry in
                geometry.contentOffset.y + geometry.contentInsets.top < Self.loadEarlierDistance
            } action: { _, nearTop in
                if nearTop, today.chat?.transcript != nil {
                    Task { await today.loadEarlier() }
                }
            }
            .scrollDismissesKeyboard(.interactively)
            .dismissesKeyboardOnTap()
            .softScrollEdges()
            .sensoryFeedback(.impact(flexibility: .soft), trigger: today.arrivals)
            // A task that is starting or working is read again every few seconds while the thread is open.
            .task(id: today.hasTasksInFlight) { await today.followTasks() }
            // The day loads after the view appears, so the bottom anchor alone opens it
            // at the top. A jump to a post (a push or an inbox tap) wins.
            .onChange(of: chat.transcript == nil, initial: true) { _, loading in
                guard !loading, !openedAtBottom else { return }
                openedAtBottom = true
                Task {
                    try? await Task.sleep(for: .milliseconds(50))
                    guard today.focusPostId == nil, highlighted == nil else { return }
                    proxy.scrollTo(Self.bottom, anchor: .bottom)
                }
            }
            .onChange(of: today.focusPostId, initial: true) { _, postId in
                guard let postId else { return }
                today.focusPostId = nil
                scroll(to: postId, with: proxy)
            }
            .onChange(of: chat.pendingMessage) { _, pending in
                // The user's own message goes to the bottom, wherever they were reading.
                if pending != nil {
                    withAnimation { proxy.scrollTo(Self.bottom, anchor: .bottom) }
                }
            }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            VStack(spacing: 0) {
                if let quote = chat.quote {
                    ReplyQuoteBar(quote: quote) { chat.quote = nil }
                }
                ComposerSlot(model: chat)
            }
        }
        .docksComposer(of: chat)
    }

    private static let bottom = "thread-bottom"

    /// A waiting post answers in place when its run can still be answered and no
    /// task card under it already does.
    private func answer(for post: ThreadPost) -> (() -> Void)? {
        guard post.kind == .waiting, tasks.cards(post).isEmpty, let run = post.runSessionId,
            let item = inbox.openWait(forRun: run)
        else { return nil }
        return { review(item) }
    }

    /// How close to the top the user scrolls before the day before is read.
    private static let loadEarlierDistance: CGFloat = 400

    private func scroll(to postId: String, with proxy: ScrollViewProxy) {
        let target = "p-\(postId)"
        Task {
            // Let a just-loaded day lay out before scrolling into it.
            try? await Task.sleep(for: .milliseconds(150))
            withAnimation { proxy.scrollTo(target, anchor: .center) }
            highlighted = target
            try? await Task.sleep(for: .seconds(1.6))
            withAnimation { highlighted = nil }
        }
    }
}

/// The day before, loading or failed to load; the scroll position starts the load.
struct EarlierDays: View {
    let today: TodayModel

    var body: some View {
        if today.loadEarlierFailed {
            Button("Couldn't load earlier messages. Try again") {
                Task { await today.loadEarlier() }
            }
            .font(.footnote)
            .frame(maxWidth: .infinity)
        } else if today.isLoadingEarlier {
            ProgressView()
                .frame(maxWidth: .infinity)
                .padding(.vertical, 8)
        }
    }
}

/// "Today", "Yesterday", "Monday", or a date.
struct DaySeparator: View {
    let name: ThreadDayName

    var body: some View {
        Text(label)
            .font(.caption.weight(.semibold))
            .foregroundStyle(.secondary)
            .frame(maxWidth: .infinity)
            .padding(.top, 16)
            .padding(.bottom, 4)
            .accessibilityAddTraits(.isHeader)
    }

    private var label: String {
        switch name {
        case .today: String(localized: "Today")
        case .yesterday: String(localized: "Yesterday")
        case .weekday(let day): day.formatted(.dateTime.weekday(.wide))
        case .date(let day): day.formatted(.dateTime.weekday(.abbreviated).month(.abbreviated).day())
        }
    }
}

/// Messages that arrived together, under one time.
struct BurstView: View {
    let burst: ThreadBurst
    let inbox: InboxModel
    let highlighted: String?
    let arrived: Set<String>
    let reply: (ThreadPost) -> Void
    let showRun: (String) -> Void
    var answer: (ThreadPost) -> (() -> Void)? = { _ in nil }
    var tasks = TaskCardActions.none

    var body: some View {
        VStack(alignment: burst.isFromUser ? .trailing : .leading, spacing: 3) {
            if let time = burst.time {
                // On the side its bubbles are on, in line with their text.
                Text(time.formatted(date: .omitted, time: .shortened))
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: burst.isFromUser ? .trailing : .leading)
                    .padding(burst.isFromUser ? .trailing : .leading, burst.isFromUser ? 13 : 18)
                    .padding(.top, 10)
                    .padding(.bottom, 2)
            }
            ForEach(burst.entries) { entry in
                switch entry {
                case .post(let post):
                    PostView(
                        post: post, inbox: inbox, isHighlighted: highlighted == entry.id,
                        reply: { reply(post) }, showRun: showRun,
                        openTask: tasks.reported(post).map { card in { tasks.open(card) } },
                        answer: answer(post), hasTaskCard: !tasks.cards(post).isEmpty
                    )
                    .id(entry.id)
                    .transition(
                        arrived.contains(post.postId)
                            ? .asymmetric(insertion: .move(edge: .bottom).combined(with: .opacity), removal: .opacity)
                            : .identity)
                    ForEach(tasks.cards(post)) { card in
                        TaskCardView(card: card, actions: tasks)
                    }
                case .message(let message):
                    MessageBubbles(message: message)
                        .id(entry.id)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: burst.isFromUser ? .trailing : .leading)
    }
}

/// A watcher's post: its label, its bubbles sent together, its items, and the
/// way to how it was found. Long-press for Useful / Not useful; swipe to reply.
struct PostView: View {
    let post: ThreadPost
    let inbox: InboxModel
    let isHighlighted: Bool
    let reply: () -> Void
    let showRun: (String) -> Void
    /// Open the task a "started" or result post is about, when its card is loaded.
    var openTask: (() -> Void)?
    /// Answer the run this waiting post is about, when it still can be.
    var answer: (() -> Void)?
    /// A task card under the post opens its task, so the post needs no link of its own.
    var hasTaskCard = false
    @State private var swipe: CGFloat = 0

    private var feedback: InboxItem.Feedback? { inbox.feedback(forPost: post.postId) }
    private var canGiveFeedback: Bool { !inbox.feedbackRowIds(for: post).isEmpty }

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            if let label = post.label {
                if post.reportsTask {
                    // Like a reply to the task's card: which task this message is about.
                    Label(label, systemImage: "arrow.turn.down.right")
                        .lineLimit(1)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .padding(.leading, 12)
                        .accessibilityLabel(Text("About the task: \(label)"))
                } else if post.kind != .waiting {
                    // A wait says what it is in its bubble, and its card or Answer names it.
                    Label(label, systemImage: "sparkles")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .padding(.leading, 12)
                }
            }
            ForEach(Array(post.bubbles.enumerated()), id: \.offset) { index, text in
                AgentBubble(tapback: index == post.bubbles.count - 1 ? feedback : nil) {
                    MarkdownBlocksView(blocks: MarkdownBlock.parse(text), depth: 0)
                }
            }
            if post.items.count > 1 {
                ItemChips(items: post.items)
            }
            if let answer {
                Button(action: answer) {
                    Text("Answer")
                        .font(.caption.weight(.semibold))
                }
                .padding(.leading, 12)
                .padding(.top, 2)
            } else if let runSessionId = post.runSessionId, !(post.kind == .waiting && hasTaskCard) {
                Button {
                    if let openTask { openTask() } else { showRun(runSessionId) }
                } label: {
                    Text(post.reportsTask ? "Open task" : "How I found this")
                        .font(.caption.weight(.medium))
                }
                .padding(.leading, 12)
                .padding(.top, 2)
            }
        }
        .padding(6)
        .background(
            isHighlighted ? AnyShapeStyle(.tint.opacity(0.15)) : AnyShapeStyle(.clear), in: .rect(cornerRadius: 22)
        )
        .offset(x: swipe)
        .overlay(alignment: .leading) {
            if swipe > 12 {
                Image(systemName: "arrowshape.turn.up.left.fill")
                    .foregroundStyle(.secondary)
                    .offset(x: swipe - 28)
                    .accessibilityHidden(true)
            }
        }
        .contentShape(.rect)
        .gesture(
            SwipeToReplyGesture(
                changed: { swipe = min($0, Self.replyDistance + 20) },
                ended: {
                    if swipe > Self.replyDistance { reply() }
                    withAnimation(.spring(duration: 0.25)) { swipe = 0 }
                }
            )
        )
        .sensoryFeedback(.selection, trigger: swipe > Self.replyDistance)
        .contextMenu {
            if canGiveFeedback {
                Button {
                    Task { await inbox.setFeedback(feedback == .useful ? nil : .useful, for: post) }
                } label: {
                    Label("Useful", systemImage: feedback == .useful ? "hand.thumbsup.fill" : "hand.thumbsup")
                }
                Button {
                    Task { await inbox.setFeedback(feedback == .notUseful ? nil : .notUseful, for: post) }
                } label: {
                    Label(
                        "Not useful", systemImage: feedback == .notUseful ? "hand.thumbsdown.fill" : "hand.thumbsdown")
                }
            }
            Button(action: reply) {
                Label("Reply", systemImage: "arrowshape.turn.up.left")
            }
            Button {
                UIPasteboard.general.string = post.bubbles.joined(separator: "\n\n")
            } label: {
                Label("Copy", systemImage: "doc.on.doc")
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityAction(named: Text("Reply"), reply)
        // Read once the user has seen it, not when the thread opens.
        .onScrollVisibilityChange(threshold: 0.5) { visible in
            if visible {
                Task { await inbox.markRead(post: post.postId) }
            }
        }
    }

    private static let replyDistance: CGFloat = 60
}

/// A swipe to the right on a post, as in a messaging app. A UIKit pan that
/// begins only on a rightward, mostly sideways drag: a SwiftUI `DragGesture` on
/// a view inside a `ScrollView` takes vertical drags from the scroll on iOS 18,
/// and the posts fill the screen, so the thread couldn't scroll.
struct SwipeToReplyGesture: UIGestureRecognizerRepresentable {
    /// The rightward distance so far.
    let changed: (CGFloat) -> Void
    let ended: () -> Void

    func makeUIGestureRecognizer(context: Context) -> UIPanGestureRecognizer {
        let pan = UIPanGestureRecognizer()
        pan.delegate = context.coordinator
        return pan
    }

    func handleUIGestureRecognizerAction(_ recognizer: UIPanGestureRecognizer, context: Context) {
        switch recognizer.state {
        case .began, .changed:
            changed(max(0, recognizer.translation(in: recognizer.view).x))
        case .ended, .cancelled, .failed:
            ended()
        default:
            break
        }
    }

    func makeCoordinator(converter: CoordinateSpaceConverter) -> Coordinator {
        Coordinator()
    }

    final class Coordinator: NSObject, UIGestureRecognizerDelegate {
        func gestureRecognizerShouldBegin(_ recognizer: UIGestureRecognizer) -> Bool {
            guard let pan = recognizer as? UIPanGestureRecognizer else { return false }
            let velocity = pan.velocity(in: pan.view)
            return velocity.x > 0 && abs(velocity.x) > abs(velocity.y) * 1.5
        }
    }
}

/// 👍 or 👎 on a post's corner.
struct Tapback: View {
    let feedback: InboxItem.Feedback

    var body: some View {
        Image(systemName: feedback == .useful ? "hand.thumbsup.fill" : "hand.thumbsdown.fill")
            .font(.caption2)
            .foregroundStyle(.white)
            .padding(5)
            .background(.accentFill, in: .circle)
            .overlay(Circle().strokeBorder(Color(.systemBackground), lineWidth: 2))
            .offset(x: 8, y: -8)
            .accessibilityLabel(feedback == .useful ? Text("Marked useful") : Text("Marked not useful"))
    }
}

/// A post's items, when it reported more than one.
struct ItemChips: View {
    let items: [ThreadPost.Item]

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                    Text(item.title)
                        .font(.caption)
                        .lineLimit(1)
                        .padding(.vertical, 5)
                        .padding(.horizontal, 10)
                        .background(.fill.tertiary, in: .capsule)
                }
            }
            .padding(.horizontal, 6)
        }
    }
}

/// A stored or streaming message as bubbles: the user's on the right in the
/// accent colour, the agent's on the left. Its prompts sit under it.
struct MessageBubbles: View {
    let message: TranscriptMessage

    var body: some View {
        VStack(alignment: message.role == .user ? .trailing : .leading, spacing: 6) {
            if !message.items.isEmpty {
                if message.role == .user {
                    UserBubble {
                        VStack(alignment: .leading, spacing: 8) { items }
                    }
                } else if message.id == "live-answer" {
                    // Still streaming: the streaming parser keeps the settled part between draws.
                    AgentBubble {
                        VStack(alignment: .leading, spacing: 8) { items }
                    }
                } else {
                    AgentBubble {
                        VStack(alignment: .leading, spacing: 8) { items }
                    }
                    .contextMenu {
                        Button {
                            UIPasteboard.general.string = plainText
                        } label: {
                            Label("Copy", systemImage: "doc.on.doc")
                        }
                    }
                }
            }
            ForEach(message.prompts) { prompt in
                PromptCard(prompt: prompt)
            }
        }
        .frame(maxWidth: .infinity, alignment: message.role == .user ? .trailing : .leading)
    }

    private var items: some View {
        ForEach(Array(message.items.enumerated()), id: \.offset) { _, item in
            ItemView(item: item)
        }
    }

    private var plainText: String {
        message.items.compactMap {
            if case .text(let text) = $0 { return text }
            return nil
        }.joined(separator: "\n\n")
    }
}

/// The agent's side: a neutral bubble on the left, with the user's tapback on
/// its corner.
struct AgentBubble<Content: View>: View {
    var tapback: InboxItem.Feedback?
    @ViewBuilder let content: Content

    var body: some View {
        content
            .padding(.vertical, 9)
            .padding(.horizontal, 13)
            .background(Color(.secondarySystemBackground), in: .rect(cornerRadius: 18))
            .overlay(alignment: .topTrailing) {
                if let tapback {
                    Tapback(feedback: tapback)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.trailing, 44)
    }
}

/// The user's side: an accent bubble on the right.
struct UserBubble<Content: View>: View {
    @ViewBuilder let content: Content

    var body: some View {
        content
            .foregroundStyle(.white)
            .tint(.white)
            .padding(.vertical, 9)
            .padding(.horizontal, 13)
            .background(.accentFill, in: .rect(cornerRadius: 18))
            .frame(maxWidth: .infinity, alignment: .trailing)
            .padding(.leading, 44)
    }
}

/// The three dots while the thread's own answer is on its way.
struct TypingBubble: View {
    var body: some View {
        AgentBubble {
            HStack(spacing: 4) {
                ForEach(0..<3) { index in
                    Circle()
                        .frame(width: 7, height: 7)
                        .foregroundStyle(.secondary)
                        .phaseAnimator([0.3, 1.0]) { dot, phase in
                            dot.opacity(phase)
                        } animation: { _ in
                            .easeInOut(duration: 0.5).delay(Double(index) * 0.15)
                        }
                }
            }
            .padding(.vertical, 4)
        }
        .accessibilityElement()
        .accessibilityLabel(Text("Typing"))
    }
}

/// How the thread's own turn is going, under the last message: typing, or why
/// a message didn't get its answer.
struct ThreadTurnStatus: View {
    let chat: ChatModel

    var body: some View {
        if chat.isAnswering, !chat.messages.contains(where: { $0.id == "live-answer" }) {
            TypingBubble()
                .padding(.top, 6)
        }
        if let failure = chat.live?.failureNotInText {
            Label(failure, systemImage: "exclamationmark.triangle")
                .font(.callout)
                .foregroundStyle(.statusDanger)
        }
        if chat.wasStopped, chat.live != nil {
            Label("Stopped", systemImage: "stop.circle")
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
        if let problem = chat.sendProblem {
            VStack(alignment: .leading, spacing: 8) {
                SendProblemText(problem: problem)
                if problem == .connectionLost {
                    Button("Refresh") {
                        Task { await chat.refresh() }
                    }
                    .buttonStyle(.bordered)
                }
            }
            .font(.callout)
            .foregroundStyle(.secondary)
        }
    }
}

/// The post being replied to, above the composer.
struct ReplyQuoteBar: View {
    let quote: String
    let cancel: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            RoundedRectangle(cornerRadius: 2)
                .fill(.tint)
                .frame(width: 3)
            VStack(alignment: .leading, spacing: 2) {
                Text("Replying to")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(.secondary)
                Text(quote)
                    .font(.footnote)
                    .lineLimit(1)
            }
            Spacer()
            Button(action: cancel) {
                Image(systemName: "xmark.circle.fill")
                    .foregroundStyle(.secondary)
            }
            .accessibilityLabel("Don't reply to this")
        }
        .fixedSize(horizontal: false, vertical: true)
        .padding(.horizontal)
        .padding(.vertical, 8)
        .background(.bar)
    }
}

#Preview("Today") {
    // The tabs load the assistant in the app; a preview of the tab alone does it here.
    let assistant = PreviewData.personalAssistant(state: PreviewData.assistantCreated)
    TodayView(
        today: PreviewData.today(), inbox: PreviewData.inbox(), connectors: PreviewData.connectors(),
        assistant: assistant, pushModel: PreviewData.pushModel(),
        push: PushCenter(), session: PreviewData.session(), user: PreviewData.user
    )
    .task { await assistant.refresh() }
}

#Preview("Today, assistant offered") {
    let assistant = PreviewData.personalAssistant()
    TodayView(
        today: PreviewData.today(threads: "[]"), inbox: PreviewData.inbox(), connectors: PreviewData.connectors(),
        assistant: assistant, pushModel: PreviewData.pushModel(),
        push: PushCenter(), session: PreviewData.session(), user: PreviewData.user
    )
    .task { await assistant.refresh() }
}

#Preview("Bubbles") {
    ScrollView {
        VStack(spacing: 8) {
            PostView(
                post: PreviewData.threadPost, inbox: PreviewData.inbox(), isHighlighted: false, reply: {},
                showRun: { _ in })
            MessageBubbles(
                message: TranscriptMessage(id: "u", role: .user, items: [.text("> The budget email\n\nDraft a reply")]))
            TypingBubble()
            ReplyQuoteBar(quote: "Two new calls for proposals match your interests") {}
        }
        .padding()
    }
}
