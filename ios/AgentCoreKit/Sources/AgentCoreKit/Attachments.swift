import Foundation
import ImageIO
import Observation
import UniformTypeIdentifiers
import os

private let logger = Logger(subsystem: "AgentCoreKit", category: "attachments")

// Files on a message or a task (docs/specs/chief-of-staff-thread.md §9.12). Each goes
// up as soon as it is picked, the way the web app's composer does it: presign, PUT the
// bytes to storage, complete. The message then names the uploads by id.

/// What the server takes, by filename. The same list as the web's `ALLOWED_MIME_TYPES`.
enum AttachmentType {
    private static let mimeTypes = [
        "pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "xls": "application/vnd.ms-excel",
        "txt": "text/plain", "sql": "text/plain", "md": "text/markdown", "html": "text/html", "csv": "text/csv",
        "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp",
        "avif": "image/avif",
    ]

    static func mimeType(for filename: String) -> String? {
        mimeTypes[(filename as NSString).pathExtension.lowercased()]
    }

    static func isImage(_ filename: String) -> Bool {
        mimeType(for: filename)?.hasPrefix("image/") == true
    }

    static var contentTypes: [UTType] {
        mimeTypes.keys.sorted().compactMap { UTType(filenameExtension: $0) } + [.heic, .heif]
    }
}

/// `GET /files/limits`, as far as the app checks it. The server checks every file again.
public struct AttachmentLimits: Sendable, Equatable, Decodable {
    /// `nil` for no limit.
    public let filesPerMessage: Int?
    let document: Int
    let image: Int
    let spreadsheet: Int
    let presentation: Int
    /// `nil` while the server doesn't take large documents.
    let largeDocument: Int?

    /// The server's own defaults, for one that didn't answer.
    public static let fallback = AttachmentLimits(
        filesPerMessage: 5, document: 4 << 20, image: 4 << 20, spreadsheet: 25 << 20, presentation: 25 << 20,
        largeDocument: nil)

    init(filesPerMessage: Int?, document: Int, image: Int, spreadsheet: Int, presentation: Int, largeDocument: Int?) {
        self.filesPerMessage = filesPerMessage
        self.document = document
        self.image = image
        self.spreadsheet = spreadsheet
        self.presentation = presentation
        self.largeDocument = largeDocument
    }

    public init(from decoder: any Decoder) throws {
        let fallback = Self.fallback
        let container = try decoder.container(keyedBy: CodingKeys.self)
        // An explicit null is the server saying there is none; anything unreadable keeps the default.
        let unlimited =
            container.contains(.filesPerMessage) && (try? container.decodeNil(forKey: .filesPerMessage)) == true
        filesPerMessage =
            unlimited ? nil : container.lenient(Int.self, forKey: .filesPerMessage) ?? fallback.filesPerMessage
        let bytes = container.lenient(Bytes.self, forKey: .maxBytes)
        document = bytes?.document ?? fallback.document
        image = bytes?.image ?? fallback.image
        spreadsheet = bytes?.spreadsheet ?? fallback.spreadsheet
        presentation = bytes?.presentation ?? fallback.presentation
        largeDocument = container.lenient(Bool.self, forKey: .largeDocuments) == true ? bytes?.largeDocument : nil
    }

    private enum CodingKeys: String, CodingKey { case filesPerMessage, maxBytes, largeDocuments }

    private struct Bytes: Decodable {
        let document: Int?
        let image: Int?
        let spreadsheet: Int?
        let presentation: Int?
        let largeDocument: Int?
    }

    func maxBytes(for mimeType: String) -> Int {
        if mimeType.hasPrefix("image/") { return image }
        if mimeType.hasSuffix(".presentation") { return presentation }
        if mimeType.hasSuffix(".sheet") || mimeType == "application/vnd.ms-excel" || mimeType == "text/csv" {
            return spreadsheet
        }
        return largeDocument ?? document
    }
}

