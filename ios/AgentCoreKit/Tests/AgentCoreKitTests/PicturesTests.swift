import CoreGraphics
import Foundation
import ImageIO
import Testing
import UniformTypeIdentifiers

@testable import AgentCoreKit

@MainActor
@Suite("Pictures")
struct PicturesTests {
    /// Two messages, each with a photo the app named "Photo 1.jpg".
    private nonisolated static let messages = #"""
        {"messages": [
          {"id": "m-0", "role": "user", "createdAt": "2026-12-01T10:00:00Z", "content": [
            {"type": "text", "text": "First\n\n[Attached files: notes.pdf, Photo 1.jpg]"},
            {"type": "document", "document": {"format": "pdf", "name": "notes_pdf"}},
            {"type": "image", "image": {"format": "jpeg"}}], "metadata": {"displayText": "First"}},
          {"id": "m-1", "role": "user", "createdAt": "2026-12-01T11:00:00Z", "content": [
            {"type": "text", "text": "\n\n[Attached files: Photo 1.jpg]"},
            {"type": "image", "image": {"format": "jpeg"}}]}
        ]}
        """#

    private static let files = #"""
        {"files": [
          {"uploadId": "up-new", "filename": "Photo 1.jpg", "createdAt": "2026-12-01T10:59:00Z"},
          {"filename": "no id"},
          {"uploadId": "up-old", "filename": "Photo 1.jpg", "createdAt": "2026-12-01T09:59:00Z"}
        ]}
        """#

    private static func api(_ stub: StubTransport) throws -> SignedInAPI {
        SignedInAPI(client: AgentCoreClient(server: try Fixtures.server, transport: stub), sealed: "sealed-value") {}
    }

    private static func server(files: (Int, String)) -> StubTransport {
        StubTransport { request in
            switch request.path {
            case "/api/sessions/c-1/messages": (200, messages)
            case "/api/files": files
            default: (404, "{}")
            }
        }
    }

    @Test("each image gets the upload its own message was sent with, not another of the same name")
    func matches() async throws {
        let stub = Self.server(files: (200, Self.files))
        let transcript = try await Self.api(stub).transcript(of: "c-1")
        #expect(transcript.messages.map { $0.pictures.map(\.uploadId) } == [["up-old"], ["up-new"]])
        #expect(
            transcript.messages[0].itemsBesidePictures == [
                .text("First"), .attachment(.document, name: "notes_pdf"),
            ])
        #expect(transcript.messages[1].itemsBesidePictures.isEmpty, "the files line isn't the user's words")
        #expect(stub.requests.last?.query("sessionId") == "c-1")
    }

    @Test("an image whose upload can't be found keeps its label")
    func unmatched() async throws {
        let transcript = try await Self.api(Self.server(files: (500, "{}"))).transcript(of: "c-1")
        #expect(transcript.messages[1].items == [.attachment(.image, name: "Photo 1.jpg")])
        #expect(transcript.messages[1].pictures.isEmpty)
    }

    @Test("same-named files with nothing to tell them apart aren't guessed at")
    func ambiguous() {
        let message = TranscriptMessage(id: "m", role: .user, items: [.attachment(.image, name: "a.png")])
        let files = ["1", "2"].map { UploadedFile(uploadId: $0, filename: "a.png", createdAt: .now) }
        let transcript = Transcript(messages: [message])
        #expect(transcript.matchingImages(to: files).messages[0].pictures.isEmpty)
        #expect(transcript.matchingImages(to: [files[0]]).messages[0].pictures.map(\.uploadId) == ["1"])
    }

    @Test("a picture is downloaded once, and storage never sees the session")
    func loads() async throws {
        let transport = PictureTransport(png: try Self.png())
        let client = AgentCoreClient(server: try Fixtures.server, transport: transport)
        let loader = PictureLoader(api: SignedInAPI(client: client, sealed: "sealed-value") {})
        #expect(loader.cached("up-1") == nil)
        async let first = loader.picture("up-1")
        async let second = loader.picture("up-1")
        let widths = await [first?.width, second?.width]
        #expect(widths == [PictureLoader.maxEdge, PictureLoader.maxEdge])
        #expect(loader.cached("up-1") != nil)
        let requests = transport.stub.requests
        #expect(requests.count == 2)
        #expect(requests[0].value(forHTTPHeaderField: "Authorization") == "BFF sealed-value")
        #expect(requests[1].value(forHTTPHeaderField: "Authorization") == nil)
        #expect(await loader.picture("gone") == nil)
    }

    private static func png() throws -> Data {
        let context = try #require(
            CGContext(
                data: nil, width: 1_600, height: 1_200, bitsPerComponent: 8, bytesPerRow: 0,
                space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        let image = try #require(context.makeImage())
        let data = NSMutableData()
        let destination = try #require(
            CGImageDestinationCreateWithData(data, UTType.png.identifier as CFString, 1, nil))
        CGImageDestinationAddImage(destination, image, nil)
        #expect(CGImageDestinationFinalize(destination))
        return data as Data
    }
}

/// Answers a preview address, then the picture at it.
private struct PictureTransport: HTTPTransport {
    let png: Data
    let stub = StubTransport { request in
        switch request.path {
        case "/api/files/up-1/preview-url": (200, #"{"url": "https://files.example.edu/up-1?sig=1"}"#)
        case "/up-1": (200, "")
        default: (404, "{}")
        }
    }

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (data, response) = try await stub.send(request)
        return (request.path == "/up-1" ? png : data, response)
    }
}
