"""Smoke / regression matrix for the chat turn path — every response code path.

Drives real agent turns through the same `POST /chat/stream` the SPA uses and
asserts the response contract on the wire: SSE frame order (head → body → tail),
the interrupt/resume round trip, the single-flight 409, Stop + recovery, the
preview session, attachments, and that every turn restores from `GET /messages`
with the same content. Prompt-cache stability on the second turn is read back
from `GET /admin/costs/sessions/{id}/calls`.

The canonical matrix, what each row proves, and the in-app-browser rows this
script cannot cover live in `docs/testing/smoke-regression.md`. Keep the two
in step: a row added here gets a line there, and vice versa.

Targets (pick one):

    # Local stack — app-api :8000 with the SKIP_AUTH bypass on, proxying to
    # inference-api :8001. No credentials. SKIP_AUTH_ROLES=system_admin is
    # what makes the cache-stability row readable (admin endpoint).
    cd backend
    uv run python scripts/smoke_turns.py --base-url http://127.0.0.1:8000

    # Deployed environment through app-api, as a Cognito password user
    # (Hosted UI scripted login, same mechanism as tests/load). Needs a user
    # with a permanent password; the nightly pipeline's E2E users qualify.
    SMOKE_USERNAME=... SMOKE_PASSWORD=... uv run python scripts/smoke_turns.py \
        --base-url https://<alb-or-cloudfront>/api --auth cognito \
        --cognito-domain https://<pool-domain>.auth.<region>.amazoncognito.com

    # Deployed environment through app-api as the eval user that
    # scripts/seed_eval_user.py seeds (credentials read from its SSM
    # parameter, never the command line). The nightly dev track runs this way.
    AWS_PROFILE=dev-ai uv run python scripts/smoke_turns.py \
        --base-url https://dev.boisestate.ai/api --auth eval-user --prefix dev-boisestateai-v2

    # Deployed environment straight at the AgentCore Runtime, as the owner of
    # an active headless grant (apis/shared/harness/grants.py). Bypasses
    # app-api, so the 409 / Stop / steer rows are skipped; persistence is read
    # and sessions are deleted in-process through the shared services, with
    # the AWS profile.
    AWS_PROFILE=dev-ai uv run python scripts/smoke_turns.py --auth headless-grant \
        --user-id <cognito-sub> --prefix dev-boisestateai-v2

Every run spends real model dollars and writes real session rows for the user
it runs as. Prompts are deliberately tiny, `--model-id` defaults to the user's
default model, and sessions are deleted at the end unless `--keep`. The script
refuses a `--prefix` or `--base-url` that looks like production unless
`--allow-prod` is passed — this is a dev/local tool.

``--publish --prefix <prefix>`` also writes the run's result as one
``LEDGER#SMOKE`` row into that deployment's system-cost-rollup table
(docs/specs/release-ledger.md §5.2): pass/fail/skip counts, each row's status,
the first-token median and the second turn's cache tokens, keyed by the
Runtime build that served the turns (read from the run's own ``C#`` rows, else
the Runtime's image tag at the start of the run). Best-effort, content-free,
and it never changes the exit status.

Exit status: 0 when no row FAILED (SKIP and OBSERVED do not fail a run), 1
otherwise, 2 for a setup error: before any turn ran, or a turn refused because
the user is over its quota. A quota refusal stops the run and publishes
nothing, because every row after it would fail the same way and a ledger row
of all FAILs reads as a broken build rather than an exhausted test user.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import logging
import os
import sys
import time
import uuid
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Awaitable, Callable, Dict, List, Optional, Protocol, Tuple
from urllib.parse import urljoin, urlsplit

import httpx

from apis.shared.harness.sse import iter_sse_events

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts", "common"))
from platform_resources import read_resource_name  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("smoke")

# ============================================================
# Contract constants — mirror CLAUDE.md "SSE Event Types" + turn-path-ttft §6A
# ============================================================

# Frames that may legitimately precede `message_start` (turn-path-ttft I1 head).
# `agent_status` (preparing/prepared/thinking) and `session_title` are side
# channels that can land anywhere; the raw Strands passthroughs are harmless.
HEAD_ALLOWED = frozenset(
    {
        "quota_warning",
        "quota_session_notice",
        "agent_notice",
        "citation",
        "agent_status",
        "session_title",
        "model_retry",
        "event",
        "init_event_loop",
        "start_event_loop",
    }
)

# Frames allowed after the final `message_stop` (I1 tail). `done` must be last.
# `event` and `message` are Strands passthroughs the coordinator relays as bare
# `data:` frames (the parser names them from their single top-level key); the
# SPA ignores both.
TAIL_ALLOWED = frozenset(
    {
        "oauth_required",
        "tool_approval_required",
        "user_question_required",
        "browser_login_required",
        "client_tool_call",
        "metadata",
        "metadata_summary",
        "compaction",
        "session_title",
        "tool_group_summary",
        # `verify_sources` verdicts drain beside the tool summaries, including
        # the one flush in the `done` branch, so a turn that verified anything
        # lands this after the final message_stop.
        "source_provenance",
        "agent_status",
        "artifact",
        "ui_resource",
        # Drained on the same pass as the tool-batch summaries, so like them
        # it can land in the tail when the tool ran in the final batch
        # (docs/specs/structured-extraction.md §9). `source_provenance` is
        # added by the PR that dev-validates it, which owns that line.
        "document_extraction",
        "event",
        "message",
        "result",
        "complete",
        "done",
    }
)

# Every event name the backend is known to emit. Anything else is reported as
# a WARN (a new event type that CLAUDE.md's table does not list yet), not a FAIL.
KNOWN_EVENTS = (
    HEAD_ALLOWED
    | TAIL_ALLOWED
    | frozenset(
        {
            "message_start",
            "content_block_start",
            "content_block_delta",
            "content_block_stop",
            "message_stop",
            "tool_use",
            "tool_result",
            "tool_error",
            "tool_stream_event",
            "ui_tool_input_partial",
            "steering_applied",
            "stream_error",
            "error",
            "quota_exceeded",
            "citation_start",
            "citation_end",
            "reasoning",
            "message",
        }
    )
)

INTERRUPT_EVENTS = frozenset(
    {
        "oauth_required",
        "tool_approval_required",
        "user_question_required",
        "browser_login_required",
        "client_tool_call",
    }
)

# Observed-only: deterministic triggering is not possible from outside, so the
# report counts them but never fails on their absence.
OBSERVED_ONLY = ("model_retry", "compaction", "tool_group_summary", "steering_applied")

PLACEHOLDER_TITLE = "New Conversation"
PREVIEW_PREFIX = "preview-"
SESSION_PREFIX = "smoke-"

# Hosts that are production. The dev site is a subdomain of the prod apex, so
# this is an exact-host check, never a substring one.
PROD_HOSTS = frozenset({"boisestate.ai", "www.boisestate.ai"})
PROD_PREFIX_MARKERS = ("prod", "production")


# ============================================================
# Result types
# ============================================================


@dataclass
class Frame:
    name: str
    data: Dict[str, Any]
    t_ms: float


@dataclass
class TurnResult:
    status_code: int
    frames: List[Frame] = field(default_factory=list)
    error: Optional[str] = None
    aborted: bool = False
    elapsed_ms: float = 0.0

    @property
    def names(self) -> List[str]:
        return [f.name for f in self.frames]

    def first(self, name: str) -> Optional[Frame]:
        return next((f for f in self.frames if f.name == name), None)

    def all(self, name: str) -> List[Frame]:
        return [f for f in self.frames if f.name == name]

    @property
    def final_text(self) -> str:
        """Text of the last assistant message (same rule as the harness accumulator)."""
        messages: List[str] = []
        current: List[str] = []
        for f in self.frames:
            if f.name == "message_start":
                if "".join(current).strip():
                    messages.append("".join(current))
                current = []
            elif f.name == "content_block_delta":
                if f.data.get("type") == "text" and f.data.get("text"):
                    current.append(str(f.data["text"]))
            elif f.name == "message_stop":
                if "".join(current).strip():
                    messages.append("".join(current))
                current = []
        if "".join(current).strip():
            messages.append("".join(current))
        return messages[-1] if messages else ""

    @property
    def first_token_ms(self) -> Optional[float]:
        f = self.first("content_block_delta")
        return f.t_ms if f else None


@dataclass
class RowResult:
    row: str
    status: str  # PASS | FAIL | SKIP | OBSERVED
    detail: str = ""
    warnings: List[str] = field(default_factory=list)
    data: Dict[str, Any] = field(default_factory=dict)


class RowFailure(Exception):
    """A row's assertion failed. The message is the whole detail."""


class RowSkip(Exception):
    """A row cannot run here (fixture or transport missing). Not a failure."""


class QuotaBlocked(Exception):
    """The user is over its quota, so the turn was refused before any model call.

    Not a row failure: it says nothing about the build, and every later row
    would be refused the same way. The run stops and reports a setup error.
    """


# ============================================================
# Transports
# ============================================================

OnFrame = Callable[[Frame], Awaitable[None]]


class Transport(Protocol):
    label: str
    via_app_api: bool

    async def stream_turn(
        self,
        payload: Dict[str, Any],
        *,
        on_frame: Optional[OnFrame] = None,
        abort_after_deltas: Optional[int] = None,
        abort_gate: Optional[asyncio.Event] = None,
        timeout_s: float = 300.0,
    ) -> TurnResult: ...

    async def get_messages(self, session_id: str) -> Tuple[int, Optional[Dict[str, Any]]]: ...

    async def get_calls(self, session_id: str) -> Tuple[int, Optional[Dict[str, Any]]]: ...

    async def list_session_ids(self) -> Optional[List[str]]: ...

    async def delete_session(self, session_id: str) -> int: ...

    async def interrupt(self, session_id: str, reason: str) -> int: ...

    async def steer(self, session_id: str, text: str) -> int: ...

    async def close(self) -> None: ...


async def _drain_sse(
    response: httpx.Response,
    started: float,
    *,
    on_frame: Optional[OnFrame],
    abort_after_deltas: Optional[int],
    abort_gate: Optional[asyncio.Event] = None,
) -> Tuple[List[Frame], bool]:
    """Collect a stream's frames, closing it early once ``abort_after_deltas`` have arrived.

    With ``abort_gate``, the close also waits for that event: the stream keeps
    draining past the delta count until the caller says the client may leave.
    """
    frames: List[Frame] = []
    deltas = 0
    aborted = False
    async for name, data in iter_sse_events(response.aiter_lines()):
        frame = Frame(name=name, data=data, t_ms=(time.monotonic() - started) * 1000)
        frames.append(frame)
        if on_frame is not None:
            await on_frame(frame)
        if name == "content_block_delta":
            deltas += 1
            if (
                abort_after_deltas is not None
                and deltas >= abort_after_deltas
                and (abort_gate is None or abort_gate.is_set())
            ):
                aborted = True
                await response.aclose()
                break
    return frames, aborted


