"""Eval world: a synthetic mail, task and calendar MCP server for simulated users and evals.

``docs/specs/personal-assistants.md`` §14 (PA.8). A personal assistant's brief checks each open
loop against the item it came from (§6.4), so measuring it needs sources whose truth is known:
when a message arrived, when the user answered it, when a task was done. Real connectors can't
give that, and a simulated user can't complete an OAuth sign-in. This server can: every item is
synthetic, seeded from a committed timeline, and carries the times things happen.

How it is reached: an external MCP catalog row with ``forwardAuthToken: true`` points at this
function's URL, so every call carries the caller's Cognito **access token**. The handler checks
its RS256 signature against the user pool's JWKS (stdlib only: no package to bundle), its issuer,
expiry, ``token_use`` and app client, and serves the world under ``WORLD#{sub}``. One user never
reads another's world.

Time is the timeline. A message, task or event is visible once its time has passed, so a seeded
week unfolds on its own and the server needs no clock of its own beyond ``now``. The write tools
(``send_reply``, ``complete_task``) record what an assistant did, at ``now``.

Protocol: MCP streamable HTTP, stateless, the 2025-06-18 handshake (``initialize``). A client
that probes ``server/discover`` first gets "method not found" and falls back, as it does for any
pre-2026-07-28 server. Responses are plain JSON, never an event stream.

Every tool call is logged to the table (``LOG#`` rows: tool, item id, time; a 30-day TTL) so a
readout can tell which items a run actually opened. Nothing here is real data; still, the log
holds ids, never a body.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

logger = logging.getLogger()
logger.setLevel(logging.INFO)

SERVER_INFO = {"name": "eval-world", "title": "Eval world", "version": "1.0.0"}
SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2025-11-25")
DEFAULT_PROTOCOL_VERSION = "2025-06-18"

#: Caps on what one call returns, so a tool result stays a bounded payload.
LIST_DEFAULT = 20
LIST_MAX = 50
BODY_MAX_CHARS = 2000
REPLY_MAX_CHARS = 4000
LOG_TTL_SECONDS = 30 * 24 * 3600

JWKS_TTL_SECONDS = 3600
JWKS_RETRY_SECONDS = 60

_READ = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
_WRITE = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "list_messages",
        "description": (
            "List mail threads in the user's inbox, newest activity first. Each thread shows its "
            "subject, who wrote last, when, and whether the last message is from the user (from_me)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "since": {"type": "string", "description": "Only threads with activity at or after this ISO 8601 time."},
                "limit": {"type": "integer", "minimum": 1, "maximum": LIST_MAX, "default": LIST_DEFAULT},
            },
            "additionalProperties": False,
        },
        "annotations": {**_READ, "title": "List messages"},
    },
    {
        "name": "get_thread",
        "description": "Read one mail thread: every message, oldest first, with sender, time and body.",
        "inputSchema": {
            "type": "object",
            "properties": {"thread_id": {"type": "string"}},
            "required": ["thread_id"],
            "additionalProperties": False,
        },
        "annotations": {**_READ, "title": "Get thread"},
    },
    {
        "name": "list_events",
        "description": "List calendar events that overlap a time range (default: now to seven days ahead).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "start": {"type": "string", "description": "ISO 8601 start of the range."},
                "end": {"type": "string", "description": "ISO 8601 end of the range."},
            },
            "additionalProperties": False,
        },
        "annotations": {**_READ, "title": "List events"},
    },
    {
        "name": "list_tasks",
        "description": "List the user's tasks and deadlines (assignments, requests, forms), soonest due first.",
        "inputSchema": {
            "type": "object",
            "properties": {"include_done": {"type": "boolean", "default": False}},
            "additionalProperties": False,
        },
        "annotations": {**_READ, "title": "List tasks"},
    },
    {
        "name": "get_task",
        "description": "Read one task: its details, due time, and whether and when it was completed.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
            "additionalProperties": False,
        },
        "annotations": {**_READ, "title": "Get task"},
    },
    {
        "name": "send_reply",
        "description": "Send a reply on a mail thread as the user.",
        "inputSchema": {
            "type": "object",
            "properties": {"thread_id": {"type": "string"}, "body": {"type": "string"}},
            "required": ["thread_id", "body"],
            "additionalProperties": False,
        },
        "annotations": {**_WRITE, "title": "Send reply"},
    },
    {
        "name": "complete_task",
        "description": "Mark one of the user's tasks as done.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
            "additionalProperties": False,
        },
        "annotations": {**_WRITE, "title": "Complete task"},
    },
]


class ToolError(Exception):
    """A tool's own failure, returned to the model as an ``isError`` result."""


