"""Tests for ``run_agent_headless`` — governance ordering, outcomes, delivery.

The runner is exercised end-to-end against an ``httpx.MockTransport``
standing in for the AgentCore Runtime data plane (via the
``_build_http_client`` seam), with a recording governance floor and spied
delivery functions. The key invariant pinned here is the F6a fail-closed
rule: **no audit record → no run** (no bearer mint, no HTTP).
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

import apis.shared.sessions.metadata as sessions_metadata
from apis.shared.harness import runner as runner_module
from apis.shared.harness.auth import HeadlessAuthError, StaticBearerAuth
from apis.shared.harness.governance import GovernanceFloor
from apis.shared.harness.runner import build_invocations_url, run_agent_headless


class RecordingAudit:
    """Stands in for RunAuditRecorder; optionally fails the start write."""

    def __init__(self, *, fail_start: bool = False):
        self.fail_start = fail_start
        self.starts: list[dict] = []
        self.ends: list = []

    def record_start(self, **kwargs):
        if self.fail_start:
            raise RuntimeError("dynamo down")
        self.starts.append(kwargs)

    def record_end(self, *, result):
        self.ends.append(result)


class SpyBearerAuth(StaticBearerAuth):
    def __init__(self, token: str = "bearer-1"):
        super().__init__(token)
        self.minted_for: list[str] = []

    async def mint_bearer_for_user(self, user_id: str) -> str:
        self.minted_for.append(user_id)
        return await super().mint_bearer_for_user(user_id)


class FailingBearerAuth:
    async def mint_bearer_for_user(self, user_id: str) -> str:
        raise HeadlessAuthError("no grant")


def _sse(*events: tuple[str, str]) -> bytes:
    return "".join(f"event: {name}\ndata: {data}\n\n" for name, data in events).encode()


_HAPPY_STREAM = _sse(
    ("message_start", '{"role": "assistant"}'),
    ("content_block_delta", '{"contentBlockIndex": 0, "type": "text", "text": "pong"}'),
    ("message_stop", '{"stopReason": "end_turn"}'),
    ("metadata", '{"usage": {"inputTokens": 5, "outputTokens": 1, "totalTokens": 6}}'),
    ("done", "{}"),
)


@pytest.fixture
def delivery_spy(monkeypatch):
    """Spy the runner's delivery calls (imported lazily from sessions.metadata)."""
    calls = {"ensure": [], "title": [], "unread": []}

    async def fake_ensure(session_id, user_id):
        calls["ensure"].append((session_id, user_id))
        return True

    async def fake_title(session_id, user_id, title):
        calls["title"].append((session_id, user_id, title))

    async def fake_unread(session_id, user_id, unread):
        calls["unread"].append((session_id, user_id, unread))

    monkeypatch.setattr(sessions_metadata, "ensure_session_metadata_exists", fake_ensure)
    monkeypatch.setattr(sessions_metadata, "update_session_title", fake_title)
    monkeypatch.setattr(sessions_metadata, "set_session_unread", fake_unread)
    return calls


def _mock_http(monkeypatch, handler):
    def factory(timeout_seconds: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(runner_module, "_build_http_client", factory)


# ---------------------------------------------------------------------------
# F6a — audit fail-closed
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_audit_start_failure_fails_closed_before_any_spend(monkeypatch):
    """No audit record → no run: neither the bearer mint nor HTTP happens."""
    auth = SpyBearerAuth()

    def no_http(timeout_seconds):  # any HTTP attempt is a test failure
        raise AssertionError("HTTP client built despite failed audit")

    monkeypatch.setattr(runner_module, "_build_http_client", no_http)

    with pytest.raises(RuntimeError, match="dynamo down"):
        await run_agent_headless(
            user_id="user-1",
            prompt="hi",
            auth=auth,
            governance=GovernanceFloor(audit=RecordingAudit(fail_start=True)),
        )

    assert auth.minted_for == []


@pytest.mark.asyncio
async def test_auth_failure_still_writes_the_end_audit_record(monkeypatch, delivery_spy):
    audit = RecordingAudit()

    with pytest.raises(HeadlessAuthError):
        await run_agent_headless(
            user_id="user-1",
            prompt="hi",
            auth=FailingBearerAuth(),
            governance=GovernanceFloor(audit=audit),
        )

    assert len(audit.starts) == 1
    (end,) = audit.ends
    assert end.status == "error"
    assert "auth" in (end.error or "")


@pytest.mark.asyncio
async def test_audit_started_skips_the_start_write_but_still_ends_the_run(monkeypatch, delivery_spy):
    """"Run now" writes the start row itself before returning its 202."""
    _mock_http(
        monkeypatch,
        lambda request: httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=_HAPPY_STREAM
        ),
    )
    audit = RecordingAudit()

    result = await run_agent_headless(
        user_id="user-1",
        prompt="ping",
        auth=SpyBearerAuth(),
        run_id="run-0123456789ab",
        invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=audit),
        audit_started=True,
    )

    assert audit.starts == []
    (end,) = audit.ends
    assert end.run_id == "run-0123456789ab"
    assert result.status == "completed"


