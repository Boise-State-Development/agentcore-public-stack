import AgentCoreKit
import SwiftUI

/// The assistant's settings, from the Today header (docs/specs/personal-assistants.md
/// §8, §8.1): name and about you, Sources, its schedules with Add it back for
/// one the user doesn't have, this phone's notifications, how it works, the
/// adoption notice once, and Delete.
struct AssistantSettingsView: View {
    let model: PersonalAssistantModel
    let pushModel: PushModel
    let push: PushCenter
    @State private var edit: AssistantEdit?
    @State private var saving = false
    @State private var problem: AssistantProblem?
    @State private var deleting = false
    /// A sources save refused because open loops depend on a source it removes (§6.4).
    @State private var dependentLoops: DependentLoopsRefusal?
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Group {
                if let assistant = model.assistant, let edit = Binding($edit) {
                    form(assistant: assistant, edit: edit)
                } else if model.assistant == nil, model.hasLoaded {
                    ContentUnavailableView(
                        "No assistant",
                        systemImage: "sparkles",
                        description: Text("You don't have an assistant set up.")
                    )
                } else {
                    ProgressView()
                }
            }
            .navigationTitle("Assistant")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    if saving {
                        ProgressView()
                    } else {
                        Button("Save", action: save)
                            .disabled(!canSave)
                    }
                }
            }
        }
        .task {
            if model.assistant == nil { await model.refresh() }
            if edit == nil, let assistant = model.assistant {
                edit = AssistantEdit(assistant)
            }
            await model.loadSources()
            if edit?.selection == nil, let sources = model.sources {
                edit?.selection = SourceSelection(sources, start: .selected)
            }
        }
        .alert(
            "Open loops depend on this source",
            isPresented: Binding(get: { dependentLoops != nil }, set: { if !$0 { dependentLoops = nil } }),
            presenting: dependentLoops
        ) { _ in
            Button("Remove anyway", role: .destructive) { save(confirmOpenLoops: true) }
            Button("Keep it", role: .cancel) { keepSources() }
        } message: { refusal in
            Text(refusal.message)
        }
        .sheet(isPresented: $deleting) {
            DeleteAssistantSheet(model: model) {
                deleting = false
                dismiss()
            }
        }
    }

    private func form(assistant: PersonalAssistant, edit: Binding<AssistantEdit>) -> some View {
        Form {
            if let notice = model.notice {
                AdoptionNoticeSection(notice: notice, sources: model.sources) {
                    model.dismissNotice()
                }
            }

            Section {
                HStack(spacing: 12) {
                    AssistantEmoji(emoji: assistant.emoji, size: 32)
                    TextField("Name", text: edit.name)
                        .textInputAutocapitalization(.words)
                }
            } header: {
                Text("Name")
            } footer: {
                if !assistant.description.isEmpty {
                    Text(assistant.description)
                }
            }

            AboutYouSection(question: assistant.aboutPrompt, text: edit.aboutUser)

            if let selection = Binding(edit.selection) {
                AssistantSourcesSection(
                    selection: selection, footer: "Changes take effect on the next message.")
            } else if let sourcesProblem = model.sourcesProblem {
                Section("Sources") {
                    SourcesProblemText(problem: sourcesProblem)
                }
            } else {
                Section("Sources") {
                    ProgressView()
                        .frame(maxWidth: .infinity)
                }
            }

            if let problem {
                Section {
                    AssistantProblemText(problem: problem)
                        .foregroundStyle(Color.statusDanger)
                }
            }

            AssistantSchedulesSection(model: model)

            if pushModel.available {
                NotificationsSection(model: pushModel, center: push)
            }

            Section {
                NavigationLink("How it works") {
                    AssistantHowItWorksView()
                }
            }

            Section {
                Button("Delete assistant", role: .destructive) { deleting = true }
            } footer: {
                Text("Deletes the assistant, its schedules and its thread.")
            }
        }
        .refreshable { await model.refresh() }
    }

    private var canSave: Bool {
        guard let edit, let assistant = model.assistant, !saving else { return false }
        return edit.issues.isEmpty && !edit.body(from: assistant).isEmpty
    }

    private func save() {
        save(confirmOpenLoops: false)
    }

    private func save(confirmOpenLoops: Bool) {
        guard let edit else { return }
        saving = true
        problem = nil
        Task {
            defer { saving = false }
            do throws(AssistantProblem) {
                try await model.save(edit, confirmOpenLoops: confirmOpenLoops)
                if let assistant = model.assistant {
                    var fresh = AssistantEdit(assistant)
                    fresh.selection = nil
                    self.edit = fresh
                }
                await model.loadSources()
                if let sources = model.sources {
                    self.edit?.selection = SourceSelection(sources, start: .selected)
                }
            } catch {
                if case .openLoops(let sentence, let loops) = error {
                    dependentLoops = DependentLoopsRefusal(sentence: sentence, loops: loops)
                } else {
                    problem = error
                }
            }
        }
    }

    /// Back out of the removal: Sources go back to what is saved.
    private func keepSources() {
        dependentLoops = nil
        if let sources = model.sources {
            edit?.selection = SourceSelection(sources, start: .selected)
        }
    }
}