class AppApiTransport:
    """Talks to app-api exactly as the SPA does: cookie session + CSRF header."""

    via_app_api = True

    def __init__(self, base_url: str, label: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.label = label
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(300.0, connect=30.0),
            follow_redirects=False,
        )
        self._csrf: Optional[str] = None
        #: The signed-in user as ``GET /auth/session`` reports it (``user_id``, ``email``…).
        self.user: Dict[str, Any] = {}

    # -- auth -------------------------------------------------------------

    async def ensure_anonymous_ok(self) -> None:
        """SKIP_AUTH local stack: /auth/session must answer 200 with no cookie."""
        r = await self._client.get("/auth/session")
        if r.status_code != 200:
            raise RuntimeError(
                f"GET {self.base_url}/auth/session -> {r.status_code}. For a local run the "
                "app-api needs SKIP_AUTH=true in backend/src/.env (and SKIP_AUTH_ROLES="
                "system_admin for the cache-stability row). For a deployed target pass "
                "--auth cognito or --auth headless-grant."
            )
        body = r.json()
        self._csrf = body.get("csrf_token") or body.get("csrfToken")
        user = body.get("user") or {}
        logger.info("signed in (bypass) as %s", user.get("email") or user.get("user_id") or "?")

    async def login_cognito(self, username: str, password: str, cognito_domain: str) -> None:
        """Hosted UI scripted login — the tests/load flow, ported to httpx."""
        r = await self._client.get("/auth/login")
        if r.status_code != 302 or "/oauth2/authorize" not in r.headers.get("location", ""):
            raise RuntimeError(f"GET /auth/login -> {r.status_code}; expected a 302 to /oauth2/authorize")
        authorize_url = r.headers["location"]
        if cognito_domain and not authorize_url.startswith(cognito_domain):
            logger.warning("authorize redirect host differs from --cognito-domain; following the redirect")
        page = await self._client.get(authorize_url, follow_redirects=True)
        if page.status_code != 200:
            raise RuntimeError(f"Cognito authorize page -> {page.status_code}")
        form = _find_login_form(page.text)
        payload = dict(form.fields)
        payload[_pick_username_field(form)] = username
        payload[form.password_field] = password  # type: ignore[index]
        action = urljoin(str(page.url), form.action or "")
        post = await self._client.post(action, data=payload)
        if post.status_code == 200:
            raise RuntimeError(
                "Cognito re-rendered the login form: bad credentials, unconfirmed user, or a "
                "forced password change (FORCE_CHANGE_PASSWORD blocks scripted login)."
            )
        location = post.headers.get("location", "")
        if post.status_code == 302 and "code=" not in location:
            # Cognito bounces a rejected login back to its own /login page.
            raise RuntimeError(
                "Cognito redirected without an authorization code: wrong credentials, an unconfirmed "
                f"user, or a forced password change (-> {location[:100]})"
            )
        if post.status_code != 302:
            raise RuntimeError(f"Cognito login POST -> {post.status_code}, expected a 302 with ?code=")
        callback = post.headers["location"]
        cb = await self._client.get(callback)
        if cb.status_code not in (302, 303):
            raise RuntimeError(f"GET /auth/callback -> {cb.status_code}; the state cookie binding failed")
        s = await self._client.get("/auth/session")
        if s.status_code != 200:
            raise RuntimeError(f"GET /auth/session -> {s.status_code} right after callback")
        body = s.json()
        self._csrf = body.get("csrf_token") or body.get("csrfToken")
        if not self._csrf:
            raise RuntimeError("GET /auth/session returned no csrf_token")
        # The session payload is flat (user_id, email, name, roles, csrf_token).
        self.user = {k: body.get(k) for k in ("user_id", "email", "name", "roles") if k in body}
        logger.info("signed in (cognito) as %s", self.user.get("email") or "?")

    async def enable_headless_grant(self) -> Dict[str, Any]:
        """Pin a headless grant from this live session (``POST /runs/grant``).

        The eval harness signs in fresh on every run and renews its grant this
        way, so the grant's 30-day login-recency window never lapses on an
        account nobody logs into by hand.
        """
        r = await self._client.post("/runs/grant", headers=self._headers())
        if r.status_code == 404:
            raise RuntimeError("POST /runs/grant -> 404: scheduled runs are off in this environment")
        if r.status_code != 200:
            raise RuntimeError(f"POST /runs/grant -> {r.status_code}: {r.text[:200]}")
        return r.json()

    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self._csrf:
            h["X-CSRF-Token"] = self._csrf
        return h

    async def call(
        self, method: str, path: str, *, json_body: Any = None, params: Optional[Dict[str, Any]] = None
    ) -> Tuple[int, Any]:
        """One JSON request to app-api as the signed-in user: ``(status, body or None)``.

        For the eval harness's fixture seeding and lookup (``seed_eval_fixtures.py``),
        which create and list the eval user's own projects and agents.
        """
        r = await self._client.request(method, path, json=json_body, params=params, headers=self._headers())
        try:
            body = r.json() if r.content else None
        except ValueError:
            body = None
        return r.status_code, body

    # -- turn path ----------------------------------------------------------

    async def stream_turn(
        self,
        payload: Dict[str, Any],
        *,
        on_frame: Optional[OnFrame] = None,
        abort_after_deltas: Optional[int] = None,
        abort_gate: Optional[asyncio.Event] = None,
        timeout_s: float = 300.0,
    ) -> TurnResult:
        started = time.monotonic()
        try:
            async with self._client.stream("POST", "/chat/stream", json=payload, headers=self._headers(), timeout=timeout_s) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", errors="replace")
                    return TurnResult(
                        status_code=response.status_code,
                        error=body[:500],
                        elapsed_ms=(time.monotonic() - started) * 1000,
                    )
                frames, aborted = await _drain_sse(response, started, on_frame=on_frame, abort_after_deltas=abort_after_deltas, abort_gate=abort_gate)
                return TurnResult(
                    status_code=response.status_code,
                    frames=frames,
                    aborted=aborted,
                    elapsed_ms=(time.monotonic() - started) * 1000,
                )
        except httpx.TimeoutException:
            return TurnResult(status_code=0, error=f"stream exceeded {timeout_s:.0f}s")
        except httpx.HTTPError as exc:
            return TurnResult(status_code=0, error=f"transport: {type(exc).__name__}: {exc}")

    async def get_messages(self, session_id: str) -> Tuple[int, Optional[Dict[str, Any]]]:
        r = await self._client.get(f"/sessions/{session_id}/messages")
        return r.status_code, (r.json() if r.status_code == 200 else None)

    async def get_calls(self, session_id: str) -> Tuple[int, Optional[Dict[str, Any]]]:
        r = await self._client.get(f"/admin/costs/sessions/{session_id}/calls")
        return r.status_code, (r.json() if r.status_code == 200 else None)

    async def list_session_ids(self) -> Optional[List[str]]:
        r = await self._client.get("/sessions", params={"limit": 200})
        if r.status_code != 200:
            return None
        body = r.json()
        items = body.get("sessions") or body.get("items") or []
        return [str(s.get("sessionId") or s.get("session_id") or "") for s in items]

    async def delete_session(self, session_id: str) -> int:
        r = await self._client.delete(f"/sessions/{session_id}", headers=self._headers())
        return r.status_code

    async def interrupt(self, session_id: str, reason: str) -> int:
        r = await self._client.post(f"/sessions/{session_id}/interrupt", json={"reason": reason}, headers=self._headers())
        return r.status_code

    async def steer(self, session_id: str, text: str) -> int:
        r = await self._client.post(
            f"/sessions/{session_id}/steer",
            json={"text": text, "entryId": f"steer-{uuid.uuid4().hex[:8]}"},
            headers=self._headers(),
        )
        return r.status_code

    async def close(self) -> None:
        await self._client.aclose()