/// Why a file didn't attach.
public enum AttachmentProblem: Error, Sendable, Equatable {
    /// A kind of file the server doesn't take, or an image that can't be read.
    case unsupported
    case tooLarge(maxBytes: Int)
    /// The message already has as many files as it can.
    case tooMany(limit: Int)
    /// The server said no, in its own words when it gave any.
    case refused(String?)
    /// The user's file storage is full.
    case storageFull
    case unreachable
    case failed

    /// Trying the same file again could work.
    public var canRetry: Bool { self == .unreachable || self == .failed }
}

/// A picked photo or file, made ready to upload.
struct AttachmentFile: Sendable, Equatable {
    let filename: String
    let mimeType: String
    let data: Data

    /// The long edge a photo is scaled down to: past this a model sees no more detail.
    static let maxImageEdge = 2_576

    /// Check a file against what the server takes. One from the photo library (`isPhoto`) is
    /// always written again, which leaves out where it was taken and its other metadata.
    static func prepared(
        _ data: Data, filename: String, isPhoto: Bool, limits: AttachmentLimits
    ) throws(AttachmentProblem) -> AttachmentFile {
        let mimeType = AttachmentType.mimeType(for: filename)
        let isHEIC = ["heic", "heif"].contains((filename as NSString).pathExtension.lowercased())
        let isTooBigImage = mimeType == "image/jpeg" && data.count > limits.image
        if isHEIC || isPhoto || isTooBigImage {
            let isPNG = mimeType == "image/png"
            var image = reencoded(data, as: isPNG ? .png : .jpeg)
            var type = isPNG ? UTType.png : .jpeg
            if isPNG, (image?.count ?? 0) > limits.image {
                image = reencoded(data, as: .jpeg)
                type = .jpeg
            }
            guard let image else { throw .unsupported }
            guard image.count <= limits.image else { throw .tooLarge(maxBytes: limits.image) }
            let name = (filename as NSString).deletingPathExtension + (type == .png ? ".png" : ".jpg")
            return AttachmentFile(filename: name, mimeType: type == .png ? "image/png" : "image/jpeg", data: image)
        }
        guard let mimeType else { throw .unsupported }
        let most = limits.maxBytes(for: mimeType)
        guard data.count <= most else { throw .tooLarge(maxBytes: most) }
        return AttachmentFile(filename: filename, mimeType: mimeType, data: data)
    }

    private static func reencoded(_ data: Data, as type: UTType) -> Data? {
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: maxImageEdge,
        ]
        let out = NSMutableData()
        guard let source = CGImageSourceCreateWithData(data as CFData, nil),
            let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary),
            let destination = CGImageDestinationCreateWithData(out, type.identifier as CFString, 1, nil)
        else { return nil }
        CGImageDestinationAddImage(
            destination, image, [kCGImageDestinationLossyCompressionQuality: 0.85] as CFDictionary)
        return CGImageDestinationFinalize(destination) ? out as Data : nil
    }
}

extension AgentCoreClient {
    /// `GET /files/limits`.
    func attachmentLimits(session: String) async throws(AgentCoreClientError) -> AttachmentLimits {
        let (data, response) = try await sendUnchecked(request(components: ["files", "limits"], session: session))
        guard response.statusCode == 200, let limits = try? JSONDecoder().decode(AttachmentLimits.self, from: data)
        else { throw .unexpectedResponse }
        return limits
    }

