import AgentCoreKit
import SwiftUI
import UIKit

/// One conversation to read and write in: the transcript, the answer as it
/// streams, and the composer with Send and Stop.
struct ChatView: View {
    @State private var model: ChatModel
    @Environment(\.scenePhase) private var scenePhase
    /// Asked of iOS while a turn streams and the app goes to the background, so
    /// a short answer can finish instead of being cut the moment the user leaves.
    @State private var backgroundTask: UIBackgroundTaskIdentifier = .invalid

    init(model: ChatModel) {
        self._model = State(initialValue: model)
    }

    var body: some View {
        content
            .safeAreaInset(edge: .bottom) {
                ComposerSlot(model: model)
            }
            .docksComposer(of: model)
            .navigationTitle(model.title ?? (model.startedNew ? String(localized: "New conversation") : ""))
            .navigationBarTitleDisplayMode(.inline)
            .task {
                if model.transcript == nil {
                    await model.load()
                }
            }
            .onChange(of: scenePhase) { _, phase in
                switch phase {
                case .background where model.isAnswering:
                    beginBackgroundTime()
                case .active:
                    endBackgroundTime()
                    Task { await model.returnedToForeground() }
                default:
                    break
                }
            }
            .onChange(of: model.isAnswering) { _, answering in
                if !answering { endBackgroundTime() }
            }
    }

    @ViewBuilder
    private var content: some View {
        if model.transcript != nil || model.pendingMessage != nil {
            ChatTranscript(model: model)
        } else if let problem = model.loadProblem {
            ContentUnavailableView {
                Label("Couldn't open this conversation", systemImage: "exclamationmark.bubble")
            } description: {
                LoadProblemText(problem: problem)
            } actions: {
                Button("Try again") {
                    Task { await model.load() }
                }
                .buttonStyle(.borderedProminent)
                .tint(.accentFill)
                .disabled(model.isLoading)
            }
        } else {
            ProgressView()
        }
    }

    private func beginBackgroundTime() {
        guard backgroundTask == .invalid else { return }
        backgroundTask = UIApplication.shared.beginBackgroundTask(withName: "Finish the answer") {
            endBackgroundTime()
        }
    }

    private func endBackgroundTime() {
        guard backgroundTask != .invalid else { return }
        UIApplication.shared.endBackgroundTask(backgroundTask)
        backgroundTask = .invalid
    }
}

/// The messages, the answer streaming in, and how the last send went.
struct ChatTranscript: View {
    let model: ChatModel

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 20) {
                if model.transcript?.isArchived == true {
                    Label(
                        "This is an archived copy: text only, without tool calls or attachments.",
                        systemImage: "archivebox"
                    )
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                }
                if model.messages.isEmpty {
                    HStack(spacing: 12) {
                        // The web app's new-chat greeting: the logo beside the line.
                        if model.isNew {
                            BrandLogo(side: 36)
                        }
                        Text(model.isNew ? "Ask anything to start a conversation." : "No messages yet.")
                            .foregroundStyle(.secondary)
                    }
                }
                ForEach(model.messages) { message in
                    MessageView(message: message, webURL: model.webURL)
                }
                TurnStatus(model: model)
            }
            .padding()
            .frame(maxWidth: 760)
            .frame(maxWidth: .infinity)
        }
        // Open at the newest message, and follow the answer as it grows.
        .defaultScrollAnchor(.bottom, for: .initialOffset)
        .defaultScrollAnchor(.bottom, for: .sizeChanges)
        .scrollDismissesKeyboard(.interactively)
        .dismissesKeyboardOnTap()
        .softScrollEdges()
    }
}

/// What the turn is doing, under the answer: thinking or running a tool, stopped, failed, or cut off.
struct TurnStatus: View {
    let model: ChatModel

    var body: some View {
        if model.isAnswering {
            // For the whole turn, as the web app's loader is: under the answer
            // as it streams, and naming a tool while one runs.
            LoadingLine(runningTool: model.live?.runningTool, startedAt: model.turnStartedAt)
        }
        if let failure = model.live?.failureNotInText {
            Label(failure, systemImage: "exclamationmark.triangle")
                .foregroundStyle(.statusDanger)
        }
        if model.wasStopped, model.live != nil {
            Label("Stopped", systemImage: "stop.circle")
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
        if let problem = model.sendProblem {
            VStack(alignment: .leading, spacing: 8) {
                SendProblemText(problem: problem)
                if problem == .connectionLost {
                    Button("Refresh") {
                        Task { await model.refresh() }
                    }
                    .buttonStyle(.bordered)
                }
            }
            .font(.callout)
            .foregroundStyle(.secondary)
        }
    }
}

/// `ChatModel.SendProblem` in words.
struct SendProblemText: View {
    let problem: ChatModel.SendProblem

    var body: some View {
        switch problem {
        case .unreachable:
            Text("Couldn't reach the server. Your message wasn't sent.")
        case .busy:
            Text("This conversation is still answering another message. Wait for it to finish, then send again.")
        case .refused:
            Text("The server didn't accept this message.")
        case .serverError:
            Text("The server had a problem. Your message wasn't sent; try again in a moment.")
        case .connectionLost:
            Text("The connection dropped. The answer keeps going on the server and appears here when it's done.")
        }
    }
}

/// The message field and its files, with Send, or Stop while an answer streams.
struct Composer: View {
    @Bindable var model: ChatModel
    @FocusState private var focused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            AttachmentTray(attachments: model.attachments)
            HStack(alignment: .bottom, spacing: 8) {
                AttachButton(attachments: model.attachments)
                TextField("Message", text: $model.draft, axis: .vertical)
                    .lineLimit(1...6)
                    .focused($focused)
                    .padding(.vertical, 8)
                    .padding(.horizontal, 12)
                    .background(.fill.tertiary, in: .rect(cornerRadius: 18))

                ComposerAction(model: model)
                    .font(.title)
            }
        }
        .padding(.horizontal)
        .padding(.vertical, 8)
        .background(.bar)
    }
}

#Preview("Chat") {
    NavigationStack {
        ChatView(model: PreviewData.chat())
    }
}

#Preview("New conversation") {
    NavigationStack {
        ChatView(model: PreviewData.newChat())
    }
}