# ---------------------------------------------------------------------------
# Outcomes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_happy_path_completes_and_delivers(monkeypatch, delivery_spy):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        seen["url"] = str(request.url)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_HAPPY_STREAM,
        )

    _mock_http(monkeypatch, handler)
    audit = RecordingAudit()

    result = await run_agent_headless(
        user_id="user-1",
        prompt="ping",
        auth=SpyBearerAuth("bearer-xyz"),
        title="My Briefing",
        trigger="run_now",
        invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=audit),
    )

    assert result.status == "completed"
    assert result.final_message == "pong"
    assert result.title == "My Briefing"
    assert result.usage["usage"]["totalTokens"] == 6
    assert seen["auth"] == "Bearer bearer-xyz"
    assert seen["url"] == "http://localhost:8001/invocations"

    # Audit trail: start before, end after, same run id.
    assert audit.starts[0]["run_id"] == result.run_id
    assert audit.starts[0]["trigger"] == "run_now"
    assert audit.ends[0].status == "completed"

    # Delivery: idempotent session ensure + explicit title override.
    assert delivery_spy["ensure"] == [(result.session_id, "user-1")]
    assert delivery_spy["title"] == [(result.session_id, "user-1", "My Briefing")]
    # "run_now" is a background/fire-and-forget surface — the user isn't
    # watching the stream, so a completed run flags the session unread (a
    # sidebar dot until they open it), same as a scheduled run.
    assert delivery_spy["unread"] == [(result.session_id, "user-1", True)]


@pytest.mark.asyncio
async def test_the_runtime_and_client_timing_are_reported(monkeypatch, delivery_spy):
    stream = _sse(
        ("message_start", '{"role": "assistant"}'),
        ("content_block_delta", '{"contentBlockIndex": 0, "type": "text", "text": "pong"}'),
        ("message_stop", '{"stopReason": "end_turn"}'),
        ("metadata", '{"usage": {"inputTokens": 5}, "metrics": {"timeToFirstByteMs": 1200}, "turnDurationMs": 3400}'),
        ("done", "{}"),
    )
    _mock_http(monkeypatch, lambda request: httpx.Response(
        200, headers={"content-type": "text/event-stream"}, content=stream))

    result = await run_agent_headless(
        user_id="user-1", prompt="ping", auth=SpyBearerAuth("b"),
        invocations_base_url="http://localhost:8001", governance=GovernanceFloor(audit=RecordingAudit()),
    )

    assert result.turn_duration_ms == 3400
    assert result.first_token_ms == 1200
    assert result.client_first_token_ms is not None and result.client_duration_ms is not None
    assert 0 <= result.client_first_token_ms <= result.client_duration_ms
    assert result.to_dict()["turn_duration_ms"] == 3400