    /// Upload one file into a conversation: `POST /files/presign`, the bytes to the
    /// address it gives, then `POST /files/{id}/complete`.
    /// - Returns: The upload's id, for the message to name.
    func upload(_ file: AttachmentFile, session: String, conversationId: String) async throws(UploadError) -> String {
        var presign = request(components: ["files", "presign"], method: "POST", session: session)
        presign.setValue("application/json", forHTTPHeaderField: "Content-Type")
        presign.httpBody = try? JSONEncoder().encode(
            PresignRequest(
                sessionId: conversationId, filename: file.filename, mimeType: file.mimeType,
                sizeBytes: file.data.count))
        let answer = try await uploadStep(presign)
        guard let ticket = try? JSONDecoder().decode(PresignResponse.self, from: answer) else {
            throw .problem(.failed)
        }

        // The address is signed for storage itself: it takes the exact type presign was told, and
        // never the session.
        var put = URLRequest(url: ticket.presignedUrl)
        put.httpMethod = "PUT"
        put.setValue(file.mimeType, forHTTPHeaderField: "Content-Type")
        put.httpBody = file.data
        put.timeoutInterval = 300
        let stored: HTTPURLResponse
        do {
            (_, stored) = try await sendUnchecked(put)
        } catch {
            throw .problem(.unreachable)
        }
        guard (200..<300).contains(stored.statusCode) else { throw .problem(.failed) }

        _ = try await uploadStep(
            request(components: ["files", ticket.uploadId, "complete"], method: "POST", session: session))
        return ticket.uploadId
    }

    private func uploadStep(_ request: URLRequest) async throws(UploadError) -> Data {
        let data: Data
        let response: HTTPURLResponse
        do {
            (data, response) = try await sendUnchecked(request)
        } catch {
            throw .problem(.unreachable)
        }
        switch response.statusCode {
        case 200..<300: return data
        case 401: throw .signedOut
        case 403: throw .problem(.storageFull)
        case 400, 413, 422: throw .problem(.refused(RefusalDetail.sentence(in: data)))
        default: throw .problem(.failed)
        }
    }

    enum UploadError: Error, Equatable {
        case signedOut
        case problem(AttachmentProblem)
    }

    private struct PresignRequest: Encodable {
        let sessionId: String
        let filename: String
        let mimeType: String
        let sizeBytes: Int
    }

    private struct PresignResponse: Decodable {
        let uploadId: String
        let presignedUrl: URL
    }
}

/// The files on one message or task that hasn't been sent, each uploading as soon as it is added.
@MainActor
@Observable
public final class AttachmentList {
    public struct Item: Identifiable, Sendable, Equatable {
        public enum State: Sendable, Equatable {
            case uploading
            case ready(uploadId: String)
            case failed(AttachmentProblem)
        }

        public let id: UUID
        public fileprivate(set) var filename: String
        public fileprivate(set) var state: State = .uploading

        public var isImage: Bool {
            AttachmentType.mimeType(for: filename)?.hasPrefix("image/") ?? filename.lowercased().hasSuffix(".heic")
        }

        public var problem: AttachmentProblem? {
            if case .failed(let problem) = state { problem } else { nil }
        }

        var uploadId: String? {
            if case .ready(let uploadId) = state { uploadId } else { nil }
        }
    }

    /// Which picker is up. On the list, not the button: a composer that rides on the
    /// keyboard goes away when a picker opens, and would take the picker with it.
    public enum Picker: Sendable, Equatable {
        case photos
        case files
    }

    public var picker: Picker?
    public private(set) var items: [Item] = []
    /// The kinds of file the server takes, for the file picker.
    public static var contentTypes: [UTType] { AttachmentType.contentTypes }

    /// How to read each file again for Try again, until it is up.
    private var sources: [UUID: Source] = [:]
    private var uploads: [UUID: Task<Void, Never>] = [:]
    private var limits: AttachmentLimits?
    private let api: SignedInAPI
    /// The conversation the files go to; `nil` for a task that hasn't started.
    @ObservationIgnored var conversationId: (@MainActor () -> String)?
    /// The conversation such a task will run in: named with its first file and taken by Run
    /// (§9.12), so nothing is copied. A list that is cleared starts another task.
    private var taskConversationId: String?

    private struct Source {
        let filename: String
        let isPhoto: Bool
        let read: @Sendable () async throws -> Data
    }

    /// Files for a task that hasn't started.
    public init(api: SignedInAPI) {
        self.api = api
    }

    private var target: String {
        if let conversationId { return conversationId() }
        let id = taskConversationId ?? Self.newTaskConversationId()
        taskConversationId = id
        return id
    }

