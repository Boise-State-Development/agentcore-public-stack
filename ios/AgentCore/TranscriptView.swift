import AgentCoreKit
import SwiftUI

/// One conversation, read-only. Loads every page, then opens at the newest message.
struct TranscriptView: View {
    @State private var model: TranscriptModel
    let title: String?

    init(model: TranscriptModel, title: String?) {
        self._model = State(initialValue: model)
        self.title = title
    }

    var body: some View {
        Group {
            if let transcript = model.transcript {
                TranscriptContent(transcript: transcript)
            } else if let problem = model.problem {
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
        .navigationTitle(title ?? "")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            if model.transcript == nil {
                await model.load()
            }
        }
    }
}

struct TranscriptContent: View {
    let transcript: Transcript

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 20) {
                if transcript.isArchived {
                    Label(
                        "This is an archived copy: text only, without tool calls or attachments.",
                        systemImage: "archivebox"
                    )
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                }
                if transcript.shownMessages.isEmpty {
                    Text("No messages yet.")
                        .foregroundStyle(.secondary)
                }
                ForEach(transcript.shownMessages) { message in
                    MessageView(message: message)
                }
            }
            .padding()
            .frame(maxWidth: 760)
            .frame(maxWidth: .infinity)
        }
        // Open at the newest message, but keep a short conversation at the top.
        .defaultScrollAnchor(.bottom, for: .initialOffset)
        .defaultScrollAnchor(.top, for: .alignment)
    }
}

struct MessageView: View {
    let message: TranscriptMessage
    /// Where a waiting prompt can be answered, when the phone can't answer it.
    var webURL: URL?

    var body: some View {
        VStack(alignment: message.role == .user ? .trailing : .leading, spacing: 8) {
            PicturesView(pictures: message.pictures)
            if message.role == .user {
                if !message.itemsBesidePictures.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        items
                    }
                    .padding(12)
                    .background(.tint.opacity(0.14), in: .rect(cornerRadius: 16))
                    .frame(maxWidth: .infinity, alignment: .trailing)
                    .padding(.leading, 40)
                }
            } else {
                items
            }
            ForEach(message.prompts) { prompt in
                PromptCard(prompt: prompt, webURL: webURL)
            }
        }
        .frame(maxWidth: .infinity, alignment: message.role == .user ? .trailing : .leading)
    }

    private var items: some View {
        ForEach(Array(message.itemsBesidePictures.enumerated()), id: \.offset) { _, item in
            ItemView(item: item)
        }
    }
}

struct ItemView: View {
    let item: TranscriptItem

    var body: some View {
        switch item {
        case .text(let text):
            MarkdownView(text: text)
        case .tool:
            // A message is shown without its tool calls (`TranscriptMessage.shown`).
            EmptyView()
        case .attachment(let kind, let name, _):
            AttachmentChip(kind: kind, name: name)
        case .notShown:
            Label("Not shown in this app", systemImage: "eye.slash")
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
    }
}

extension EnvironmentValues {
    /// Loads the pictures in a transcript; set once for the signed-in app.
    @Entry var pictureLoader: PictureLoader?
}

/// The images on a message, one under the other.
struct PicturesView: View {
    let pictures: [Picture]

    var body: some View {
        ForEach(pictures) { picture in
            PictureView(picture: picture)
        }
    }
}

/// One attached image, whole, in a box that keeps nearly the same height while it loads so
/// the conversation doesn't jump. It falls back to its label when it can't be read.
struct PictureView: View {
    let picture: Picture
    @Environment(\.pictureLoader) private var loader
    @State private var loaded: CGImage?
    @State private var failed = false

    private static let maxEdge: CGFloat = 240

