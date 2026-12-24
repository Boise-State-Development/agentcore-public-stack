import CoreGraphics
import Foundation
import ImageIO
import Testing
import UniformTypeIdentifiers

@testable import AgentCoreKit

@MainActor
@Suite("Attachments")
struct AttachmentsTests {
    private static let limits = AttachmentLimits(
        filesPerMessage: 5, document: 100, image: 200_000, spreadsheet: 1_000, presentation: 1_000, largeDocument: nil)

    /// app-api's upload routes and the storage they sign for. Every presign gets the next id.
    private static func server(
        presign: (Int, String)? = nil, store: Int = 200, complete: Int = 200, limits: (Int, String) = (404, "{}"),
        run: Int = 202
    ) -> StubTransport {
        StubTransport { request in
            if request.httpMethod == "PUT" { return (store, "") }
            switch request.path {
            case "/api/files/limits": return limits
            case "/api/files/presign":
                let name = request.jsonObject["filename"] as? String ?? ""
                return presign
                    ?? (200, #"{"uploadId": "up-\#(name)", "presignedUrl": "https://files.example.edu/put?sig=1"}"#)
            case let path where path.hasSuffix("/complete"): return (complete, #"{"status": "ready"}"#)
            case "/api/tools/": return (200, ChatFixtures.tools)
            case "/api/skills/": return (200, ChatFixtures.skills)
            case "/api/chat/stream": return (run, ChatFixtures.toolTurn)
            case "/api/threads":
                return (200, #"[{"scope": "ast-1", "title": "Assistant", "currentSessionId": "t-today"}]"#)
            case "/api/tasks" where request.httpMethod == "POST":
                return (run, #"{"handoffId": "h-1", "sessionId": "t-today", "kind": "suggested", "title": "A"}"#)
            default: return (404, "{}")
            }
        }
    }

    private static func api(_ stub: StubTransport) throws -> SignedInAPI {
        SignedInAPI(client: AgentCoreClient(server: try Fixtures.server, transport: stub), sealed: "sealed-value") {}
    }

    private static func settle(_ until: () -> Bool) async {
        for _ in 0..<400 where !until() {
            try? await Task.sleep(for: .milliseconds(5))
        }
    }

    private static func add(_ names: String..., to list: AttachmentList) async {
        for name in names { list.add(filename: name) { Data("hello".utf8) } }
        await settle { !list.isUploading }
    }

    @Test("a file goes presign, storage, complete, and storage never sees the session")
    func uploads() async throws {
        let stub = Self.server()
        let list = AttachmentList(api: try Self.api(stub))
        list.conversationId = { "c-1" }
        await Self.add("Notes.md", to: list)

        #expect(list.uploadIds == ["up-Notes.md"])
        let sent = stub.requests.filter { $0.path != "/api/files/limits" }
        #expect(sent.map(\.path) == ["/api/files/presign", "/put", "/api/files/up-Notes.md/complete"])
        #expect(sent[0].jsonObject["sessionId"] as? String == "c-1")
        #expect(sent[0].jsonObject["mimeType"] as? String == "text/markdown")
        #expect(sent[0].jsonObject["sizeBytes"] as? Int == 5)
        // The signature covers the type, so the PUT must repeat what presign was told.
        #expect(sent[1].value(forHTTPHeaderField: "Content-Type") == "text/markdown")
        #expect(sent[1].value(forHTTPHeaderField: "Authorization") == nil)
        #expect(sent[1].httpBody == Data("hello".utf8))
    }

    @Test("a file the server won't take is stopped here, with why")
    func refusedHere() async throws {
        let stub = Self.server(limits: (200, #"{"filesPerMessage": 2, "maxBytes": {"document": 3}}"#))
        let list = AttachmentList(api: try Self.api(stub))
        await Self.add("tool.zip", "big.txt", "third.csv", to: list)
        #expect(list.items.map(\.problem) == [.unsupported, .tooLarge(maxBytes: 3), .tooMany(limit: 2)])
        #expect(!stub.requests.contains { $0.path == "/api/files/presign" })
    }

    @Test("the server's own reason is kept, and only a passing failure can be retried")
    func refusedThere() async throws {
        func problem(_ stub: StubTransport) async throws -> AttachmentProblem? {
            let list = AttachmentList(api: try Self.api(stub))
            await Self.add("a.pdf", to: list)
            return list.items.first?.problem
        }
        let refused = try await problem(Self.server(presign: (400, #"{"detail": "Too many pages."}"#)))
        #expect(refused == .refused("Too many pages."))
        #expect(refused?.canRetry == false)
        #expect(try await problem(Self.server(presign: (403, "{}"))) == .storageFull)
        let failed = try await problem(Self.server(store: 500))
        #expect(failed == .failed)
        #expect(failed?.canRetry == true)
    }

    @Test("limits: null means none, and what can't be read keeps the default")
    func limitsDecode() throws {
        func decode(_ body: String) throws -> AttachmentLimits {
            try JSONDecoder().decode(AttachmentLimits.self, from: Data(body.utf8))
        }
        #expect(try decode("{}") == .fallback)
        #expect(try decode(#"{"filesPerMessage": null}"#).filesPerMessage == nil)
        #expect(try decode(#"{"filesPerMessage": "x"}"#).filesPerMessage == 5)
        let large = #""maxBytes": {"document": 1, "largeDocument": 9}"#
        #expect(try decode("{\"largeDocuments\": true, \(large)}").maxBytes(for: "application/pdf") == 9)
        #expect(try decode("{\"largeDocuments\": false, \(large)}").maxBytes(for: "application/pdf") == 1)
    }

    @Test("a photo is written again as a JPEG without where it was taken")
    func photo() throws {
        let pixels = try #require(
            CGContext(
                data: nil, width: 3_000, height: 20, bitsPerComponent: 8, bytesPerRow: 0,
                space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)?.makeImage())
        let taken = NSMutableData()
        let destination = try #require(
            CGImageDestinationCreateWithData(taken, UTType.heic.identifier as CFString, 1, nil))
        let gps = [kCGImagePropertyGPSDictionary: [kCGImagePropertyGPSLatitude: 1.0]] as CFDictionary
        CGImageDestinationAddImage(destination, pixels, gps)
        #expect(CGImageDestinationFinalize(destination))

        let file = try AttachmentFile.prepared(
            taken as Data, filename: "Photo 1.heic", isPhoto: true, limits: Self.limits)
        #expect(file.filename == "Photo 1.jpg")
        #expect(file.mimeType == "image/jpeg")
        let source = try #require(CGImageSourceCreateWithData(file.data as CFData, nil))
        let properties = try #require(CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any])
        #expect(properties[kCGImagePropertyGPSDictionary] == nil)
        #expect(properties[kCGImagePropertyPixelWidth] as? Int == AttachmentFile.maxImageEdge)
        #expect(throws: AttachmentProblem.unsupported) {
            try AttachmentFile.prepared(Data("no".utf8), filename: "a.heic", isPhoto: true, limits: Self.limits)
        }
    }

    // MARK: - On a message

    @Test("a new conversation's first message goes to the one its file went up into")
    func newConversation() async throws {
        let stub = Self.server(run: 200)
        let chat = ChatModel(conversationId: nil, source: try Self.api(stub), reloadDelay: .milliseconds(1))
        chat.attachments.add(filename: "a.pdf") { Data("hello".utf8) }
        chat.draft = "Read this"
        #expect(!chat.canSend, "still uploading")
        await Self.settle { !chat.attachments.isUploading }
        chat.send()
        #expect(chat.attachments.isEmpty)
        #expect(chat.messages.last?.items == [.attachment(.document, name: "a.pdf"), .text("Read this")])
        await Self.settle { !chat.isAnswering }

        let presign = try #require(stub.requests.first { $0.path == "/api/files/presign" })
        let turn = try #require(stub.requests.first { $0.path == "/api/chat/stream" })
        #expect(turn.jsonObject["file_upload_ids"] as? [String] == ["up-a.pdf"])
        #expect(turn.jsonObject["session_id"] as? String == presign.jsonObject["sessionId"] as? String)
    }

    @Test("files alone can be sent, and come back when the message doesn't go")
    func filesAlone() async throws {
        let stub = Self.server(run: 503)
        let chat = ChatModel(conversationId: "c-1", source: try Self.api(stub), reloadDelay: .milliseconds(1))
        await Self.add("a.pdf", "b.zip", to: chat.attachments)
        #expect(chat.canSend)
        chat.send()
        #expect(chat.attachments.items.map(\.filename) == ["b.zip"], "one that failed stays to be dealt with")
        #expect(chat.messages.last?.items == [.attachment(.document, name: "a.pdf")])
        await Self.settle { !chat.isAnswering }
        #expect(chat.attachments.items.map(\.filename) == ["a.pdf", "b.zip"])
        #expect(chat.canSend)
    }

    @Test("a message without files is sent exactly as before")
    func noFiles() throws {
        let turn = ChatTurnRequest(sessionId: "c", message: "Hi", selection: TurnSelection(enabledTools: []))
        let body = try JSONSerialization.jsonObject(with: JSONEncoder().encode(turn)) as? [String: Any]
        #expect(body?.keys.contains("file_upload_ids") == false)
    }

    // MARK: - On a task

    private static func tasks(_ stub: StubTransport) async throws -> TasksModel {
        let api = try Self.api(stub)
        let today = TodayModel(api: api)
        await today.refreshThreads()
        return TasksModel(api: api, today: today)
    }

    private static func targets(_ stub: StubTransport) -> [String] {
        stub.requests.filter { $0.path == "/api/files/presign" }
            .compactMap { $0.jsonObject["sessionId"] as? String }
    }

    @Test("a new task's files share one conversation of its own, and the next task gets another")
    func newTask() async throws {
        let stub = Self.server()
        let tasks = try await Self.tasks(stub)
        await Self.add("a.pdf", "b.pdf", to: tasks.attachments)
        #expect(await tasks.add("Compare these"))
        #expect(tasks.attachments.isEmpty)
        await Self.add("c.pdf", to: tasks.attachments)

        let added = try #require(stub.requests.first { $0.path == "/api/tasks" && $0.httpMethod == "POST" })
        #expect(added.jsonObject["fileUploadIds"] as? [String] == ["up-a.pdf", "up-b.pdf"])
        let targets = Self.targets(stub)
        #expect(targets.count == 3)
        #expect(targets[0] == targets[1])
        #expect(targets[1] != targets[2])
        #expect(targets.allSatisfy { $0.wholeMatch(of: /headless-[0-9a-f]{16}/) != nil })
    }

    @Test("a refused file keeps the task and its files, and says it was the files")
    func filesRefused() async throws {
        let tasks = try await Self.tasks(Self.server(run: 400))
        await Self.add("a.pdf", to: tasks.attachments)
        #expect(await !tasks.add("Compare these"))
        #expect(tasks.addProblem == .filesRefused)
        #expect(tasks.attachments.uploadIds == ["up-a.pdf"])
    }

    @Test("a note goes after the instructions, and fits what Run takes")
    func note() {
        let card = TaskCard(handoffId: "h", sessionId: "s", title: "t")
        let draft = TaskRunDraft(card: card, prompt: "Do it.", agent: nil)
        #expect(draft.promptToSend("Do it.", note: "  ") == nil)
        #expect(
            draft.promptToSend("Do it.", note: "Skip Monday")
                == "Do it.\n\nA note from me, which comes first where it differs from the above:\nSkip Monday")
        let longest = String(repeating: "x", count: TaskRunDraft.maxNoteLength(after: "Do it."))
        let sent = draft.promptToSend("Do it.", note: longest)
        #expect(sent?.count == TaskRunDraft.maxPromptLength)
        #expect(sent?.hasSuffix(longest) == true)
        #expect(TaskRunDraft.maxNoteLength(after: String(repeating: "x", count: 4_000)) == 0)
    }

    @Test("a suggestion finds the post that offered it, on a day that isn't loaded too")
    func offer() async throws {
        let stub = StubTransport { request in
            request.path == "/api/sessions/t-old/messages"
                ? (
                    200,
                    #"""
                    {"messages": [], "threadPosts": [
                      {"postId": "p-1", "kind": "task_started", "text": "I've started.", "taskIds": ["h-1"]},
                      {"postId": "p-2", "kind": "finding", "text": "Two calls.", "taskIds": ["h-1"]}]}
                    """#
                ) : (404, "{}")
        }
        let today = TodayModel(api: try Self.api(stub))
        let card = TaskCard(handoffId: "h-1", sessionId: "t-old", title: "t")
        #expect(await today.offer(of: card)?.postId == "p-2")
        let own = TaskCard(handoffId: "h-1", sessionId: "t-old", title: "t", isUsersOwn: true)
        #expect(await today.offer(of: own) == nil)
    }
}

extension URLRequest {
    fileprivate var jsonObject: [String: Any] {
        guard let httpBody, let object = try? JSONSerialization.jsonObject(with: httpBody) else { return [:] }
        return object as? [String: Any] ?? [:]
    }
}
