import AgentCoreKit
import SwiftUI

/// A task the assistant suggests, with what the user needs to decide (docs/specs/chief-of-staff-thread.md
/// §9.11): why it was offered, what it proposes, the message it came from, and the exact instructions its
/// Agent gets. The user can add a note or files, or change the instructions, then Start it or say Not now.
/// It runs in the background in its own conversation; anything it would send, post or change still asks first.
struct TaskOfferSheet: View {
    let today: TodayModel
    let card: TaskCard
    /// The thread the task runs for, whose own Agent does it when no other is named.
    let thread: StandingThread?
    let inbox: InboxModel
    /// Opened to change the instructions, so they are unfolded.
    var opensInstructions = false
    /// Called once the server took the run.
    var ran: () -> Void = {}
    var notNow: () -> Void = {}
    @State private var draft: TaskRunDraft?
    @State private var prompt = ""
    @State private var note = ""
    @State private var agentId = ""
    @State private var attachments: AttachmentList
    /// The message that offered it, once found.
    @State private var post: ThreadPost?
    @State private var showsInstructions = false
    @State private var showsWholeProposal = false
    @State private var loadFailed = false
    @State private var running = false
    @State private var problem: TaskRunProblem?
    @State private var started = 0
    @Environment(\.dismiss) private var dismiss
    private static let instructionsId = "instructions"

    init(
        today: TodayModel, card: TaskCard, thread: StandingThread?, inbox: InboxModel, opensInstructions: Bool = false,
        ran: @escaping () -> Void = {}, notNow: @escaping () -> Void = {}
    ) {
        self.today = today
        self.card = card
        self.thread = thread
        self.inbox = inbox
        self.opensInstructions = opensInstructions
        self.ran = ran
        self.notNow = notNow
        self._attachments = State(initialValue: AttachmentList(api: today.api))
    }