    /// `headless-` and 16 hex digits, the shape Run mints for itself.
    private static func newTaskConversationId() -> String {
        let digits = String(UInt64.random(in: .min ... .max), radix: 16)
        return "headless-" + String(repeating: "0", count: 16 - digits.count) + digits
    }

    public var isEmpty: Bool { items.isEmpty }
    public var isUploading: Bool { items.contains { $0.state == .uploading } }
    public var uploadIds: [String] { items.compactMap(\.uploadId) }

    /// Add a file and start uploading it. `read` runs off the main actor.
    public func add(filename: String, isPhoto: Bool = false, read: @escaping @Sendable () async throws -> Data) {
        let item = Item(id: UUID(), filename: filename)
        items.append(item)
        sources[item.id] = Source(filename: filename, isPhoto: isPhoto, read: read)
        start(item.id)
    }

    public func remove(_ id: UUID) {
        uploads.removeValue(forKey: id)?.cancel()
        sources[id] = nil
        items.removeAll { $0.id == id }
    }

    public func retry(_ id: UUID) {
        guard let item = items.first(where: { $0.id == id }), item.problem?.canRetry == true else { return }
        update(id) { $0.state = .uploading }
        start(id)
    }

    public func clear() {
        for item in items { remove(item.id) }
        taskConversationId = nil
    }

    /// The files that went with a message, off the list; one that failed stays to be dealt with.
    func takeReady() -> [Item] {
        let ready = items.filter { $0.uploadId != nil }
        items.removeAll { $0.uploadId != nil }
        return ready
    }

    /// The message didn't go: its files come back.
    func putBack(_ taken: [Item]) {
        items.insert(contentsOf: taken.filter { item in !items.contains { $0.id == item.id } }, at: 0)
    }

    private func start(_ id: UUID) {
        uploads[id] = Task {
            await upload(id)
            uploads[id] = nil
        }
    }

    private func upload(_ id: UUID) async {
        guard let source = sources[id] else { return }
        let limits = await currentLimits()
        guard let position = items.firstIndex(where: { $0.id == id }) else { return }
        if let most = limits.filesPerMessage, position >= most {
            fail(id, .tooMany(limit: most))
            return
        }
        do {
            let file = try await Self.prepare(source, limits: limits)
            guard !Task.isCancelled else { return }
            update(id) { $0.filename = file.filename }
            let uploadId = try await api.client.upload(
                file, session: api.sealed, conversationId: target)
            guard !Task.isCancelled else { return }
            sources[id] = nil
            update(id) { $0.state = .ready(uploadId: uploadId) }
        } catch let problem as AttachmentProblem {
            fail(id, problem)
        } catch AgentCoreClient.UploadError.problem(let problem) {
            fail(id, problem)
        } catch AgentCoreClient.UploadError.signedOut {
            fail(id, .failed)
            api.onSessionEnded()
        } catch {
            fail(id, .failed)
        }
    }

    /// Reading and re-encoding a photo is real work, so it stays off the main actor.
    nonisolated private static func prepare(_ source: Source, limits: AttachmentLimits) async throws -> AttachmentFile {
        try await Task.detached(priority: .userInitiated) {
            let data = try await source.read()
            return try AttachmentFile.prepared(
                data, filename: source.filename, isPhoto: source.isPhoto, limits: limits)
        }.value
    }

    private func currentLimits() async -> AttachmentLimits {
        if let limits { return limits }
        let read = try? await api.client.attachmentLimits(session: api.sealed)
        limits = read
        return read ?? .fallback
    }

    private func fail(_ id: UUID, _ problem: AttachmentProblem) {
        guard !Task.isCancelled else { return }
        // The file's name and contents stay out of the log.
        logger.info("A file didn't attach: \(String(describing: problem), privacy: .private)")
        update(id) { $0.state = .failed(problem) }
    }

    private func update(_ id: UUID, _ change: (inout Item) -> Void) {
        guard let index = items.firstIndex(where: { $0.id == id }) else { return }
        change(&items[index])
    }
}
