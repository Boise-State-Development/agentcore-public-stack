import Foundation

/// `POST /chat/stream` bodies, written as app-api relays them.
enum ChatFixtures {
    /// One SSE event as the server writes it.
    static func event(_ name: String, _ data: String = "{}") -> String {
        "event: \(name)\ndata: \(data)\n\n"
    }

    /// A turn that calls one tool and answers, with the passthrough and
    /// lifecycle frames the real stream interleaves.
    static let toolTurn = [
        event("init_event_loop"),
        event("message_start", #"{"role": "assistant"}"#),
        event("content_block_delta", #"{"contentBlockIndex": 0, "text": "Let me "}"#),
        event("content_block_delta", #"{"contentBlockIndex": 0, "text": "check."}"#),
        event("event", #"{"contentBlockDelta": {"delta": {"text": "check."}}}"#),
        event(
            "content_block_start",
            #"{"contentBlockIndex": 1, "toolUse": {"toolUseId": "t-1", "name": "read_calendar"}}"#),
        event("content_block_delta", #"{"contentBlockIndex": 1, "input": "{\"day\": "}"#),
        event("tool_use", #"{"tool_use": {"toolUseId": "t-1", "name": "read_calendar", "input": {"day": "Tue"}}}"#),
        event("agent_status", #"{"phase": "tool_start", "toolName": "read_calendar"}"#),
        event(
            "tool_result", #"{"tool_result": {"toolUseId": "t-1", "status": "success", "content": [{"text": "free"}]}}"#
        ),
        event("message_start", #"{"role": "assistant"}"#),
        event("content_block_delta", #"{"contentBlockIndex": 0, "text": "Tuesday is free."}"#),
        event("message_stop", #"{"stopReason": "end_turn"}"#),
        event("metadata", #"{"usage": {"inputTokens": 10, "outputTokens": 5}}"#),
        event("session_title", #"{"sessionId": "s-1", "title": "Field trip"}"#),
        event("done"),
    ].joined()

    /// A plain answer with events and fields no build has heard of, mixed in.
    static let withUnknowns = [
        event("message_start", #"{"role": "assistant", "brandNewField": [1, 2, 3]}"#),
        event("hologram_frame", #"{"depth": 3}"#),
        event("content_block_delta", #"{"contentBlockIndex": 0, "text": "Hello", "sparkle": true}"#),
        "event: telemetry_v9\ndata: not json at all\n\n",
        #"data: {"type": "future_bare_frame", "x": 1}"# + "\n\n",
        event("content_block_delta", #"{"contentBlockIndex": 0, "text": " there."}"#),
        event("hologram_frame", #"{"depth": 4}"#),
        event("done", #"{"extra": {"nested": true}}"#),
    ].joined()

    /// A turn that pauses on a tool approval.
    static let pausedTurn = [
        event("message_start"),
        event("content_block_delta", #"{"contentBlockIndex": 0, "text": "I'll send it."}"#),
        event("tool_use", #"{"toolUseId": "t-9", "name": "send_email", "input": "{}"}"#),
        event("message_stop", #"{"stopReason": "interrupt"}"#),
        event(
            "tool_approval_required",
            #"{"interruptId": "i-1", "toolUseId": "t-9", "toolName": "send_email", "message": "Send it?", "toolInput": "{}"}"#
        ),
        event("done"),
    ].joined()

    /// A failure the server streams as the assistant's text, then reports.
    static let failedTurn = [
        event("message_start"),
        event("content_block_delta", #"{"contentBlockIndex": 0, "text": "The model is unavailable right now."}"#),
        event(
            "stream_error",
            #"{"code": "provider_unavailable", "message": "The model is unavailable right now.", "recoverable": true}"#),
        event("done"),
    ].joined()

    /// The connection closed partway, with no `done`.
    static let cutOff = [
        event("message_start"),
        event("content_block_delta", #"{"contentBlockIndex": 0, "text": "Half an"}"#),
        event("tool_use", #"{"toolUseId": "t-2", "name": "web_search"}"#),
    ].joined()

    static let tools =
        #"{"tools": [{"toolId": "web_search", "isEnabled": true}, {"toolId": "read_calendar", "isEnabled": true}, {"toolId": "send_email", "isEnabled": false}, {"oddRow": 1}], "categories": [], "appRolesApplied": []}"#
    static let skills =
        #"{"skills": [{"skillId": "deck-maker", "isEnabled": true}, {"skillId": "off-skill", "isEnabled": false}], "totalCount": 2}"#
    static let metadata =
        #"{"sessionId": "c-3", "title": "Plan the field trip", "preferences": {"lastModel": "example.model-v1", "selectedPromptId": "concise", "enabledTools": ["stale"]}}"#
    static let agentMetadata =
        #"{"sessionId": "c-4", "preferences": {"assistantId": "agent-1", "selectedPromptId": "concise"}}"#

    static let transcriptBefore =
        #"{"messages": [{"id": "m-0", "role": "user", "content": [{"type": "text", "text": "Earlier"}]}, {"id": "m-1", "role": "assistant", "content": [{"type": "text", "text": "Earlier answer"}]}]}"#
    static let transcriptAfter =
        #"{"messages": [{"id": "m-0", "role": "user", "content": [{"type": "text", "text": "Earlier"}]}, {"id": "m-1", "role": "assistant", "content": [{"type": "text", "text": "Earlier answer"}]}, {"id": "m-2", "role": "user", "content": [{"type": "text", "text": "Is Tuesday free?"}]}, {"id": "m-3", "role": "assistant", "content": [{"type": "text", "text": "Tuesday is free."}]}]}"#

    /// A quiet watcher's run: the worker's prompt, one tool call, the report.
    static let watchRunBefore =
        #"{"messages": [{"id": "m-0", "role": "user", "content": [{"type": "text", "text": "<watch_state>\n{\"seen\": []}\n</watch_state>\n\nAnything new?"}]}, {"id": "m-1", "role": "assistant", "content": [{"type": "toolUse", "toolUse": {"toolUseId": "t-1", "name": "read_calendar"}}]}, {"id": "m-1r", "role": "user", "content": [{"type": "toolResult", "toolResult": {"toolUseId": "t-1", "status": "success", "content": [{"text": "raw"}]}}]}, {"id": "m-2", "role": "assistant", "content": [{"type": "text", "text": "One new meeting on Tuesday."}]}]}"#

    static let watchRunAfter =
        #"{"messages": [{"id": "m-0", "role": "user", "content": [{"type": "text", "text": "<watch_state>\n{\"seen\": []}\n</watch_state>\n\nAnything new?"}]}, {"id": "m-1", "role": "assistant", "content": [{"type": "toolUse", "toolUse": {"toolUseId": "t-1", "name": "read_calendar"}}]}, {"id": "m-1r", "role": "user", "content": [{"type": "toolResult", "toolResult": {"toolUseId": "t-1", "status": "success", "content": [{"text": "raw"}]}}]}, {"id": "m-2", "role": "assistant", "content": [{"type": "text", "text": "One new meeting on Tuesday."}]}, {"id": "m-3", "role": "user", "content": [{"type": "text", "text": "Is Tuesday free?"}]}, {"id": "m-4", "role": "assistant", "content": [{"type": "text", "text": "Tuesday is free."}]}]}"#
}