    var body: some View {
        NavigationStack {
            Group {
                if let draft {
                    ScrollViewReader { proxy in
                        offer(draft)
                            .task {
                                // Edit instructions was tapped, so open on them, once the form has laid out.
                                guard opensInstructions else { return }
                                try? await Task.sleep(for: .milliseconds(100))
                                withAnimation { proxy.scrollTo(Self.instructionsId, anchor: .top) }
                            }
                    }
                } else if loadFailed {
                    ContentUnavailableView {
                        Label("Couldn't open this task", systemImage: "exclamationmark.triangle")
                    } actions: {
                        Button("Try again") {
                            Task { await load() }
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(.accentFill)
                    }
                } else {
                    ProgressView()
                }
            }
            .navigationTitle(card.isUsersOwn ? "Your task" : "Suggested task")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close") { dismiss() }
                        .disabled(running)
                }
            }
            // "How I found this": the run's own conversation, read-only.
            .navigationDestination(for: String.self) { runSessionId in
                TranscriptView(model: inbox.transcript(for: runSessionId), title: String(localized: "How I found this"))
            }
        }
        .attachmentPickers(for: attachments)
        .task { await load() }
        .sensoryFeedback(.success, trigger: started)
        .interactiveDismissDisabled(running)
    }

    private func offer(_ draft: TaskRunDraft) -> some View {
        Form {
            Section {
                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 10) {
                        TaskKindTile(kind: card.kind)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(card.isUsersOwn ? String(localized: "Your task") : card.kind.label)
                                .font(.subheadline.weight(.semibold))
                            dates(draft.card)
                                .font(.footnote)
                                .foregroundStyle(.secondary)
                        }
                    }
                    Text(draft.card.title)
                        .font(.title3.weight(.semibold))
                        .accessibilityAddTraits(.isHeader)
                    if let why = draft.card.tldr {
                        Text(why)
                            .foregroundStyle(.secondary)
                    }
                    if let proposal = draft.card.proposal {
                        TaskProposal(kind: draft.card.kind, text: proposal, showsAll: $showsWholeProposal)
                    }
                }
                .padding(.vertical, 4)
            }
            if let post {
                source(post, itemKey: draft.card.itemKey)
            }
            Section {
                DisclosureGroup("What \(agentName(draft)) will be told", isExpanded: $showsInstructions) {
                    TextEditor(text: $prompt)
                        .frame(minHeight: 180)
                        .accessibilityLabel("Instructions")
                }
                .id(Self.instructionsId)
            }
            if needsAgent(draft) {
                Section {
                    Picker("Who does it", selection: $agentId) {
                        Text("Choose an Agent").tag("")
                        ForEach(today.agents ?? []) { Text($0.name).tag($0.agentId) }
                    }
                }
            }
            Section {
                AttachmentTray(attachments: attachments)
                HStack(alignment: .bottom, spacing: 8) {
                    AttachButton(attachments: attachments)
                        .buttonStyle(.borderless)
                    TextField("Anything to change or keep in mind", text: $note, axis: .vertical)
                        .lineLimit(1...6)
                        .padding(.vertical, 6)
                        .accessibilityLabel("Note")
                        .onChange(of: note) { _, typed in
                            let most = TaskRunDraft.maxNoteLength(after: prompt)
                            if typed.count > most { note = String(typed.prefix(most)) }
                        }
                }
            } header: {
                Text("Add a note or files (optional)")
            }
        }
        .disabled(running)
        .scrollDismissesKeyboard(.interactively)
        .safeAreaInset(edge: .bottom) { choices(draft) }
    }

    private func dates(_ card: TaskCard) -> Text {
        let suggested = card.createdAt.map { $0.formatted(.relative(presentation: .named)) }
        let expires = card.expiresAt.map { $0.formatted(.dateTime.month(.abbreviated).day()) }
        return switch (suggested, expires) {
        case (let suggested?, let expires?): Text("Suggested \(suggested) · Expires \(expires)")
        case (let suggested?, nil): Text("Suggested \(suggested)")
        case (nil, let expires?): Text("Expires \(expires)")
        case (nil, nil): Text("Suggested")
        }
    }

    private func source(_ post: ThreadPost, itemKey: String?) -> some View {
        Section("Where this came from") {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 4) {
                    Text(post.label ?? String(localized: "Your thread"))
                        .fontWeight(.medium)
                    if let postedAt = post.postedAt {
                        Text(verbatim: "· \(postedAt.formatted(date: .abbreviated, time: .shortened))")
                    }
                }
                .font(.footnote)
                .foregroundStyle(.secondary)
                if let itemKey, let item = post.items.first(where: { $0.key == itemKey }) {
                    Text(item.title)
                        .fontWeight(.medium)
                }
                ForEach(Array(post.bubbles.enumerated()), id: \.offset) { _, text in
                    MarkdownBlocksView(blocks: MarkdownBlock.parse(text), depth: 0)
                }
                .font(.callout)
            }
            if let runSessionId = post.runSessionId {
                NavigationLink("How I found this", value: runSessionId)
            }
        }
    }

    private func choices(_ draft: TaskRunDraft) -> some View {
        VStack(spacing: 10) {
            if let problem {
                Text(problem.message)
                    .font(.footnote)
                    .foregroundStyle(.statusDanger)
            }
            HStack(spacing: 10) {
                Button("Not now") {
                    notNow()
                    dismiss()
                }
                .buttonStyle(TaskChoiceStyle(isPrimary: false))
                Button {
                    Task { await run() }
                } label: {
                    if running {
                        ProgressView()
                            .tint(Color(.systemBackground))
                    } else {
                        Text("Start")
                    }
                }
                .buttonStyle(TaskChoiceStyle(isPrimary: true))
                .disabled(attachments.isUploading || (needsAgent(draft) && agentId.isEmpty))
            }
            Text("\(agentName(draft)) works in the background and asks you before it sends or changes anything.")
                .font(.caption)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
        }
        .disabled(running)
        .padding(.horizontal)
        .padding(.vertical, 10)
        .background(.bar)
    }

    /// No Agent was named and the thread has none of its own, so the user picks one.
    private func needsAgent(_ draft: TaskRunDraft) -> Bool {
        draft.agent == nil && thread?.hasOwnAgent == false
    }

    private func agentName(_ draft: TaskRunDraft) -> String {
        if let agent = draft.agent { return agent.name }
        if needsAgent(draft) {
            return today.agents?.first { $0.agentId == agentId }?.name ?? String(localized: "the Agent")
        }
        return thread.flatMap { $0.title.isEmpty ? nil : $0.title } ?? String(localized: "the Agent")
    }

    private func load() async {
        loadFailed = false
        do {
            let draft = try await today.draft(for: card)
            prompt = draft.prompt
            // A proposal already says what would happen; without one the instructions do.
            showsInstructions = opensInstructions || draft.card.proposal == nil
            self.draft = draft
        } catch {
            loadFailed = true
            return
        }
        post = await today.offer(of: card)
    }

    private func run() async {
        guard let draft else { return }
        running = true
        problem = nil
        defer { running = false }
        do {
            try await today.run(
                draft, prompt: prompt, agentId: agentId.isEmpty ? nil : agentId, note: note,
                fileUploadIds: attachments.uploadIds)
            started += 1
            ran()
            dismiss()
        } catch {
            problem = error
        }
    }
}

#Preview("Suggested task") {
    let today = PreviewData.today()
    TaskOfferSheet(today: today, card: PreviewData.taskCards[0], thread: today.thread, inbox: PreviewData.inbox())
        .task { await today.refresh() }
}
