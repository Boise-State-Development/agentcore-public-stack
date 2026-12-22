import AgentCoreKit
import SwiftUI

/// The Schedules tab: the user's schedules and watchers, what each is doing,
/// and pause, resume, delete, new and edit.
struct SchedulesView: View {
    let schedules: SchedulesModel
    let pushModel: PushModel
    let push: PushCenter
    let session: SessionModel
    let user: SessionUser
    @State private var editing: FormTarget?
    @State private var deleting: Schedule?
    @State private var actionProblem: ScheduleProblem?
    @State private var showingAccount = false

    /// What the form sheet is for.
    enum FormTarget: Identifiable {
        case new
        case edit(Schedule)

        var id: String {
            switch self {
            case .new: "new"
            case .edit(let schedule): schedule.scheduleId
            }
        }
    }

    var body: some View {
        NavigationStack {
            List {
                if schedules.scheduledRunsOn == false {
                    Section {
                        Label {
                            Text(
                                "Scheduled runs are off for your account, so nothing here runs yet. Turn them on in the web app’s Schedules page."
                            )
                        } icon: {
                            Image(systemName: "pause.circle")
                        }
                        .font(.callout)
                    }
                }
                if let problem = schedules.problem, !schedules.schedules.isEmpty {
                    Section {
                        LoadProblemText(problem: problem)
                            .font(.footnote)
                    }
                }
                if !schedules.personal.isEmpty {
                    Section {
                        ForEach(schedules.personal) { row($0) }
                    } header: {
                        if !schedules.inProjects.isEmpty { Text("Yours") }
                    }
                }
                if !schedules.inProjects.isEmpty {
                    Section {
                        ForEach(schedules.inProjects) { row($0) }
                    } header: {
                        Text("In projects")
                    } footer: {
                        Text("Change these from their project in the web app. You can pause or delete them here.")
                    }
                }
            }
            .overlay { placeholder }
            .refreshable { await schedules.refresh() }
            .navigationTitle("Schedules")
            .toolbar {
                AccountButton(showingAccount: $showingAccount, user: user)
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        editing = .new
                    } label: {
                        Label("New schedule", systemImage: "plus")
                    }
                    .disabled(!schedules.hasLoaded || !schedules.isAvailable)
                }
            }
        }
        .task {
            if !schedules.hasLoaded {
                await schedules.refresh()
            }
        }
        .sheet(item: $editing) { target in
            switch target {
            case .new: ScheduleFormView(schedules: schedules, editing: nil)
            case .edit(let schedule): ScheduleFormView(schedules: schedules, editing: schedule)
            }
        }
        .confirmationDialog(
            "Delete “\(deleting?.label ?? "")”?", isPresented: deletingBinding, titleVisibility: .visible,
            presenting: deleting
        ) { schedule in
            Button("Delete schedule", role: .destructive) {
                Task { actionProblem = await schedules.delete(schedule) }
            }
        } message: { _ in
            Text("It stops running. Its past runs stay in your conversations.")
        }
        .alert(
            "That didn’t go through", isPresented: actionProblemBinding, presenting: actionProblem
        ) { _ in
            Button("OK", role: .cancel) {}
        } message: { problem in
            ScheduleProblemText(problem: problem)
        }
        .sheet(isPresented: $showingAccount) {
            AccountView(
                session: session, user: user, showsDone: true,
                notifications: AccountNotifications(model: pushModel, center: push))
        }
    }

    private func row(_ schedule: Schedule) -> some View {
        Button {
            if schedule.isEditableHere { editing = .edit(schedule) }
        } label: {
            ScheduleRow(schedule: schedule, busy: schedules.busy.contains(schedule.scheduleId))
        }
        .buttonStyle(.plain)
        .swipeActions(edge: .trailing) {
            Button("Delete", systemImage: "trash", role: .destructive) {
                deleting = schedule
            }
            pauseButton(schedule)
        }
        .contextMenu {
            if schedule.isEditableHere {
                Button("Edit", systemImage: "pencil") { editing = .edit(schedule) }
            }
            pauseButton(schedule)
            Button("Delete", systemImage: "trash", role: .destructive) { deleting = schedule }
        }
    }

    /// Pause for a running schedule; Resume for a paused or stopped personal one.
    /// A project schedule is resumed from its project, where its creator's standing is checked.
    @ViewBuilder
    private func pauseButton(_ schedule: Schedule) -> some View {
        if schedule.state == .active {
            Button("Pause", systemImage: "pause") {
                Task { actionProblem = await schedules.setPaused(schedule, true) }
            }
            .tint(.orange)
        } else if !schedule.isProject {
            Button("Resume", systemImage: "play") {
                Task { actionProblem = await schedules.setPaused(schedule, false) }
            }
            .tint(.green)
        }
    }

    private var deletingBinding: Binding<Bool> {
        Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } })
    }

    private var actionProblemBinding: Binding<Bool> {
        Binding(get: { actionProblem != nil }, set: { if !$0 { actionProblem = nil } })
    }

    @ViewBuilder
    private var placeholder: some View {
        if !schedules.schedules.isEmpty {
            EmptyView()
        } else if !schedules.hasLoaded {
            ProgressView()
        } else if let problem = schedules.problem {
            ContentUnavailableView {
                Label("Couldn't load your schedules", systemImage: "calendar.badge.clock")
            } description: {
                LoadProblemText(problem: problem)
            } actions: {
                Button("Try again") {
                    Task { await schedules.refresh() }
                }
                .buttonStyle(.borderedProminent)
                .disabled(schedules.isRefreshing)
            }
        } else {
            ContentUnavailableView {
                Label("No schedules yet", systemImage: "calendar.badge.clock")
            } description: {
                Text(
                    schedules.features.watch
                        ? "A watcher checks things for you on a schedule and only tells you when something is new."
                        : "A schedule runs a prompt for you at the times you choose.")
            } actions: {
                Button(schedules.features.watch ? "New watcher" : "New schedule") {
                    editing = .new
                }
                .buttonStyle(.borderedProminent)
            }
        }
    }
}

