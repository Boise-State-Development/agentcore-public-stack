import AgentCoreKit
import SwiftUI

/// What a thread's task cards can do, handed down from the Today tab.
struct TaskCardActions {
    /// The cards a post offers.
    let cards: (ThreadPost) -> [TaskCard]
    /// The card a "started" or result post is about.
    let reported: (ThreadPost) -> TaskCard?
    /// Start the task as offered, in one tap.
    let start: (TaskCard) -> Void
    /// Open the Run sheet, to read or change the instructions first.
    let edit: (TaskCard) -> Void
    let notNow: (TaskCard) -> Void
    /// Open the task's own conversation.
    let open: (TaskCard) -> Void
    /// Why the last Start didn't take, if it didn't.
    let problem: (TaskCard) -> TaskRunProblem?

    static var none: TaskCardActions {
        TaskCardActions(
            cards: { _ in [] }, reported: { _ in nil }, start: { _ in }, edit: { _ in }, notNow: { _ in },
            open: { _ in }, problem: { _ in nil })
    }
}

/// Something the assistant offers to do, under its post (docs/specs/chief-of-staff-thread.md
/// §9.1, §9.9): the offer, why, and the solution itself (a drafted reply, the calendar
/// changes), to accept with Start or wave off with Not now. Once started it folds
/// down to how the task is getting on. The row decides the state; the card never guesses.
struct TaskCardView: View {
    let card: TaskCard
    let actions: TaskCardActions
    @State private var showsWholeProposal = false
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let state = card.state()
        Group {
            if state.isOffered {
                offer
            } else {
                progress(state)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(.secondarySystemBackground).opacity(0.55), in: shape(state))
        .overlay(shape(state).strokeBorder(Color(.separator)))
        .padding(.vertical, 6)
        .animation(.spring(duration: 0.3), value: state)
    }

    private func shape(_ state: TaskCard.State) -> RoundedRectangle {
        RoundedRectangle(cornerRadius: state.isOffered ? 24 : 20, style: .continuous)
    }

    // MARK: Offered

    private var offer: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 10) {
                TaskKindTile(kind: card.kind)
                Text(card.kind.label)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(.secondary)
            }
            VStack(alignment: .leading, spacing: 6) {
                Text(card.title)
                    .font(.title3.weight(.semibold))
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.isHeader)
                if let why = card.tldr {
                    Text(why)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            if let proposal = card.proposal {
                TaskProposal(kind: card.kind, text: proposal, showsAll: $showsWholeProposal)
            }
            HStack(spacing: 6) {
                if let agent = card.agentName ?? card.agentHint {
                    Text("Runs on \(agent)")
                        .lineLimit(1)
                }
                Spacer(minLength: 8)
                Button("Edit instructions") { actions.edit(card) }
                    .fontWeight(.medium)
            }
            .font(.caption)
            .foregroundStyle(.secondary)
            if let problem = actions.problem(card) {
                Label(problem.message, systemImage: "exclamationmark.circle")
                    .font(.footnote)
                    .foregroundStyle(.statusDanger)
                    .fixedSize(horizontal: false, vertical: true)
            }
            choices
        }
        .padding(18)
    }

    /// Not now and Start, side by side at equal width; stacked at the largest text sizes.
    @ViewBuilder
    private var choices: some View {
        let notNow = Button("Not now") { actions.notNow(card) }
            .buttonStyle(TaskChoiceStyle(isPrimary: false))
        let start = Button("Start") { actions.start(card) }
            .buttonStyle(TaskChoiceStyle(isPrimary: true))
        if typeSize.isAccessibilitySize {
            VStack(spacing: 8) {
                start
                notNow
            }
        } else {
            HStack(spacing: 10) {
                notNow
                start
            }
        }
    }

    // MARK: Started

    private func progress(_ state: TaskCard.State) -> some View {
        HStack(spacing: 12) {
            TaskKindTile(kind: card.kind)
            VStack(alignment: .leading, spacing: 3) {
                Text(card.title)
                    .font(.subheadline.weight(.semibold))
                    .lineLimit(2)
                TaskStateLine(state: state, statusLine: card.statusLine)
            }
            Spacer(minLength: 0)
            if card.targetSessionId != nil {
                Button(state == .waitingForYou ? "Answer" : "Open") { actions.open(card) }
                    .font(.footnote.weight(.semibold))
                    .buttonStyle(.bordered)
                    .buttonBorderShape(.capsule)
                    .controlSize(.small)
                    .accessibilityLabel(state == .waitingForYou ? Text("Answer the task") : Text("Open task"))
            }
        }
        .padding(14)
    }
}