@pytest.mark.asyncio
async def test_a_quota_exceeded_frame_is_flagged_and_the_status_is_unchanged(monkeypatch, delivery_spy):
    stream = _sse(
        ("message_start", '{"role": "assistant"}'),
        ("content_block_delta", '{"contentBlockIndex": 0, "type": "text", "text": "limit reached"}'),
        ("message_stop", '{"stopReason": "quota_exceeded"}'),
        ("quota_exceeded", '{"type": "quota_exceeded"}'),
        ("done", "{}"),
    )
    _mock_http(monkeypatch, lambda request: httpx.Response(
        200, headers={"content-type": "text/event-stream"}, content=stream))
    result = await run_agent_headless(
        user_id="user-1", prompt="ping", auth=SpyBearerAuth("b"),
        invocations_base_url="http://localhost:8001", governance=GovernanceFloor(audit=RecordingAudit()),
    )
    assert result.quota_exceeded and result.status == "completed"


@pytest.mark.asyncio
async def test_a_stream_error_s_code_reaches_the_result(monkeypatch, delivery_spy):
    stream = _sse(
        ("message_start", '{"role": "assistant"}'),
        ("stream_error", '{"type": "stream_error", "code": "provider_unavailable", "message": "provider down"}'),
        ("done", "{}"),
    )
    _mock_http(monkeypatch, lambda request: httpx.Response(
        200, headers={"content-type": "text/event-stream"}, content=stream))
    result = await run_agent_headless(
        user_id="user-1", prompt="ping", auth=SpyBearerAuth("b"),
        invocations_base_url="http://localhost:8001", governance=GovernanceFloor(audit=RecordingAudit()),
    )
    assert result.status == "error" and result.error == "provider down"
    assert result.error_code == "provider_unavailable"


@pytest.mark.asyncio
async def test_scheduled_completion_marks_session_unread(monkeypatch, delivery_spy):
    """An unattended (schedule) run flags the session unread on completion."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_HAPPY_STREAM,
        )

    _mock_http(monkeypatch, handler)

    result = await run_agent_headless(
        user_id="user-1",
        prompt="daily briefing",
        auth=SpyBearerAuth("bearer-xyz"),
        trigger="schedule",
        invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=RecordingAudit()),
    )

    assert result.status == "completed"
    assert delivery_spy["unread"] == [(result.session_id, "user-1", True)]


@pytest.mark.asyncio
async def test_scheduled_error_does_not_mark_unread(monkeypatch, delivery_spy):
    """A failed schedule run leaves no unread dot (nothing worth reading)."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"message": "OAuth authorization failed"})

    _mock_http(monkeypatch, handler)

    result = await run_agent_headless(
        user_id="user-1",
        prompt="daily briefing",
        auth=SpyBearerAuth("bearer-xyz"),
        trigger="schedule",
        invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=RecordingAudit()),
    )

    assert result.status != "completed"
    assert delivery_spy["unread"] == []


@pytest.mark.asyncio
async def test_http_error_from_the_gateway_is_an_error_result(monkeypatch, delivery_spy):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"message": "OAuth authorization failed"})

    _mock_http(monkeypatch, handler)

    result = await run_agent_headless(
        user_id="user-1",
        prompt="ping",
        auth=StaticBearerAuth("t"),
        invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=RecordingAudit()),
    )

    assert result.status == "error"
    assert "HTTP 403" in (result.error or "")


@pytest.mark.asyncio
async def test_stream_without_done_event_is_an_error(monkeypatch, delivery_spy):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_sse(("message_start", '{"role": "assistant"}')),
        )

    _mock_http(monkeypatch, handler)

    result = await run_agent_headless(
        user_id="user-1",
        prompt="ping",
        auth=StaticBearerAuth("t"),
        invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=RecordingAudit()),
    )

    assert result.status == "error"
    assert "without a done event" in (result.error or "")


@pytest.mark.asyncio
async def test_read_timeout_surfaces_as_timeout_status(monkeypatch, delivery_spy):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow")

    _mock_http(monkeypatch, handler)

    result = await run_agent_headless(
        user_id="user-1",
        prompt="ping",
        auth=StaticBearerAuth("t"),
        invocations_base_url="http://localhost:8001",
        read_timeout_seconds=660.0,
        governance=GovernanceFloor(audit=RecordingAudit()),
    )

    assert result.status == "timeout"
    # A read timeout is silence, not a total: say so, in the user's units.
    assert result.error == "The agent sent nothing for 11 minutes, so the run was stopped."


