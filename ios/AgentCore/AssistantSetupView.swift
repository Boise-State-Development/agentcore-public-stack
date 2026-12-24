import AgentCoreKit
import SwiftUI

/// The Today tab's empty state while a blueprint is offered and the user has no
/// assistant yet (docs/specs/personal-assistants.md §8.1): Create a personal
/// assistant, a line under it, and the way into the onboarding.
struct AssistantOfferView: View {
    let offer: AssistantOffer
    let setUp: () -> Void

    var body: some View {
        ContentUnavailableView {
            VStack(spacing: 12) {
                AssistantEmoji(emoji: offer.emoji, size: 56)
                Text("Create a personal assistant")
                    .font(.title2.weight(.semibold))
            }
        } description: {
            VStack(spacing: 6) {
                Text("A morning brief and check-ins in one thread")
                if !offer.name.isEmpty {
                    Text(offer.name)
                        .font(.footnote)
                }
            }
        } actions: {
            Button("Get started", action: setUp)
                .buttonStyle(.borderedProminent)
                .tint(.accentFill)
                .controlSize(.large)
        }
    }
}

/// The blueprint's emoji, or the sparkle when it has none.
struct AssistantEmoji: View {
    let emoji: String
    var size: CGFloat = 44

    var body: some View {
        Group {
            if emoji.isEmpty {
                Image(systemName: "sparkles")
                    .font(.system(size: size * 0.7, weight: .semibold))
                    .foregroundStyle(.tint)
            } else {
                Text(emoji)
                    .font(.system(size: size))
            }
        }
        .accessibilityHidden(true)
    }
}

/// The assistant's onboarding (§4.4, §8.1): a welcome that says what the
/// assistant is, then its name, the blueprint's question about the user,
/// Sources and the brief's time in the phone's time zone; then what happens
/// next, the sign-ins the sources need and Turn on notifications.
struct AssistantSetupView: View {
    private enum Phase {
        case welcome
        case form
        case ready
    }

    let model: PersonalAssistantModel
    let offer: AssistantOffer
    let connectors: ConnectorsModel
    let pushModel: PushModel
    let push: PushCenter
    @State private var draft: AssistantSetupDraft
    @State private var saving = false
    @State private var problem: AssistantProblem?
    @State private var phase: Phase = .welcome
    @Environment(\.dismiss) private var dismiss

    init(
        model: PersonalAssistantModel, offer: AssistantOffer, connectors: ConnectorsModel, pushModel: PushModel,
        push: PushCenter, timeZone: TimeZone = .current
    ) {
        self.model = model
        self.offer = offer
        self.connectors = connectors
        self.pushModel = pushModel
        self.push = push
        self._draft = State(initialValue: AssistantSetupDraft(offer: offer, timeZone: timeZone))
    }

    var body: some View {
        NavigationStack {
            switch phase {
            case .welcome:
                AssistantWelcomeView(offer: offer) {
                    withAnimation { phase = .form }
                } notNow: {
                    dismiss()
                }
            case .form:
                form
            case .ready:
                AssistantReadyView(model: model, connectors: connectors, pushModel: pushModel, push: push) {
                    dismiss()
                }
            }
        }
        .interactiveDismissDisabled(saving)
    }

