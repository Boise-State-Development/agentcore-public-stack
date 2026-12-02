import AgentCoreKit
import SwiftUI

/// What a thread's task cards can do, handed down from the Today tab.
struct TaskCardActions {
    /// The cards a post offers.
    let cards: (ThreadPost) -> [TaskCard]
    /// Open the Run sheet.
    let approve: (TaskCard) -> Void
    let notNow: (TaskCard) -> Void
    /// Open the task's own conversation.
    let open: (TaskCard) -> Void

    static var none: TaskCardActions {
        TaskCardActions(cards: { _ in [] }, approve: { _ in }, notNow: { _ in }, open: { _ in })
    }
}

/// A task a watcher offers to do, under its post (docs/specs/chief-of-staff-thread.md
/// §9.1, §9.6): what, why and which Agent, then Approve / Not now, or how the task
/// is getting on. The row decides the state; the card never guesses.
struct TaskCardView: View {
    let card: TaskCard
    let actions: TaskCardActions

    var body: some View {
        let state = card.state()
        VStack(alignment: .leading, spacing: 8) {
            Label {
                Text(card.title)
                    .font(.subheadline.weight(.semibold))
            } icon: {
                Image(systemName: "checklist")
                    .foregroundStyle(.tint)
            }
            if let why = card.tldr {
                Text(why)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            if let agent = card.agentName ?? card.agentHint {
                Text("Agent: \(agent)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            if state.isOffered {
                HStack(spacing: 8) {
                    Button("Approve") { actions.approve(card) }
                        .buttonStyle(.borderedProminent)
                    Button("Not now") { actions.notNow(card) }
                        .buttonStyle(.bordered)
                }
                .controlSize(.small)
                .padding(.top, 2)
            } else {
                HStack(spacing: 8) {
                    TaskStateLine(state: state, statusLine: card.statusLine)
                    Spacer(minLength: 0)
                    if card.targetSessionId != nil {
                        // Answer opens what the task asks when the phone can answer it.
                        Button(state == .waitingForYou ? "Answer" : "Open task") { actions.open(card) }
                            .font(.footnote.weight(.semibold))
                    }
                }
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(.systemBackground), in: .rect(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(.tint.opacity(state.isOffered ? 0.5 : 0.2)))
        .padding(.leading, 6)
        .padding(.trailing, 44)
        .animation(.default, value: state)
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
                .foregroundStyle(state == .waitingForYou ? AnyShapeStyle(.orange) : AnyShapeStyle(.secondary))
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
        case .waitingForYou: .orange
        case .done: .green
        default: .secondary
        }
    }
}

/// Approve: the instructions the Agent will be given, in full and editable, and
/// Run (§9.1). The task runs in the background in its own conversation; anything
/// it would send, post or change still asks first.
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
                    Text(message(for: problem))
                        .foregroundStyle(.red)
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

    private func message(for problem: TaskRunProblem) -> String {
        switch problem {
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

#Preview("Task cards") {
    ScrollView {
        VStack(spacing: 10) {
            ForEach(PreviewData.taskCards) { card in
                TaskCardView(card: card, actions: .none)
            }
        }
        .padding()
    }
}