@pytest.mark.asyncio
async def test_a_run_that_keeps_streaming_still_stops_at_the_wall_clock_cap(monkeypatch, delivery_spy):
    """The read timeout never fires on a stream that keeps sending bytes.

    The cap is what ends such a run, so a scheduled run finishes before the
    worker Lambda's own timeout (which Lambda would retry, re-running it).
    """

    async def endless():
        yield b"event: message_start\ndata: {\"role\": \"assistant\"}\n\n"
        while True:
            await asyncio.sleep(0.01)
            yield b": keepalive\n"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=endless())

    _mock_http(monkeypatch, handler)

    result = await run_agent_headless(
        user_id="user-1",
        prompt="ping",
        auth=StaticBearerAuth("t"),
        invocations_base_url="http://localhost:8001",
        max_duration_seconds=0.2,
        governance=GovernanceFloor(audit=RecordingAudit()),
    )

    assert result.status == "timeout"
    assert result.error.startswith("The run hit its ")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kwargs, expected",
    [
        ({}, {}),
        (
            {"file_upload_ids": ["up-1"], "enabled_skills": ["web_research"]},
            {"file_upload_ids": ["up-1"], "enabled_skills": ["web_research"]},
        ),
        ({"enabled_skills": []}, {"enabled_skills": []}),
    ],
)
async def test_upload_ids_and_skills_pass_through_only_when_given(monkeypatch, delivery_spy, kwargs, expected):
    """``None`` leaves the field off the request (the runtime's default); an empty list is sent as-is.

    The eval harness relies on both: a document case attaches fixtures by upload id
    the way the SPA does, and ``enabled_skills=[]`` must mean "no skills", not "all".
    """
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_HAPPY_STREAM)

    _mock_http(monkeypatch, handler)
    await run_agent_headless(
        user_id="user-1",
        prompt="ping",
        auth=StaticBearerAuth("t"),
        invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=RecordingAudit()),
        **kwargs,
    )

    payload = seen["payload"]
    for field in ("file_upload_ids", "enabled_skills"):
        if field in expected:
            assert payload[field] == expected[field]
        else:
            assert field not in payload


_PAUSE_STREAM = (
    b'event: message_start\ndata: {"role": "assistant"}\n\n'
    b'event: message_stop\ndata: {"stopReason": "tool_use"}\n\n'
    b'event: client_tool_call\ndata: {"type": "client_tool_call", "interruptId": "int-1", "toolUseId": "tu-1", '
    b'"toolName": "read_file", "arguments": {"path": "./a.txt"}}\n\n'
    b'event: done\ndata: {}\n\n'
)


@pytest.mark.asyncio
async def test_the_terminal_fields_pass_through_and_a_client_tool_pause_is_its_own_status(monkeypatch, delivery_spy):
    """The eval harness's terminal cases: declare client tools, see the pause, answer it on the resume."""
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_PAUSE_STREAM)

    _mock_http(monkeypatch, handler)
    spec = {"name": "read_file", "description": "Read a file.", "inputSchema": {"type": "object"}}
    answer = [{"interruptId": "int-0", "response": {"output": "x", "isError": False}}]
    result = await run_agent_headless(
        user_id="user-1", prompt="", auth=StaticBearerAuth("t"), invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=RecordingAudit()),
        client_surface="terminal", client_tools=[spec], interrupt_responses=answer,
    )
    payload = seen["payload"]
    assert payload["client_surface"] == "terminal" and payload["client_tools"] == [spec]
    assert payload["interrupt_responses"] == answer
    assert result.status == "client_tool_call"
    assert result.client_tool_calls == [
        {"interruptId": "int-1", "toolUseId": "tu-1", "toolName": "read_file", "arguments": {"path": "./a.txt"}}
    ]


@pytest.mark.asyncio
async def test_the_terminal_fields_are_absent_unless_given(monkeypatch, delivery_spy):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_HAPPY_STREAM)

    _mock_http(monkeypatch, handler)
    result = await run_agent_headless(
        user_id="user-1", prompt="ping", auth=StaticBearerAuth("t"), invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=RecordingAudit()),
    )
    assert not {"client_surface", "client_tools", "interrupt_responses"} & set(seen["payload"])
    assert result.status == "completed" and result.client_tool_calls == []