/// The open loops a sources save would leave with nothing to check them.
struct DependentLoopsRefusal {
    let sentence: String
    let loops: [DependentOpenLoop]

    var message: String {
        ([sentence] + loops.map { "• \($0.text)" }).joined(separator: "\n")
    }
}

/// "Your assistant was updated", once: the server sends it on one read only.
struct AdoptionNoticeSection: View {
    let notice: AdoptionNotice
    let sources: AssistantSources?
    let dismiss: () -> Void

    var body: some View {
        Section {
            VStack(alignment: .leading, spacing: 6) {
                Label("Your assistant was updated", systemImage: "sparkles")
                    .font(.headline)
                Text(message)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            .padding(.vertical, 4)
            Button("OK", action: dismiss)
        }
    }

    private var message: String {
        let names = notice.removedSources.map { sources?.displayName(of: $0) ?? $0 }
        guard !names.isEmpty else {
            return String(localized: "Your admin improved how it works. Nothing you chose changed.")
        }
        let list = names.formatted(.list(type: .and))
        return String(localized: "It no longer reads \(list), which your admin no longer allows.")
    }
}

/// The assistant's schedules, and the blueprint's ones the user doesn't have.
struct AssistantSchedulesSection: View {
    let model: PersonalAssistantModel
    @State private var problem: AssistantProblem?

    var body: some View {
        let schedules = model.state?.schedules ?? []
        let missing = model.state?.missingSchedules ?? []
        if !schedules.isEmpty || !missing.isEmpty {
            Section {
                ForEach(schedules) { schedule in
                    AssistantScheduleRow(schedule: schedule)
                }
                ForEach(missing) { schedule in
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(schedule.label)
                            Text(schedule.cadenceText)
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 8)
                        if let id = schedule.scheduleId, model.addingBack.contains(id) {
                            ProgressView()
                        } else {
                            Button("Add it back") { addBack(schedule) }
                                .buttonStyle(.bordered)
                                .buttonBorderShape(.capsule)
                                .disabled(schedule.scheduleId == nil)
                                .accessibilityLabel(Text("Add \(schedule.label) back"))
                        }
                    }
                }
                if let problem {
                    AssistantProblemText(problem: problem)
                        .font(.footnote)
                        .foregroundStyle(Color.statusDanger)
                }
                if model.scheduledRunsEnabled == false, !schedules.isEmpty {
                    ScheduledRunsOffLabel()
                }
            } header: {
                Text("Brief and check-ins")
            } footer: {
                Text("They post to the Today tab. Change times, pause or delete them on the Schedules tab.")
            }
        }
    }

    private func addBack(_ schedule: BlueprintScheduleSummary) {
        problem = nil
        Task {
            do throws(AssistantProblem) {
                try await model.addBack(schedule)
            } catch {
                problem = error
            }
        }
    }
}

