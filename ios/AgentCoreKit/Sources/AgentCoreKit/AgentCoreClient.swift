import Foundation

/// app-api, as the app reaches it.
///
/// Every authenticated call presents the session as `Authorization: BFF <sealed>`,
/// the transport the terminal client already uses (`SessionRefreshMiddleware`).
/// The scheme is `BFF`, not `Bearer`, because the value is a sealed session id
/// and not a token.
public struct AgentCoreClient: Sendable {
    public let server: ServerConfiguration
    private let transport: any HTTPTransport

    public init(server: ServerConfiguration, transport: any HTTPTransport = URLSessionTransport()) {
        self.server = server
        self.transport = transport
    }

    /// `GET /auth/providers`. Unauthenticated; also proves the server answers.
    public func signInOptions() async throws(AgentCoreClientError) -> SignInOptions {
        let (data, _) = try await send(request(path: "auth/providers"))
        return try decode(SignInOptions.self, from: data)
    }

    /// `GET /auth/session`: who the session belongs to.
    public func currentUser(session: String) async throws(AgentCoreClientError) -> SessionUser {
        let (data, _) = try await send(request(path: "auth/session", session: session))
        return try decode(SessionUser.self, from: data)
    }

    /// `POST /auth/native/exchange`: trade a handoff code and the verifier
    /// for a session. The code is single-use and dies after 120 seconds.
    public func exchange(
        handoff: String,
        verifier: String,
        device: DeviceDescription
    ) async throws(AgentCoreClientError) -> NativeSession {
        var request = request(path: "auth/native/exchange", method: "POST")
        let body = ExchangeRequest(
            handoff: handoff,
            codeVerifier: verifier,
            deviceModel: device.model,
            appVersion: device.appVersion
        )
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try encode(body)

        let (data, _) = try await send(request)
        let response = try decode(ExchangeResponse.self, from: data)
        return NativeSession(
            sealed: response.session,
            expiresAt: Date(timeIntervalSince1970: TimeInterval(response.expiresAt)),
            user: response.user
        )
    }

    /// `POST /auth/logout` with the session, so the server deletes it.
    public func signOut(session: String) async throws(AgentCoreClientError) {
        _ = try await send(request(path: "auth/logout", method: "POST", session: session))
    }

    /// `GET /sessions`: one page of the user's conversations, newest first.
    /// Pass the previous page's `nextToken` as `after` for the next one.
    public func conversations(
        session: String,
        limit: Int,
        after nextToken: String? = nil
    ) async throws(AgentCoreClientError) -> ConversationPage {
        var query = [URLQueryItem(name: "limit", value: String(limit))]
        if let nextToken {
            query.append(URLQueryItem(name: "next_token", value: nextToken))
        }
        let (data, _) = try await send(request(path: "sessions", query: query, session: session))
        return try decode(ConversationPage.self, from: data, keys: .useDefaultKeys)
    }

    /// `GET /sessions/{id}/messages`, every page, as the transcript shows it.
    ///
    /// The server pages oldest first, so the newest messages are on the last
    /// page and a reader opening a conversation needs them all.
    public func transcript(
        session: String,
        conversationId: String,
        pageSize: Int = 200
    ) async throws(AgentCoreClientError) -> Transcript {
        var pages: [MessagesPage] = []
        var nextToken: String?
        repeat {
            var query = [URLQueryItem(name: "limit", value: String(pageSize))]
            if let nextToken {
                query.append(URLQueryItem(name: "next_token", value: nextToken))
            }
            let path = ["sessions", conversationId, "messages"]
            let (data, _) = try await send(request(components: path, query: query, session: session))
            let page = try decode(MessagesPage.self, from: data, keys: .useDefaultKeys)
            pages.append(page)
            // A token the server already gave would loop forever.
            if let token = page.nextToken, token == nextToken { break }
            nextToken = page.nextToken
        } while nextToken != nil && pages.count < Self.maxTranscriptPages
        let transcript = Transcript(pages: pages)
        guard transcript.hasUnmatchedImages else { return transcript }
        // An image that can't be matched stays a label, so a failed read costs only that.
        let files = (try? await uploadedFiles(session: session, conversationId: conversationId)) ?? []
        return transcript.matchingImages(to: files)
    }