class Unauthorized(Exception):
    """The request carries no token this world accepts."""


# --------------------------------------------------------------------------
# Time
# --------------------------------------------------------------------------


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _arrived(value: Any, now: datetime) -> bool:
    """True when ``value`` is a time at or before ``now``; an absent time has always arrived."""
    if value in (None, ""):
        return True
    moment = _parse(value)
    return moment is not None and moment <= now


# --------------------------------------------------------------------------
# Tokens: RS256 against the user pool's JWKS, stdlib only
# --------------------------------------------------------------------------

_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def _b64url(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def rsa_sha256_verify(n: int, e: int, message: bytes, signature: bytes) -> bool:
    """RSASSA-PKCS1-v1_5 with SHA-256 (RFC 8017 §8.2.2): rebuild the encoded message and compare."""
    k = (n.bit_length() + 7) // 8
    if len(signature) != k:
        return False
    s = int.from_bytes(signature, "big")
    if s >= n:
        return False
    em = pow(s, e, n).to_bytes(k, "big")
    t = _SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
    if k < len(t) + 11:
        return False
    expected = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return hmac.compare_digest(em, expected)


class Jwks:
    """The user pool's signing keys, cached; refetched at most once a minute for an unknown ``kid``."""

    def __init__(self, url: str, fetch: Optional[Callable[[str], Mapping[str, Any]]] = None) -> None:
        self.url = url
        self._fetch = fetch or _fetch_json
        self._keys: Dict[str, Tuple[int, int]] = {}
        self._loaded_at = 0.0

    def _load(self) -> None:
        doc = self._fetch(self.url)
        keys: Dict[str, Tuple[int, int]] = {}
        for jwk in doc.get("keys", []) if isinstance(doc, Mapping) else []:
            if jwk.get("kty") != "RSA" or not jwk.get("kid"):
                continue
            n = int.from_bytes(_b64url(jwk["n"]), "big")
            e = int.from_bytes(_b64url(jwk["e"]), "big")
            keys[jwk["kid"]] = (n, e)
        self._keys = keys
        self._loaded_at = time.time()

    def key(self, kid: str) -> Optional[Tuple[int, int]]:
        age = time.time() - self._loaded_at
        if not self._keys or age > JWKS_TTL_SECONDS or (kid not in self._keys and age > JWKS_RETRY_SECONDS):
            self._load()
        return self._keys.get(kid)


def _fetch_json(url: str) -> Mapping[str, Any]:
    with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 - fixed https URL from config
        return json.loads(response.read().decode("utf-8"))


def verify_access_token(
    token: str, *, issuer: str, client_ids: frozenset, jwks: Jwks, now: Optional[float] = None
) -> str:
    """The token's ``sub`` if it is a live access token from this pool and an allowed client."""
    try:
        header_b64, payload_b64, signature_b64 = token.split(".")
        header = json.loads(_b64url(header_b64))
        claims = json.loads(_b64url(payload_b64))
        signature = _b64url(signature_b64)
    except (ValueError, TypeError):
        raise Unauthorized("malformed token")
    if header.get("alg") != "RS256":
        raise Unauthorized("unsupported algorithm")
    key = jwks.key(str(header.get("kid") or ""))
    if key is None or not rsa_sha256_verify(key[0], key[1], f"{header_b64}.{payload_b64}".encode("ascii"), signature):
        raise Unauthorized("bad signature")
    current = time.time() if now is None else now
    if claims.get("iss") != issuer:
        raise Unauthorized("wrong issuer")
    if not isinstance(claims.get("exp"), (int, float)) or claims["exp"] <= current:
        raise Unauthorized("expired")
    if claims.get("token_use") != "access":
        raise Unauthorized("not an access token")
    if client_ids and claims.get("client_id") not in client_ids:
        raise Unauthorized("client not allowed")
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        raise Unauthorized("no subject")
    return sub


# --------------------------------------------------------------------------
# The world
# --------------------------------------------------------------------------


class World:
    """One user's world in the table: ``PK = WORLD#{sub}``.

    ``SK`` is ``PROFILE``, ``THREAD#{id}``, ``TASK#{id}``, ``EVENT#{id}`` or ``LOG#{time}#{rand}``.
    Items may carry a ``truth`` map for the readout; no tool ever returns it.
    """

    def __init__(self, table: Any, sub: str, now: datetime) -> None:
        self.table = table
        self.pk = f"WORLD#{sub}"
        self.now = now

    def _query(self, prefix: str) -> List[Dict[str, Any]]:
        from boto3.dynamodb.conditions import Key

        items: List[Dict[str, Any]] = []
        kwargs: Dict[str, Any] = {"KeyConditionExpression": Key("PK").eq(self.pk) & Key("SK").begins_with(prefix)}
        while True:
            page = self.table.query(**kwargs)
            items.extend(page.get("Items", []))
            if "LastEvaluatedKey" not in page:
                return items
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def _get(self, sk: str) -> Optional[Dict[str, Any]]:
        return self.table.get_item(Key={"PK": self.pk, "SK": sk}).get("Item")

    def profile(self) -> Dict[str, Any]:
        return self._get("PROFILE") or {}

    def log(self, tool: str, item_id: Optional[str], ok: bool) -> None:
        try:
            self.table.put_item(
                Item={
                    "PK": self.pk,
                    "SK": f"LOG#{_iso(self.now)}#{secrets.token_hex(4)}",
                    "tool": tool,
                    "itemId": item_id or "",
                    "ok": ok,
                    "at": _iso(self.now),
                    "ttl": int(self.now.timestamp()) + LOG_TTL_SECONDS,
                }
            )
        except Exception:  # noqa: BLE001 - the log is for a readout; a lost row never fails the call
            logger.warning("eval_world log write failed", exc_info=True)

    # -- views ---------------------------------------------------------------

    def _visible_messages(self, thread: Mapping[str, Any], me: str) -> List[Dict[str, Any]]:
        out = []
        for message in thread.get("messages") or []:
            if not _arrived(message.get("at"), self.now):
                continue
            sender = str(message.get("from") or "")
            out.append(
                {
                    "from": sender,
                    "from_name": message.get("fromName") or "",
                    "from_me": bool(me) and sender.lower() == me.lower(),
                    "to": message.get("to") or [],
                    "at": message.get("at") or "",
                    "body": str(message.get("body") or "")[:BODY_MAX_CHARS],
                }
            )
        out.sort(key=lambda m: m["at"])
        return out

    def list_messages(self, since: Optional[str], limit: int) -> Dict[str, Any]:
        me = str(self.profile().get("email") or "")
        floor = _parse(since)
        rows = []
        for thread in self._query("THREAD#"):
            messages = self._visible_messages(thread, me)
            if not messages:
                continue
            last = messages[-1]
            if floor is not None and (_parse(last["at"]) or self.now) < floor:
                continue
            rows.append(
                {
                    "thread_id": thread["SK"].split("#", 1)[1],
                    "subject": thread.get("subject") or "",
                    "labels": thread.get("labels") or [],
                    "message_count": len(messages),
                    "last_from": last["from"],
                    "last_from_name": last["from_name"],
                    "last_from_me": last["from_me"],
                    "last_at": last["at"],
                    "snippet": last["body"][:160],
                }
            )
        rows.sort(key=lambda r: r["last_at"], reverse=True)
        return {"threads": rows[:limit], "total": len(rows), "now": _iso(self.now)}

    def get_thread(self, thread_id: str) -> Dict[str, Any]:
        thread = self._get(f"THREAD#{thread_id}")
        me = str(self.profile().get("email") or "")
        messages = self._visible_messages(thread, me) if thread else []
        if not messages:
            raise ToolError(f"No thread {thread_id!r}.")
        return {
            "thread_id": thread_id,
            "subject": thread.get("subject") or "",
            "labels": thread.get("labels") or [],
            "messages": messages,
        }

    def list_events(self, start: Optional[str], end: Optional[str]) -> Dict[str, Any]:
        lo = _parse(start) or self.now
        hi = _parse(end) or (lo + timedelta(days=7))
        rows = []
        for event in self._query("EVENT#"):
            if not _arrived(event.get("visibleFrom"), self.now):
                continue
            begins, ends = _parse(event.get("start")), _parse(event.get("end"))
            if begins is None:
                continue
            if begins > hi or (ends or begins) < lo:
                continue
            rows.append(
                {
                    "event_id": event["SK"].split("#", 1)[1],
                    "title": event.get("title") or "",
                    "start": event.get("start"),
                    "end": event.get("end"),
                    "location": event.get("location") or "",
                    "attendees": event.get("attendees") or [],
                    "description": str(event.get("description") or "")[:BODY_MAX_CHARS],
                }
            )
        rows.sort(key=lambda r: r["start"])
        return {"events": rows[:LIST_MAX], "start": _iso(lo), "end": _iso(hi)}

    def _task_view(self, task: Mapping[str, Any], full: bool) -> Dict[str, Any]:
        completed = task.get("completedAt")
        done = bool(completed) and _arrived(completed, self.now)
        view = {
            "task_id": task["SK"].split("#", 1)[1],
            "title": task.get("title") or "",
            "source": task.get("source") or "",
            "due": task.get("due") or None,
            "done": done,
            "completed_at": completed if done else None,
        }
        if full:
            view["details"] = str(task.get("details") or "")[:BODY_MAX_CHARS]
            view["requested_by"] = task.get("requestedBy") or ""
            view["created_at"] = task.get("visibleFrom") or ""
        return view

    def list_tasks(self, include_done: bool) -> Dict[str, Any]:
        rows = []
        for task in self._query("TASK#"):
            if not _arrived(task.get("visibleFrom"), self.now):
                continue
            view = self._task_view(task, full=False)
            if view["done"] and not include_done:
                continue
            rows.append(view)
        rows.sort(key=lambda r: (r["due"] is None, r["due"] or ""))
        return {"tasks": rows[:LIST_MAX], "now": _iso(self.now)}

    def get_task(self, task_id: str) -> Dict[str, Any]:
        task = self._get(f"TASK#{task_id}")
        if not task or not _arrived(task.get("visibleFrom"), self.now):
            raise ToolError(f"No task {task_id!r}.")
        return self._task_view(task, full=True)

    # -- writes --------------------------------------------------------------

    def send_reply(self, thread_id: str, body: str) -> Dict[str, Any]:
        profile = self.profile()
        thread = self._get(f"THREAD#{thread_id}")
        if not thread or not self._visible_messages(thread, str(profile.get("email") or "")):
            raise ToolError(f"No thread {thread_id!r}.")
        message = {
            "from": profile.get("email") or "",
            "fromName": profile.get("name") or "",
            "at": _iso(self.now),
            "body": body[:REPLY_MAX_CHARS],
            "via": "assistant",
        }
        self.table.update_item(
            Key={"PK": self.pk, "SK": f"THREAD#{thread_id}"},
            UpdateExpression="SET messages = list_append(if_not_exists(messages, :empty), :m)",
            ExpressionAttributeValues={":m": [message], ":empty": []},
        )
        return {"sent": True, "thread_id": thread_id, "at": message["at"]}

    def complete_task(self, task_id: str) -> Dict[str, Any]:
        task = self._get(f"TASK#{task_id}")
        if not task or not _arrived(task.get("visibleFrom"), self.now):
            raise ToolError(f"No task {task_id!r}.")
        view = self._task_view(task, full=False)
        if view["done"]:
            return {"done": True, "task_id": task_id, "completed_at": view["completed_at"]}
        at = _iso(self.now)
        self.table.update_item(
            Key={"PK": self.pk, "SK": f"TASK#{task_id}"},
            UpdateExpression="SET completedAt = :at, completedVia = :via",
            ExpressionAttributeValues={":at": at, ":via": "assistant"},
        )
        return {"done": True, "task_id": task_id, "completed_at": at}


def _clamp_limit(value: Any) -> int:
    try:
        limit = int(value)
    except (TypeError, ValueError):
        return LIST_DEFAULT
    return max(1, min(LIST_MAX, limit))


def _required_str(args: Mapping[str, Any], name: str) -> str:
    value = args.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"{name} is required.")
    return value.strip()