/// One of the assistant's schedules: its name, how often, its state, and
/// whether it still follows the blueprint.
struct AssistantScheduleRow: View {
    let schedule: AssistantSchedule

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(schedule.label)
            Text(schedule.cadenceText)
                .font(.subheadline)
                .foregroundStyle(.secondary)
            switch schedule.state {
            case .active:
                if let next = schedule.nextRunAt {
                    Text("Next run \(next.formatted(.relative(presentation: .named)))")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            case .paused:
                Text("Paused")
                    .font(.footnote)
                    .foregroundStyle(Color.statusWarning)
            case .stopped:
                Text("Stopped")
                    .font(.footnote)
                    .foregroundStyle(Color.statusDanger)
            case .other(let state):
                Text(state)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            if !schedule.followsBlueprint {
                Text("No longer updated by your admin")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            } else if schedule.customized {
                Text("Edited — keeps your version")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
        .accessibilityElement(children: .combine)
    }
}

/// Delete, after offering the memory export first.
struct DeleteAssistantSheet: View {
    let model: PersonalAssistantModel
    let deleted: () -> Void
    @State private var exportURL: URL?
    @State private var exporting = false
    @State private var deletingNow = false
    @State private var confirming = false
    @State private var problem: AssistantProblem?
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text(
                        "Deleting removes your assistant, its schedules and its thread. What it remembers is deleted too."
                    )
                }

                if model.assistant?.personalSpaceId != nil {
                    Section {
                        if let exportURL {
                            ShareLink(item: exportURL) {
                                Label("Share memory export", systemImage: "square.and.arrow.up")
                            }
                        } else {
                            Button(action: export) {
                                HStack {
                                    Label("Download memory first", systemImage: "arrow.down.circle")
                                    Spacer()
                                    if exporting { ProgressView() }
                                }
                            }
                            .disabled(exporting || deletingNow)
                        }
                    } footer: {
                        Text("A zip of everything it remembers, to keep or bring to a new assistant.")
                    }
                }

                if let problem {
                    Section {
                        AssistantProblemText(problem: problem)
                            .foregroundStyle(Color.statusDanger)
                    }
                }

                Section {
                    Button(role: .destructive) {
                        confirming = true
                    } label: {
                        HStack {
                            Text("Delete assistant")
                            Spacer()
                            if deletingNow { ProgressView() }
                        }
                    }
                    .disabled(deletingNow || exporting)
                    .confirmationDialog(
                        "Delete your assistant?", isPresented: $confirming, titleVisibility: .visible
                    ) {
                        Button("Delete", role: .destructive, action: delete)
                    } message: {
                        Text("This can't be undone.")
                    }
                }
            }
            .navigationTitle("Delete assistant")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                        .disabled(deletingNow)
                }
            }
        }
        .interactiveDismissDisabled(deletingNow)
    }

    private func export() {
        exporting = true
        problem = nil
        Task {
            defer { exporting = false }
            do throws(AssistantProblem) {
                exportURL = try await model.exportMemory()
            } catch {
                problem = error
            }
        }
    }

    private func delete() {
        deletingNow = true
        problem = nil
        Task {
            defer { deletingNow = false }
            do throws(AssistantProblem) {
                try await model.delete()
                deleted()
            } catch {
                problem = error
            }
        }
    }
}

#Preview("Settings") {
    let model = PreviewData.personalAssistant(state: PreviewData.assistantWithNotice)
    AssistantSettingsView(model: model, pushModel: PreviewData.pushModel(), push: PushCenter())
}

#Preview("Schedule rows") {
    List {
        ForEach(PreviewData.assistantSchedules) { AssistantScheduleRow(schedule: $0) }
    }
}

#Preview("Delete") {
    let model = PreviewData.personalAssistant(state: PreviewData.assistantCreated)
    DeleteAssistantSheet(model: model) {}
        .task { await model.refresh() }
}
