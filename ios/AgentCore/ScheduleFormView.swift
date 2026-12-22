import AgentCoreKit
import SwiftUI

/// New schedule, or edit one: what it does, when it runs and, where the server
/// offers watch mode, the watcher's instructions, brief, thread and budget.
///
/// The checks are the server's (`ScheduleDraft.issues`), so Save is offered
/// only for what it accepts; a refusal it sends anyway shows in its own words.
/// Tools, the model and Act without asking aren't shown: a new schedule gets
/// the server's defaults, and an edit sends only what changed, so they stay.
struct ScheduleFormView: View {
    let schedules: SchedulesModel
    let editing: Schedule?
    @State private var draft: ScheduleDraft
    @State private var saving = false
    @State private var problem: ScheduleProblem?
    @Environment(\.dismiss) private var dismiss

    init(schedules: SchedulesModel, editing: Schedule?) {
        self.schedules = schedules
        self.editing = editing
        self._draft = State(initialValue: editing.map(ScheduleDraft.init(editing:)) ?? schedules.newDraft())
    }

    private var features: ScheduleFeatures { schedules.features }
    private var issues: [ScheduleDraft.Issue] { draft.issues(features: features, editing: editing) }
    private var isWatch: Bool { features.watch && draft.mode == .watch }

    var body: some View {
        NavigationStack {
            Form {
                if let problem {
                    Section {
                        ScheduleProblemText(problem: problem)
                            .foregroundStyle(.red)
                    }
                }
                basics
                if features.watch {
                    modeSection
                }
                timing
                if isWatch {
                    watcher
                }
                if features.watch {
                    budgetSection
                }
                agentSection
            }
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    if saving {
                        ProgressView()
                    } else {
                        Button(editing == nil ? "Create" : "Save") {
                            Task { await save() }
                        }
                        .disabled(!issues.isEmpty)
                    }
                }
            }
            .interactiveDismissDisabled(saving)
            .task { await schedules.loadAgents() }
        }
    }

    private var title: LocalizedStringKey {
        if editing != nil { return "Edit schedule" }
        return features.watch && draft.mode == .watch ? "New watcher" : "New schedule"
    }

    // MARK: Sections

    private var basics: some View {
        Section {
            TextField("Name", text: $draft.label, prompt: Text("Morning brief"))
            TextField(
                "Prompt", text: $draft.promptText,
                prompt: Text(
                    isWatch
                        ? "Check my calendar and email for anything that needs me today."
                        : "Summarize what happened in my classes yesterday."),
                axis: .vertical
            )
            .lineLimit(3...10)
        } header: {
            Text(isWatch ? "What it checks" : "What it does")
        } footer: {
            issueText([.labelMissing, .labelTooLong, .promptMissing, .promptTooLong])
        }
    }

    private var modeSection: some View {
        Section {
            Picker("Mode", selection: $draft.mode) {
                Text("Watch, and only tell me when something is new").tag(Schedule.Mode.watch)
                Text("Run and deliver every time").tag(Schedule.Mode.standard)
            }
            .pickerStyle(.inline)
            .labelsHidden()
        } header: {
            Text("What should it do?")
        } footer: {
            Text(
                draft.mode == .watch
                    ? "A run that finds nothing new leaves nothing behind. A finding leaves a conversation and a notification."
                    : "Each run leaves a new conversation in your list.")
        }
    }

    private var timing: some View {
        Section {
            Picker("Repeats", selection: $draft.cadence) {
                Text("Every day").tag(Schedule.Cadence.daily)
                Text("Every weekday").tag(Schedule.Cadence.weekday)
                Text("Every week").tag(Schedule.Cadence.weekly)
                Text("On an interval").tag(Schedule.Cadence.interval)
            }
            if draft.cadence == .weekly {
                Picker("Day", selection: $draft.weekday) {
                    ForEach(ScheduleWording.weekdays.indices, id: \.self) { index in
                        Text(ScheduleWording.weekdays[index]).tag(index)
                    }
                }
            }
            if draft.cadence == .interval {
                Stepper(value: $draft.intervalValue, in: 1...(draft.intervalUnit == .hours ? 24 : 720)) {
                    LabeledContent("Every", value: "\(draft.intervalValue)")
                }
                Picker("Unit", selection: $draft.intervalUnit) {
                    Text("Minutes").tag(Schedule.IntervalUnit.minutes)
                    Text("Hours").tag(Schedule.IntervalUnit.hours)
                }
                .pickerStyle(.segmented)
                Toggle("Only run between", isOn: $draft.onlyBetween)
                if draft.onlyBetween {
                    DatePicker("From", selection: clockBinding(\.activeStart), displayedComponents: .hourAndMinute)
                        .environment(\.timeZone, Self.clockZone)
                    DatePicker("To", selection: clockBinding(\.activeEnd), displayedComponents: .hourAndMinute)
                        .environment(\.timeZone, Self.clockZone)
                }
            } else {
                Picker("At", selection: $draft.hourLocal) {
                    ForEach(0..<24, id: \.self) { hour in
                        Text(ScheduleWording.hour(hour)).tag(hour)
                    }
                }
            }
            LabeledContent("Time zone", value: draft.timezone)
            if draft.timezone != TimeZone.current.identifier {
                Button("Use this phone’s time zone (\(TimeZone.current.identifier))") {
                    draft.timezone = TimeZone.current.identifier
                }
            }
        } header: {
            Text("When it runs")
        } footer: {
            VStack(alignment: .leading, spacing: 4) {
                Text(
                    ScheduleWording.cadence(
                        draft.cadence, hourLocal: draft.hourLocal, weekday: draft.weekday,
                        intervalValue: draft.intervalValue, intervalUnit: draft.intervalUnit))
                if draft.cadence == .interval {
                    Text("At least every \(ScheduleDraft.minIntervalMinutes) minutes.")
                    if draft.onlyBetween {
                        Text(
                            "Outside these hours, in its time zone, it doesn’t run at all, so they cost nothing. An end before the start runs overnight."
                        )
                    }
                }
                issueText([.intervalTooShort, .windowEmpty])
            }
        }
    }

    private var watcher: some View {
        Group {
            Section {
                TextField(
                    "Standing instructions", text: $draft.standingInstructions,
                    prompt: Text("Always tell me about review requests; never about newsletters."),
                    axis: .vertical
                )
                .lineLimit(2...8)
            } header: {
                Text("Standing instructions")
            } footer: {
                VStack(alignment: .leading, spacing: 4) {
                    Text(
                        "What it should always or never tell you about. They win when they disagree with the prompt. The watcher may suggest changes, and nothing changes until you accept one."
                    )
                    Text("\(draft.standingInstructions.count) of \(ScheduleDraft.maxInstructions) characters")
                    issueText([.instructionsTooLong])
                }
            }
            Section {
                Toggle("Include what I haven’t opened since the last run", isOn: $draft.includeHeld)
            } footer: {
                Text(
                    "For a morning brief. Each run also reads the findings your other watchers raised that you haven’t opened, and once it sends you something, those are marked read."
                )
            }
            if features.postToThread {
                Section {
                    Toggle("Post to my thread", isOn: $draft.postToThread)
                } footer: {
                    Text("What it finds arrives in Today, as a message in your ongoing thread.")
                }
            }
        }
    }

    private var budgetSection: some View {
        Section {
            HStack {
                Text("$")
                    .foregroundStyle(.secondary)
                TextField("Daily budget", text: $draft.budgetText, prompt: Text(budgetPrompt))
                    .keyboardType(.decimalPad)
            }
        } header: {
            Text("Daily budget")
        } footer: {
            VStack(alignment: .leading, spacing: 4) {
                Text(budgetFooter)
                issueText([.budgetUnreadable, .budgetTooLarge, .budgetRequired])
            }
        }
    }

    private var budgetPrompt: String {
        if draft.needsBudget, editing == nil, let fallback = features.defaultMaxCostPerDay {
            return ScheduleDraft.dollars(fallback)
        }
        return String(localized: "No limit")
    }

    private var budgetFooter: LocalizedStringKey {
        if draft.needsBudget {
            return
                "It runs more often than hourly, so it needs a budget. Once a day’s runs spend it, it waits until midnight."
        }
        return "Optional. Once a day’s runs spend it, it waits until midnight."
    }

    private var agentSection: some View {
        Section {
            Picker("Runs on", selection: $draft.assistantId) {
                Text("Default").tag(String?.none)
                ForEach(schedules.agents) { agent in
                    Text(agent.name).tag(Optional(agent.agentId))
                }
                if let current = editing?.assistantId, !schedules.agents.contains(where: { $0.agentId == current }) {
                    Text("Its current Agent").tag(Optional(current))
                }
            }
        } header: {
            Text("Agent")
        } footer: {
            Text("An Agent brings its own instructions, tools and knowledge to every run.")
        }
    }

    // MARK: Saving

    @ViewBuilder
    private func issueText(_ shown: [ScheduleDraft.Issue]) -> some View {
        let messages = issues.filter(shown.contains).compactMap(message)
        if !messages.isEmpty {
            ForEach(messages.indices, id: \.self) { index in
                Text(messages[index]).foregroundStyle(.red)
            }
        }
    }

    /// Only what the user has had a chance to fill in: an empty name or prompt
    /// on a new form disables Save without shouting.
    private func message(_ issue: ScheduleDraft.Issue) -> LocalizedStringKey? {
        switch issue {
        case .labelMissing, .promptMissing: nil
        case .labelTooLong: "The name can be at most \(ScheduleDraft.maxLabel) characters."
        case .promptTooLong: "The prompt can be at most \(ScheduleDraft.maxPrompt) characters."
        case .intervalTooShort: "It can run at most every \(ScheduleDraft.minIntervalMinutes) minutes."
        case .instructionsTooLong: "Standing instructions can be at most \(ScheduleDraft.maxInstructions) characters."
        case .budgetUnreadable: "Enter the budget in dollars, like 0.50."
        case .budgetTooLarge: "The budget can be at most $1,000 a day."
        case .budgetRequired: "It runs more often than hourly, so it can’t be left without a budget."
        case .windowEmpty: "The start and end times must differ."
        }
    }

    /// The zone the window's pickers show their clock in. The window is wall-clock
    /// minutes in the schedule's own zone, so the pickers read and write it in a
    /// fixed zone that never shifts the hour.
    private static let clockZone = TimeZone(identifier: "UTC") ?? .gmt

    /// A picker's `Date` for minutes past midnight, on a fixed day in ``clockZone``.
    private func clockBinding(_ keyPath: WritableKeyPath<ScheduleDraft, Int>) -> Binding<Date> {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = Self.clockZone
        return Binding(
            get: { Date(timeIntervalSinceReferenceDate: TimeInterval(draft[keyPath: keyPath] * 60)) },
            set: { date in
                let parts = calendar.dateComponents([.hour, .minute], from: date)
                draft[keyPath: keyPath] = (parts.hour ?? 0) * 60 + (parts.minute ?? 0)
            })
    }

    private func save() async {
        saving = true
        problem = nil
        defer { saving = false }
        do {
            try await schedules.save(draft, editing: editing)
            dismiss()
        } catch {
            problem = error
        }
    }
}

#Preview("New watcher") {
    ScheduleFormView(schedules: PreviewData.schedules(), editing: nil)
}

#Preview("Edit") {
    ScheduleFormView(schedules: PreviewData.schedules(), editing: PreviewData.watcher)
}

#Preview("Edit, with a run window") {
    ScheduleFormView(schedules: PreviewData.schedules(), editing: PreviewData.windowedWatcher)
}