/// One schedule: its name, how often, what it's doing now, and today's spend.
struct ScheduleRow: View {
    let schedule: Schedule
    var busy = false

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Image(systemName: schedule.mode == .watch ? "eye" : "clock")
                .foregroundStyle(schedule.state == .active ? AnyShapeStyle(.tint) : AnyShapeStyle(.secondary))
                .frame(width: 24)
                .accessibilityLabel(schedule.mode == .watch ? "Watcher" : "Schedule")
            VStack(alignment: .leading, spacing: 3) {
                Text(schedule.label)
                    .font(.headline)
                Text(ScheduleWording.cadence(of: schedule))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                status
                    .font(.footnote)
                if let last = schedule.lastRunAt {
                    lastRun(last)
                        .font(.footnote)
                }
                if let spend = ScheduleWording.spend(of: schedule, today: ScheduleWording.localDay(of: schedule)) {
                    Text(spend)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                if !schedule.isProject, schedule.cadence == nil {
                    Text("Edit this one in the web app.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
            Spacer(minLength: 0)
            if busy {
                ProgressView()
            }
        }
        .contentShape(.rect)
        .accessibilityElement(children: .combine)
    }

    private func lastRun(_ date: Date) -> some View {
        let when = date.formatted(.relative(presentation: .named))
        let failed = ["failed", "error"].contains(schedule.lastRunStatus?.lowercased() ?? "")
        return Text(failed ? "Last run failed \(when)" : "Last ran \(when)")
            .foregroundStyle(failed ? AnyShapeStyle(.red) : AnyShapeStyle(.secondary))
    }

    @ViewBuilder
    private var status: some View {
        switch schedule.state {
        case .active:
            if let hold = schedule.budgetHoldUntil, hold > .now {
                Text("Today’s budget is spent. It runs again after midnight.")
                    .foregroundStyle(.orange)
            } else if let next = schedule.nextRunAt {
                Text("Next run \(next.formatted(.relative(presentation: .named)))")
                    .foregroundStyle(.secondary)
            }
        case .paused:
            Text(ScheduleWording.stop(reason: schedule.stateReason) ?? String(localized: "Paused"))
                .foregroundStyle(.orange)
        case .stopped:
            Text(
                ScheduleWording.stop(reason: schedule.stateReason) ?? schedule.lastError ?? String(localized: "Stopped")
            )
            .foregroundStyle(.red)
        case .other(let state):
            Text(state)
                .foregroundStyle(.secondary)
        }
    }
}

/// A `ScheduleProblem` in words.
struct ScheduleProblemText: View {
    let problem: ScheduleProblem

    var body: some View {
        switch problem {
        case .refused(let sentence): Text(sentence)
        case .notFound: Text("That schedule is gone. It may have been deleted somewhere else.")
        case .unreachable: Text("Couldn't reach the server. Check your connection and try again.")
        case .signedOut: Text("Your session ended. Sign in again.")
        case .failed: Text("Something went wrong on the server. Try again.")
        }
    }
}

#Preview("Schedules") {
    SchedulesView(
        schedules: PreviewData.schedules(), pushModel: PreviewData.pushModel(), push: PushCenter(),
        session: PreviewData.session(), user: PreviewData.user)
}

#Preview("Row") {
    List {
        ScheduleRow(schedule: PreviewData.watcher)
        ScheduleRow(schedule: PreviewData.pausedSchedule)
    }
}