    /// `GET /notifications`: one page of the inbox, newest first, with the unread count.
    public func inbox(
        session: String,
        limit: Int,
        after cursor: String? = nil
    ) async throws(AgentCoreClientError) -> InboxPage {
        var query = [URLQueryItem(name: "limit", value: String(limit))]
        if let cursor {
            query.append(URLQueryItem(name: "cursor", value: cursor))
        }
        let (data, _) = try await send(request(path: "notifications", query: query, session: session))
        return try decode(InboxPage.self, from: data, keys: .useDefaultKeys)
    }

    /// `POST /notifications/{id}/read`.
    public func markRead(session: String, notificationId: String) async throws(AgentCoreClientError) {
        let path = ["notifications", notificationId, "read"]
        _ = try await send(request(components: path, method: "POST", session: session))
    }

    /// `POST /notifications/read-all`.
    public func markAllRead(session: String) async throws(AgentCoreClientError) {
        _ = try await send(request(path: "notifications/read-all", method: "POST", session: session))
    }

    /// `GET /notifications/{id}`: one of the caller's rows, read without marking it
    /// read. The notification service extension reads a finding's title here
    /// (docs/specs/push-notifications.md §5.5), within `timeout` seconds when given.
    public func inboxItem(
        session: String,
        notificationId: String,
        timeout: TimeInterval? = nil
    ) async throws(AgentCoreClientError) -> InboxItem {
        var request = request(components: ["notifications", notificationId], session: session)
        if let timeout {
            request.timeoutInterval = timeout
        }
        let (data, _) = try await send(request)
        return try decode(InboxItem.self, from: data, keys: .useDefaultKeys)
    }

    /// `GET /notifications/{id}/prompts`: the live prompts behind a waiting run's row.
    public func inboxPrompts(
        session: String,
        notificationId: String
    ) async throws(AgentCoreClientError) -> [InboxPrompt] {
        let path = ["notifications", notificationId, "prompts"]
        let (data, _) = try await send(request(components: path, session: session))
        return try decode(InboxPromptsPage.self, from: data, keys: .useDefaultKeys).prompts
    }

    /// `POST /notifications/{id}/respond`: answer every prompt at once. The run
    /// continues in the background; follow it with `run(session:id:)`.
    /// - Returns: The resumed run's id.
    public func respond(
        session: String,
        notificationId: String,
        answers: [(interruptId: String, response: JSONValue)]
    ) async throws(AgentCoreClientError) -> String {
        let path = ["notifications", notificationId, "respond"]
        var request = request(components: path, method: "POST", session: session)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let body = RespondRequest(responses: answers.map { RespondRequest.Answer(interruptId: $0, response: $1) })
        // Answers carry the user's own keys (question headers, form field names), which a
        // key strategy would rewrite.
        request.httpBody = try encode(body, keys: .useDefaultKeys)
        let (data, response) = try await sendUnchecked(request)
        // Two refusals share 409: the row was already answered (`already_answered`), or the
        // account has no headless grant, which only the web app can turn on.
        if response.statusCode == 409,
            (try? JSONDecoder().decode(RefusalBody.self, from: data))?.code != "already_answered"
        {
            throw .scheduledRunsOff
        }
        try Self.check(response)
        return try decode(RespondResponse.self, from: data, keys: .useDefaultKeys).resumeRunId
    }