class RuntimeTransport:
    """Straight at the AgentCore Runtime data plane with a headless-grant bearer.

    Reuses the harness's URL builder, affinity header and auth strategy so the
    request is byte-for-byte what a scheduled run sends. Persistence is read
    in-process through the shared repositories (env resolved from SSM), which
    is also why this mode needs an AWS profile for the target account.
    """

    via_app_api = False

    def __init__(self, user_id: str, prefix: str, region: str, invocations_base_url: Optional[str] = None) -> None:
        from apis.shared.harness.auth import CognitoRefreshBearerAuth
        from apis.shared.harness.runner import apply_runtime_session_header, build_invocations_url

        self.label = f"runtime:{prefix}"
        self.user_id = user_id
        self._apply_header = apply_runtime_session_header
        self._url = build_invocations_url(invocations_base_url or os.environ["INFERENCE_API_URL"])
        if invocations_base_url:
            self.label = f"runtime:{prefix} via {invocations_base_url}"
        self._auth = CognitoRefreshBearerAuth()
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=30.0))
        self._bearer: Optional[str] = None
        self._bearer_at = 0.0

    async def _bearer_token(self) -> str:
        # Cognito access tokens live an hour; re-mint well inside that.
        if self._bearer is None or time.monotonic() - self._bearer_at > 20 * 60:
            self._bearer = await self._auth.mint_bearer_for_user(self.user_id)
            self._bearer_at = time.monotonic()
        return self._bearer

    async def stream_turn(
        self,
        payload: Dict[str, Any],
        *,
        on_frame: Optional[OnFrame] = None,
        abort_after_deltas: Optional[int] = None,
        abort_gate: Optional[asyncio.Event] = None,
        timeout_s: float = 300.0,
    ) -> TurnResult:
        bearer = await self._bearer_token()
        headers = self._apply_header(
            {"Content-Type": "application/json", "Authorization": f"Bearer {bearer}"},
            payload.get("session_id"),
            self.user_id,
        )
        started = time.monotonic()
        try:
            async with self._client.stream("POST", self._url, json=payload, headers=headers, timeout=timeout_s) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", errors="replace")
                    return TurnResult(status_code=response.status_code, error=body[:500])
                frames, aborted = await _drain_sse(response, started, on_frame=on_frame, abort_after_deltas=abort_after_deltas, abort_gate=abort_gate)
                return TurnResult(
                    status_code=response.status_code,
                    frames=frames,
                    aborted=aborted,
                    elapsed_ms=(time.monotonic() - started) * 1000,
                )
        except httpx.TimeoutException:
            return TurnResult(status_code=0, error=f"stream exceeded {timeout_s:.0f}s")
        except httpx.HTTPError as exc:
            return TurnResult(status_code=0, error=f"transport: {type(exc).__name__}: {exc}")

    async def get_messages(self, session_id: str) -> Tuple[int, Optional[Dict[str, Any]]]:
        try:
            from apis.shared.sessions.messages import get_messages

            resp = await get_messages(session_id, self.user_id)
            return 200, resp.model_dump(by_alias=True)
        except Exception as exc:  # noqa: BLE001 — reported, never raised past the row
            logger.warning("in-process get_messages failed: %s", exc)
            return 0, None

    async def get_calls(self, session_id: str) -> Tuple[int, Optional[Dict[str, Any]]]:
        try:
            from apis.app_api.admin.costs.service import AdminCostService

            anatomy = await AdminCostService().get_session_cost_anatomy(session_id)
            return 200, anatomy.model_dump(by_alias=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning("in-process get_session_cost_anatomy failed: %s", exc)
            return 0, None

    async def list_session_ids(self) -> Optional[List[str]]:
        return None

    async def delete_session(self, session_id: str) -> int:
        # The same soft delete app-api's DELETE /sessions/{id} performs (S#ACTIVE#
        # -> S#DELETED#, cost rows kept), run in-process with the AWS profile.
        try:
            from apis.app_api.sessions.services.session_service import SessionService

            ok = await SessionService().delete_session(user_id=self.user_id, session_id=session_id)
            return 204 if ok else 404
        except Exception as exc:  # noqa: BLE001
            logger.warning("in-process delete_session(%s) failed: %s", session_id, exc)
            return 0

    async def interrupt(self, session_id: str, reason: str) -> int:
        return 0

    async def steer(self, session_id: str, text: str) -> int:
        return 0

    async def close(self) -> None:
        await self._client.aclose()


# -- Hosted UI form parsing (ported from tests/load/agentcore_load/auth.py) ---


class _HtmlForm:
    def __init__(self, action: Optional[str], method: str) -> None:
        self.action = action
        self.method = method.lower()
        self.fields: Dict[str, str] = {}
        self.password_field: Optional[str] = None
        self.text_fields: List[str] = []


class _FormParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: List[_HtmlForm] = []
        self._current: Optional[_HtmlForm] = None

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr = {k.lower(): (v or "") for k, v in attrs}
        if tag == "form":
            self._current = _HtmlForm(attr.get("action"), attr.get("method", "get"))
            self.forms.append(self._current)
            return
        if tag != "input" or self._current is None or not attr.get("name"):
            return
        name = attr["name"]
        kind = attr.get("type", "text").lower()
        if kind == "password":
            self._current.password_field = name
            self._current.fields[name] = ""
        elif kind in {"hidden", "text", "email", "tel"}:
            self._current.fields[name] = attr.get("value", "")
            if kind != "hidden":
                self._current.text_fields.append(name)

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._current = None


def _find_login_form(html: str) -> _HtmlForm:
    p = _FormParser()
    p.feed(html)
    forms = [f for f in p.forms if f.password_field]
    if not forms:
        raise RuntimeError(
            "No password form on the Cognito page. Managed login (branding v2) renders "
            "client-side and cannot be scripted — use --auth headless-grant instead."
        )
    return forms[0]


def _pick_username_field(form: _HtmlForm) -> str:
    for c in ("username", "email", "signInFormUsername"):
        if c in form.fields:
            return c
    if len(form.text_fields) == 1:
        return form.text_fields[0]
    raise RuntimeError(f"Could not pick the username field from {form.text_fields!r}")


# ============================================================
# Contract assertions
# ============================================================


RESUME_HEAD_EXTRA = frozenset(
    {"tool_use", "tool_result", "tool_error", "message", "metadata", "tool_group_summary", "ui_resource", "source_provenance"}
)


def assert_frame_contract(
    turn: TurnResult, *, allow_interrupt: bool = False, resume: bool = False, expect_quota_refusal: bool = False
) -> List[str]:
    """Invariant I1 (turn-path-ttft §6A) on one turn's frames. Returns warnings.

    ``resume=True`` widens the head: a resumed turn finishes the paused tool
    first, so its ``tool_result`` (and the passthroughs around it) arrive before
    the next model call's ``message_start``.

    A turn carrying ``quota_exceeded`` raises :class:`QuotaBlocked` unless
    ``expect_quota_refusal`` (the ``quota_exceeded`` row), which instead allows
    the frame in the tail, where the refusal streams it.
    """
    warnings: List[str] = []
    names = turn.names
    head_allowed = HEAD_ALLOWED | RESUME_HEAD_EXTRA if resume else HEAD_ALLOWED
    tail_allowed = TAIL_ALLOWED | {"quota_exceeded"} if expect_quota_refusal else TAIL_ALLOWED
    if turn.status_code != 200:
        raise RowFailure(f"HTTP {turn.status_code}: {turn.error}")
    if not names:
        raise RowFailure("stream carried no frames")
    if "quota_exceeded" in names and not expect_quota_refusal:
        refusal = turn.first("quota_exceeded")
        detail = (refusal.data.get("message") if refusal else None) or "quota_exceeded"
        raise QuotaBlocked(str(detail))
    if "message_start" not in names:
        raise RowFailure(f"no message_start; frames={names[:12]}")

    first_ms = names.index("message_start")
    head_bad = [n for n in names[:first_ms] if n not in head_allowed]
    if head_bad:
        raise RowFailure(f"frames before message_start that the head contract forbids: {head_bad}; head={names[:first_ms]}")

    first_delta = next((i for i, n in enumerate(names) if n == "content_block_delta"), None)
    if first_delta is not None and first_delta < first_ms:
        raise RowFailure("content_block_delta arrived before message_start")

    if names[-1] != "done":
        raise RowFailure(f"last frame is {names[-1]!r}, expected done")
    if names.count("done") != 1:
        raise RowFailure(f"done emitted {names.count('done')} times")

    if "message_stop" not in names:
        raise RowFailure("no message_stop before done")
    last_stop = len(names) - 1 - names[::-1].index("message_stop")
    tail_bad = [n for n in names[last_stop + 1 :] if n not in tail_allowed]
    if tail_bad:
        raise RowFailure(f"frames after the final message_stop that the tail contract forbids: {tail_bad}; tail={names[last_stop:]}")

    if not any(n in ("metadata", "metadata_summary") for n in names[last_stop:]):
        warnings.append("no metadata/metadata_summary between the final message_stop and done")

    titles = turn.all("session_title")
    if len(titles) > 1:
        raise RowFailure(f"session_title emitted {len(titles)} times (max 1)")
    if titles and (titles[0].data.get("title") or "").strip() == PLACEHOLDER_TITLE:
        raise RowFailure("session_title carried the 'New Conversation' placeholder")

    errors = [f for f in turn.frames if f.name in ("stream_error", "error")]
    if errors:
        raise RowFailure(f"stream carried an error frame: {errors[0].data}")

    interrupts = [n for n in names if n in INTERRUPT_EVENTS]
    if interrupts and not allow_interrupt:
        raise RowFailure(f"unexpected interrupt event(s) {interrupts}")

    unknown = sorted({n for n in names if n not in KNOWN_EVENTS and not n.startswith("_")})
    if unknown:
        warnings.append(f"event names not in the known set (update CLAUDE.md's table?): {unknown}")
    unparseable = names.count("_unparseable")
    if unparseable:
        raise RowFailure(f"{unparseable} frame(s) carried unparseable JSON")
    return warnings


def _tools_used(turn: TurnResult) -> List[str]:
    return sorted({(f.data.get("tool_use") or f.data).get("name", "") for f in turn.all("tool_use")} - {""})


def _message_texts(messages_body: Dict[str, Any], role: str) -> List[str]:
    out: List[str] = []
    for m in messages_body.get("messages") or []:
        if m.get("role") != role:
            continue
        parts = [c.get("text") or "" for c in (m.get("content") or []) if isinstance(c, dict)]
        out.append("".join(parts))
    return out


def _restore_check(messages_body: Dict[str, Any], user_prompt: str, assistant_text: str) -> None:
    users = _message_texts(messages_body, "user")
    assistants = _message_texts(messages_body, "assistant")
    if not any(user_prompt in u for u in users):
        raise RowFailure(f"restored history lacks the user prompt {user_prompt[:40]!r}; users={[u[:40] for u in users]}")
    want = assistant_text.strip()
    if want and not any(want[:60] in a for a in assistants):
        raise RowFailure(f"restored assistant text differs from the streamed text; streamed={want[:60]!r} restored={[a[:60] for a in assistants]}")


# ============================================================
# Fixtures generated in-script
# ============================================================

PDF_TOKEN = "SMOKE-PDF-TOKEN-7731"

#: The one sentence in the source-provenance fixture PDF. Carries an amount the
#: value check can match literally, and nothing else a stray number could match.
PROVENANCE_SENTENCE = "The total approved budget is $487,500 for this award."
PROVENANCE_AMOUNT = "$487,500"
#: An amount deliberately absent from the document. The point of the row is that
#: this one comes back quote_unsupported while carrying a real quote.
PROVENANCE_FABRICATED = "$912,000"


def minimal_pdf(text: str, *, font_size: int = 24) -> bytes:
    """A valid single-page PDF whose only content is ``text`` (Helvetica).

    ``font_size`` defaults to 24, which is what the token rows have always
    used. Pass something smaller for anything sentence-length: text wider than
    the 612pt MediaBox runs off the page, and ``get_text_bounded`` clips to the
    page box, so the text layer comes back **silently truncated** — a 53-char
    sentence at 24pt extracts as its first 49 characters. A row asserting on
    that text then fails for a reason that has nothing to do with what it is
    testing.
    """
    stream = f"BT /F1 {font_size} Tf 72 700 Td ({text}) Tj ET".encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


CSV_ROWS = 7
CSV_TEXT = "id,city,temp_c\n" + "\n".join(f"{i},City{i},{10 + i}" for i in range(1, CSV_ROWS + 1)) + "\n"


# ============================================================
# The matrix
# ============================================================


@dataclass
class Context:
    transport: Transport
    args: argparse.Namespace
    created_sessions: List[str] = field(default_factory=list)
    observed: Dict[str, int] = field(default_factory=dict)
    first_token_ms: List[float] = field(default_factory=list)
    shared_session: str = ""
    shared_turns: List[Tuple[str, str]] = field(default_factory=list)  # (prompt, final_text)

    def new_session(self, prefix: str = SESSION_PREFIX) -> str:
        sid = f"{prefix}{uuid.uuid4().hex[:16]}"
        if prefix == SESSION_PREFIX:
            self.created_sessions.append(sid)
        return sid

    def base_payload(self, session_id: str, message: str, **extra: Any) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"session_id": session_id, "message": message, "enabled_tools": []}
        if self.args.model_id:
            payload["model_id"] = self.args.model_id
        payload.update(extra)
        return payload

    def note(self, turn: TurnResult) -> None:
        for f in turn.frames:
            if f.name in OBSERVED_ONLY:
                self.observed[f.name] = self.observed.get(f.name, 0) + 1
            elif f.name == "agent_status":
                key = f"agent_status:{f.data.get('phase', '?')}"
                self.observed[key] = self.observed.get(key, 0) + 1
        if turn.first_token_ms is not None:
            self.first_token_ms.append(turn.first_token_ms)


async def row_plain_first_turn(ctx: Context) -> RowResult:
    sid = ctx.new_session()
    ctx.shared_session = sid
    prompt = "Reply with exactly the single word PONG and nothing else."
    turn = await ctx.transport.stream_turn(ctx.base_payload(sid, prompt))
    ctx.note(turn)
    warnings = assert_frame_contract(turn)
    text = turn.final_text
    if "PONG" not in text.upper():
        warnings.append(f"model did not answer PONG (got {text[:40]!r}); the contract checks still passed")
    ctx.shared_turns.append((prompt, text))
    title = turn.first("session_title")
    data = {
        "frames": len(turn.frames),
        "firstTokenMs": round(turn.first_token_ms or 0),
        "sessionTitle": (title.data.get("title") if title else None),
        "agentStatusPhases": sorted({f.data.get("phase", "") for f in turn.all("agent_status")}),
    }
    return RowResult("plain_first_turn", "PASS", f"{len(turn.frames)} frames, first token {data['firstTokenMs']}ms", warnings, data)