    private var form: some View {
        Form {
            Section {
                VStack(spacing: 8) {
                    AssistantEmoji(emoji: offer.emoji, size: 56)
                    Text(offer.name)
                        .font(.title2.weight(.semibold))
                        .multilineTextAlignment(.center)
                    if !offer.description.isEmpty {
                        Text(offer.description)
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                    }
                }
                .frame(maxWidth: .infinity)
                .listRowBackground(Color.clear)
            }

            Section {
                TextField("Name", text: $draft.name)
                    .textInputAutocapitalization(.words)
            } header: {
                Text("Its name")
            } footer: {
                Text("You can change it later.")
            }

            AboutYouSection(question: offer.aboutPrompt, text: $draft.aboutUser)

            sources

            if !offer.schedules.isEmpty {
                Section {
                    if offer.brief != nil {
                        Picker("Morning brief", selection: $draft.briefHour) {
                            ForEach(0..<24, id: \.self) { hour in
                                Text(ScheduleWording.hour(hour)).tag(hour)
                            }
                        }
                    }
                    ForEach(offer.schedules.filter { $0.role != .brief }) { schedule in
                        LabeledContent(schedule.label, value: schedule.cadenceText)
                    }
                } header: {
                    Text("Brief and check-ins")
                } footer: {
                    Text(
                        "They post to the Today tab. A check-in stays quiet unless it finds something you should see. Times are in \(draft.timeZone); change them later on the Schedules tab."
                    )
                }
            }

            if let problem {
                Section {
                    AssistantProblemText(problem: problem)
                        .foregroundStyle(Color.statusDanger)
                }
            }

            Section {
                Button(action: setUp) {
                    HStack {
                        Spacer()
                        if saving {
                            ProgressView()
                        } else {
                            Text("Create assistant")
                                .font(.headline)
                        }
                        Spacer()
                    }
                }
                .buttonStyle(.borderedProminent)
                .tint(.accentFill)
                .controlSize(.large)
                .disabled(!canSetUp)
                .listRowBackground(Color.clear)
                .listRowInsets(EdgeInsets())
            }
        }
        .navigationTitle("Your assistant")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .cancellationAction) {
                Button("Back") {
                    withAnimation { phase = .welcome }
                }
                .disabled(saving)
            }
        }
        .task {
            if model.sources == nil { await model.loadSources() }
            if draft.selection == nil, let sources = model.sources {
                draft.selection = SourceSelection(sources, start: .recommended)
            }
        }
    }

    @ViewBuilder
    private var sources: some View {
        if let selection = Binding($draft.selection) {
            AssistantSourcesSection(
                selection: selection,
                footer:
                    "It reads only what you tick, and required sources are always on. Some ask you to sign in, which you'll do at the end."
            )
        } else if let sourcesProblem = model.sourcesProblem {
            Section("Sources") {
                SourcesProblemText(problem: sourcesProblem)
                Button("Try again") {
                    Task {
                        await model.loadSources()
                        if let sources = model.sources {
                            draft.selection = SourceSelection(sources, start: .recommended)
                        }
                    }
                }
            }
        } else {
            Section("Sources") {
                ProgressView()
                    .frame(maxWidth: .infinity)
            }
        }
    }

    private var canSetUp: Bool {
        !saving && draft.selection != nil && draft.issues.isEmpty
    }

    private func setUp() {
        saving = true
        problem = nil
        Task {
            defer { saving = false }
            do throws(AssistantProblem) {
                try await model.setUp(draft)
                withAnimation { phase = .ready }
            } catch {
                problem = error
            }
        }
    }
}

/// The blueprint's question about the user, and their answer (at most 2,000 characters).
struct AboutYouSection: View {
    let question: String
    @Binding var text: String

    var body: some View {
        Section {
            TextField("About you", text: $text, axis: .vertical)
                .lineLimit(3...10)
        } header: {
            Text(question.isEmpty ? String(localized: "About you") : question)
                .textCase(nil)
        } footer: {
            let count = text.count
            Text(
                "\(count) of \(AssistantSetupDraft.maxAbout) characters. This is where its memory starts; only your assistant reads it."
            )
            .foregroundStyle(count > AssistantSetupDraft.maxAbout ? Color.statusDanger : .secondary)
        }
    }
}

/// The Sources list (§5.2): required ones ticked and locked, a server picked
/// tool by tool listed with its tools. Forbidden ones never arrive.
struct AssistantSourcesSection: View {
    @Binding var selection: SourceSelection
    let footer: LocalizedStringKey

    var body: some View {
        Section {
            ForEach(selection.options) { option in
                if option.wholeServer {
                    Toggle(isOn: binding(for: option)) {
                        SourceLabel(option: option, partial: selection.isPartial(option))
                    }
                    .disabled(option.required)
                } else {
                    SourceLabel(option: option, partial: false)
                    ForEach(option.serverTools) { tool in
                        Toggle(isOn: binding(for: tool, of: option)) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(tool.name)
                                if tool.required {
                                    Text("Always on")
                                        .font(.footnote)
                                        .foregroundStyle(.secondary)
                                }
                            }
                        }
                        .disabled(option.required || tool.required)
                        .padding(.leading, 16)
                    }
                }
            }
        } header: {
            Text("Sources")
        } footer: {
            Text(footer)
        }
    }

    private func binding(for option: SourceOption) -> Binding<Bool> {
        Binding(
            get: { selection.isOn(option) },
            set: { selection.set(option, on: $0) }
        )
    }

    private func binding(for tool: SourceServerTool, of option: SourceOption) -> Binding<Bool> {
        Binding(
            get: { selection.isOn(tool, of: option) },
            set: { selection.set(tool, of: option, on: $0) }
        )
    }
}