/// The card's mark: what kind of help is on offer.
struct TaskKindTile: View {
    let kind: TaskCard.Kind

    var body: some View {
        Image(systemName: kind.symbol)
            .font(.system(size: 17, weight: .medium))
            .foregroundStyle(.tint)
            .frame(width: 38, height: 38)
            .background(Color(.tertiarySystemFill), in: .rect(cornerRadius: 11, style: .continuous))
            .accessibilityHidden(true)
    }
}

/// The solution itself: the reply as it would be sent, or what changes on the
/// calendar. Plain text, since a watch run wrote it from what it read.
struct TaskProposal: View {
    let kind: TaskCard.Kind
    let text: String
    @Binding var showsAll: Bool

    /// Longer than the folded block shows.
    private var isLong: Bool {
        text.count > 320 || text.split(separator: "\n", omittingEmptySubsequences: false).count > Self.foldedLines
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(kind.proposalHeading)
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
            Text(verbatim: text)
                .font(.callout)
                .lineLimit(showsAll ? nil : Self.foldedLines)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
            if isLong {
                Button(showsAll ? "Show less" : "Show more") {
                    withAnimation(.spring(duration: 0.25)) { showsAll.toggle() }
                }
                .font(.caption.weight(.semibold))
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(.tertiarySystemFill), in: .rect(cornerRadius: 14, style: .continuous))
    }

    private static let foldedLines = 6
}

/// The card's two answers: a filled pill for Start, an outlined one for Not now.
struct TaskChoiceStyle: ButtonStyle {
    let isPrimary: Bool
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.body.weight(.semibold))
            .foregroundStyle(isPrimary ? Color(.systemBackground) : Color.primary)
            .frame(maxWidth: .infinity, minHeight: 48)
            .background {
                if isPrimary {
                    Capsule().fill(Color.primary)
                } else {
                    Capsule().strokeBorder(Color(.separator), lineWidth: 1.5)
                }
            }
            .contentShape(.capsule)
            .opacity(configuration.isPressed ? 0.7 : isEnabled ? 1 : 0.4)
    }
}

extension TaskCard.Kind {
    var symbol: String {
        switch self {
        case .reply: "envelope"
        case .calendar: "calendar"
        case .other: "lightbulb"
        }
    }

    var label: String {
        switch self {
        case .reply: String(localized: "Draft reply")
        case .calendar: String(localized: "Calendar")
        case .other: String(localized: "Suggestion")
        }
    }

    /// What the proposal block is, above its text.
    var proposalHeading: String {
        switch self {
        case .reply: String(localized: "Draft")
        case .calendar: String(localized: "Changes")
        case .other: String(localized: "Plan")
        }
    }
}

extension TaskRunProblem {
    /// Why the task didn't start, for the card and the Run sheet.
    var message: String {
        switch self {
        case .alreadyHandled:
            String(localized: "This task was already run or set aside.")
        case .needsAgent:
            String(localized: "This thread has no Agent of its own. Run it from the web app, where you can choose one.")
        case .unavailable:
            String(localized: "That Agent isn't available to you any more.")
        case .signedOut:
            String(localized: "You've been signed out. Sign in again to run it.")
        case .unreachable:
            String(localized: "Couldn't reach the server. Nothing was run.")
        case .failed:
            String(localized: "The server couldn't start this task. Try again in a moment.")
        }
    }
}

/// How a task is getting on, in a few words.
struct TaskStateLine: View {
    let state: TaskCard.State
    let statusLine: String?