# ---------------------------------------------------------------------------
# build_invocations_url — the single shared resolver (chat proxy imports it)
# ---------------------------------------------------------------------------


def test_build_invocations_url_encodes_the_runtime_arn():
    base = (
        "https://bedrock-agentcore.us-west-2.amazonaws.com/runtimes/"
        "arn:aws:bedrock-agentcore:us-west-2:123456789012:runtime/my-runtime"
    )
    url = build_invocations_url(base)
    assert url == (
        "https://bedrock-agentcore.us-west-2.amazonaws.com/runtimes/"
        "arn%3Aaws%3Abedrock-agentcore%3Aus-west-2%3A123456789012%3Aruntime%2F"
        "my-runtime/invocations?qualifier=DEFAULT"
    )


def test_build_invocations_url_local_passthrough():
    assert (
        build_invocations_url("http://localhost:8001")
        == "http://localhost:8001/invocations"
    )


def test_chat_proxy_uses_the_shared_resolver():
    from apis.app_api.chat import proxy_routes

    assert proxy_routes._build_invocations_url is build_invocations_url


# ---------------------------------------------------------------------------
# Quiet watcher (docs/specs/quiet-watcher.md §3.3)
# ---------------------------------------------------------------------------


_REPORT_STREAM = _sse(
    ("message_start", '{"role": "assistant"}'),
    ("tool_use", '{"tool_use": {"name": "report", "tool_use_id": "r1", "input": "{\\"outcome\\": \\"nothing_new\\"}"}}'),
    ("tool_result", '{"toolUseId": "r1", "result": "Recorded."}'),
    ("tool_use", '{"toolUseId": "r2", "name": "report", "input": {"outcome": "notify", "items": [{"key": "k1", "title": "T"}]}}'),
    ("tool_result", '{"toolUseId": "r2", "result": "Recorded."}'),
    ("message_stop", '{"stopReason": "end_turn"}'),
    ("done", "{}"),
)


@pytest.mark.asyncio
async def test_a_watch_run_sends_run_mode_and_incognito_and_leaves_unread_to_the_caller(monkeypatch, delivery_spy):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_REPORT_STREAM)

    _mock_http(monkeypatch, handler)
    result = await run_agent_headless(
        user_id="user-1", prompt="check", auth=StaticBearerAuth("t"), invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=RecordingAudit()),
        trigger="schedule", run_mode="watch", incognito=True, mark_unread=False,
    )
    assert seen["payload"]["run_mode"] == "watch"
    assert seen["payload"]["incognito"] is True
    assert result.status == "completed"
    assert delivery_spy["unread"] == []
    # The last report call wins.
    assert result.report_input == {"outcome": "notify", "items": [{"key": "k1", "title": "T"}]}


@pytest.mark.asyncio
async def test_static_prefix_ttl_is_sent_only_when_given(monkeypatch, delivery_spy):
    payloads = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_REPORT_STREAM)

    _mock_http(monkeypatch, handler)
    for ttl in ("1h", None):
        await run_agent_headless(
            user_id="user-1", prompt="check", auth=StaticBearerAuth("t"), invocations_base_url="http://localhost:8001",
            governance=GovernanceFloor(audit=RecordingAudit()),
            trigger="schedule", run_mode="watch", static_prefix_ttl=ttl,
        )
    assert payloads[0]["static_prefix_ttl"] == "1h"
    assert "static_prefix_ttl" not in payloads[1]


@pytest.mark.asyncio
async def test_run_mode_and_incognito_are_absent_unless_given(monkeypatch, delivery_spy):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_HAPPY_STREAM)

    _mock_http(monkeypatch, handler)
    result = await run_agent_headless(
        user_id="user-1", prompt="ping", auth=StaticBearerAuth("t"), invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=RecordingAudit()), trigger="schedule",
    )
    assert not {"run_mode", "incognito"} & set(seen["payload"])
    assert result.report_input is None
    assert delivery_spy["unread"] == [(result.session_id, "user-1", True)]