private struct SourceLabel: View {
    let option: SourceOption
    let partial: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(option.displayName)
            if !option.description.isEmpty {
                Text(option.description)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
            }
            if option.required {
                Text("Always on")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            } else if partial {
                Text("Some of its tools")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            } else if !option.wholeServer {
                Text("Choose its tools one by one")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
    }
}

/// The onboarding's last screen: when the first brief arrives, Turn on
/// notifications through the push permission path, the sign-ins the sources
/// need, and whether scheduled runs are on.
struct AssistantReadyView: View {
    let model: PersonalAssistantModel
    let connectors: ConnectorsModel
    let pushModel: PushModel
    let push: PushCenter
    let done: () -> Void

    var body: some View {
        let name = model.assistant?.name ?? ""
        let signIns = model.state?.access?.signIns.map(\.providerId) ?? []
        List {
            Section {
                VStack(spacing: 10) {
                    Image(systemName: "checkmark.circle.fill")
                        .font(.system(size: 48))
                        .foregroundStyle(Color.statusSuccess)
                        .accessibilityHidden(true)
                    Group {
                        if name.isEmpty {
                            Text("Your assistant is ready")
                        } else {
                            Text("\(name) is ready")
                        }
                    }
                    .font(.title2.weight(.semibold))
                    .multilineTextAlignment(.center)
                    Group {
                        if let next = model.state?.nextBrief {
                            Text(
                                "Your first brief arrives \(next.formatted(.dateTime.weekday(.wide).hour().minute())). It starts your thread in the Today tab."
                            )
                        } else {
                            Text("Its brief and check-ins post to the Today tab.")
                        }
                    }
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                }
                .frame(maxWidth: .infinity)
                .listRowBackground(Color.clear)
            }

            AssistantNotificationsSection(pushModel: pushModel, push: push)

            if model.scheduledRunsEnabled == false {
                Section {
                    ScheduledRunsOffLabel()
                }
            }

            if !signIns.isEmpty {
                Section {
                    ForEach(connectors.connectors(for: signIns)) { connector in
                        ConnectorRow(model: connectors, connector: connector, showsDisconnect: false)
                    }
                } header: {
                    Text("Sign in so it can read your sources")
                } footer: {
                    Text(
                        "You can connect these later: tap your assistant’s name on the Today tab, then Connected accounts."
                    )
                }
            }
        }
        .navigationTitle("Ready")
        .navigationBarTitleDisplayMode(.inline)
        .navigationBarBackButtonHidden()
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button("Done", action: done)
            }
        }
        .task { await connectors.refresh() }
        .connectedAlert(model: connectors)
        .connectorProblemAlert(model: connectors)
    }
}

/// Why the Sources list didn't load, in words.
struct SourcesProblemText: View {
    let problem: LoadProblem

    var body: some View {
        if problem == .notFound {
            Text("Sources aren't available right now.")
        } else {
            LoadProblemText(problem: problem)
        }
    }
}

/// An `AssistantProblem` in words.
struct AssistantProblemText: View {
    let problem: AssistantProblem

    var body: some View {
        switch problem {
        case .refused(let sentence): Text(sentence)
        case .openLoops(let sentence, _): Text(sentence)
        case .notFound: Text("Your assistant isn't available any more. Pull to refresh the Today tab.")
        case .unreachable: Text("Couldn't reach the server. Check your connection and try again.")
        case .signedOut: Text("Your session ended. Sign in again.")
        case .failed: Text("Something went wrong on the server. Try again.")
        }
    }
}

#Preview("Offer") {
    AssistantOfferView(offer: PreviewData.offer) {}
}

#Preview("Setup") {
    let model = PreviewData.personalAssistant()
    AssistantSetupView(
        model: model, offer: PreviewData.offer, connectors: PreviewData.connectors(),
        pushModel: PreviewData.pushModel(), push: PushCenter())
}

#Preview("Ready") {
    let model = PreviewData.personalAssistant(state: PreviewData.assistantCreated)
    NavigationStack {
        AssistantReadyView(
            model: model, connectors: PreviewData.connectors(), pushModel: PreviewData.pushModel(), push: PushCenter()
        ) {}
    }
    .task { await model.refresh() }
}