    var body: some View {
        if let image = loaded ?? loader?.cached(picture.uploadId) {
            Image(decorative: image, scale: 1)
                .resizable()
                .scaledToFit()
                .frame(maxWidth: Self.maxEdge, maxHeight: Self.maxEdge)
                .clipShape(.rect(cornerRadius: 18))
                .accessibilityElement()
                .accessibilityLabel(label)
                .accessibilityAddTraits(.isImage)
        } else if failed || loader == nil {
            AttachmentChip(kind: .image, name: picture.name)
        } else {
            RoundedRectangle(cornerRadius: 18)
                .fill(.fill.tertiary)
                .frame(width: Self.maxEdge, height: 180)
                .overlay { ProgressView() }
                .accessibilityElement()
                .accessibilityLabel(label)
                .accessibilityValue(Text("Loading"))
                .task(id: picture.uploadId) {
                    let image = await loader?.picture(picture.uploadId)
                    guard !Task.isCancelled else { return }
                    loaded = image
                    failed = image == nil
                }
        }
    }

    private var label: Text {
        picture.name.map { Text("Image: \($0)") } ?? Text("Image")
    }
}

/// An attachment by name: a document, or an image that can't be shown.
struct AttachmentChip: View {
    let kind: AttachmentKind
    let name: String?

    var body: some View {
        Label {
            switch kind {
            case .image: Text(name ?? String(localized: "Image"))
            case .document: Text(name ?? String(localized: "Document"))
            }
        } icon: {
            Image(systemName: kind == .image ? "photo" : "doc")
        }
        .font(.footnote)
        .lineLimit(1)
        .padding(.vertical, 6)
        .padding(.horizontal, 10)
        .background(.fill.tertiary, in: .capsule)
        .accessibilityHint(Text("Not shown in this app yet"))
    }
}

/// A paused prompt, read-only. A waiting scheduled run is answered from the
/// Inbox; anything else opens in the web app.
struct PromptCard: View {
    let prompt: PendingPrompt
    var webURL: URL?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(title, systemImage: "exclamationmark.bubble.fill")
                .font(.headline)
                .foregroundStyle(.statusWarning)
            detail
            Text("Waiting for your answer. You can answer it on the web for now.")
                .font(.footnote)
                .foregroundStyle(.secondary)
            if let webURL {
                Link(destination: webURL) {
                    Label("Open in the web app", systemImage: "safari")
                }
                .font(.callout.weight(.semibold))
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.statusWarning.opacity(0.10), in: .rect(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.statusWarning.opacity(0.5)))
        .accessibilityElement(children: .combine)
    }

    private var title: LocalizedStringKey {
        switch prompt.kind {
        case .toolApproval(let toolName?, _): "Allow \(toolName) to run?"
        case .toolApproval: "Allow a tool to run?"
        case .question: "A question for you"
        case .form(let serverName?, _): "\(serverName) needs some details"
        case .form: "A connected service needs some details"
        case .connectAccount: "Connect an account to continue"
        case .browserSignIn: "Sign-in needed"
        case .localTool: "A step to run on your computer"
        case .other: "Waiting for you"
        }
    }

    @ViewBuilder
    private var detail: some View {
        switch prompt.kind {
        case .toolApproval(_, let message?), .form(_, let message?):
            Text(message)
        case .question(let questions):
            ForEach(Array(questions.enumerated()), id: \.offset) { _, question in
                Text(question)
            }
        case .browserSignIn(let reason?):
            Text(reason)
        case .localTool(let toolName?):
            Text("\(toolName) runs in the terminal app.")
        default:
            EmptyView()
        }
    }
}

#Preview("Transcript") {
    NavigationStack {
        TranscriptContent(transcript: PreviewData.transcript)
            .navigationTitle("Plan the field trip")
            .navigationBarTitleDisplayMode(.inline)
    }
}

#Preview("Picture") {
    MessageView(
        message: TranscriptMessage(
            id: "u", role: .user,
            items: [
                .attachment(.image, name: "Photo 1.jpg", uploadId: "up-1"), .text("What is in this photo?"),
            ])
    )
    .padding()
    .environment(\.pictureLoader, PreviewData.pictures())
}

#Preview("Prompts") {
    ScrollView {
        VStack(spacing: 12) {
            PromptCard(prompt: PendingPrompt(id: "1", kind: .question(["Which week works best?"])))
            PromptCard(prompt: PendingPrompt(id: "2", kind: .form(serverName: "Example Tracker", message: nil)))
            PromptCard(prompt: PendingPrompt(id: "3", kind: .browserSignIn(reason: "Sign in to the portal")))
        }
        .padding()
    }
}