# ---------------------------------------------------------------------------
# needs_user (answer-from-inbox §3.1)
# ---------------------------------------------------------------------------


def _pause_stream(*frames: tuple[str, str]) -> bytes:
    return _sse(
        ("message_start", '{"role": "assistant"}'),
        ("content_block_delta", '{"contentBlockIndex": 0, "type": "text", "text": "Drafted a reply."}'),
        ("message_stop", '{"stopReason": "tool_use"}'),
        *frames,
        ("done", "{}"),
    )


_APPROVAL = ("tool_approval_required", '{"type": "tool_approval_required", "interruptId": "int-a", '
             '"toolUseId": "tu-a", "toolName": "send_message", "toolInput": "{}", "message": "Send it?"}')
_QUESTION = ("user_question_required", '{"type": "user_question_required", "interruptId": "int-q", '
             '"toolUseId": "tu-q", "questions": []}')
_FORM = ("mcp_elicitation_required", '{"type": "mcp_elicitation_required", "interruptId": "int-f"}')
_LOGIN = ("browser_login_required", '{"type": "browser_login_required", "interruptId": "int-l"}')
_OAUTH = ("oauth_required", '{"providerId": "github", "authorizationUrl": "https://example.test/consent"}')


async def _run_stream(monkeypatch, stream: bytes, **kwargs):
    _mock_http(monkeypatch, lambda request: httpx.Response(
        200, headers={"content-type": "text/event-stream"}, content=stream))
    return await run_agent_headless(
        user_id="user-1", prompt="ping", auth=SpyBearerAuth("b"),
        invocations_base_url="http://localhost:8001", governance=GovernanceFloor(audit=RecordingAudit()),
        **kwargs,
    )


@pytest.mark.asyncio
async def test_a_pause_on_the_user_is_needs_user_with_every_interrupt_id(monkeypatch, delivery_spy):
    result = await _run_stream(monkeypatch, _pause_stream(_APPROVAL, _QUESTION, _FORM, _LOGIN, _APPROVAL))
    assert result.status == "needs_user"
    # In stream order, each once; ids only, no tool input.
    assert result.pending_interrupt_ids == ["int-a", "int-q", "int-f", "int-l"]
    assert result.to_dict()["pending_interrupt_ids"] == ["int-a", "int-q", "int-f", "int-l"]


@pytest.mark.asyncio
async def test_oauth_still_wins_over_a_pause_on_the_user(monkeypatch, delivery_spy):
    result = await _run_stream(monkeypatch, _pause_stream(_APPROVAL, _OAUTH))
    assert result.status == "oauth_required"


@pytest.mark.asyncio
async def test_an_error_wins_over_a_pause_on_the_user(monkeypatch, delivery_spy):
    stream = _pause_stream(
        _APPROVAL,
        ("stream_error", '{"type": "stream_error", "code": "bad_request", "message": "Send your message again.", '
                         '"metadata": {"error_kind": "resume_unavailable"}}'),
    )
    result = await _run_stream(monkeypatch, stream)
    assert result.status == "error"
    assert (result.error_code, result.error_kind) == ("bad_request", "resume_unavailable")


@pytest.mark.asyncio
async def test_a_paused_scheduled_run_keeps_its_unread_dot(monkeypatch, delivery_spy):
    result = await _run_stream(monkeypatch, _pause_stream(_APPROVAL), trigger="schedule")
    assert result.status == "needs_user"
    assert delivery_spy["unread"] == [(result.session_id, "user-1", True)]


@pytest.mark.asyncio
async def test_a_turn_with_no_pause_is_completed_with_no_ids(monkeypatch, delivery_spy):
    result = await _run_stream(monkeypatch, _HAPPY_STREAM)
    assert (result.status, result.pending_interrupt_ids, result.error_kind) == ("completed", [], None)


