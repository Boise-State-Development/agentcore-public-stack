import AgentCoreKit
import SwiftUI

/// Answer a paused task from its card (docs/specs/chief-of-staff-thread.md §9.1):
/// what the task wants to send or change, readably, with Approve / Decline; a
/// question or a form when it asks one. Nothing has been sent until the user
/// answers. The answer resumes the task in the background, as the inbox's
/// review does (docs/specs/answer-from-inbox.md §3.5).
struct TaskAnswerView: View {
    @State private var model: InboxReviewModel
    let card: TaskCard
    /// Called once the answer has been sent, so the card can show Working.
    let answered: () -> Void
    let openTask: () -> Void
    @State private var decided = 0
    @Environment(\.dismiss) private var dismiss

    init(model: InboxReviewModel, card: TaskCard, answered: @escaping () -> Void, openTask: @escaping () -> Void) {
        self._model = State(initialValue: model)
        self.card = card
        self.answered = answered
        self.openTask = openTask
    }

    var body: some View {
        NavigationStack {
            content
                .navigationTitle("Answer the task")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { toolbar }
        }
        .interactiveDismissDisabled(model.phase == .sending)
        .sensoryFeedback(.success, trigger: decided)
        .onChange(of: wasSent) { _, sent in
            if sent { answered() }
        }
        .task {
            if model.phase == .loading {
                await model.load()
            }
        }
    }

    /// The answer has left: the task is carrying on, or has already ended.
    private var wasSent: Bool {
        switch model.phase {
        case .following, .ended: true
        default: false
        }
    }

    @ViewBuilder
    private var content: some View {
        switch model.phase {
        case .loading:
            ProgressView()
        case .answering, .sending:
            TaskPromptsForm(model: model, card: card)
                .safeAreaInset(edge: .bottom) {
                    if model.isApprovalsOnly {
                        decisionBar
                    }
                }
        case .following:
            ContentUnavailableView {
                Label("Sent", systemImage: "paperplane")
            } description: {
                Text("The task is carrying on. Its result will be posted in this thread.")
            } actions: {
                PulseOrb()
                    .padding(.top, 8)
                    .accessibilityLabel("Waiting for the task")
            }
        case .ended(let outcome):
            outcomeView(outcome)
        case .lost:
            result(
                "No word yet", symbol: "questionmark.circle",
                detail: "The task didn't report back. Its conversation will have the result.")
        case .alreadyAnswered:
            result(
                "Already answered", symbol: "checkmark.circle",
                detail: "This was answered somewhere else before your answer arrived.")
        case .expired:
            result("Expired", symbol: "clock.badge.xmark", detail: "This expired before it was answered.")
        case .scheduledRunsOff:
            result(
                "Background runs are off", symbol: "pause.circle",
                detail: "Turn scheduled runs back on in the web app's Schedules page, then answer again.")
        case .openConversationInstead:
            result(
                "Answer this one in the task", symbol: "bubble.left.and.text.bubble.right",
                detail: "It needs something this screen can't do, like a sign-in. Open the task to answer it.")
        case .failed(let problem):
            ContentUnavailableView {
                Label("Couldn't load this", systemImage: "exclamationmark.bubble")
            } description: {
                LoadProblemText(problem: problem)
            } actions: {
                Button("Try again") {
                    Task { await model.load() }
                }
                .buttonStyle(.borderedProminent)
                .tint(.accentFill)
            }
        }
    }

    /// Decline and Approve, one tap each, for a pause that is only approvals.
    private var decisionBar: some View {
        HStack(spacing: 10) {
            Button {
                Task { await decide(false) }
            } label: {
                Text("Decline")
                    .frame(maxWidth: .infinity, minHeight: 34)
            }
            .buttonStyle(.bordered)
            Button {
                Task { await decide(true) }
            } label: {
                Text("Approve")
                    .frame(maxWidth: .infinity, minHeight: 34)
            }
            .buttonStyle(.borderedProminent)
            .tint(.accentFill)
        }
        .font(.body.weight(.semibold))
        .controlSize(.large)
        .disabled(model.phase == .sending)
        .padding(.horizontal)
        .padding(.vertical, 10)
        .background(.bar)
    }

    private func decide(_ approve: Bool) async {
        decided += 1
        await model.decideAll(approve: approve)
    }