    var body: some View {
        HStack(spacing: 6) {
            switch state {
            case .starting, .working:
                ProgressView()
                    .controlSize(.mini)
            default:
                Image(systemName: symbol)
                    .foregroundStyle(color)
            }
            Text(text)
                .foregroundStyle(state == .waitingForYou ? AnyShapeStyle(.statusWarning) : AnyShapeStyle(.secondary))
        }
        .font(.footnote)
        .accessibilityElement(children: .combine)
    }

    private var text: String {
        switch state {
        case .offered: String(localized: "Offered")
        case .starting: String(localized: "Starting…")
        case .working: String(localized: "Working…")
        case .waitingForYou: String(localized: "Waiting for you")
        case .done: String(localized: "Done")
        case .stopped: statusLine ?? String(localized: "Stopped")
        case .expired: String(localized: "Expired")
        case .dismissed: String(localized: "Not now")
        case .other(let status): statusLine ?? status
        }
    }

    private var symbol: String {
        switch state {
        case .waitingForYou: "exclamationmark.bubble.fill"
        case .done: "checkmark.circle.fill"
        case .stopped: "stop.circle"
        case .expired: "clock"
        default: "circle"
        }
    }

    private var color: Color {
        switch state {
        case .waitingForYou: .statusWarning
        case .done: .statusSuccess
        default: .secondary
        }
    }
}

/// Edit instructions: what the Agent will be given, in full and editable, and Run
/// (§9.1). Start on the card runs the same thing unedited. The task runs in the
/// background in its own conversation; anything it would send, post or change still asks first.
struct RunTaskSheet: View {
    let today: TodayModel
    let card: TaskCard
    /// The thread's own name, for "Runs on" when no Agent was matched.
    let threadTitle: String?
    @State private var draft: TaskRunDraft?
    @State private var prompt = ""
    @State private var loadFailed = false
    @State private var running = false
    @State private var problem: TaskRunProblem?
    @State private var started = 0
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Group {
                if let draft {
                    form(draft)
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
            .navigationTitle("Run task")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Run") {
                        Task { await run() }
                    }
                    .disabled(draft == nil || running || prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
        }
        .task { await load() }
        .sensoryFeedback(.success, trigger: started)
        .interactiveDismissDisabled(running)
    }

    private func form(_ draft: TaskRunDraft) -> some View {
        Form {
            Section {
                Text(draft.card.title)
                    .font(.headline)
                if let why = draft.card.tldr {
                    Text(why)
                        .foregroundStyle(.secondary)
                }
                if let proposal = draft.card.proposal {
                    Text(verbatim: proposal)
                        .font(.callout)
                }
            }
            Section("Runs on") {
                Text(draft.agent?.name ?? threadTitle ?? String(localized: "This thread's Agent"))
            }
            Section {
                TextEditor(text: $prompt)
                    .frame(minHeight: 220)
                    .accessibilityLabel("Instructions")
            } header: {
                Text("Instructions")
            } footer: {
                Text(
                    "It runs in the background in its own conversation. Anything it would send, post or change asks you first."
                )
            }
            if let problem {
                Section {
                    Text(problem.message)
                        .foregroundStyle(.statusDanger)
                }
            }
        }
        .disabled(running)
    }

    private func load() async {
        loadFailed = false
        do {
            let draft = try await today.draft(for: card)
            prompt = draft.prompt
            self.draft = draft
        } catch {
            loadFailed = true
        }
    }

    private func run() async {
        guard let draft else { return }
        running = true
        problem = nil
        defer { running = false }
        do {
            try await today.run(draft, prompt: prompt)
            started += 1
            dismiss()
        } catch {
            problem = error
        }
    }
}

#Preview("Task cards") {
    ScrollView {
        VStack(spacing: 4) {
            ForEach(PreviewData.taskCards) { card in
                TaskCardView(card: card, actions: .none)
            }
        }
        .padding()
    }
}

#Preview("Task cards, dark") {
    ScrollView {
        VStack(spacing: 4) {
            ForEach(PreviewData.taskCards) { card in
                TaskCardView(card: card, actions: .none)
            }
        }
        .padding()
    }
    .preferredColorScheme(.dark)
}
