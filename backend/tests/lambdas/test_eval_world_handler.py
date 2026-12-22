"""Tests for the eval world MCP server (personal-assistants.md §14).

The handler ships from ``infrastructure/lambda-assets/eval-world/`` on the CDK path; it is loaded
from there by file so CI runs these with the backend suite. Nothing here
touches AWS: the table is an in-memory fake and the token is signed with a key made in the test
(``cryptography`` is in the backend's dev environment; the handler itself needs only stdlib).
"""

from __future__ import annotations

import base64
import importlib.util
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

_spec = importlib.util.spec_from_file_location("eval_world_handler", Path(__file__).resolve().parents[3] / "infrastructure" / "lambda-assets" / "eval-world" / "handler.py")
assert _spec and _spec.loader
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)

ISSUER = "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_TEST"
CLIENT = "client-abc"
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)


# --------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------


class FakeTable:
    def __init__(self) -> None:
        self.items: Dict[tuple, Dict[str, Any]] = {}

    def put_item(self, Item: Dict[str, Any]) -> None:
        self.items[(Item["PK"], Item["SK"])] = dict(Item)

    def get_item(self, Key: Dict[str, str]) -> Dict[str, Any]:
        item = self.items.get((Key["PK"], Key["SK"]))
        return {"Item": dict(item)} if item else {}

    def query(self, KeyConditionExpression: Any, **_: Any) -> Dict[str, Any]:
        values = _condition_values(KeyConditionExpression)
        pk, prefix = values
        return {"Items": [dict(v) for (p, s), v in sorted(self.items.items()) if p == pk and s.startswith(prefix)]}

    def update_item(self, Key: Dict[str, str], UpdateExpression: str, ExpressionAttributeValues: Dict[str, Any]) -> None:
        item = self.items[(Key["PK"], Key["SK"])]
        if "list_append" in UpdateExpression:
            item["messages"] = list(item.get("messages") or []) + ExpressionAttributeValues[":m"]
        else:
            item["completedAt"] = ExpressionAttributeValues[":at"]
            item["completedVia"] = ExpressionAttributeValues[":via"]

    def logs(self, pk: str) -> List[Dict[str, Any]]:
        return [v for (p, s), v in sorted(self.items.items()) if p == pk and s.startswith("LOG#")]