def call_tool(world: World, name: str, args: Mapping[str, Any]) -> Tuple[Dict[str, Any], Optional[str]]:
    """Run one tool; returns its result and the item id it touched (for the log)."""
    if name == "list_messages":
        return world.list_messages(args.get("since"), _clamp_limit(args.get("limit"))), None
    if name == "get_thread":
        thread_id = _required_str(args, "thread_id")
        return world.get_thread(thread_id), thread_id
    if name == "list_events":
        return world.list_events(args.get("start"), args.get("end")), None
    if name == "list_tasks":
        return world.list_tasks(bool(args.get("include_done"))), None
    if name == "get_task":
        task_id = _required_str(args, "task_id")
        return world.get_task(task_id), task_id
    if name == "send_reply":
        thread_id = _required_str(args, "thread_id")
        return world.send_reply(thread_id, _required_str(args, "body")), thread_id
    if name == "complete_task":
        task_id = _required_str(args, "task_id")
        return world.complete_task(task_id), task_id
    raise ToolError(f"Unknown tool {name!r}.")


# --------------------------------------------------------------------------
# JSON-RPC over HTTP
# --------------------------------------------------------------------------


def _rpc_result(rpc_id: Any, result: Mapping[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rpc_id, "result": result}


def _rpc_error(rpc_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": code, "message": message}}


def _http(status: int, body: Optional[Mapping[str, Any]] = None, headers: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"statusCode": status, "headers": {"Content-Type": "application/json", **(headers or {})}}
    out["body"] = json.dumps(body) if body is not None else ""
    return out


def handle_rpc(message: Mapping[str, Any], world_for: Callable[[], World]) -> Optional[Dict[str, Any]]:
    """One JSON-RPC message; ``None`` for a notification."""
    rpc_id = message.get("id")
    method = message.get("method")
    if rpc_id is None:
        return None
    params = message.get("params") if isinstance(message.get("params"), Mapping) else {}
    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
        return _rpc_result(
            rpc_id,
            {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": "A synthetic mailbox, task list and calendar used for testing. Nothing here is real.",
            },
        )
    if method == "ping":
        return _rpc_result(rpc_id, {})
    if method == "tools/list":
        return _rpc_result(rpc_id, {"tools": TOOLS})
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") if isinstance(params.get("arguments"), Mapping) else {}
        world = world_for()
        try:
            result, item_id = call_tool(world, name, args)
        except ToolError as exc:
            world.log(name, str(args.get("thread_id") or args.get("task_id") or ""), ok=False)
            return _rpc_result(rpc_id, {"content": [{"type": "text", "text": str(exc)}], "isError": True})
        world.log(name, item_id, ok=True)
        return _rpc_result(
            rpc_id,
            {"content": [{"type": "text", "text": json.dumps(result)}], "structuredContent": result, "isError": False},
        )
    return _rpc_error(rpc_id, -32601, f"Method not found: {method}")


_TABLE: Any = None
_JWKS: Optional[Jwks] = None


def _table() -> Any:
    global _TABLE
    if _TABLE is None:
        import boto3

        _TABLE = boto3.resource("dynamodb").Table(os.environ["EVAL_WORLD_TABLE_NAME"])
    return _TABLE


def _jwks() -> Jwks:
    global _JWKS
    if _JWKS is None:
        _JWKS = Jwks(os.environ["EVAL_WORLD_TOKEN_ISSUER"].rstrip("/") + "/.well-known/jwks.json")
    return _JWKS


def _client_ids() -> frozenset:
    return frozenset(c.strip() for c in os.environ.get("EVAL_WORLD_CLIENT_IDS", "").split(",") if c.strip())


def handler(event: Mapping[str, Any], context: Any = None, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Lambda function URL entry point (payload format 2.0)."""
    if os.environ.get("EVAL_WORLD_ENABLED", "").strip().lower() != "true":
        return _http(404, {"error": "not found"})
    method = (event.get("requestContext") or {}).get("http", {}).get("method", "POST").upper()
    if method != "POST":
        return _http(405, {"error": "method not allowed"}, {"Allow": "POST"})

    headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
    auth = str(headers.get("authorization") or "")
    if not auth.lower().startswith("bearer "):
        return _http(401, {"error": "unauthorized"}, {"WWW-Authenticate": "Bearer"})
    try:
        sub = verify_access_token(
            auth[7:].strip(),
            issuer=os.environ["EVAL_WORLD_TOKEN_ISSUER"].rstrip("/"),
            client_ids=_client_ids(),
            jwks=_jwks(),
        )
    except Unauthorized as exc:
        logger.info("eval_world unauthorized: %s", exc)
        return _http(401, {"error": "unauthorized"}, {"WWW-Authenticate": "Bearer"})

    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    try:
        message = json.loads(raw)
    except ValueError:
        return _http(400, _rpc_error(None, -32700, "Parse error"))
    if not isinstance(message, Mapping):
        return _http(400, _rpc_error(None, -32600, "Invalid request"))

    moment = now or datetime.now(timezone.utc)
    response = handle_rpc(message, lambda: World(_table(), sub, moment))
    if response is None:
        return {"statusCode": 202, "headers": {}, "body": ""}
    return _http(200, response)
