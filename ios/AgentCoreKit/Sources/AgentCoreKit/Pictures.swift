import CoreGraphics
import Foundation
import ImageIO

// The images a user attached, drawn in the transcript as the web app draws them: from the
// upload itself, because a stored message needn't carry its image's bytes. The message names
// its files, `GET /files?sessionId=` gives their upload ids, and
// `GET /files/{id}/preview-url` a short-lived address in storage.

/// One of a conversation's uploads, from `GET /files?sessionId=`.
struct UploadedFile: Sendable, Equatable, Decodable {
    let uploadId: String
    let filename: String
    let createdAt: Date?

    init(uploadId: String, filename: String, createdAt: Date?) {
        self.uploadId = uploadId
        self.filename = filename
        self.createdAt = createdAt
    }

    init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        uploadId = try container.decode(String.self, forKey: .uploadId)
        filename = try container.decode(String.self, forKey: .filename)
        createdAt = ServerTimestamp.parse(container.lenient(String.self, forKey: .createdAt))
    }

    private enum CodingKeys: String, CodingKey { case uploadId, filename, createdAt }
}

extension AgentCoreClient {
    /// A conversation's uploads: the newest 100, the most the server lists at once.
    func uploadedFiles(
        session: String, conversationId: String
    ) async throws(AgentCoreClientError) -> [UploadedFile] {
        let query = [
            URLQueryItem(name: "sessionId", value: conversationId), URLQueryItem(name: "limit", value: "100"),
        ]
        let (data, response) = try await sendUnchecked(request(components: ["files"], query: query, session: session))
        guard response.statusCode == 200, let page = try? JSONDecoder().decode(FilesPage.self, from: data) else {
            throw .unexpectedResponse
        }
        return page.files
    }

    /// An upload's bytes. `nil` when it is gone or can't be read now.
    func uploadedBytes(session: String, uploadId: String) async -> Data? {
        let ask = request(components: ["files", uploadId, "preview-url"], session: session)
        guard let (answer, response) = try? await sendUnchecked(ask), response.statusCode == 200,
            let preview = try? JSONDecoder().decode(PreviewAddress.self, from: answer)
        else { return nil }
        // The address is signed for storage itself, which never sees the session.
        guard let (data, stored) = try? await sendUnchecked(URLRequest(url: preview.url)), stored.statusCode == 200
        else { return nil }
        return data
    }

    private struct FilesPage: Decodable {
        let files: [UploadedFile]

        init(from decoder: any Decoder) throws {
            let container = try decoder.container(keyedBy: CodingKeys.self)
            files = container.lenientList(UploadedFile.self, forKey: .files).elements.compactMap { $0 }
        }

        private enum CodingKeys: String, CodingKey { case files }
    }

    private struct PreviewAddress: Decodable {
        let url: URL
    }
}

extension Transcript {
    /// Whether any image has a name to look its upload up by.
    var hasUnmatchedImages: Bool {
        messages.contains { message in
            message.items.contains {
                if case .attachment(.image, _?, nil) = $0 { return true }
                return false
            }
        }
    }

    /// Give each named image its upload.
    ///
    /// A name alone doesn't say which: the app names every photo for its place in the pick, so
    /// a long conversation holds many a "Photo 1.jpg". A message's file is the newest of that
    /// name uploaded before the message was sent. Where nothing says which, the image stays a
    /// label, because the wrong picture is worse than none.
    func matchingImages(to files: [UploadedFile]) -> Transcript {
        let byName = Dictionary(grouping: files, by: \.filename)
        let messages = messages.map { message in
            var used: Set<String> = []
            let items = message.items.map { item -> TranscriptItem in
                guard case .attachment(.image, let name?, nil) = item else { return item }
                let named = (byName[name] ?? []).filter { !used.contains($0.uploadId) }
                guard let file = Self.upload(among: named, for: message) else { return item }
                used.insert(file.uploadId)
                return .attachment(.image, name: name, uploadId: file.uploadId)
            }
            return TranscriptMessage(
                id: message.id, role: message.role, createdAt: message.createdAt, items: items,
                prompts: message.prompts)
        }
        return Transcript(
            messages: messages, isArchived: isArchived, threadPosts: threadPosts, taskCards: taskCards)
    }

    private static func upload(among files: [UploadedFile], for message: TranscriptMessage) -> UploadedFile? {
        if files.count < 2 { return files.first }
        guard let sent = message.createdAt else { return nil }
        return files.filter { $0.createdAt.map { $0 <= sent } ?? false }
            .max { ($0.createdAt ?? .distantPast) < ($1.createdAt ?? .distantPast) }
    }
}

/// Loads the pictures a transcript shows, one per sign-in, and keeps the recent ones in memory.
@MainActor
public final class PictureLoader {
    /// The long edge a picture is decoded to: enough for a bubble at 3x.
    nonisolated static let maxEdge = 800

    private let api: SignedInAPI
    private let cache = NSCache<NSString, CGImage>()
    private var loading: [String: Task<CGImage?, Never>] = [:]

    public init(api: SignedInAPI) {
        self.api = api
        cache.countLimit = 60
    }

    /// The picture, when it is already in memory.
    public func cached(_ uploadId: String) -> CGImage? {
        cache.object(forKey: uploadId as NSString)
    }

    /// The picture, or `nil` when it can't be shown. Two views asking at once share one download.
    public func picture(_ uploadId: String) async -> CGImage? {
        if let image = cached(uploadId) { return image }
        if let task = loading[uploadId] { return await task.value }
        let client = api.client
        let sealed = api.sealed
        let task = Task.detached(priority: .userInitiated) { () -> CGImage? in
            guard let data = await client.uploadedBytes(session: sealed, uploadId: uploadId) else { return nil }
            return Self.decode(data)
        }
        loading[uploadId] = task
        let image = await task.value
        loading[uploadId] = nil
        if let image { cache.setObject(image, forKey: uploadId as NSString) }
        return image
    }

    nonisolated static func decode(_ data: Data) -> CGImage? {
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: maxEdge,
        ]
        guard let source = CGImageSourceCreateWithData(data as CFData, nil) else { return nil }
        return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
    }
}

extension SessionModel {
    /// The picture loader for whoever is signed in, or `nil` when nobody is.
    public func makePictures() -> PictureLoader? {
        guard case .signedIn = phase, let api = signedInAPI() else { return nil }
        return PictureLoader(api: api)
    }
}