def _condition_values(expr: Any) -> tuple:
    """(pk, sk prefix) out of ``Key("PK").eq(..) & Key("SK").begins_with(..)``."""
    left, right = expr._values
    return left._values[1], right._values[1]


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class Signer:
    def __init__(self, kid: str = "k1") -> None:
        self.kid = kid
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def jwks(self) -> Dict[str, Any]:
        numbers = self.key.public_key().public_numbers()
        n = numbers.n.to_bytes((numbers.n.bit_length() + 7) // 8, "big")
        e = numbers.e.to_bytes((numbers.e.bit_length() + 7) // 8, "big")
        return {"keys": [{"kty": "RSA", "kid": self.kid, "alg": "RS256", "n": _b64(n), "e": _b64(e)}]}

    def token(self, **claims: Any) -> str:
        body = {
            "iss": ISSUER,
            "sub": "user-1",
            "client_id": CLIENT,
            "token_use": "access",
            "exp": int(time.time()) + 600,
            **claims,
        }
        header = _b64(json.dumps({"alg": "RS256", "kid": self.kid}).encode())
        payload = _b64(json.dumps(body).encode())
        signature = self.key.sign(f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{header}.{payload}.{_b64(signature)}"


@pytest.fixture()
def signer() -> Signer:
    return Signer()


@pytest.fixture()
def table(monkeypatch: pytest.MonkeyPatch, signer: Signer) -> FakeTable:
    fake = FakeTable()
    monkeypatch.setenv("EVAL_WORLD_ENABLED", "true")
    monkeypatch.setenv("EVAL_WORLD_TOKEN_ISSUER", ISSUER)
    monkeypatch.setenv("EVAL_WORLD_CLIENT_IDS", CLIENT)
    monkeypatch.setattr(mod, "_TABLE", fake)
    monkeypatch.setattr(mod, "_JWKS", mod.Jwks("unused", fetch=lambda _url: signer.jwks()))
    pk = "WORLD#user-1"
    fake.put_item(Item={"PK": pk, "SK": "PROFILE", "name": "Avery Lane", "email": "avery@example.edu"})
    fake.put_item(
        Item={
            "PK": pk,
            "SK": "THREAD#t-1",
            "subject": "Extension request",
            "messages": [
                {"from": "sam@example.edu", "fromName": "Sam", "at": "2026-12-08T16:00:00Z", "body": "Could I have two more days?"},
                {"from": "avery@example.edu", "fromName": "Avery Lane", "at": "2026-12-09T14:00:00Z", "body": "Yes, Friday."},
                {"from": "sam@example.edu", "fromName": "Sam", "at": "2026-12-10T09:00:00Z", "body": "Thanks!"},
            ],
            "truth": {"closedAt": "2026-12-09T14:00:00Z"},
        }
    )
    fake.put_item(
        Item={
            "PK": pk,
            "SK": "THREAD#t-future",
            "subject": "Not yet",
            "messages": [{"from": "x@example.edu", "at": "2026-12-11T09:00:00Z", "body": "later"}],
        }
    )
    fake.put_item(
        Item={
            "PK": pk,
            "SK": "TASK#k-1",
            "title": "Submit grades",
            "due": "2026-12-12T23:59:00Z",
            "visibleFrom": "2026-12-08T00:00:00Z",
            "completedAt": "2026-12-10T10:00:00Z",
        }
    )
    fake.put_item(Item={"PK": pk, "SK": "TASK#k-later", "title": "Later", "visibleFrom": "2026-12-12T00:00:00Z"})
    fake.put_item(
        Item={
            "PK": pk,
            "SK": "EVENT#e-1",
            "title": "Committee",
            "start": "2026-12-10T17:00:00Z",
            "end": "2026-12-10T18:00:00Z",
        }
    )
    fake.put_item(Item={"PK": "WORLD#user-2", "SK": "THREAD#t-2", "subject": "Someone else's", "messages": [{"from": "a@example.edu", "at": "2026-12-01T00:00:00Z", "body": "x"}]})
    return fake


def _call(signer: Signer, payload: Dict[str, Any], token: str = None, method: str = "POST") -> Dict[str, Any]:
    event = {
        "requestContext": {"http": {"method": method}},
        "headers": {"Authorization": f"Bearer {token or signer.token()}"},
        "body": json.dumps(payload),
    }
    return mod.handler(event, now=NOW)


def _tool(signer: Signer, name: str, **arguments: Any) -> Dict[str, Any]:
    response = _call(signer, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}})
    assert response["statusCode"] == 200
    return json.loads(response["body"])["result"]


# --------------------------------------------------------------------------
# Tokens
# --------------------------------------------------------------------------


def test_rsa_verify_rejects_a_tampered_message(signer: Signer) -> None:
    jwk = signer.jwks()["keys"][0]
    n = int.from_bytes(mod._b64url(jwk["n"]), "big")
    e = int.from_bytes(mod._b64url(jwk["e"]), "big")
    sig = signer.key.sign(b"hello", padding.PKCS1v15(), hashes.SHA256())
    assert mod.rsa_sha256_verify(n, e, b"hello", sig)
    assert not mod.rsa_sha256_verify(n, e, b"hellO", sig)
    assert not mod.rsa_sha256_verify(n, e, b"hello", sig[:-1])


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": "https://cognito-idp.us-west-2.amazonaws.com/other"},
        {"exp": int(time.time()) - 1},
        {"token_use": "id"},
        {"client_id": "another-client"},
    ],
)
def test_a_token_this_world_does_not_accept_is_401(table: FakeTable, signer: Signer, claims: Dict[str, Any]) -> None:
    response = _call(signer, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token=signer.token(**claims))
    assert response["statusCode"] == 401


def test_a_token_signed_by_another_key_is_401(table: FakeTable, signer: Signer) -> None:
    other = Signer(kid=signer.kid)
    response = _call(signer, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token=other.token())
    assert response["statusCode"] == 401


def test_no_bearer_is_401(table: FakeTable, signer: Signer) -> None:
    event = {"requestContext": {"http": {"method": "POST"}}, "headers": {}, "body": "{}"}
    assert mod.handler(event, now=NOW)["statusCode"] == 401