    @ViewBuilder
    private func outcomeView(_ outcome: RunStatus.Outcome) -> some View {
        switch outcome {
        case .running, .finished:
            result(
                "Done", symbol: "checkmark.circle", detail: "The task finished. Its result is posted in this thread.")
        case .waitingAgain:
            result(
                "It needs you again", symbol: "exclamationmark.bubble",
                detail: "The task carried on and stopped at another step. Answer it from its card.")
        case .needsConnection:
            result(
                "Connect an account", symbol: "link",
                detail: "The task needs an account connected. Open it on the web to connect it.")
        case .failed(let error):
            result(
                "The task stopped", symbol: "xmark.octagon",
                detail: error ?? String(localized: "It stopped with an error. Its conversation may say more."))
        }
    }

    private func result(_ title: LocalizedStringKey, symbol: String, detail: String) -> some View {
        ContentUnavailableView {
            Label(title, systemImage: symbol)
        } description: {
            Text(detail)
        } actions: {
            Button("Open task", action: openTask)
                .buttonStyle(.borderedProminent)
                .tint(.accentFill)
        }
    }

    @ToolbarContentBuilder
    private var toolbar: some ToolbarContent {
        switch model.phase {
        case .answering, .sending:
            ToolbarItem(placement: .cancellationAction) {
                Button("Cancel") { dismiss() }
                    .disabled(model.phase == .sending)
            }
            ToolbarItem(placement: .confirmationAction) {
                if model.phase == .sending {
                    ProgressView()
                } else if !model.isApprovalsOnly {
                    Button("Send") {
                        Task { await model.send() }
                    }
                    .disabled(!model.canSend)
                }
            }
        default:
            ToolbarItem(placement: .confirmationAction) {
                Button("Done") { dismiss() }
            }
        }
    }
}

/// The task, then every prompt it waits on: an approval as what it would do,
/// a question or a form as the inbox shows them.
struct TaskPromptsForm: View {
    @Bindable var model: InboxReviewModel
    let card: TaskCard

    var body: some View {
        Form {
            Section {
                Label {
                    Text(card.title)
                        .font(.headline)
                } icon: {
                    Image(systemName: "checklist")
                        .foregroundStyle(.tint)
                }
                Text(intro)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            ForEach(model.prompts) { prompt in
                switch prompt.kind {
                case .toolApproval(let toolName, let message, let toolInput):
                    ToolActionSection(
                        summary: ToolActionSummary(toolName: toolName, toolInput: toolInput), message: message,
                        toolInput: toolInput)
                case .questions(let questions):
                    QuestionsSection(questions: questions, draft: questionsBinding(prompt.id))
                case .form(let form):
                    FormSection(form: form, draft: formBinding(prompt.id, form: form))
                case .notAnswerableHere:
                    EmptyView()
                }
            }
            if let problem = model.sendProblem {
                Section {
                    LoadProblemText(problem: problem)
                        .foregroundStyle(.statusDanger)
                }
            }
        }
        .disabled(model.phase == .sending)
    }

    private var intro: String {
        model.isApprovalsOnly
            ? String(localized: "The task stopped to ask before doing this. Nothing has been sent or changed yet.")
            : String(localized: "The task stopped to ask you something. It carries on once you answer.")
    }

    private func questionsBinding(_ id: String) -> Binding<QuestionsDraft> {
        Binding {
            if case .questions(let draft) = model.drafts[id] { return draft }
            return QuestionsDraft()
        } set: {
            model.drafts[id] = .questions($0)
        }
    }

    private func formBinding(_ id: String, form: ElicitationForm) -> Binding<FormDraft> {
        Binding {
            if case .form(let draft) = model.drafts[id] { return draft }
            return FormDraft(form: form)
        } set: {
            model.drafts[id] = .form($0)
        }
    }
}

/// What one approval would do: the action and service, the fields a person
/// checks (who, what, when), the text it would send, and the call in full.
struct ToolActionSection: View {
    let summary: ToolActionSummary
    let message: String?
    let toolInput: String?

    var body: some View {
        Section {
            if let message = message.nonEmpty {
                Text(message)
            }
            ForEach(summary.lines) { line in
                LabeledContent {
                    ToolActionValueText(value: line.value)
                        .multilineTextAlignment(.trailing)
                } label: {
                    Text(line.label)
                }
            }
            if let body = summary.body {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Message")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(.secondary)
                    Text(verbatim: body)
                        .textSelection(.enabled)
                }
                .padding(.vertical, 2)
            }
            if let toolInput = toolInput.nonEmpty {
                DisclosureGroup(summary.isEmpty ? "What it will send" : "All details") {
                    ScrollView(.horizontal) {
                        Text(verbatim: toolInput)
                            .font(.footnote.monospaced())
                            .textSelection(.enabled)
                    }
                }
            }
        } header: {
            Text(heading)
                .textCase(nil)
        }
    }

