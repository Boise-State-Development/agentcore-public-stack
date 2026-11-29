import Foundation

/// Sends one request and returns the body and the HTTP response.
///
/// A seam rather than a direct `URLSession` call so the client and the
/// sign-in flow can be tested against a stub server with no network.
public protocol HTTPTransport: Sendable {
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse)

    /// The response, then its body one line at a time as it arrives.
    ///
    /// Blank lines are kept, because they end an SSE event. Cancelling the
    /// task that reads the lines cancels the request.
    func lines(for request: URLRequest) async throws -> (HTTPURLResponse, AsyncThrowingStream<String, any Error>)
}

extension HTTPTransport {
    /// The whole body, split into lines once it has all arrived. Enough for a
    /// stub server; the real transport streams.
    public func lines(
        for request: URLRequest
    ) async throws -> (HTTPURLResponse, AsyncThrowingStream<String, any Error>) {
        let (data, response) = try await send(request)
        let lines = String(decoding: data, as: UTF8.self)
            .split(separator: "\n", omittingEmptySubsequences: false)
            .map { $0.hasSuffix("\r") ? String($0.dropLast()) : String($0) }
        let stream = AsyncThrowingStream<String, any Error> { continuation in
            for line in lines {
                continuation.yield(line)
            }
            continuation.finish()
        }
        return (response, stream)
    }
}

/// The real transport. Uses an ephemeral session: the app authenticates with
/// the `Authorization` header alone, so it must never pick up or keep a
/// cookie, least of all a web session cookie for the same host.
public struct URLSessionTransport: HTTPTransport {
    private let session: URLSession

    public init() {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpShouldSetCookies = false
        configuration.httpCookieAcceptPolicy = .never
        configuration.urlCache = nil
        self.session = URLSession(configuration: configuration)
    }

    public func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else {
            throw URLError(.badServerResponse)
        }
        return (data, http)
    }

    public func lines(
        for request: URLRequest
    ) async throws -> (HTTPURLResponse, AsyncThrowingStream<String, any Error>) {
        let (bytes, response) = try await session.bytes(for: request)
        guard let http = response as? HTTPURLResponse else {
            bytes.task.cancel()
            throw URLError(.badServerResponse)
        }
        // Not `bytes.lines`: it drops blank lines, and a blank line is what ends an SSE event.
        let stream = AsyncThrowingStream<String, any Error> { continuation in
            let reader = Task {
                var line: [UInt8] = []
                do {
                    for try await byte in bytes {
                        guard byte == UInt8(ascii: "\n") else {
                            line.append(byte)
                            continue
                        }
                        if line.last == UInt8(ascii: "\r") {
                            line.removeLast()
                        }
                        continuation.yield(String(decoding: line, as: UTF8.self))
                        line.removeAll(keepingCapacity: true)
                    }
                    if !line.isEmpty {
                        continuation.yield(String(decoding: line, as: UTF8.self))
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in reader.cancel() }
        }
        return (http, stream)
    }
}
