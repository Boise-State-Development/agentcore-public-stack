import AgentCoreKit
import PhotosUI
import SwiftUI

/// Add photos or files to a message or a task. The pickers themselves are shown by
/// `attachmentPickers(for:)`, on a view that outlives this button: opening one takes
/// the keyboard down, and a composer that rides on the keyboard goes with it.
struct AttachButton: View {
    let attachments: AttachmentList

    var body: some View {
        Menu {
            Button("Photos", systemImage: "photo.on.rectangle") { attachments.picker = .photos }
            Button("Files", systemImage: "folder") { attachments.picker = .files }
        } label: {
            Image(systemName: "plus")
                .font(.body.weight(.semibold))
                .frame(width: 34, height: 34)
                .contentShape(.rect)
        }
        .accessibilityLabel("Add photos or files")
    }
}

extension View {
    /// Shows the photo and file pickers an `AttachButton` asks for,
    /// and calls `added` once the user has picked something.
    func attachmentPickers(for attachments: AttachmentList, added: @escaping () -> Void = {}) -> some View {
        modifier(AttachmentPickers(attachments: attachments, added: added))
    }
}

private struct AttachmentPickers: ViewModifier {
    let attachments: AttachmentList
    let added: () -> Void
    @State private var photos: [PhotosPickerItem] = []

    func body(content: Content) -> some View {
        content
            // Apple's own picker, out of process: the app sees only what is picked, so it
            // needs no photo permission.
            .photosPicker(isPresented: shows(.photos), selection: $photos, matching: .images)
            .onChange(of: photos) { _, picked in
                guard !picked.isEmpty else { return }
                for (index, photo) in picked.enumerated() { add(photo, number: index + 1) }
                photos = []
                added()
            }
            .fileImporter(
                isPresented: shows(.files), allowedContentTypes: AttachmentList.contentTypes,
                allowsMultipleSelection: true
            ) { result in
                guard case .success(let urls) = result, !urls.isEmpty else { return }
                for url in urls { add(url) }
                added()
            }
    }

    private func shows(_ picker: AttachmentList.Picker) -> Binding<Bool> {
        Binding(
            get: { attachments.picker == picker },
            set: { if !$0, attachments.picker == picker { attachments.picker = nil } })
    }

    /// The picker gives no filename, so a photo is named for its place in the pick.
    private func add(_ photo: PhotosPickerItem, number: Int) {
        let type = photo.supportedContentTypes.first?.preferredFilenameExtension ?? "jpg"
        attachments.add(filename: String(localized: "Photo \(number)") + ".\(type)", isPhoto: true) {
            guard let data = try await photo.loadTransferable(type: Data.self) else {
                throw CocoaError(.fileReadUnknown)
            }
            return data
        }
    }

    private func add(_ url: URL) {
        attachments.add(filename: url.lastPathComponent) {
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            return try Data(contentsOf: url)
        }
    }
}

/// The files on a message or a task, above its field: how each upload is going, and a way to
/// take it off. Nothing when there are none.
struct AttachmentTray: View {
    let attachments: AttachmentList

    var body: some View {
        if !attachments.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(attachments.items) { item in
                            chip(item)
                        }
                    }
                }
                if let problem = attachments.items.lazy.compactMap(\.problem).first {
                    Text(problem.message)
                        .font(.footnote)
                        .foregroundStyle(.statusDanger)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private func chip(_ item: AttachmentList.Item) -> some View {
        HStack(spacing: 6) {
            HStack(spacing: 6) {
                switch item.state {
                case .uploading:
                    ProgressView()
                        .controlSize(.mini)
                case .ready:
                    Image(systemName: item.isImage ? "photo" : "doc")
                        .foregroundStyle(.secondary)
                case .failed:
                    Image(systemName: "exclamationmark.circle.fill")
                        .foregroundStyle(.statusDanger)
                }
                Text(verbatim: item.filename)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .frame(maxWidth: 160)
                    .fixedSize(horizontal: true, vertical: false)
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(Text(verbatim: item.filename))
            .accessibilityValue(status(item))
            if item.problem?.canRetry == true {
                Button {
                    attachments.retry(item.id)
                } label: {
                    Image(systemName: "arrow.clockwise")
                        .frame(width: 24, height: 32)
                        .contentShape(.rect)
                }
                .accessibilityLabel("Try \(item.filename) again")
            }
            Button {
                attachments.remove(item.id)
            } label: {
                Image(systemName: "xmark")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
                    .frame(width: 28, height: 32)
                    .contentShape(.rect)
            }
            .accessibilityLabel("Remove \(item.filename)")
        }
        // Inside a list row, a plain button would make the whole row press it.
        .buttonStyle(.borderless)
        .font(.footnote)
        .padding(.leading, 10)
        .padding(.trailing, 2)
        .background(.fill.tertiary, in: .capsule)
    }

    private func status(_ item: AttachmentList.Item) -> Text {
        switch item.state {
        case .uploading: Text("Uploading")
        case .ready: Text("Attached")
        case .failed(let problem): Text(problem.message)
        }
    }
}

extension AttachmentProblem {
    var message: String {
        switch self {
        case .unsupported:
            String(localized: "That kind of file can't be attached.")
        case .tooLarge(let maxBytes):
            String(
                localized:
                    "That file is too large. The most is \(Int64(maxBytes).formatted(.byteCount(style: .memory)))."
            )
        case .tooMany(let limit):
            String(localized: "You can attach up to \(limit) files. Remove some to add this one.")
        case .refused(let reason):
            reason ?? String(localized: "The server didn't accept that file.")
        case .storageFull:
            String(localized: "Your file storage is full. Delete files in the web app to make room.")
        case .unreachable:
            String(localized: "Couldn't reach the server. The file wasn't attached.")
        case .failed:
            String(localized: "That file didn't upload. Try again.")
        }
    }
}

#Preview("Attachments") {
    let attachments = PreviewData.attachments()
    VStack(alignment: .leading) {
        AttachmentTray(attachments: attachments)
        AttachButton(attachments: attachments)
    }
    .padding()
    .attachmentPickers(for: attachments)
}