    private var heading: String {
        guard let service = summary.service else { return summary.action }
        return "\(summary.action) · \(service)"
    }
}

/// A summary value: text as written, a time in the user's own zone.
struct ToolActionValueText: View {
    let value: ToolActionSummary.Value

    var body: some View {
        switch value {
        case .text(let text):
            Text(verbatim: text)
        case .date(let date):
            Text(date, format: .dateTime.weekday(.abbreviated).month(.abbreviated).day().hour().minute())
        case .day(let components):
            if let date = Calendar.current.date(from: components) {
                Text(date, format: .dateTime.weekday(.abbreviated).month(.abbreviated).day().year())
            } else {
                Text(verbatim: "")
            }
        }
    }
}

// MARK: - Previews

/// A task waiting on one approval (a drafted reply) or a question, with no network.
private enum TaskAnswerPreview {
    static let card = TaskCard(
        handoffId: "h-3", sessionId: "t-today", title: "Reply to the budget email", status: "needs_input",
        targetSessionId: "headless-task-1")

    static let approval = """
        {"prompts": [{"interruptId": "i-1", "kind": "tool_approval", "toolName": "gmail___send_message",
          "toolInput": "{\\"to\\": [\\"office@example.edu\\"], \\"subject\\": \\"Re: Budget numbers\\", \\"body\\": \\"Hi,\\\\n\\\\nThe numbers for next term are attached. The travel line is down 10% from last year.\\\\n\\\\nThanks\\"}"}]}
        """

    static let calendar = """
        {"prompts": [{"interruptId": "i-1", "kind": "tool_approval", "toolName": "calendar___update_event",
          "toolInput": "{\\"summary\\": \\"Budget review\\", \\"start\\": {\\"dateTime\\": \\"2026-12-04T15:00:00-07:00\\"}, \\"end\\": {\\"dateTime\\": \\"2026-12-04T16:00:00-07:00\\"}, \\"location\\": \\"Room A-101\\", \\"attendees\\": [{\\"email\\": \\"office@example.edu\\"}]}"}]}
        """

    static let question = """
        {"prompts": [{"interruptId": "i-2", "kind": "user_question",
          "questions": "[{\\"header\\": \\"Tone\\", \\"question\\": \\"How formal should the reply be?\\", \\"options\\": [{\\"label\\": \\"Formal\\"}, {\\"label\\": \\"Friendly\\"}]}]"}]}
        """

    @MainActor
    static func model(prompts: String) -> InboxReviewModel {
        let server: ServerConfiguration
        do {
            server = try ServerConfiguration(validating: "https://ai.example.edu/api")
        } catch {
            preconditionFailure("The example address is valid")
        }
        let client = AgentCoreClient(server: server, transport: Transport(prompts: prompts))
        return InboxReviewModel(
            notificationId: "1795900000000-aaaaaaaaaaaa", label: card.title,
            api: SignedInAPI(client: client, sealed: "preview") {})
    }

    private struct Transport: HTTPTransport {
        let prompts: String

        func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
            let url = request.url ?? URL(filePath: "/")
            let path = url.path()
            let (status, body) =
                if path.hasSuffix("/prompts") {
                    (200, prompts)
                } else if path.hasSuffix("/respond") {
                    (
                        202,
                        #"{"resumeRunId": "run-1", "resolution": {"state": "applying", "at": "2026-12-01T00:00:00Z"}}"#
                    )
                } else {
                    (200, #"{"runId": "run-1", "status": "started"}"#)
                }
            guard let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil)
            else {
                throw URLError(.badServerResponse)
            }
            return (Data(body.utf8), response)
        }
    }
}

#Preview("Approve a reply") {
    TaskAnswerView(
        model: TaskAnswerPreview.model(prompts: TaskAnswerPreview.approval), card: TaskAnswerPreview.card, answered: {}
    ) {
    }
}

#Preview("Approve a reply, dark") {
    TaskAnswerView(
        model: TaskAnswerPreview.model(prompts: TaskAnswerPreview.approval), card: TaskAnswerPreview.card, answered: {}
    ) {
    }
    .preferredColorScheme(.dark)
}

#Preview("Approve a calendar change") {
    TaskAnswerView(
        model: TaskAnswerPreview.model(prompts: TaskAnswerPreview.calendar), card: TaskAnswerPreview.card, answered: {}
    ) {
    }
}

#Preview("Answer a question, dark") {
    TaskAnswerView(
        model: TaskAnswerPreview.model(prompts: TaskAnswerPreview.question), card: TaskAnswerPreview.card, answered: {}
    ) {
    }
    .preferredColorScheme(.dark)
}
