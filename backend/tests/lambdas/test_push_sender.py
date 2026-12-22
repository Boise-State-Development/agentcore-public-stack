"""The push-sender Lambda's handler: which stream records it acts on (push-notifications.md §3.4)."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
from boto3.dynamodb.types import TypeSerializer

HANDLER_DIR = Path(__file__).resolve().parents[2] / "src" / "lambdas" / "push_sender"


@pytest.fixture
def handler(monkeypatch):
    monkeypatch.syspath_prepend(str(HANDLER_DIR))
    sys.modules.pop("handler", None)
    module = importlib.import_module("handler")
    yield module
    sys.modules.pop("handler", None)


def _image(item: Dict[str, Any]) -> Dict[str, Any]:
    serializer = TypeSerializer()
    return {key: serializer.serialize(value) for key, value in item.items()}


def _record(item: Dict[str, Any], event: str = "INSERT") -> Dict[str, Any]:
    return {"eventName": event, "dynamodb": {"NewImage": _image(item)}}


INBOX_ROW = {
    "PK": "INBOX#user@example.edu",
    "SK": "NOTIF#0001732800000000-abc",
    "notificationId": "0001732800000000-abc",
    "recipientEmail": "user@example.edu",
    "kind": "agent_needs_input",
    "payload": {"label": "Inbox watcher", "scheduleId": "sched-1"},
    "createdAt": "2026-11-28T15:00:00Z",
    "ttl": 1_800_000_000,
}


def test_an_inserted_inbox_row_is_read_as_a_notification(handler):
    notification = handler.notification_from_record(_record(INBOX_ROW))
    assert notification.kind == "agent_needs_input"
    assert notification.recipient_email == "user@example.edu"
    assert notification.payload["label"] == "Inbox watcher"


@pytest.mark.parametrize(
    "record",
    [
        _record(INBOX_ROW, event="MODIFY"),
        _record(INBOX_ROW, event="REMOVE"),
        _record({**INBOX_ROW, "PK": "PROJECT#p-1"}),
        _record({**INBOX_ROW, "SK": "OTHER#1"}),
        _record({**INBOX_ROW, "kind": "not_a_kind"}),
        {"eventName": "INSERT", "dynamodb": {}},
    ],
)
def test_anything_else_is_ignored(handler, record):
    assert handler.notification_from_record(record) is None


def test_the_flag_off_sends_nothing(handler, monkeypatch):
    monkeypatch.delenv("PUSH_NOTIFICATIONS_ENABLED", raising=False)
    monkeypatch.setattr(handler, "_get_sender", lambda: pytest.fail("built a sender while off"))
    assert handler.lambda_handler({"Records": [_record(INBOX_ROW)]}, None) == {"sent": 0}


def test_unconfigured_apns_sends_nothing(handler, monkeypatch):
    monkeypatch.setenv("PUSH_NOTIFICATIONS_ENABLED", "true")
    for name in ("APNS_TEAM_ID", "APNS_KEY_ID", "APNS_BUNDLE_ID"):
        monkeypatch.delenv(name, raising=False)
    assert handler.lambda_handler({"Records": [_record(INBOX_ROW)]}, None) == {"sent": 0}


def test_cdks_placeholder_key_is_not_a_signing_key(handler, monkeypatch):
    class FakeSecrets:
        def get_secret_value(self, SecretId: str) -> Dict[str, str]:
            return {"SecretString": "aRandomPlaceholderFromCloudFormation"}

    import boto3

    monkeypatch.setenv("APNS_SIGNING_KEY_SECRET_ARN", "arn:aws:secretsmanager:us-west-2:111111111111:secret:x")
    monkeypatch.setattr(boto3, "client", lambda name, **_: FakeSecrets())
    assert handler._signing_key() is None


def test_a_record_that_fails_never_stops_the_batch(handler, monkeypatch):
    calls: List[str] = []

    class Sender:
        async def handle(self, notification):
            calls.append(notification.notification_id)
            if len(calls) == 1:
                raise RuntimeError("boom")

            class Summary:
                sent = 1

            return Summary()

    monkeypatch.setenv("PUSH_NOTIFICATIONS_ENABLED", "true")
    monkeypatch.setattr(handler, "_get_sender", lambda: Sender())
    second = {**INBOX_ROW, "SK": "NOTIF#2", "notificationId": "2"}
    assert handler.lambda_handler({"Records": [_record(INBOX_ROW), _record(second)]}, None) == {"sent": 1}
    assert calls == ["0001732800000000-abc", "2"]


def test_a_batch_says_what_it_was_given(handler, monkeypatch, caplog):
    class Sender:
        async def handle(self, notification):
            class Summary:
                sent = 1

            return Summary()

    monkeypatch.setenv("PUSH_NOTIFICATIONS_ENABLED", "true")
    monkeypatch.setattr(handler, "_get_sender", lambda: Sender())
    caplog.set_level("INFO")
    handler.lambda_handler({"Records": [_record(INBOX_ROW), _record(INBOX_ROW, event="MODIFY")]}, None)
    assert "Push batch: records=2 ignored=1 sent=1" in caplog.text


@pytest.mark.asyncio
async def test_a_send_never_logs_the_device_token(handler, caplog):
    """httpx logs each request URL at INFO, and an APNs URL ends in the token (push spec §3.1)."""
    import httpx
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    from apis.shared.push.apns import ApnsClient
    from apis.shared.push.config import ApnsSettings
    from apis.shared.push.rules import ApnsRequest

    pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    client = ApnsClient(
        ApnsSettings("TEAM123456", "KEY1234567", "org.example.app"),
        pem,
        transport=httpx.MockTransport(lambda request: httpx.Response(200)),
        retry_delay=0,
    )
    caplog.set_level("INFO")  # the root level the handler runs at; its own setting must win for httpx
    token = "cd" * 32
    assert (await client.send(token, "sandbox", ApnsRequest(headers={}, body={}))).delivered
    await client.aclose()
    assert token not in caplog.text