# ---------------------------------------------------------------------------
# The action audit's request fields (docs/specs/proactive-trust.md §7.2)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "trigger, schedule_id, expected",
    [
        ("schedule", "sched-1", {"run_trigger": "schedule", "run_schedule_id": "sched-1"}),
        ("run_now", None, {"run_trigger": "run_now"}),
        ("inbox_respond", "sched-1", {"run_trigger": "inbox_respond"}),
    ],
)
async def test_an_unattended_run_sends_its_run(monkeypatch, delivery_spy, trigger, schedule_id, expected):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_HAPPY_STREAM)

    _mock_http(monkeypatch, handler)
    await run_agent_headless(
        user_id="user-1", prompt="ping", auth=StaticBearerAuth("t"), invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=RecordingAudit()), run_id="run-abc", trigger=trigger,
        schedule_id=schedule_id, act_without_asking=["mail/create_draft"],
    )
    payload = seen["payload"]
    assert payload["run_id"] == "run-abc"
    for field, value in expected.items():
        assert payload[field] == value
    if "run_schedule_id" not in expected:
        assert "run_schedule_id" not in payload
    assert payload["act_without_asking"] == ["mail/create_draft"]


@pytest.mark.asyncio
async def test_any_other_trigger_sends_no_run(monkeypatch, delivery_spy):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_HAPPY_STREAM)

    _mock_http(monkeypatch, handler)
    await run_agent_headless(
        user_id="user-1", prompt="ping", auth=StaticBearerAuth("t"), invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=RecordingAudit()), schedule_id="sched-1",
    )
    assert not {"run_id", "run_trigger", "run_schedule_id", "act_without_asking"} & set(seen["payload"])


@pytest.mark.asyncio
async def test_a_frames_source_lands_on_its_own_call(monkeypatch, delivery_spy):
    """personal-assistants.md §6.4: the stamp the worker holds a loop closure to names one call,
    and a flat frame's result and error status land on the call it names, not the latest one."""
    stream = _sse(
        ("tool_use", json.dumps({"toolUseId": "t1", "name": "get_thread", "input": {"id": "a"}})),
        ("tool_use", json.dumps({"toolUseId": "t2", "name": "get_issue", "input": {"n": 1}})),
        ("tool_result", json.dumps({"source": "google_workspace_gmail", "message": {"content": [
            {"toolResult": {"toolUseId": "t1", "status": "success", "content": [{"text": "ok"}]}}]},
            "tool_result": {"toolUseId": "t1", "status": "success"}})),
        ("tool_result", json.dumps({"source": "github", "tool_result": {
            "toolUseId": "t2", "status": "error", "content": [{"text": "404"}]}})),
        ("done", "{}"),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=stream)

    _mock_http(monkeypatch, handler)
    result = await run_agent_headless(
        user_id="user-1", prompt="ping", auth=StaticBearerAuth("t"), invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=RecordingAudit()), trigger="schedule",
    )
    by_id = {e.tool_use_id: e for e in result.tool_trace}
    assert (by_id["t1"].source, by_id["t1"].is_error, by_id["t1"].result_preview) == ("google_workspace_gmail", False, "ok")
    assert (by_id["t2"].source, by_id["t2"].is_error, by_id["t2"].result_preview) == ("github", True, "404")


@pytest.mark.asyncio
async def test_audited_frames_become_the_runs_write_count(monkeypatch, delivery_spy):
    stream = _sse(
        ("tool_result", json.dumps({"audited": "write", "tool_result": {"toolUseId": "t1", "status": "success"}})),
        ("tool_result", json.dumps({"audited": "write", "message": {"content": [{"toolResult": {"toolUseId": "t1"}}]}})),
        ("tool_result", json.dumps({"audited": "unclassified", "tool_result": {"toolUseId": "t2"}})),
        ("tool_result", json.dumps({"tool_result": {"toolUseId": "t3"}})),
        ("done", "{}"),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=stream)

    _mock_http(monkeypatch, handler)
    result = await run_agent_headless(
        user_id="user-1", prompt="ping", auth=StaticBearerAuth("t"), invocations_base_url="http://localhost:8001",
        governance=GovernanceFloor(audit=RecordingAudit()), trigger="schedule",
    )
    assert (result.write_count, result.unclassified_count) == (1, 1)