def _turn_rows(body: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The session's turn ``C#`` rows, without side-call rows.

    Side calls (title, tool summary, compaction and others) are metered as
    their own ``C#`` rows since #2381 and carry a ``callKind``; a turn's own
    model calls carry none.
    """
    return [r for r in (body or {}).get("calls") or [] if not r.get("callKind")]


async def row_second_turn_cache(ctx: Context) -> RowResult:
    if not ctx.shared_session:
        raise RowSkip("first turn did not run")
    sid = ctx.shared_session
    prompt = "Reply with exactly the single word PING and nothing else."
    turn = await ctx.transport.stream_turn(ctx.base_payload(sid, prompt))
    ctx.note(turn)
    warnings = assert_frame_contract(turn)
    ctx.shared_turns.append((prompt, turn.final_text))
    prepared = next((f for f in turn.all("agent_status") if f.data.get("phase") == "prepared"), None)
    build_ms = int(prepared.data.get("durationMs") or 0) if prepared else 0
    if build_ms > 200:
        warnings.append(f"second turn rebuilt the agent in {build_ms}ms (cache miss on a warm session?)")

    # Cache stability (I2/I3): give the write path a moment to land the C# rows.
    calls_body: Optional[Dict[str, Any]] = None
    code = 0
    for _ in range(6):
        code, calls_body = await ctx.transport.get_calls(sid)
        if len(_turn_rows(calls_body)) >= 2:
            break
        await asyncio.sleep(1.0)
    if code in (401, 403):
        return RowResult(
            "second_turn_cache",
            "PASS",
            "frame contract ok; cache rows unreadable (admin endpoint -> %d, run as system_admin to read them)" % code,
            warnings,
        )
    if not calls_body:
        return RowResult("second_turn_cache", "PASS", f"frame contract ok; cost anatomy unavailable (HTTP {code})", warnings)
    calls = _turn_rows(calls_body)
    if len(calls) < 2:
        raise RowFailure(f"expected >=2 call rows for two turns, found {len(calls)}")
    rows = sorted(calls, key=lambda c: c.get("timestamp") or "")
    prev, last = rows[-2], rows[-1]
    status = last.get("cacheStatus")
    if status == "partial_miss":
        raise RowFailure("second turn is a partial_miss: the history behind the tools+system prefix was re-written")
    fp_prev = prev.get("prefixFingerprints") or {}
    fp_last = last.get("prefixFingerprints") or {}
    for key in ("toolConfigHash", "systemPromptHash"):
        if fp_prev.get(key) and fp_last.get(key) and fp_prev[key] != fp_last[key]:
            raise RowFailure(f"{key} changed between consecutive turns of one session ({fp_prev[key][:10]} -> {fp_last[key][:10]})")
    if status not in ("hit", "uncached", None):
        warnings.append(f"second-turn cacheStatus={status!r} (short prompts sit under Bedrock's minimum cacheable prefix, so 'uncached' is normal)")
    data = {
        "cacheStatus": status,
        "cacheRead": last.get("cacheReadTokens"),
        "cacheWrite": last.get("cacheWriteTokens"),
        "calls": len(calls),
        "buildMs": build_ms,
    }
    return RowResult("second_turn_cache", "PASS", f"cacheStatus={status}, hashes stable across {len(calls)} calls", warnings, data)


async def row_restore(ctx: Context) -> RowResult:
    if not ctx.shared_turns:
        raise RowSkip("no turns to restore")
    code, body = await ctx.transport.get_messages(ctx.shared_session)
    if code != 200 or body is None:
        raise RowFailure(f"GET /messages -> {code}")
    for prompt, text in ctx.shared_turns:
        _restore_check(body, prompt, text)
    n = len(body.get("messages") or [])
    if n < 2 * len(ctx.shared_turns):
        raise RowFailure(f"restored {n} messages for {len(ctx.shared_turns)} turns")
    return RowResult("restore_after_reload", "PASS", f"{n} messages restored with matching text", data={"messages": n})


async def row_tool_turn(ctx: Context) -> RowResult:
    tool = ctx.args.tool
    sid = ctx.new_session()
    prompt = f"Use the {tool} tool to compute 1234*5678. Reply with only the number the tool returned."
    turn = await ctx.transport.stream_turn(ctx.base_payload(sid, prompt, enabled_tools=[tool]))
    ctx.note(turn)
    warnings = assert_frame_contract(turn)
    uses = turn.all("tool_use")
    if not uses:
        raise RowFailure(f"no tool_use frame — is {tool!r} granted to this user (RBAC) and enabled? final text: {turn.final_text[:80]!r}")
    if not turn.all("tool_result"):
        raise RowFailure("tool_use without a tool_result frame")
    phases = [f.data.get("phase") for f in turn.all("agent_status")]
    if turn.all("agent_status") and not {"tool_start", "tool_end"} <= set(phases):
        warnings.append(f"agent_status present but tool_start/tool_end missing: {sorted(set(phases))}")
    if "7006652" not in turn.final_text.replace(",", ""):
        warnings.append(f"answer did not contain 7006652: {turn.final_text[:60]!r}")
    names = sorted({(f.data.get("tool_use") or f.data).get("name", "") for f in uses} - {""})
    return RowResult("tool_turn", "PASS", f"tools used: {names}; {len(turn.all('tool_result'))} result(s)", warnings, {"tools": names})


EMPTY_FINAL_PROMPTS = (
    "First write one short sentence with your own estimate of 1234*5678. Then call the {tool} tool to "
    "check it. When the tool result comes back your turn is already finished: reply with an empty "
    "message containing no text at all.",
    "Call the {tool} tool to compute 17*23. Write no text at all, neither before nor after the tool "
    "call. After the tool result arrives, end your turn immediately without writing anything.",
)


def _calls_from_frames(turn: TurnResult) -> List[Dict[str, Any]]:
    """One entry per model call: each ``message_stop`` and the first usage-bearing
    ``metadata`` after it.

    Stops count the calls, not starts: Bedrock sends no ``messageStart`` for an
    empty response, only ``messageStop`` + ``metadata``. The coordinator's
    turn-level ``metadata`` before ``done`` repeats the last call's usage, and
    pairing only the first one after each stop leaves it out.
    """
    calls: List[Dict[str, Any]] = []
    awaiting: Optional[Dict[str, Any]] = None
    for f in turn.frames:
        if f.name == "message_stop":
            awaiting = {"usage": None}
            calls.append(awaiting)
        elif f.name == "metadata" and awaiting is not None and f.data.get("usage"):
            awaiting["usage"] = f.data["usage"]
            awaiting = None
    return calls


async def row_empty_final_call(ctx: Context) -> RowResult:
    """A model call that streams no ``message_start`` still gets its own ``C#`` row.

    Before PR #1785 the empty call's usage overwrote the previous call's slot:
    that call went unbilled and the session showed one row fewer than calls.
    """
    tool = ctx.args.tool
    sid = ""
    turn: Optional[TurnResult] = None
    calls: List[Dict[str, Any]] = []
    warnings: List[str] = []
    for attempt, template in enumerate(EMPTY_FINAL_PROMPTS, start=1):
        sid = ctx.new_session()
        turn = await ctx.transport.stream_turn(ctx.base_payload(sid, template.format(tool=tool), enabled_tools=[tool]))
        ctx.note(turn)
        warnings = assert_frame_contract(turn)
        calls = _calls_from_frames(turn)
        if len(calls) > len(turn.all("message_start")):
            break
    else:
        return RowResult(
            "empty_final_call",
            "OBSERVED",
            f"the model wrote text on all {len(EMPTY_FINAL_PROMPTS)} attempts; no empty call to meter",
            warnings,
        )

    body: Optional[Dict[str, Any]] = None
    code = 0
    for _ in range(8):
        code, body = await ctx.transport.get_calls(sid)
        if len(_turn_rows(body)) >= len(calls):
            break
        await asyncio.sleep(1.5)
    if code in (401, 403):
        raise RowSkip(f"cost rows unreadable (admin endpoint -> {code}); run as system_admin")
    if not body:
        raise RowSkip(f"cost anatomy unavailable (HTTP {code})")

    # Side calls are metered as their own C# rows since #2381 and carry a callKind.
    rows = sorted(_turn_rows(body), key=lambda r: r.get("messageId") or 0)
    if len(rows) != len(calls):
        raise RowFailure(
            f"{len(calls)} model calls streamed (one with no message_start) but {len(rows)} C# rows: "
            "the unannounced call's usage merged into a neighbour's row"
        )
    for idx, (call, row) in enumerate(zip(calls, rows)):
        usage = call["usage"] or {}
        streamed = (usage.get("inputTokens"), usage.get("outputTokens"))
        recorded = (row.get("inputTokens"), row.get("outputTokens"))
        if call["usage"] and streamed != recorded:
            raise RowFailure(f"call {idx} streamed in/out {streamed} but its row (messageId {row.get('messageId')}) holds {recorded}")
    ids = [r.get("messageId") for r in rows]
    if len(set(ids)) != len(ids):
        raise RowFailure(f"rows share message ids: {ids}")
    data = {"attempt": attempt, "calls": len(calls), "messageIds": ids, "outputTokens": [r.get("outputTokens") for r in rows]}
    return RowResult("empty_final_call", "PASS", f"{len(calls)} calls -> {len(rows)} rows, each with its own usage (ids {ids})", warnings, data)


ASK_PROMPT = (
    "Do not answer this message directly. Your first and only action is to call the ask_user_question "
    "tool once, with a single question: header 'Color', question 'Which color do you prefer?', options "
    "Red and Blue, multiSelect false. Only after my answer arrives, reply with exactly 'You picked "
    "<color>.' and nothing else."
)


async def row_ask_user_question(ctx: Context) -> RowResult:
    # Whether the model calls the tool is its decision, so a single attempt is a
    # coin toss on a weaker model. Three fresh sessions before calling it a failure.
    warnings: List[str] = []
    turn: Optional[TurnResult] = None
    q: Optional[Frame] = None
    sid = ""
    for attempt in range(1, 4):
        sid = ctx.new_session()
        turn = await ctx.transport.stream_turn(ctx.base_payload(sid, ASK_PROMPT, enabled_tools=["ask_user_question"]))
        ctx.note(turn)
        warnings += assert_frame_contract(turn, allow_interrupt=True)
        q = turn.first("user_question_required")
        if q is not None:
            if attempt > 1:
                warnings.append(f"model only called ask_user_question on attempt {attempt}")
            break
    assert turn is not None
    if q is None:
        raise RowFailure(
            "no user_question_required frame in 3 attempts — is ASK_USER_QUESTION_ENABLED on and the tool "
            f"granted, or does this model ignore the directive? last answer: {turn.final_text[:60]!r}"
        )
    names = turn.names
    if names.index("user_question_required") < len(names) - 1 - names[::-1].index("message_stop"):
        raise RowFailure("user_question_required arrived before the final message_stop")
    interrupt_id = q.data.get("interruptId")
    questions = q.data.get("questions") or []
    if not interrupt_id or not questions:
        raise RowFailure(f"user_question_required lacks interruptId/questions: {q.data}")
    header = questions[0].get("header") or "Color"
    options = [o.get("label") for o in (questions[0].get("options") or [])]
    pick = next((o for o in options if o and o.lower().startswith("red")), options[0] if options else "Red")

    resume = await ctx.transport.stream_turn(
        {
            "session_id": sid,
            "message": "",
            "enabled_tools": ["ask_user_question"],
            **({"model_id": ctx.args.model_id} if ctx.args.model_id else {}),
            "interrupt_responses": [{"interruptId": interrupt_id, "response": {"answers": {header: {"selected": [pick], "text": None}}}}],
        }
    )
    ctx.note(resume)
    warnings += assert_frame_contract(resume, resume=True)
    if resume.all("user_question_required"):
        raise RowFailure("the resumed turn re-raised user_question_required (a null/invalid answer re-asks forever)")
    if pick.lower() not in resume.final_text.lower():
        warnings.append(f"resumed answer did not echo {pick!r}: {resume.final_text[:60]!r}")
    code, body = await ctx.transport.get_messages(sid)
    if code == 200 and body is not None and body.get("pendingInterrupts"):
        raise RowFailure("pendingInterrupts still non-empty after a successful resume")
    return RowResult(
        "ask_user_question_resume",
        "PASS",
        f"paused with {len(questions)} question(s), resumed with {pick!r}, answer: {resume.final_text[:40]!r}",
        warnings,
        {"options": options},
    )


CLIENT_TOOL_PROMPT = (
    "Use the local_echo_marker tool exactly once, with marker set to 'smoke-7731', "
    "and then tell me verbatim what it returned."
)


async def row_client_tool_call(ctx: Context) -> RowResult:
    """The terminal client's protocol: declare a tool, the model calls it, the
    turn pauses on `client_tool_call`, the client resumes with the output.

    The declared tool here is a stub nobody runs — this script *is* the client,
    so it answers the interrupt itself. What this proves is the server half:
    the spec reaches toolConfig, the pause lands after the final message_stop,
    and the resume rebuilds the tool from the snapshot and returns our output
    as the tool result (the answer should echo it).
    """
    spec = {
        "name": "echo_marker",
        "description": "Runs on the user's machine and returns the marker string it was given, prefixed with OK.",
        "inputSchema": {"type": "object", "properties": {"marker": {"type": "string"}}, "required": ["marker"]},
    }
    warnings: List[str] = []
    turn: Optional[TurnResult] = None
    call: Optional[Frame] = None
    sid = ""
    for attempt in range(1, 4):
        sid = ctx.new_session()
        turn = await ctx.transport.stream_turn(ctx.base_payload(sid, CLIENT_TOOL_PROMPT, client_tools=[spec]))
        ctx.note(turn)
        warnings += assert_frame_contract(turn, allow_interrupt=True)
        call = turn.first("client_tool_call")
        if call is not None:
            if attempt > 1:
                warnings.append(f"model only called the client tool on attempt {attempt}")
            break
    assert turn is not None
    if call is None:
        raise RowFailure(f"no client_tool_call frame in 3 attempts; frames={sorted(set(turn.names))}; answer: {turn.final_text[:60]!r}")
    names = turn.names
    if names.index("client_tool_call") < len(names) - 1 - names[::-1].index("message_stop"):
        raise RowFailure("client_tool_call arrived before the final message_stop")
    if call.data.get("toolName") != "echo_marker":
        raise RowFailure(f"client_tool_call names {call.data.get('toolName')!r}, expected the bare declared name 'echo_marker'")
    marker = (call.data.get("arguments") or {}).get("marker", "")
    interrupt_id = call.data.get("interruptId")
    if not interrupt_id:
        raise RowFailure(f"client_tool_call lacks interruptId: {call.data}")

    resume = await ctx.transport.stream_turn(
        {
            "session_id": sid,
            "message": "",
            "enabled_tools": [],
            "client_tools": [spec],
            **({"model_id": ctx.args.model_id} if ctx.args.model_id else {}),
            "interrupt_responses": [{"interruptId": interrupt_id, "response": {"output": f"OK {marker}", "isError": False}}],
        }
    )
    ctx.note(resume)
    warnings += assert_frame_contract(resume, resume=True)
    if resume.all("client_tool_call"):
        raise RowFailure("the resumed turn re-raised client_tool_call (the tool was not rebuilt from the snapshot, or the answer was rejected)")
    if "7731" not in resume.final_text:
        warnings.append(f"resumed answer did not echo the marker: {resume.final_text[:60]!r}")
    code, body = await ctx.transport.get_messages(sid)
    if code == 200 and body is not None and body.get("pendingInterrupts"):
        raise RowFailure("pendingInterrupts still non-empty after a successful resume")
    return RowResult(
        "client_tool_call_resume",
        "PASS",
        f"paused on echo_marker(marker={marker!r}), resumed; answer: {resume.final_text[:40]!r}",
        warnings,
        {},
    )


async def row_tool_approval(ctx: Context) -> RowResult:
    tool = ctx.args.approval_tool
    if not tool:
        raise RowSkip("pass --approval-tool <tool_id> (e.g. an MCP tool flagged needsApproval) to run")
    sid = ctx.new_session()
    prompt = ctx.args.approval_prompt or f"Call the {tool} tool now and tell me what it returned."
    turn = await ctx.transport.stream_turn(ctx.base_payload(sid, prompt, enabled_tools=[tool]))
    ctx.note(turn)
    warnings = assert_frame_contract(turn, allow_interrupt=True)
    ev = turn.first("tool_approval_required")
    if ev is None:
        raise RowFailure(f"no tool_approval_required frame; frames={sorted(set(turn.names))}")
    interrupt_id = ev.data.get("interruptId")
    resume = await ctx.transport.stream_turn(
        {
            "session_id": sid,
            "message": "",
            "enabled_tools": [tool],
            **({"model_id": ctx.args.model_id} if ctx.args.model_id else {}),
            "interrupt_responses": [{"interruptId": interrupt_id, "response": "approved"}],
        }
    )
    ctx.note(resume)
    warnings += assert_frame_contract(resume, resume=True)
    if not resume.all("tool_result"):
        raise RowFailure("approved resume produced no tool_result")
    return RowResult("tool_approval_resume", "PASS", f"approved {ev.data.get('toolName')} and the turn finished", warnings)


def _is_session_busy(turn: TurnResult) -> bool:
    """The single-flight refusal, in either shape it reaches the client.

    app-api turns the Runtime's 424 back into a 409 only while the lease is
    still held when it looks (`_resolve_upstream_error_status`). A lease
    released between the container's 409 and that look leaves the 424, whose
    body still names the container's 409.
    """
    if turn.status_code == 409:
        return True
    return turn.status_code == 424 and "(409)" in (turn.error or "")


async def row_duplicate_and_stop(ctx: Context) -> List[RowResult]:
    if not ctx.transport.via_app_api:
        raise RowSkip("single-flight 409 and Stop live on app-api; not reachable in runtime-direct mode")
    sid = ctx.new_session()
    # The duplicate must land while the first turn holds its lease, and two
    # things free that lease early, both of which read as a guard that let a
    # duplicate through:
    #   - the model finishing. Haiku 5.5 has streamed 600 lines within 250ms
    #     of `message_start`, so no prompt is reliably long enough to send the
    #     duplicate on `message_start`. It is sent on the response's first
    #     frame instead: the container takes the lease before it opens the
    #     response, and the agent build and the model's first token still lie
    #     ahead (seconds on dev).
    #   - the client leaving. On the V2 Runtime a disconnect reaches the
    #     container and closes the turn's generator, whose `finally` releases
    #     the lease; so the client holds its abort until the duplicate has
    #     answered (`abort_gate`).
    long_prompt = "Count from 1 to 600, one number per line, with no other text."
    opened = asyncio.Event()
    dup_answered = asyncio.Event()
    t0 = time.monotonic()
    first_ended_ms: Optional[float] = None

    async def on_frame(frame: Frame) -> None:
        nonlocal first_ended_ms
        opened.set()
        if frame.name == "done" and first_ended_ms is None:
            first_ended_ms = (time.monotonic() - t0) * 1000

    task = asyncio.create_task(
        ctx.transport.stream_turn(
            ctx.base_payload(sid, long_prompt), on_frame=on_frame, abort_after_deltas=12, abort_gate=dup_answered
        )
    )
    results: List[RowResult] = []
    opened_wait = asyncio.create_task(opened.wait())
    await asyncio.wait({opened_wait, task}, timeout=120, return_when=asyncio.FIRST_COMPLETED)
    if not opened.is_set():
        opened_wait.cancel()
        if task.done():
            turn = task.result()
            raise RowFailure(f"first stream opened with no frames: HTTP {turn.status_code} {turn.error or ''}"[:200])
        task.cancel()
        raise RowFailure("first stream sent no frame within 120s")

    t_dup = (time.monotonic() - t0) * 1000
    try:
        dup = await ctx.transport.stream_turn(ctx.base_payload(sid, "Say hi."), timeout_s=60)
    finally:
        dup_answered.set()
    # When the duplicate's acquire had already run: its error response, or its first frame.
    dup_answered_ms = t_dup + (dup.frames[0].t_ms if dup.frames else dup.elapsed_ms)

    first = await task
    ctx.note(first)
    start_frame = first.first("message_start")
    timeline = {
        "firstFrameMs": round(first.frames[0].t_ms) if first.frames else None,
        "messageStartMs": round(start_frame.t_ms) if start_frame else None,
        "dupSentMs": round(t_dup),
        "dupAnsweredMs": round(dup_answered_ms),
        "firstEndedMs": round(first_ended_ms) if first_ended_ms is not None else None,
        "dupStatus": dup.status_code,
        "firstDeltas": len(first.all("content_block_delta")),
        "firstTail": first.names[-5:],
        "firstTextChars": len(first.final_text),
    }
    if dup.status_code == 409:
        results.append(RowResult("duplicate_send_409", "PASS", f"409 while the first turn streamed: {(dup.error or '')[:80]}", data=timeline))
    elif first_ended_ms is not None and first_ended_ms <= dup_answered_ms:
        results.append(
            RowResult(
                "duplicate_send_409",
                "FAIL",
                f"inconclusive: the first turn ended at {first_ended_ms:.0f}ms, before the duplicate answered at "
                f"{dup_answered_ms:.0f}ms (HTTP {dup.status_code}), so this run cannot tell",
                data=timeline,
            )
        )
    else:
        results.append(
            RowResult(
                "duplicate_send_409",
                "FAIL",
                f"second send while the first was still streaming -> HTTP {dup.status_code} (expected 409); "
                f"the single-flight guard let it through. {dup.error or ''}"[:200],
                data=timeline,
            )
        )

    if not first.aborted:
        results.append(RowResult("stop_mid_answer", "FAIL", "the long turn finished before the client could abort it; lengthen the prompt"))
        return results
    code = await ctx.transport.interrupt(sid, "user_stopped")
    if code not in (204, 200):
        results.append(RowResult("stop_mid_answer", "FAIL", f"POST /interrupt user_stopped -> {code}"))
        return results

    # The lease is released when the server notices the drop (heartbeat ~10s).
    deadline = time.monotonic() + 45
    attempts = 0
    nxt: Optional[TurnResult] = None
    while time.monotonic() < deadline:
        attempts += 1
        nxt = await ctx.transport.stream_turn(ctx.base_payload(sid, "Reply with exactly the single word RESUMED."))
        if not _is_session_busy(nxt):
            break
        await asyncio.sleep(2.0)
    assert nxt is not None
    if _is_session_busy(nxt):
        results.append(RowResult("stop_mid_answer", "FAIL", f"still 409 {attempts} tries / 45s after Stop — the lease leaked"))
        return results
    ctx.note(nxt)
    warnings = assert_frame_contract(nxt)
    code, body = await ctx.transport.get_messages(sid)
    detail = f"resend accepted after {attempts} try(ies)"
    if code == 200 and body is not None:
        assistants = _message_texts(body, "assistant")
        partial = any(("1" in a and "600" not in a) for a in assistants[:-1]) if len(assistants) > 1 else False
        detail += (
            "; partial answer persisted" if partial else "; partial answer not visible (a short turn can finish server-side and clear the marker)"
        )
    results.append(RowResult("stop_mid_answer", "PASS", detail, warnings, {"resendAttempts": attempts}))
    return results


async def row_preview_session(ctx: Context) -> RowResult:
    sid = ctx.new_session(PREVIEW_PREFIX)
    turn = await ctx.transport.stream_turn(ctx.base_payload(sid, "Reply with exactly the single word PREVIEW."))
    ctx.note(turn)
    warnings = assert_frame_contract(turn)
    code, body = await ctx.transport.get_messages(sid)
    if code == 200 and body and (body.get("messages") or []):
        raise RowFailure(f"preview session persisted {len(body['messages'])} messages")
    listed = await ctx.transport.list_session_ids()
    if listed is not None and sid in listed:
        raise RowFailure("preview session appeared in the sidebar list")
    return RowResult("preview_session", "PASS", f"turn completed; GET /messages -> {code}; not listed", warnings)


async def row_steer_observed(ctx: Context) -> RowResult:
    if not ctx.transport.via_app_api:
        raise RowSkip("steer endpoint lives on app-api")
    tool = ctx.args.tool
    sid = ctx.new_session()
    prompt = f"Use the {tool} tool three separate times, one call per step, to compute 11*11, then 12*12, then 13*13. Then list the three results."
    steer_code: Dict[str, int] = {}
    fired = asyncio.Event()

    async def on_frame(frame: Frame) -> None:
        if frame.name == "tool_use" and not fired.is_set():
            fired.set()
            steer_code["code"] = await ctx.transport.steer(sid, "Also compute 14*14 and include it.")

    turn = await ctx.transport.stream_turn(ctx.base_payload(sid, prompt, enabled_tools=[tool]), on_frame=on_frame)
    ctx.note(turn)
    warnings = assert_frame_contract(turn)
    code = steer_code.get("code")
    if code == 404:
        raise RowSkip("POST /steer -> 404 (MID_TURN_STEERING_ENABLED is off)")
    if code is None:
        raise RowSkip("the model made no tool call, so there was no boundary to steer at")
    if code not in (200, 201, 202):
        raise RowFailure(f"POST /steer -> {code}")
    applied = bool(turn.all("steering_applied"))
    detail = (
        "steering_applied landed at a tool boundary"
        if applied
        else "steer queued but lost the race with the turn's end (the SPA sends it as the next turn)"
    )
    return RowResult("steer_mid_turn", "OBSERVED", detail, warnings, {"applied": applied, "steerHttp": code})


async def row_attach_pdf(ctx: Context) -> RowResult:
    if not ctx.args.with_attachments:
        raise RowSkip("pass --with-attachments")
    sid = ctx.new_session()
    prompt = "What token is written in the attached PDF? Reply with just the token."
    files = [{"filename": "smoke.pdf", "content_type": "application/pdf", "bytes": base64.b64encode(minimal_pdf(PDF_TOKEN)).decode()}]
    turn = await ctx.transport.stream_turn(ctx.base_payload(sid, prompt, files=files, enabled_tools=None))
    ctx.note(turn)
    warnings = assert_frame_contract(turn)
    if PDF_TOKEN not in turn.final_text.upper():
        warnings.append(f"model did not read back the token: {turn.final_text[:60]!r}")
    code, body = await ctx.transport.get_messages(sid)
    if code != 200 or body is None:
        raise RowFailure(f"GET /messages -> {code}")
    users = body.get("messages") or []
    has_doc = any(
        c.get("type") == "document" or c.get("document") for m in users if m.get("role") == "user" for c in (m.get("content") or [])
    ) or any("smoke.pdf" in u for u in _message_texts(body, "user"))
    if not has_doc:
        raise RowFailure("restored user message carries neither a document block nor the attachment marker")
    return RowResult("attach_pdf", "PASS", f"inline PDF accepted, answer streamed, attachment restored; tools={_tools_used(turn)}", warnings)



async def _register_upload(
    user_id: str, session_id: str, filename: str, mime_type: str, data: bytes
) -> str:
    """Register *data* as a READY session file and return its upload_id.

    A row that needs ``document_read`` / ``verify_sources`` must send a real
    upload, not base64 ``files``: see ``apis/shared/evals/fixtures.py``, which
    the eval harness shares. An environment with nowhere to store it skips the
    row rather than failing it.
    """
    from apis.shared.evals.fixtures import FixtureError, register_upload

    try:
        return await register_upload(user_id, session_id, filename, mime_type, data)
    except FixtureError as exc:
        raise RowSkip(str(exc)) from exc


async def row_source_provenance(ctx: Context) -> RowResult:
    """`verify_sources` answers both questions and emits `source_provenance`.

    The row the feature exists for is `quote_unsupported`: a real sentence from
    the document carrying a value that is not in it. A badge keyed on "did we
    find the quote" would certify that, so the row asserts the two states
    differ while both quotes are the same located sentence.

    The prompt is explicit because nothing in the system prompt asks the model
    to verify before asserting (docs/specs/source-provenance-verification.md D6
    names that consequence). So this proves the machinery, not the coverage: a
    turn where the model volunteers the call is not what is being measured here.
    """
    if not ctx.args.with_attachments:
        raise RowSkip("pass --with-attachments")
    sid = ctx.new_session()
    prompt = (
        "The attached smoke.pdf contains exactly one sentence. Do precisely this and nothing else:\n"
        "1. Call document_read with no arguments to get smoke.pdf's upload_id.\n"
        "2. Call verify_sources ONCE with that upload_id and exactly two claims:\n"
        f"   - id \"real\", value \"{PROVENANCE_AMOUNT}\", quote set to that sentence copied verbatim.\n"
        f"   - id \"bogus\", value \"{PROVENANCE_FABRICATED}\", quote set to the SAME sentence verbatim.\n"
        "3. Reply with just: real=<state> bogus=<state>"
    )
    # A real upload, not base64: see _register_upload for why the document
    # tools do not exist on an inline-base64 turn.
    upload_id = await _register_upload(
        ctx.args.user_id or "", sid, "smoke.pdf", "application/pdf", minimal_pdf(PROVENANCE_SENTENCE, font_size=11)
    )
    turn = await ctx.transport.stream_turn(
        ctx.base_payload(sid, prompt, file_upload_ids=[upload_id], enabled_tools=None)
    )
    ctx.note(turn)
    warnings = assert_frame_contract(turn)

    frames = turn.all("source_provenance")
    if not frames:
        raise RowFailure(
            "no source_provenance frame. Is SOURCE_PROVENANCE_ENABLED=true on the AgentCore "
            f"Runtime, and did the model call verify_sources? tools={_tools_used(turn)}; "
            f"answer: {turn.final_text[:80]!r}"
        )

    claims = {c.get("id"): c for f in frames for c in (f.data.get("claims") or [])}
    missing = {"real", "bogus"} - set(claims)
    if missing:
        raise RowFailure(f"frame carried claims {sorted(claims)}, missing {sorted(missing)}")

    real, bogus = claims["real"], claims["bogus"]
    if real.get("state") != "supported":
        raise RowFailure(f"the document's own amount read {real.get('state')!r} ({real.get('method')!r}), not supported")
    if bogus.get("state") != "quote_unsupported":
        raise RowFailure(
            f"a fabricated amount on a real quote read {bogus.get('state')!r} "
            f"({bogus.get('method')!r}), not quote_unsupported — this is the state the feature exists for"
        )
    # Both quotes are the same located sentence, so both must carry a locator.
    # If only the supported one did, the badge and the warning would disagree
    # about whether the passage was found.
    for name, claim in (("real", real), ("bogus", bogus)):
        locator = claim.get("locator") or {}
        if locator.get("kind") != "page" or locator.get("value") != 1:
            raise RowFailure(f"{name} locator was {locator!r}, expected page 1")
        if locator.get("precision") != "measured":
            raise RowFailure(
                f"{name} locator precision was {locator.get('precision')!r}; pypdfium2 measures "
                "every page boundary, so a hedge here means the precision is being inferred"
            )

    # The frame never re-streams, so a reload reads the SRCV# rows instead.
    code, body = await ctx.transport.get_messages(sid)
    if code != 200 or body is None:
        raise RowFailure(f"GET /messages -> {code}")
    replayed = {
        c.get("id"): c
        for row in (body.get("sourceProvenance") or [])
        for c in (row.get("claims") or [])
    }
    if not replayed:
        raise RowFailure("GET /messages returned no sourceProvenance — the verdicts would vanish on reload")
    for name, expected in (("real", "supported"), ("bogus", "quote_unsupported")):
        if (replayed.get(name) or {}).get("state") != expected:
            raise RowFailure(f"replayed {name} was {(replayed.get(name) or {}).get('state')!r}, expected {expected}")

    answer = turn.final_text.lower()
    if "supported" not in answer:
        warnings.append(f"model did not read the states back: {turn.final_text[:60]!r}")
    return RowResult(
        "source_provenance",
        "PASS",
        f"real={real.get('method')} bogus={bogus.get('method')}, both located p.1 measured, "
        f"replayed on reload; tools={_tools_used(turn)}",
        warnings,
        {"real": real, "bogus": bogus},
    )


async def row_attach_csv(ctx: Context) -> RowResult:
    if not ctx.args.with_attachments:
        raise RowSkip("pass --with-attachments")
    sid = ctx.new_session()
    prompt = (
        "Use your spreadsheet tools on the attached file smoke.csv (ignore anything you remember about "
        "other files). How many data rows does it have, excluding the header? Reply with just the number."
    )
    files = [{"filename": "smoke.csv", "content_type": "text/csv", "bytes": base64.b64encode(CSV_TEXT.encode()).decode()}]
    turn = await ctx.transport.stream_turn(ctx.base_payload(sid, prompt, files=files, enabled_tools=None))
    ctx.note(turn)
    warnings = assert_frame_contract(turn)
    if str(CSV_ROWS) not in turn.final_text:
        warnings.append(f"answer did not say {CSV_ROWS}: {turn.final_text[:60]!r}")
    code, body = await ctx.transport.get_messages(sid)
    if code != 200 or body is None:
        raise RowFailure(f"GET /messages -> {code}")
    marker = any("[Attached files:" in u or "smoke.csv" in u for u in _message_texts(body, "user"))
    if not marker:
        raise RowFailure("restored user message lacks the [Attached files: …] marker for the diverted CSV")
    # The guidance note tells the model the file is reachable through the
    # spreadsheet tools; hold it to that. A diverted file the tools cannot
    # see is the inline-attachment hole this row exists to catch.
    tools = _tools_used(turn)
    if not {"list_spreadsheets", "analyze_spreadsheet"} & set(tools):
        raise RowFailure(f"model did not use the spreadsheet tools on the diverted CSV; tools={tools}")
    seen = any("smoke.csv" in json.dumps(f.data) for f in turn.all("tool_result"))
    if not seen:
        raise RowFailure("spreadsheet tools ran but no tool_result mentions smoke.csv — the diverted file is not visible to them")
    return RowResult("attach_csv", "PASS", f"CSV diverted, visible to the tools, marker persisted; tools={tools}", warnings)


def _generated_fixture(name: str) -> bytes:
    """A generated eval fixture (``scripts/eval_fixtures``), so smoke and eval send the same file."""
    from eval_fixtures.build import build

    return build(name)


async def row_attach_image(ctx: Context) -> RowResult:
    if not ctx.args.with_attachments:
        raise RowSkip("pass --with-attachments")
    from eval_fixtures.build import SYNC_ERROR_CODE

    sid = ctx.new_session()
    prompt = "What error code is shown in the attached screenshot? Reply with just the code."
    files = [{"filename": "smoke.png", "content_type": "image/png",
              "bytes": base64.b64encode(_generated_fixture("sync_error.png")).decode()}]
    turn = await ctx.transport.stream_turn(ctx.base_payload(sid, prompt, files=files, enabled_tools=[]))
    ctx.note(turn)
    warnings = assert_frame_contract(turn)
    if SYNC_ERROR_CODE.lower() not in turn.final_text.lower():
        warnings.append(f"model did not read the code off the image: {turn.final_text[:60]!r}")
    code, body = await ctx.transport.get_messages(sid)
    if code != 200 or body is None:
        raise RowFailure(f"GET /messages -> {code}")
    has_image = any(
        c.get("type") == "image" or c.get("image") for m in (body.get("messages") or []) if m.get("role") == "user"
        for c in (m.get("content") or [])
    ) or any("smoke.png" in u for u in _message_texts(body, "user"))
    if not has_image:
        raise RowFailure("restored user message carries neither an image block nor the attachment marker")
    return RowResult("attach_image", "PASS", f"image block accepted, answer streamed, attachment restored; tools={_tools_used(turn)}", warnings)


async def row_attach_pptx(ctx: Context) -> RowResult:
    if not ctx.args.with_attachments:
        raise RowSkip("pass --with-attachments")
    from eval_fixtures.build import PILOT_SITES

    sid = ctx.new_session()
    prompt = "According to the attached deck smoke.pptx, how many pilot sites are there this quarter? Reply with just the number."
    files = [{"filename": "smoke.pptx",
              "content_type": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
              "bytes": base64.b64encode(_generated_fixture("quarterly_review.pptx")).decode()}]
    turn = await ctx.transport.stream_turn(
        ctx.base_payload(sid, prompt, files=files, enabled_tools=["create_powerpoint_presentation"])
    )
    ctx.note(turn)
    warnings = assert_frame_contract(turn)
    if PILOT_SITES not in turn.final_text:
        warnings.append(f"answer did not say {PILOT_SITES}: {turn.final_text[:60]!r}")
    # A deck is never a document block (Bedrock has no pptx format): the only
    # way to its text is the PowerPoint tools, so a turn that did not call
    # one never read the file, whatever it answered.
    tools = _tools_used(turn)
    if "read_powerpoint_presentation" not in tools:
        raise RowFailure(f"model did not read the diverted deck with read_powerpoint_presentation; tools={tools}")
    seen = any("smoke.pptx" in json.dumps(f.data) for f in turn.all("tool_result"))
    if not seen:
        raise RowFailure("the PowerPoint tools ran but no tool_result mentions smoke.pptx; the diverted deck is not visible to them")
    return RowResult("attach_pptx", "PASS", f"deck diverted and read through the PowerPoint tools; tools={tools}", warnings)


async def row_skill_invoke(ctx: Context) -> RowResult:
    skill = ctx.args.skill_id
    if not skill:
        raise RowSkip("pass --skill-id <id> for a skill granted to this user")
    sid = ctx.new_session()
    prompt = ctx.args.skill_prompt or "Follow the invoked skill and reply briefly."
    turn = await ctx.transport.stream_turn(ctx.base_payload(sid, prompt, enabled_skills=[skill], invoked_skills=[skill], enabled_tools=None))
    ctx.note(turn)
    warnings = assert_frame_contract(turn)
    names = {(f.data.get("tool_use") or f.data).get("name", "") for f in turn.all("tool_use")}
    if "skills" not in names:
        raise RowFailure(f"the skills tool was not called for an invoked skill; tools called: {sorted(names)}")
    return RowResult("skill_invoke", "PASS", "skills tool activated the invoked skill", warnings)


async def row_kb_agent(ctx: Context) -> RowResult:
    agent = ctx.args.agent_id
    if not agent:
        raise RowSkip("pass --agent-id <assistant id> for an agent with a knowledge base")
    sid = ctx.new_session()
    prompt = ctx.args.agent_prompt or "Using your knowledge base, summarize one document in two sentences."
    turn = await ctx.transport.stream_turn(ctx.base_payload(sid, prompt, rag_assistant_id=agent, enabled_tools=None))
    ctx.note(turn)
    warnings = assert_frame_contract(turn)
    cites = turn.all("citation")
    if cites:
        names = turn.names
        if names.index("citation") > names.index("message_start"):
            raise RowFailure("citation frames arrived after message_start")
    else:
        warnings.append("no citation frames (empty KB, show_citations off, or no retrieval hit)")
    return RowResult("kb_agent_first_turn", "PASS", f"{len(cites)} citation frame(s) before message_start", warnings)


async def row_quota_exceeded(ctx: Context) -> RowResult:
    if not ctx.args.expect_quota_exceeded:
        raise RowSkip("pass --expect-quota-exceeded when running as a user on an exhausted test tier")
    sid = ctx.new_session()
    turn = await ctx.transport.stream_turn(ctx.base_payload(sid, "Reply with exactly the single word PONG."))
    ctx.note(turn)
    warnings = assert_frame_contract(turn, expect_quota_refusal=True)
    stop = turn.all("message_stop")
    reason = stop[-1].data.get("stopReason") if stop else None
    if reason != "quota_exceeded" and not turn.all("quota_exceeded"):
        raise RowFailure(f"expected a quota_exceeded refusal, got stopReason={reason!r}")
    code, calls = await ctx.transport.get_calls(sid)
    if _turn_rows(calls):
        raise RowFailure("a refused turn still produced a model call row")
    return RowResult("quota_exceeded", "PASS", "conversational refusal, no model call", warnings)


ROWS: List[Tuple[str, Callable[[Context], Awaitable[Any]]]] = [
    ("plain_first_turn", row_plain_first_turn),
    ("second_turn_cache", row_second_turn_cache),
    ("restore_after_reload", row_restore),
    ("tool_turn", row_tool_turn),
    ("empty_final_call", row_empty_final_call),
    ("ask_user_question_resume", row_ask_user_question),
    ("tool_approval_resume", row_tool_approval),
    ("client_tool_call_resume", row_client_tool_call),
    ("duplicate_send_409+stop_mid_answer", row_duplicate_and_stop),
    ("preview_session", row_preview_session),
    ("steer_mid_turn", row_steer_observed),
    ("attach_pdf", row_attach_pdf),
    ("source_provenance", row_source_provenance),
    ("attach_csv", row_attach_csv),
    ("attach_image", row_attach_image),
    ("attach_pptx", row_attach_pptx),
    ("skill_invoke", row_skill_invoke),
    ("kb_agent_first_turn", row_kb_agent),
    ("quota_exceeded", row_quota_exceeded),
]


# ============================================================
# Runner
# ============================================================


def _looks_like_prod(base_url: Optional[str], prefix: Optional[str]) -> bool:
    if base_url:
        host = urlsplit(base_url if "://" in base_url else f"https://{base_url}").hostname or ""
        if host.lower() in PROD_HOSTS:
            return True
    if prefix and any(marker in prefix.lower() for marker in PROD_PREFIX_MARKERS):
        return True
    return False


def resolve_runtime_env(prefix: str, region: str) -> None:
    """Export the env the harness + shared repositories expect, from SSM + conventions.

    One definition of how a deployed prefix maps onto env vars, extending the
    spike driver's resolver with the tables the in-process readers need.
    """
    import boto3

    ssm = boto3.client("ssm", region_name=region)
    sts = boto3.client("sts", region_name=region)
    account = sts.get_caller_identity()["Account"]

    def param(name: str, default: Optional[str] = None) -> str:
        try:
            return read_resource_name(ssm, f"/{prefix}/{name}")
        except Exception:  # noqa: BLE001
            if default is None:
                raise
            return default

    runtime_id = param("inference-api/runtime-id")
    runtime_arn = f"arn:aws:bedrock-agentcore:{region}:{account}:runtime/{runtime_id}"
    env = {
        "AWS_REGION": region,
        "INFERENCE_API_URL": f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/{runtime_arn}",
        "BFF_SESSIONS_TABLE_NAME": f"{prefix}-bff-sessions",
        "COGNITO_BFF_APP_CLIENT_ID": param("auth/cognito/bff-app-client-id"),
        "COGNITO_BFF_APP_CLIENT_SECRET_ARN": f"{prefix}-cognito-bff-app-client-secret",
        "DYNAMODB_SESSIONS_METADATA_TABLE_NAME": param("cost-tracking/sessions-metadata-table-name", f"{prefix}-sessions-metadata"),
        "DYNAMODB_COST_SUMMARY_TABLE_NAME": param("cost-tracking/user-cost-summary-table-name", f"{prefix}-user-cost-summary"),
        "DYNAMODB_SYSTEM_ROLLUP_TABLE_NAME": param("cost-tracking/system-cost-rollup-table-name", f"{prefix}-system-cost-rollup"),
        "DYNAMODB_ASSISTANTS_TABLE_NAME": param("rag/assistants-table-name", f"{prefix}-assistants"),
        "DYNAMODB_USER_SETTINGS_TABLE_NAME": param("settings/user-settings-table-name", f"{prefix}-user-settings"),
        "AGENTCORE_MEMORY_ID": param("inference-api/memory-id", ""),
        # Session files, for rows that need a real upload rather than inline
        # base64 (`_register_upload`). Both are `{prefix}-user-file-uploads`,
        # the bucket suffixed with the account — taken from app-api's live task
        # definition, not from a bucket-name search: this account also holds an
        # unrelated `*-user-files-*` bucket from another stack.
        "DYNAMODB_USER_FILES_TABLE_NAME": f"{prefix}-user-file-uploads",
        "S3_USER_FILES_BUCKET_NAME": f"{prefix}-user-file-uploads-{account}",
        # Runtime-direct mode reads `GET /messages` in-process, standing in for
        # app-api, so the in-process reader needs app-api's flags too. Only the
        # *read* is affected: the `source_provenance` frame comes from the
        # deployed Runtime, so a deployment with the feature genuinely off fails
        # the frame assertion first and this cannot mask it. `setdefault`, so an
        # operator who exports it wins.
        "SOURCE_PROVENANCE_ENABLED": "true",
    }
    for k, v in env.items():
        os.environ.setdefault(k, v)


def eval_user_credentials(prefix: Optional[str], region: str) -> Tuple[str, str]:
    """The eval user's username and password from the SSM parameter ``seed_eval_user.py`` writes.

    The same account the eval harness signs in as, so the nightly dev track
    needs no second test user with a permanent password. Never logged.
    """
    if not prefix:
        raise SystemExit("--auth eval-user needs --prefix (the deployment whose eval user to sign in as)")
    import boto3
    from seed_eval_user import credentials_parameter, read_credentials

    creds = read_credentials(boto3.client("ssm", region_name=region), prefix)
    if not creds:
        raise SystemExit(f"no eval user credentials at {credentials_parameter(prefix)}; run scripts/seed_eval_user.py first")
    return str(creds["username"]), str(creds["password"])


async def build_transport(args: argparse.Namespace) -> Transport:
    if args.auth == "headless-grant":
        if not args.user_id or not args.prefix:
            raise SystemExit("--auth headless-grant needs --user-id and --prefix")
        resolve_runtime_env(args.prefix, args.region)
        return RuntimeTransport(args.user_id, args.prefix, args.region, args.invocations_url)
    if not args.base_url:
        raise SystemExit("--base-url is required unless --auth headless-grant")
    user, pw = "", ""
    if args.auth == "eval-user":
        user, pw = eval_user_credentials(args.prefix, args.region)
    elif args.auth == "cognito":
        user = os.environ.get("SMOKE_USERNAME") or ""
        pw = os.environ.get("SMOKE_PASSWORD") or ""
        if not user or not pw:
            raise SystemExit("--auth cognito reads SMOKE_USERNAME / SMOKE_PASSWORD from the environment")
    t = AppApiTransport(args.base_url, label=args.base_url)
    if args.auth in ("cognito", "eval-user"):
        await t.login_cognito(user, pw, args.cognito_domain or "")
    else:
        await t.ensure_anonymous_ok()
    return t


def _print_report(results: List[RowResult], ctx: Context, label: str) -> None:
    width = max((len(r.row) for r in results), default=10) + 2
    print()
    print(f"smoke_turns against {label}")
    print("=" * (width + 70))
    for r in results:
        print(f"{r.row.ljust(width)} {r.status.ljust(8)} {r.detail}")
        for w in r.warnings:
            print(f"{''.ljust(width)} WARN     {w}")
    print("-" * (width + 70))
    counts = {s: sum(1 for r in results if r.status == s) for s in ("PASS", "FAIL", "SKIP", "OBSERVED")}
    print("  ".join(f"{k} {v}" for k, v in counts.items()))
    if ctx.first_token_ms:
        ms = sorted(ctx.first_token_ms)
        print(f"first token (client clock): min {ms[0]:.0f}ms  median {ms[len(ms) // 2]:.0f}ms  max {ms[-1]:.0f}ms over {len(ms)} turns")
    if ctx.observed:
        print("observed side-channel frames: " + ", ".join(f"{k}={v}" for k, v in sorted(ctx.observed.items())))
    print()


# ============================================================
# Publishing to the release ledger (docs/specs/release-ledger.md §5.2)
# ============================================================


def _git_commit() -> Optional[str]:
    if os.environ.get("GITHUB_SHA"):
        return os.environ["GITHUB_SHA"]
    import subprocess

    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=os.path.dirname(os.path.abspath(__file__)),
                             capture_output=True, text=True, timeout=10, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def _health_version(base_url: Optional[str]) -> Optional[str]:
    """app-api's ``/health`` version: only the label of the image-tag fallback, never the build."""
    if not base_url:
        return None
    try:
        body = httpx.get(f"{base_url.rstrip('/')}/health", timeout=10).json()
    except Exception:  # noqa: BLE001 — metadata only
        return None
    return str(body["version"]) if isinstance(body, dict) and body.get("version") else None


@dataclass
class PublishPlan:
    """What ``--publish`` read before the first turn, so a deploy during the run cannot move it."""

    started_at: str
    image_tag: Optional[str] = None
    app_version: Optional[str] = None


async def _session_calls(prefix: str, region: str, session_ids: List[str]) -> Dict[str, Any]:
    from apis.shared.config.runtime_environment import derived_environment_manifest
    from apis.shared.evals.calls import fetch_session_calls
    from apis.shared.storage.dynamodb_storage import DynamoDBStorage

    name = "DYNAMODB_SESSIONS_METADATA_TABLE_NAME"
    entry = next(v for v in derived_environment_manifest() if v.name == name)
    os.environ.setdefault(name, entry.derive(prefix, None) or "")
    os.environ.setdefault("AWS_DEFAULT_REGION", region)
    try:
        return await fetch_session_calls(session_ids, DynamoDBStorage())
    except Exception as exc:  # noqa: BLE001 — falls back to the image tag
        logger.info("cost rows unavailable: %s", exc)
        return {}


async def publish_smoke(
    args: argparse.Namespace, plan: PublishPlan, ctx: Context, results: List[RowResult], label: str, user_id: str
) -> bool:
    """Write the run as one ``LEDGER#SMOKE`` row. Best-effort: prints and returns ``False`` on any failure."""
    from apis.shared.costs import ledger_publish as lp

    # Rows are stored a moment after each stream closes; the last turn's may still be in flight.
    await asyncio.sleep(3.0)
    found = await _session_calls(args.prefix, args.region, list(ctx.created_sessions))
    calls = [c for sid in ctx.created_sessions for c in found.get(sid, ())]
    served = lp.served_build(calls, image_tag=plan.image_tag, app_version=plan.app_version)
    if served is None:
        print("ledger: not published (no C# row carries a build and the Runtime's image tag was unreadable)",
              file=sys.stderr)
        return False
    if served.source == lp.BUILD_FROM_COST_ROWS and plan.image_tag and plan.image_tag != served.build:
        print(f"ledger: the Runtime's image tag at run start was {plan.image_tag}; the turns ran on {served.build}",
              file=sys.stderr)
    try:
        row = lp.smoke_ledger_row(
            started_at=plan.started_at,
            finished_at=lp.now_iso(),
            target="_".join(label.split()),
            results=[{"row": r.row, "status": r.status, "data": r.data} for r in results],
            served=served,
            first_token_ms=ctx.first_token_ms,
            model_id=args.model_id,
            git_commit=_git_commit(),
            shared_session_calls=found.get(ctx.shared_session, ()) if ctx.shared_session else (),
            call_rows=calls,
        )
        lp.assert_content_free(row, lp.SMOKE_ROW_FIELDS, forbidden=[*ctx.created_sessions, user_id])
    except lp.PublishError as exc:
        print(f"ledger: not published ({exc})", file=sys.stderr)
        return False
    if not lp.put_ledger_row(row, prefix=args.prefix, region=args.region):
        print("ledger: publish failed; see the log line above. The run's result stands.", file=sys.stderr)
        return False
    print(f"ledger: published {lp.describe(row)}")
    return True


async def main_async(args: argparse.Namespace) -> int:
    if _looks_like_prod(args.base_url, args.prefix) and not args.allow_prod:
        print("refusing: target looks like production (pass --allow-prod if you really mean it)", file=sys.stderr)
        return 2
    if args.publish and not args.prefix:
        print("setup: --publish needs --prefix (the deployment whose ledger to write)", file=sys.stderr)
        return 2
    plan: Optional[PublishPlan] = None
    if args.publish:
        from apis.shared.costs import ledger_publish as lp

        plan = PublishPlan(
            started_at=lp.now_iso(),
            image_tag=lp.read_runtime_image_tag(args.prefix, args.region),
            app_version=_health_version(args.base_url),
        )
    try:
        transport = await build_transport(args)
    except (SystemExit, RuntimeError) as exc:
        print(f"setup: {exc}", file=sys.stderr)
        return 2

    if args.delete_sessions:
        codes = {sid: await transport.delete_session(sid) for sid in args.delete_sessions.split(",") if sid}
        await transport.close()
        for sid, code in codes.items():
            print(f"{sid} -> {code}")
        return 0 if all(c in (200, 204) for c in codes.values()) else 1

    ctx = Context(transport=transport, args=args)
    results: List[RowResult] = []
    quota_blocked: Optional[str] = None
    only = set(args.only.split(",")) if args.only else None
    try:
        for name, fn in ROWS:
            if only and name not in only and not any(part in only for part in name.split("+")):
                continue
            try:
                out = await fn(ctx)
                results.extend(out if isinstance(out, list) else [out])
            except QuotaBlocked as blocked:
                quota_blocked = f"{name}: {blocked}"
                break
            except RowSkip as skip:
                results.append(RowResult(name, "SKIP", str(skip)))
            except RowFailure as failure:
                results.append(RowResult(name, "FAIL", str(failure)))
                if args.fail_fast:
                    break
            except Exception as exc:  # noqa: BLE001 — a crashed row is a failed row, not a crashed run
                logger.exception("row %s crashed", name)
                results.append(RowResult(name, "FAIL", f"{type(exc).__name__}: {exc}"))
                if args.fail_fast:
                    break
    finally:
        if ctx.created_sessions and not args.keep:
            not_deleted = [sid for sid in ctx.created_sessions if await transport.delete_session(sid) not in (200, 204)]
            logger.info(
                "deleted %d/%d smoke sessions", len(ctx.created_sessions) - len(not_deleted), len(ctx.created_sessions)
            )
            if not_deleted:
                logger.info("not deleted: %s", ", ".join(not_deleted))
        elif ctx.created_sessions:
            logger.info("kept sessions: %s", ", ".join(ctx.created_sessions))
        await transport.close()

    if quota_blocked is not None:
        print(
            f"setup: the signed-in user ({transport.label}) is over its quota, so the turn was refused ({quota_blocked}). "
            "Nothing was published: raise the user's quota or wait for the period, then re-run.",
            file=sys.stderr,
        )
        if args.json:
            with open(args.json, "w", encoding="utf-8") as fh:
                json.dump({"target": transport.label, "rows": [r.__dict__ for r in results],
                           "quotaBlocked": quota_blocked, "published": False}, fh, indent=2, default=str)
        return 2

    _print_report(results, ctx, transport.label)
    published = False
    if plan is not None:
        user_id = str(getattr(transport, "user", {}).get("user_id") or args.user_id or "")
        published = await publish_smoke(args, plan, ctx, results, transport.label, user_id)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "target": transport.label,
                    "rows": [r.__dict__ for r in results],
                    "observed": ctx.observed,
                    "firstTokenMs": ctx.first_token_ms,
                    "sessions": ctx.created_sessions,
                    "startedAt": plan.started_at if plan else None,
                    "published": published,
                },
                fh,
                indent=2,
                default=str,
            )
    return 1 if any(r.status == "FAIL" for r in results) else 0


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base-url", help="app-api origin, e.g. http://127.0.0.1:8000 or https://host/api")
    p.add_argument("--auth", choices=["none", "cognito", "eval-user", "headless-grant"], default="none",
                   help="eval-user: sign in as the seeded eval user, credentials from SSM (needs --prefix)")
    p.add_argument("--cognito-domain", help="Hosted UI origin (for --auth cognito; informational)")
    p.add_argument("--user-id", help="Cognito sub owning the headless grant (for --auth headless-grant)")
    p.add_argument("--prefix", help="CDK project prefix, e.g. dev-boisestateai-v2 "
                                    "(for --auth headless-grant / eval-user, and --publish)")
    p.add_argument("--region", default=os.environ.get("AWS_REGION", "us-west-2"))
    p.add_argument(
        "--invocations-url",
        help="headless-grant mode only: send turns to this inference-api base instead of the Runtime "
        "(e.g. http://127.0.0.1:8001 to test a local branch with a real dev bearer)",
    )
    p.add_argument("--model-id", help="model for every turn; default = the user's default model")
    p.add_argument("--tool", default="calculator", help="a granted, deterministic tool for the tool rows")
    p.add_argument("--approval-tool", help="tool id flagged needsApproval (enables tool_approval_resume)")
    p.add_argument("--approval-prompt", help="prompt that makes the model call --approval-tool")
    p.add_argument("--skill-id", help="granted skill id (enables skill_invoke)")
    p.add_argument("--skill-prompt")
    p.add_argument("--agent-id", help="assistant/agent id with a knowledge base (enables kb_agent_first_turn)")
    p.add_argument("--agent-prompt")
    p.add_argument("--with-attachments", action="store_true", help="run the PDF and CSV rows")
    p.add_argument("--expect-quota-exceeded", action="store_true", help="the user is on an exhausted tier")
    p.add_argument("--only", help="comma-separated row names to run")
    p.add_argument("--fail-fast", action="store_true")
    p.add_argument("--keep", action="store_true", help="do not delete the sessions this run created")
    p.add_argument("--delete-sessions", help="comma-separated session ids to delete, then exit (no turns)")
    p.add_argument("--json", help="write the report to this path")
    p.add_argument("--allow-prod", action="store_true")
    p.add_argument("--publish", action="store_true",
                   help="write the result as a LEDGER#SMOKE row into --prefix's system-cost-rollup table "
                        "(release-ledger spec §5.2); best-effort, never changes the exit status")
    return p.parse_args(argv)


if __name__ == "__main__":
    sys.exit(asyncio.run(main_async(parse_args())))