    /// `POST /notifications/{id}/feedback`: a watcher's finding marked Useful or
    /// Not useful, or the mark cleared with `nil` (proactive-trust.md §3.2).
    public func feedback(
        session: String,
        notificationId: String,
        value: InboxItem.Feedback?
    ) async throws(AgentCoreClientError) {
        let path = ["notifications", notificationId, "feedback"]
        var request = request(components: path, method: "POST", session: session)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = Data((value.map { #"{"value":"\#($0.rawValue)"}"# } ?? #"{"value":null}"#).utf8)
        _ = try await send(request)
    }

    /// `GET /threads`: the user's standing threads, most recently posted to
    /// first. Empty on a server without them (the route 404s while they're off).
    public func threads(session: String) async throws(AgentCoreClientError) -> [StandingThread] {
        do {
            let (data, _) = try await send(request(components: ["threads"], session: session))
            return try decode(ThreadList.self, from: data, keys: .useDefaultKeys).threads
        } catch .notSupported {
            return []
        }
    }

    /// `GET /threads/{scope}/notes`: the thread's notes, with its open loops.
    public func threadNotes(session: String, scope: String) async throws(AgentCoreClientError) -> ThreadNotesSnapshot {
        let (data, _) = try await send(request(components: ["threads", scope, "notes"], session: session))
        return try decode(ThreadNotesSnapshot.self, from: data, keys: .useDefaultKeys)
    }

    /// `POST /threads/{scope}/loops/{loopId}/done`: close an open loop now
    /// (personal-assistants.md §6.4 step 3). The server removes it, adds a dated
    /// "Marked done" What lands line and answers with the notes. A loop already
    /// closed elsewhere answers with the notes as they stand.
    public func markLoopDone(
        session: String, scope: String, loopId: String
    ) async throws(AgentCoreClientError) -> ThreadNotesSnapshot {
        let path = ["threads", scope, "loops", loopId, "done"]
        let (data, _) = try await send(request(components: path, method: "POST", session: session))
        return try decode(ThreadNotesSnapshot.self, from: data, keys: .useDefaultKeys)
    }

    /// `GET /sessions/{id}/handoffs/{handoffId}`: one task card with its full
    /// instructions, which the thread's replay leaves out.
    public func taskCard(
        session: String, conversationId: String, handoffId: String
    ) async throws(AgentCoreClientError) -> TaskCard {
        let path = ["sessions", conversationId, "handoffs", handoffId]
        let (data, _) = try await send(request(components: path, session: session))
        return try decode(TaskCard.self, from: data, keys: .useDefaultKeys)
    }

    /// `POST /sessions/{id}/handoffs/{handoffId}/dismiss`: the card's Not now.
    public func dismissTaskCard(
        session: String, conversationId: String, handoffId: String
    ) async throws(AgentCoreClientError) {
        let path = ["sessions", conversationId, "handoffs", handoffId, "dismiss"]
        _ = try await send(request(components: path, method: "POST", session: session))
    }

    /// `POST /sessions/{id}/handoffs/{handoffId}/run`: run a task card in the
    /// background. No `agentId` runs it on the thread's own Agent; no `prompt`
    /// runs the card's instructions as they are. `fileUploadIds` go with its first message (§9.12).
    public func runTaskCard(
        session: String, conversationId: String, handoffId: String, agentId: String?, prompt: String?,
        fileUploadIds: [String] = []
    ) async throws(TaskRunProblem) -> TaskRunStarted {
        let path = ["sessions", conversationId, "handoffs", handoffId, "run"]
        var request = request(components: path, method: "POST", session: session)
        var body: [String: JSONValue] = [:]
        if let agentId { body["agentId"] = .string(agentId) }
        if let prompt { body["prompt"] = .string(prompt) }
        if !fileUploadIds.isEmpty { body["fileUploadIds"] = .array(fileUploadIds.map(JSONValue.string)) }
        return try await startTask(TaskRunStarted.self, with: &request, body: body)
    }

    /// `GET /tasks`: the user's tasks across their threads, newest first.
    public func tasks(session: String) async throws(AgentCoreClientError) -> [TaskCard] {
        let (data, _) = try await send(request(components: ["tasks"], session: session))
        return try decode(TaskList.self, from: data, keys: .useDefaultKeys).tasks
    }

    /// `POST /tasks`: add a task in the user's words and start it. No `agentId`
    /// runs it on the thread's own Agent.
    public func addTask(
        session: String, prompt: String, scope: String, agentId: String?, fileUploadIds: [String] = []
    ) async throws(TaskRunProblem) -> TaskCard {
        var request = request(components: ["tasks"], method: "POST", session: session)
        var body: [String: JSONValue] = ["prompt": .string(prompt), "scope": .string(scope)]
        if let agentId { body["agentId"] = .string(agentId) }
        if !fileUploadIds.isEmpty { body["fileUploadIds"] = .array(fileUploadIds.map(JSONValue.string)) }
        return try await startTask(TaskCard.self, with: &request, body: body)
    }

    /// `POST /tasks/{id}/done`, or `/reopen` to undo it.
    public func setTaskDone(
        session: String, handoffId: String, done: Bool
    ) async throws(AgentCoreClientError) -> TaskCard {
        let path = ["tasks", handoffId, done ? "done" : "reopen"]
        let (data, _) = try await send(request(components: path, method: "POST", session: session))
        return try decode(TaskCard.self, from: data, keys: .useDefaultKeys)
    }

    /// `DELETE /tasks/{id}`: take a task off the list. Its conversation stays.
    public func deleteTask(session: String, handoffId: String) async throws(AgentCoreClientError) {
        _ = try await send(request(components: ["tasks", handoffId], method: "DELETE", session: session))
    }

    /// Send a request that starts a task; its refusals are the Run route's.
    private func startTask<T: Decodable>(
        _ type: T.Type, with request: inout URLRequest, body: [String: JSONValue]
    ) async throws(TaskRunProblem) -> T {
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        do {
            request.httpBody = try JSONEncoder().encode(body)
        } catch {
            throw .failed
        }
        let data: Data
        let response: HTTPURLResponse
        do {
            (data, response) = try await sendUnchecked(request)
        } catch {
            throw .unreachable
        }
        switch response.statusCode {
        case 200..<300:
            guard let started = try? JSONDecoder().decode(type, from: data) else { throw .failed }
            return started
        case 400 where body["fileUploadIds"] != nil: throw .filesRefused
        case 409: throw .alreadyHandled
        case 422: throw .needsAgent
        case 404: throw .unavailable
        case 401: throw .signedOut
        default: throw .failed
        }
    }

    /// The Agents the user can hand work to: their own finished Agents
    /// (`GET /agents`) and their pins (`GET /agents/pins`), own first, each once.
    /// Empty on a server without Agents.
    public func mentionableAgents(session: String) async throws(AgentCoreClientError) -> [MentionableAgent] {
        var agents: [MentionableAgent] = []
        let reads: [(path: [String], query: [URLQueryItem])] = [
            (["agents"], [URLQueryItem(name: "include_drafts", value: "false")]),
            (["agents", "pins"], []),
        ]
        for read in reads {
            do {
                let (data, _) = try await send(request(components: read.path, query: read.query, session: session))
                for agent in try decode(AgentList.self, from: data, keys: .useDefaultKeys).agents
                where !agents.contains(where: { $0.agentId == agent.agentId }) {
                    agents.append(agent)
                }
            } catch .notSupported {
                continue
            }
        }
        return agents
    }

    /// `POST /sessions/{id}/read`: clear the conversation's unread dot.
    public func markConversationRead(session: String, conversationId: String) async throws(AgentCoreClientError) {
        _ = try await send(request(components: ["sessions", conversationId, "read"], method: "POST", session: session))
    }

    /// `GET /runs/{runId}`.
    public func run(session: String, id runId: String) async throws(AgentCoreClientError) -> RunStatus {
        let (data, _) = try await send(request(components: ["runs", runId], session: session))
        return try decode(RunStatus.self, from: data, keys: .useDefaultKeys)
    }

    /// `GET /auth/devices/current/push`: whether this server sends push to the
    /// app, and whether this phone has a token on file. `.notSupported` when the
    /// server has no push (the route 404s while it is off).
    public func pushStatus(session: String) async throws(AgentCoreClientError) -> PushStatus {
        let (data, _) = try await send(request(path: "auth/devices/current/push", session: session))
        return try decode(PushStatus.self, from: data, keys: .useDefaultKeys)
    }

    /// `PUT /auth/devices/current/push`: register this phone's APNs token. Sent on
    /// every launch, because APNs can change a token.
    public func registerPush(
        session: String,
        token: String,
        environment: PushEnvironment
    ) async throws(AgentCoreClientError) -> PushStatus {
        var request = request(path: "auth/devices/current/push", method: "PUT", session: session)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try encode(PushRegistrationRequest(token: token, environment: environment.rawValue))
        let (data, _) = try await send(request)
        return try decode(PushStatus.self, from: data, keys: .useDefaultKeys)
    }

    /// `DELETE /auth/devices/current/push`: stop pushing to this phone.
    public func unregisterPush(session: String) async throws(AgentCoreClientError) {
        _ = try await send(request(path: "auth/devices/current/push", method: "DELETE", session: session))
    }

    // MARK: - Connectors

    /// `GET /connectors/`: the connectors an admin enabled for the user's roles.
    public func connectors(session: String) async throws(AgentCoreClientError) -> [Connector] {
        let (data, _) = try await send(request(components: ["connectors"], session: session, trailingSlash: true))
        return try decode(ConnectorList.self, from: data).connectors
    }

    /// `GET /connectors/{id}/status`: whether the user has a usable grant. A read
    /// with no side effects. The callback header is the one consent would use,
    /// which app-api needs to ask AgentCore at all.
    public func connectorStatus(
        session: String, providerId: String, callbackURL: String
    ) async throws(AgentCoreClientError) -> Bool {
        var request = request(components: ["connectors", providerId, "status"], session: session)
        request.setValue(callbackURL, forHTTPHeaderField: "OAuth2CallbackUrl")
        let (data, _) = try await send(request)
        return try decode(ConsentStart.self, from: data).connected
    }

    /// `POST /connectors/{id}/initiate-consent`: already connected, or the
    /// provider's consent URL, which ends on `callbackURL`.
    func initiateConsent(
        session: String, providerId: String, callbackURL: String
    ) async throws(AgentCoreClientError) -> ConsentStart {
        var request = request(
            components: ["connectors", providerId, "initiate-consent"], method: "POST", session: session)
        request.setValue(callbackURL, forHTTPHeaderField: "OAuth2CallbackUrl")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = Data("{}".utf8)
        let (data, _) = try await send(request)
        return try decode(ConsentStart.self, from: data)
    }

    /// `POST /connectors/complete-consent`: redeem the redirect's `session_id`
    /// for this user, which puts the grant in the vault. Answers with the ids of
    /// the tools connecting turned on (`enabled_tool_ids`), empty when none were,
    /// or when the server predates it.
    @discardableResult
    public func completeConsent(
        session: String, sessionURI: String, providerId: String
    ) async throws(AgentCoreClientError) -> [String] {
        var request = request(components: ["connectors", "complete-consent"], method: "POST", session: session)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try encode(CompleteConsentRequest(sessionUri: sessionURI, providerId: providerId))
        let (data, _) = try await send(request)
        return (try? decode(CompleteConsentResult.self, from: data))?.enabledToolIds ?? []
    }

    /// `DELETE /connectors/{id}/connection`: the next use asks for consent again.
    public func disconnectConnector(session: String, providerId: String) async throws(AgentCoreClientError) {
        _ = try await send(
            request(components: ["connectors", providerId, "connection"], method: "DELETE", session: session))
    }

    // MARK: - Chat

    /// `GET /tools/`: the ids a turn sends as `enabled_tools`, in the server's
    /// order and built as the web app builds them (`ToolSelection.enabledIds`).
    public func enabledTools(session: String) async throws(AgentCoreClientError) -> [String] {
        let tools = try await userTools(session: session)
        return ToolSelection.enabledIds(tools)
    }

    /// `GET /tools/`: every tool the user can reach, with whether it's on.
    public func userTools(session: String) async throws(AgentCoreClientError) -> [UserTool] {
        // Trailing slash: the router mounts it that way, and the bare path redirects.
        let (data, _) = try await send(request(components: ["tools"], session: session, trailingSlash: true))
        return try decode(UserToolsPage.self, from: data, keys: .useDefaultKeys).tools
    }

    /// `PUT /tools/preferences`: save the given tools' on/off, leaving the rest.
    public func saveToolPreferences(session: String, preferences: [String: Bool]) async throws(AgentCoreClientError) {
        var request = request(components: ["tools", "preferences"], method: "PUT", session: session)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try encode(ToolPreferencesRequest(preferences: preferences), keys: .useDefaultKeys)
        _ = try await send(request)
    }

    /// `GET /skills/`: the ids of the skills the user has on. Empty when the
    /// deployment has skills off (the route 404s).
    public func enabledSkills(session: String) async throws(AgentCoreClientError) -> [String] {
        do {
            let (data, _) = try await send(request(components: ["skills"], session: session, trailingSlash: true))
            return try decode(UserSkillsPage.self, from: data, keys: .useDefaultKeys).enabledIds
        } catch .notSupported {
            return []
        }
    }

    /// `GET /sessions/{id}/metadata`: the model, Agent and mode the conversation runs with.
    public func conversationSettings(
        session: String,
        conversationId: String
    ) async throws(AgentCoreClientError) -> ConversationSettings {
        let path = ["sessions", conversationId, "metadata"]
        let (data, _) = try await send(request(components: path, session: session))
        return try decode(ConversationSettings.self, from: data, keys: .useDefaultKeys)
    }

    /// `POST /chat/stream`: send one message and stream the answer.
    ///
    /// Throws before any event for a refusal: `.serverError(409)` while the
    /// conversation is already answering, `.unauthorized` when signed out. A
    /// failure after that arrives as a `.failure` event, because the server
    /// has already answered 200. The event stream throws only when the
    /// connection drops. Never resend a turn on a dropped connection: the
    /// server has kept the message and may have run tools.
    public func chatStream(
        session: String,
        turn: ChatTurnRequest
    ) async throws(AgentCoreClientError) -> AsyncThrowingStream<ChatEvent, any Error> {
        var request = request(path: "chat/stream", method: "POST", session: session)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        // A tool can keep a turn quiet for minutes; the server's own budget is 600 s.
        request.timeoutInterval = 600
        request.httpBody = try encode(turn, keys: .useDefaultKeys)

        let response: HTTPURLResponse
        let lines: AsyncThrowingStream<String, any Error>
        do {
            (response, lines) = try await transport.lines(for: request)
        } catch {
            throw .unreachable
        }
        try Self.check(response)

        return AsyncThrowingStream { continuation in
            let reader = Task {
                var decoder = ServerSentEventDecoder()
                do {
                    for try await line in lines {
                        if let event = decoder.feed(line) {
                            continuation.yield(ChatEvent.parse(event))
                        }
                    }
                    if let event = decoder.flush() {
                        continuation.yield(ChatEvent.parse(event))
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in reader.cancel() }
        }
    }

    /// `POST /sessions/{id}/interrupt` with `user_stopped`: the web app's Stop.
    /// The server cancels the turn and records that the user stopped it.
    public func stopTurn(session: String, conversationId: String) async throws(AgentCoreClientError) {
        var request = request(components: ["sessions", conversationId, "interrupt"], method: "POST", session: session)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = Data(#"{"reason":"user_stopped"}"#.utf8)
        _ = try await send(request)
    }

    // MARK: - Schedules

    /// `GET /schedules`: the user's schedules and what this deployment's offer.
    /// `.notSupported` when the server has scheduled runs off (every route 404s).
    public func schedules(
        session: String
    ) async throws(AgentCoreClientError) -> (
        schedules: [Schedule], features: ScheduleFeatures
    ) {
        let (data, _) = try await send(request(components: ["schedules"], session: session))
        let list = try decode(ScheduleList.self, from: data, keys: .useDefaultKeys)
        return (list.schedules, list.features)
    }

    /// `GET /runs/grant`: whether the account's scheduled runs are on. Only the
    /// web app turns them on.
    public func scheduledRunsOn(session: String) async throws(AgentCoreClientError) -> Bool {
        let (data, _) = try await send(request(components: ["runs", "grant"], session: session))
        return try decode(GrantStatus.self, from: data, keys: .useDefaultKeys).enabled
    }

    /// `POST /schedules`.
    public func createSchedule(
        session: String, body: [String: JSONValue]
    ) async throws(ScheduleProblem) -> Schedule {
        var request = request(components: ["schedules"], method: "POST", session: session)
        try Self.attach(body, to: &request)
        return try Self.schedule(from: await scheduleWrite(request))
    }

    /// `PATCH /schedules/{id}` with only what changed.
    public func updateSchedule(
        session: String, id scheduleId: String, body: [String: JSONValue]
    ) async throws(ScheduleProblem) -> Schedule {
        var request = request(components: ["schedules", scheduleId], method: "PATCH", session: session)
        try Self.attach(body, to: &request)
        return try Self.schedule(from: await scheduleWrite(request))
    }

    /// `POST /schedules/{id}/pause` or `…/resume`.
    public func setSchedulePaused(
        session: String, id scheduleId: String, paused: Bool
    ) async throws(ScheduleProblem) -> Schedule {
        let path = ["schedules", scheduleId, paused ? "pause" : "resume"]
        return try Self.schedule(from: await scheduleWrite(request(components: path, method: "POST", session: session)))
    }

    /// `DELETE /schedules/{id}`: the schedule and its timer, gone.
    public func deleteSchedule(session: String, id scheduleId: String) async throws(ScheduleProblem) {
        _ = try await scheduleWrite(request(components: ["schedules", scheduleId], method: "DELETE", session: session))
    }

    /// A schedule write's answer, or what went wrong in the server's own words.
    private func scheduleWrite(_ request: URLRequest) async throws(ScheduleProblem) -> Data {
        let data: Data
        let response: HTTPURLResponse
        do {
            (data, response) = try await sendUnchecked(request)
        } catch {
            throw .unreachable
        }
        switch response.statusCode {
        case 200..<300: return data
        case 401: throw .signedOut
        case 404: throw .notFound
        case 400, 409, 422: throw .refused(RefusalDetail.sentence(in: data) ?? "The server refused this change.")
        default: throw .failed
        }
    }

    private static func attach(_ body: [String: JSONValue], to request: inout URLRequest) throws(ScheduleProblem) {
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        do {
            // Default keys: the body is already in the route's camelCase aliases.
            request.httpBody = try JSONEncoder().encode(body)
        } catch {
            throw .failed
        }
    }

    private static func schedule(from data: Data) throws(ScheduleProblem) -> Schedule {
        guard let schedule = try? JSONDecoder().decode(Schedule.self, from: data) else { throw .failed }
        return schedule
    }

    /// 50 pages of 200 is far past any conversation compaction allows.
    static let maxTranscriptPages = 50

    // MARK: - Plumbing

    private func request(
        path: String,
        method: String = "GET",
        query: [URLQueryItem] = [],
        session: String? = nil
    ) -> URLRequest {
        request(
            components: path.split(separator: "/").map(String.init), method: method, query: query, session: session)
    }

    /// `components` are escaped one by one, so an id can never add a path segment.
    func request(
        components: [String],
        method: String = "GET",
        query: [URLQueryItem] = [],
        session: String? = nil,
        trailingSlash: Bool = false
    ) -> URLRequest {
        var url = server.baseURL
        for (index, component) in components.enumerated() {
            let last = index == components.count - 1
            url.append(component: component, directoryHint: last && trailingSlash ? .isDirectory : .notDirectory)
        }
        if !query.isEmpty {
            url.append(queryItems: query)
        }
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let session {
            request.setValue("BFF \(session)", forHTTPHeaderField: "Authorization")
        }
        return request
    }

    private func send(_ request: URLRequest) async throws(AgentCoreClientError) -> (Data, HTTPURLResponse) {
        let (data, response) = try await sendUnchecked(request)
        try Self.check(response)
        return (data, response)
    }

    /// The answer, whatever its status; only no answer at all throws.
    func sendUnchecked(_ request: URLRequest) async throws(AgentCoreClientError) -> (Data, HTTPURLResponse) {
        do {
            return try await transport.send(request)
        } catch {
            throw .unreachable
        }
    }

    private static func check(_ response: HTTPURLResponse) throws(AgentCoreClientError) {
        switch response.statusCode {
        case 200..<300:
            return
        case 401:
            throw .unauthorized
        case 404:
            throw .notSupported
        case 400:
            throw .rejected
        default:
            throw .serverError(status: response.statusCode)
        }
    }

    /// The auth routes answer in snake_case; the sessions routes answer in
    /// their Pydantic aliases (camelCase), which are matched as written.
    private func decode<T: Decodable>(
        _ type: T.Type,
        from data: Data,
        keys: JSONDecoder.KeyDecodingStrategy = .convertFromSnakeCase
    ) throws(AgentCoreClientError) -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = keys
        do {
            return try decoder.decode(type, from: data)
        } catch {
            throw .unexpectedResponse
        }
    }

    private func encode<T: Encodable>(
        _ value: T,
        keys: JSONEncoder.KeyEncodingStrategy = .convertToSnakeCase
    ) throws(AgentCoreClientError) -> Data {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = keys
        do {
            return try encoder.encode(value)
        } catch {
            throw .unexpectedResponse
        }
    }
}

public enum AgentCoreClientError: Error, Equatable, Sendable {
    /// No HTTP answer: offline, wrong host, TLS failure.
    case unreachable
    /// The session is gone: expired, signed out elsewhere, or a rotated key.
    case unauthorized
    /// The route does not exist here, e.g. a server without native sign-in.
    case notSupported
    /// The server refused the request as made, e.g. a spent handoff code.
    case rejected
    case serverError(status: Int)
    case unexpectedResponse
    /// The account's scheduled runs are off (no headless grant), so a waiting run
    /// can't be answered from here. Only the web app turns them on.
    case scheduledRunsOff
}

/// A refusal's `detail` (`{"detail": {"code", "message"}}`), read for its code only.
private struct RefusalBody: Decodable {
    let code: String?

    private enum CodingKeys: String, CodingKey { case detail }
    private struct Detail: Decodable { let code: String? }

    init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        code = (try? container.decode(Detail.self, forKey: .detail))?.code
    }
}

/// A refusal's `detail` as a sentence: FastAPI's `HTTPException` sends a
/// string, and a request that fails validation sends a list whose first `msg`
/// is the reason ("Value error, interval must be at least 15 minutes").
enum RefusalDetail {
    static func sentence(in data: Data) -> String? {
        guard let body = try? JSONDecoder().decode([String: JSONValue].self, from: data), let detail = body["detail"]
        else { return nil }
        if let text = detail.stringValue, !text.isEmpty { return text }
        guard let first = detail.arrayValue?.first?.objectValue?["msg"]?.stringValue else { return nil }
        let prefix = "Value error, "
        let text = first.hasPrefix(prefix) ? String(first.dropFirst(prefix.count)) : first
        return text.isEmpty ? nil : text.prefix(1).uppercased() + text.dropFirst()
    }
}

private struct ExchangeRequest: Encodable {
    let handoff: String
    let codeVerifier: String
    let deviceModel: String
    let appVersion: String
}

private struct ExchangeResponse: Decodable {
    let session: String
    let expiresAt: Int
    let user: SessionUser
}

private struct RespondRequest: Encodable {
    struct Answer: Encodable {
        let interruptId: String
        let response: JSONValue
    }

    let responses: [Answer]
}

private struct CompleteConsentRequest: Encodable {
    let sessionUri: String
    let providerId: String
}

private struct PushRegistrationRequest: Encodable {
    let token: String
    let environment: String
}

private struct RespondResponse: Decodable {
    let resumeRunId: String
}
