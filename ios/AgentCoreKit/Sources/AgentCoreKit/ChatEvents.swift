import Foundation

/// One event of `POST /chat/stream`, as much of it as the app draws.
///
/// The stream's wire shapes are the SSE table in the repo-root `CLAUDE.MD`;
/// `tui/src/aps_tui/client/agent_events.py` is the reference reader this
/// follows. A shipped app can't be updated, so anything this build doesn't
/// know (an event name, a field, a frame that isn't JSON) becomes `.unknown`
/// or `.ignored` and the turn carries on. Nothing here throws.
public enum ChatEvent: Sendable, Equatable {
    /// A new assistant message opened. A turn that calls tools has several.
    case messageStart
    /// A chunk of the answer's text.
    case text(String)
    /// A tool call began. The same id can arrive more than once while its
    /// arguments stream in.
    case toolStarted(id: String, name: String)
    /// A tool call ended.
    case toolFinished(id: String, failed: Bool)
    /// The turn paused on the user, or a connector needs consent before its
    /// tools can run. `toolUseId` names the call that is waiting, if any.
    case prompt(PendingPrompt, toolUseId: String?)
    /// The server reported a failure inside the stream (`stream_error`,
    /// `error`, or a hard quota stop). Shown as the assistant's message.
    case failure(String)
    /// The conversation's first turn got its title.
    case title(String)
    /// The server finished the turn.
    case done
    /// A known event the app has nothing to draw for.
    case ignored(String)
    /// An event this build doesn't know. Skipped.
    case unknown(String)

    /// Parse one SSE event.
    public static func parse(_ event: ServerSentEvent) -> ChatEvent {
        let payload: JSONValue
        if event.data.isEmpty {
            payload = .object([:])
        } else if let decoded = try? JSONDecoder().decode(JSONValue.self, from: Data(event.data.utf8)) {
            payload = decoded
        } else {
            // One bad frame costs that frame, never the turn.
            return .unknown(event.name.isEmpty ? "unparseable" : event.name)
        }
        // A bare `data:` frame carries its name in `type`.
        let name = event.name.isEmpty ? (payload.string("type") ?? "") : event.name
        return parse(name: name, payload: payload)
    }

    static func parse(name: String, payload: JSONValue) -> ChatEvent {
        switch name {
        case "message_start":
            return .messageStart

        case "content_block_delta":
            // A tool's streaming arguments arrive as `input`; only `text` is prose.
            if payload["input"]?.stringValue != nil { return .ignored(name) }
            guard let text = payload["text"]?.stringValue else { return .ignored(name) }
            return .text(text)

        case "content_block_start":
            guard let toolUse = payload["toolUse"], let id = toolUse.string("toolUseId", "tool_use_id") else {
                return .ignored(name)
            }
            return .toolStarted(id: id, name: toolUse.string("name") ?? "")

        case "tool_use":
            let call = payload["tool_use"] ?? payload
            guard let id = call.string("toolUseId", "tool_use_id") else { return .ignored(name) }
            return .toolStarted(id: id, name: call.string("name") ?? "")

        case "tool_result", "tool_error":
            let result = toolResult(in: payload)
            guard let id = result.string("toolUseId", "tool_use_id") else { return .ignored(name) }
            let failed = name == "tool_error" || result.string("status") == "error"
            return .toolFinished(id: id, failed: failed)

        case "tool_approval_required":
            return prompt(
                payload,
                .toolApproval(toolName: payload.string("toolName", "tool_name"), message: payload.string("message")))

        case "user_question_required":
            let questions = (payload["questions"]?.arrayValue ?? []).compactMap { $0.string("question") }
            return prompt(payload, .question(questions))

        case "mcp_elicitation_required":
            return prompt(payload, .form(serverName: payload.string("serverName"), message: payload.string("message")))

        case "oauth_required":
            // Without an interrupt id it is a pre-flight: nothing is paused, but a
            // connector's tools were left out until the user consents.
            let provider = payload.string("providerId", "provider_id")
            let id = payload.string("interruptId", "interrupt_id") ?? "oauth-\(provider ?? "connector")"
            return .prompt(PendingPrompt(id: id, kind: .connectAccount(providerId: provider)), toolUseId: nil)

        case "browser_login_required":
            return prompt(payload, .browserSignIn(reason: payload.string("reason", "message")))

        case "client_tool_call":
            // The app declares no client tools, so this shouldn't come; show it rather than hang.
            return prompt(payload, .localTool(toolName: payload.string("toolName", "tool_name")))

        case "stream_error", "error":
            return .failure(payload.string("message", "error") ?? String(localized: "Something went wrong."))

        case "quota_exceeded":
            return .failure(payload.string("message") ?? String(localized: "You've reached your usage limit."))

        case "session_title":
            guard let title = payload.string("title") else { return .ignored(name) }
            return .title(title)

        case "done", "complete":
            return .done

        default:
            return ignoredNames.contains(name) ? .ignored(name) : .unknown(name)
        }
    }

    /// Events the app knows and has nothing to draw for.
    static let ignoredNames: Set<String> = [
        // Raw Strands frames that repeat what the typed events carry; drawing them
        // would double the answer.
        "event", "message", "result",
        // Lifecycle frames with nothing in them.
        "init_event_loop", "start_event_loop",
        // Known, and nothing the phone draws yet.
        "content_block_stop", "message_stop", "reasoning", "metadata", "metadata_summary",
        "agent_status", "tool_progress", "tool_group_summary", "citation", "artifact",
        "compaction", "quota_warning", "quota_session_notice", "quota_funding_notice",
        "agent_notice", "model_retry", "steering_applied", "source_provenance",
        "document_extraction", "ui_resource", "ui_tool_input_partial", "handoff_suggested",
    ]

    private static func prompt(_ payload: JSONValue, _ kind: PendingPrompt.Kind) -> ChatEvent {
        let toolUseId = payload.string("toolUseId", "tool_use_id")
        let id = payload.string("interruptId", "interrupt_id") ?? toolUseId ?? UUID().uuidString
        return .prompt(PendingPrompt(id: id, kind: kind), toolUseId: toolUseId)
    }

    /// The result object, from any of its three nestings: `{tool_result: {…}}`,
    /// a Strands message's `toolResult` block, or the payload itself.
    private static func toolResult(in payload: JSONValue) -> JSONValue {
        if let inner = payload["tool_result"], inner.objectValue != nil {
            return inner
        }
        if let blocks = payload["message"]?["content"]?.arrayValue,
            let result = blocks.lazy.compactMap({ $0["toolResult"] }).first
        {
            return result
        }
        return payload
    }
}
