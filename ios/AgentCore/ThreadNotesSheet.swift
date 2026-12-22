import AgentCoreKit
import SwiftUI

/// A thread's notes, opened from the Today tab's header (chief-of-staff-thread.md
/// §7.4). Read-only, except that an open loop can be marked done with a swipe,
/// or VoiceOver's Mark done action (personal-assistants.md §6.4 step 3): it
/// leaves at once and moves to What lands, and comes back if the server refuses.
struct ThreadNotesSheet: View {
    @State var model: ThreadNotesModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            content
                .navigationTitle("Notes")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Close") { dismiss() }
                    }
                }
        }
        .task { await model.load() }
        .sensoryFeedback(.success, trigger: model.closedCount)
        .alert(
            "Couldn't mark that done",
            isPresented: Binding(get: { model.doneFailed != nil }, set: { if !$0 { model.doneFailed = nil } })
        ) {
            Button("OK", role: .cancel) {}
        } message: {
            Text("It's back in your open loops. Try again in a moment.")
        }
    }

    @ViewBuilder
    private var content: some View {
        if let notes = model.notes {
            List {
                loops(notes.openLoops)
                lines("For the brief", notes.forTheBrief)
                lines("Talked through", notes.talkedThrough)
                lines("What lands", notes.whatLands)
                lines("About you", notes.aboutUser)
                lines("Requests", notes.requests)
            }
            .refreshable { await model.load() }
        } else if model.loadFailed {
            ContentUnavailableView {
                Label("Couldn't load the notes", systemImage: "exclamationmark.triangle")
            } actions: {
                Button("Try again") { Task { await model.load() } }
            }
        } else {
            ProgressView()
        }
    }

    @ViewBuilder
    private func loops(_ loops: [OpenLoop]) -> some View {
        Section {
            if loops.isEmpty {
                Text("No open loops.")
                    .foregroundStyle(.secondary)
            }
            ForEach(loops) { loop in
                LoopRow(loop: loop)
                    .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                        Button {
                            Task { await model.markDone(loop) }
                        } label: {
                            Label("Done", systemImage: "checkmark")
                        }
                        .tint(.statusSuccess)
                    }
                    .accessibilityAction(named: Text("Mark done")) {
                        Task { await model.markDone(loop) }
                    }
            }
        } header: {
            Text("Open loops")
        } footer: {
            Text("Who owes what. Swipe one you've handled to mark it done; it moves to What lands.")
        }
    }

    @ViewBuilder
    private func lines(_ title: LocalizedStringKey, _ lines: [String]) -> some View {
        if !lines.isEmpty {
            Section(title) {
                ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                    Text(line)
                }
            }
        }
    }
}

/// One open loop: what it is, who it waits on, and since or until when.
struct LoopRow: View {
    let loop: OpenLoop

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(loop.text)
            Text(status)
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .combine)
    }

    private var status: String {
        let who =
            loop.waitingOn == .user ? String(localized: "Waiting on you") : String(localized: "Waiting on them")
        if let due = Self.day(loop.due) {
            return String(localized: "\(who) · due \(due)")
        }
        if let since = Self.day(loop.since) {
            return String(localized: "\(who) · since \(since)")
        }
        return who
    }

    /// `2026-12-05` as the user's calendar writes a short day, or `nil`.
    private static func day(_ raw: String?) -> String? {
        guard let raw, let date = try? Date(raw, strategy: Date.ISO8601FormatStyle().year().month().day()) else {
            return nil
        }
        return date.formatted(.dateTime.month(.abbreviated).day())
    }
}

#Preview("Notes") {
    ThreadNotesSheet(model: PreviewData.threadNotes())
}