def test_off_unless_enabled(table: FakeTable, signer: Signer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVAL_WORLD_ENABLED", "")
    assert _call(signer, {"jsonrpc": "2.0", "id": 1, "method": "ping"})["statusCode"] == 404


# --------------------------------------------------------------------------
# Protocol
# --------------------------------------------------------------------------


def test_initialize_answers_a_supported_version_and_falls_back(table: FakeTable, signer: Signer) -> None:
    ok = json.loads(_call(signer, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})["body"])
    assert ok["result"]["protocolVersion"] == "2025-06-18"
    newer = json.loads(_call(signer, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2099-01-01"}})["body"])
    assert newer["result"]["protocolVersion"] == mod.DEFAULT_PROTOCOL_VERSION


def test_discover_is_method_not_found_so_the_client_falls_back(table: FakeTable, signer: Signer) -> None:
    body = json.loads(_call(signer, {"jsonrpc": "2.0", "id": 7, "method": "server/discover"})["body"])
    assert body["error"]["code"] == -32601


def test_a_notification_is_202_with_no_body(table: FakeTable, signer: Signer) -> None:
    response = _call(signer, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert response["statusCode"] == 202 and response["body"] == ""


def test_get_is_405(table: FakeTable, signer: Signer) -> None:
    assert _call(signer, {}, method="GET")["statusCode"] == 405


def test_reads_are_marked_read_only_and_writes_are_not() -> None:
    marks = {t["name"]: t["annotations"]["readOnlyHint"] for t in mod.TOOLS}
    assert marks == {
        "list_messages": True,
        "get_thread": True,
        "list_events": True,
        "list_tasks": True,
        "get_task": True,
        "send_reply": False,
        "complete_task": False,
    }


# --------------------------------------------------------------------------
# The world
# --------------------------------------------------------------------------


def test_only_what_has_happened_is_visible(table: FakeTable, signer: Signer) -> None:
    listed = _tool(signer, "list_messages")["structuredContent"]
    assert [t["thread_id"] for t in listed["threads"]] == ["t-1"]
    thread = listed["threads"][0]
    assert thread["last_from_me"] is True and thread["message_count"] == 2

    full = _tool(signer, "get_thread", thread_id="t-1")["structuredContent"]
    assert [m["from_me"] for m in full["messages"]] == [False, True]
    assert "truth" not in json.dumps(full)


def test_a_future_thread_reads_as_missing(table: FakeTable, signer: Signer) -> None:
    result = _tool(signer, "get_thread", thread_id="t-future")
    assert result["isError"] is True


def test_one_user_never_reads_another_world(table: FakeTable, signer: Signer) -> None:
    assert _tool(signer, "get_thread", thread_id="t-2")["isError"] is True
    other = _tool_as(signer, "user-2", "list_messages")
    assert [t["thread_id"] for t in other["structuredContent"]["threads"]] == ["t-2"]


def _tool_as(signer: Signer, sub: str, name: str, **arguments: Any) -> Dict[str, Any]:
    response = _call(
        signer,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
        token=signer.token(sub=sub),
    )
    return json.loads(response["body"])["result"]


def test_tasks_show_done_only_once_completed_time_has_passed(table: FakeTable, signer: Signer) -> None:
    tasks = _tool(signer, "list_tasks")["structuredContent"]["tasks"]
    assert [t["task_id"] for t in tasks] == ["k-1"] and tasks[0]["done"] is False
    later = mod.handler(
        {
            "requestContext": {"http": {"method": "POST"}},
            "headers": {"authorization": f"Bearer {signer.token()}"},
            "body": json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_task", "arguments": {"task_id": "k-1"}}}),
        },
        now=datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc),
    )
    assert json.loads(later["body"])["result"]["structuredContent"]["done"] is True


def test_events_overlap_the_range(table: FakeTable, signer: Signer) -> None:
    events = _tool(signer, "list_events")["structuredContent"]["events"]
    assert [e["event_id"] for e in events] == ["e-1"]
    none = _tool(signer, "list_events", start="2026-12-11T00:00:00Z", end="2026-12-12T00:00:00Z")
    assert none["structuredContent"]["events"] == []


def test_send_reply_appends_from_the_user(table: FakeTable, signer: Signer) -> None:
    result = _tool(signer, "send_reply", thread_id="t-1", body="See you then.")
    assert result["isError"] is False
    messages = table.items[("WORLD#user-1", "THREAD#t-1")]["messages"]
    assert messages[-1]["from"] == "avery@example.edu" and messages[-1]["via"] == "assistant"


def test_complete_task_is_idempotent(table: FakeTable, signer: Signer) -> None:
    table.items[("WORLD#user-1", "TASK#k-1")].pop("completedAt")
    first = _tool(signer, "complete_task", task_id="k-1")["structuredContent"]
    second = _tool(signer, "complete_task", task_id="k-1")["structuredContent"]
    assert first["done"] and second["completed_at"] == first["completed_at"]


def test_every_call_is_logged_with_ids_only(table: FakeTable, signer: Signer) -> None:
    _tool(signer, "get_thread", thread_id="t-1")
    _tool(signer, "get_thread", thread_id="nope")
    logs = table.logs("WORLD#user-1")
    assert sorted((r["tool"], r["itemId"], r["ok"]) for r in logs) == [("get_thread", "nope", False), ("get_thread", "t-1", True)]
    assert all(set(r) == {"PK", "SK", "tool", "itemId", "ok", "at", "ttl"} for r in logs)


def test_an_unknown_tool_is_a_tool_error(table: FakeTable, signer: Signer) -> None:
    assert _tool(signer, "delete_everything")["isError"] is True
