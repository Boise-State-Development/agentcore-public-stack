"""Push: urgency, text, the APNs request, the APNs client and the sender (push-notifications.md §3–4)."""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from apis.shared.notification_prefs.models import NotificationPrefs
from apis.shared.notifications.models import Notification
from apis.shared.push import rules
from apis.shared.push.apns import ApnsClient, ApnsResult, ProviderToken
from apis.shared.push.config import ApnsSettings, apns_settings, ios_push_available
from apis.shared.push.sender import PushSender
from apis.shared.sessions_bff.models import DEVICE_KIND_NATIVE, DEVICE_KIND_TERMINAL, DevicePointer

SETTINGS = ApnsSettings(team_id="TEAM123456", key_id="KEY1234567", bundle_id="edu.example.agentcore")


def _key_pair() -> tuple[str, Any]:
    private = ec.generate_private_key(ec.SECP256R1())
    pem = private.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    return pem, private.public_key()


def _row(kind: str, payload: Optional[Dict[str, Any]] = None, **extra: Any) -> Notification:
    return Notification(
        notification_id="0001732800000000-abc",
        recipient_email="user@example.edu",
        kind=kind,
        payload=payload or {},
        created_at="2026-11-28T15:00:00Z",
        **extra,
    )


APPROVAL = {
    "scheduleId": "sched-1",
    "runId": "run-1",
    "sessionId": "sess-1",
    "label": "Inbox watcher",
    "expiresAt": "2026-12-05T15:00:00Z",
    "answerable": True,
    "prompts": [{"interruptId": "i-1", "kind": "tool_approval", "toolName": "send_message"}],
}


# ─── config ──────────────────────────────────────────────────────────


def test_apns_needs_all_three_ids(monkeypatch):
    monkeypatch.setenv("APNS_TEAM_ID", "T")
    monkeypatch.setenv("APNS_KEY_ID", "K")
    monkeypatch.setenv("APNS_BUNDLE_ID", "")
    assert apns_settings() is None
    monkeypatch.setenv("APNS_BUNDLE_ID", "b")
    assert apns_settings() == ApnsSettings("T", "K", "b")
    monkeypatch.delenv("PUSH_NOTIFICATIONS_ENABLED", raising=False)
    assert ios_push_available() is False
    monkeypatch.setenv("PUSH_NOTIFICATIONS_ENABLED", "true")
    assert ios_push_available() is True


# ─── rules ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "kind,payload,expected",
    [
        ("agent_needs_approval", {}, "now"),
        ("agent_needs_input", {"urgency": "fyi"}, "now"),
        ("agent_item", {"urgency": "fyi"}, "fyi"),
        ("agent_item", {}, "today"),
        ("agent_item", {"urgency": "bogus"}, "today"),
        ("connection_expiring", {"urgency": "now"}, "now"),
        ("schedule_paused", {"urgency": "fyi"}, "fyi"),
        ("handoff_needs_input", {}, "today"),
        ("handoff_done", {}, "fyi"),
        ("project_invited", {"urgency": "now"}, "fyi"),
        ("quota_request_decided", {}, "fyi"),
    ],
)
def test_urgency(kind, payload, expected):
    assert rules.urgency_for(kind, payload) == expected


def test_a_findings_model_written_title_never_reaches_the_lock_screen():
    row = _row("agent_item", {"label": "Inbox watcher", "title": "Reply from the provost about the budget"})
    request = rules.build_request(row, urgency="today", badge=1, bundle_id=SETTINGS.bundle_id)
    assert "provost" not in json.dumps(request.body)
    assert request.body["aps"]["alert"] == {"title": "Inbox watcher", "body": "Found something new"}


def test_a_tool_name_never_reaches_the_lock_screen():
    request = rules.build_request(_row("agent_needs_approval", APPROVAL), urgency="now", badge=2, bundle_id="b")
    assert "send_message" not in json.dumps(request.body)
    assert request.body["aps"]["alert"]["body"] == "Waiting for you: approve a tool call"


def test_a_single_answerable_approval_gets_the_action_category_and_is_time_sensitive():
    now = time.time()
    request = rules.build_request(_row("agent_needs_approval", APPROVAL), urgency="now", badge=3, bundle_id="b", now=now)
    aps = request.body["aps"]
    assert aps["category"] == rules.APPROVAL_CATEGORY
    assert aps["interruption-level"] == "time-sensitive"
    assert aps["badge"] == 3 and aps["thread-id"] == "sched-1" and aps["mutable-content"] == 1
    assert request.body["notificationId"] == "0001732800000000-abc"
    assert request.body["sessionId"] == "sess-1"
    assert request.headers["apns-priority"] == "10"
    assert request.headers["apns-collapse-id"] == "0001732800000000-abc"
    assert request.headers["apns-topic"] == "b" and request.headers["apns-push-type"] == "alert"


def test_the_push_expires_with_the_pause():
    now = 1_764_000_000.0
    payload = {**APPROVAL, "expiresAt": "2025-11-25T00:00:00Z"}
    expected = 1_764_028_800
    request = rules.build_request(_row("agent_needs_approval", payload), urgency="now", badge=0, bundle_id="b", now=now)
    assert request.headers["apns-expiration"] == str(expected)
    item = rules.build_request(_row("agent_item", {"label": "x"}), urgency="today", badge=0, bundle_id="b", now=now)
    assert item.headers["apns-expiration"] == str(int(now) + rules.DEFAULT_EXPIRY_SECONDS)


@pytest.mark.parametrize(
    "payload",
    [
        {**APPROVAL, "answerable": False},
        {**APPROVAL, "prompts": APPROVAL["prompts"] * 2},
        # A standing thread's task is answered in the app, never the lock screen (§9.6).
        {**APPROVAL, "handoffId": "h-1", "threadSessionId": "thread-day-1"},
    ],
)
def test_no_action_category_unless_the_lock_screen_can_answer_it(payload):
    request = rules.build_request(_row("agent_needs_approval", payload), urgency="now", badge=0, bundle_id="b")
    assert "category" not in request.body["aps"]
    assert "interruption-level" in request.body["aps"]


def test_a_long_label_is_cut_and_a_missing_one_has_a_fallback():
    long = rules.alert_text(_row("agent_item", {"label": "x" * 200}))[0]
    assert len(long) == rules.LABEL_MAX_CHARS and long.endswith("…")
    assert rules.alert_text(_row("schedule_paused", {}))[0] == "Scheduled run"
    assert rules.alert_text(_row("project_invited", project_name="Grants"))[0] == "Grants"


def test_a_today_row_is_not_time_sensitive():
    request = rules.build_request(_row("agent_item", {"label": "x"}), urgency="today", badge=0, bundle_id="b")
    assert "interruption-level" not in request.body["aps"]
    assert request.headers["apns-priority"] == "5"


# ─── APNs client ─────────────────────────────────────────────────────


def test_the_provider_token_is_signed_and_reused_for_fifty_minutes():
    pem, public = _key_pair()
    clock = [1000.0]
    provider = ProviderToken(SETTINGS, pem, clock=lambda: clock[0])
    first = provider.get()
    assert jwt.get_unverified_header(first)["kid"] == SETTINGS.key_id
    claims = jwt.decode(first, public, algorithms=["ES256"])
    assert claims == {"iss": SETTINGS.team_id, "iat": 1000}
    clock[0] += 49 * 60
    assert provider.get() == first
    clock[0] += 2 * 60
    assert provider.get() != first


def _client_with(responses: List[httpx.Response], seen: List[httpx.Request]) -> ApnsClient:
    pem, _ = _key_pair()

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return responses.pop(0)

    return ApnsClient(SETTINGS, pem, transport=httpx.MockTransport(handler), retry_delay=0)


@pytest.mark.asyncio
async def test_a_send_posts_to_the_device_on_its_own_host():
    seen: List[httpx.Request] = []
    client = _client_with([httpx.Response(200)], seen)
    request = rules.build_request(_row("agent_item", {"label": "x"}), urgency="today", badge=1, bundle_id="b")

    result = await client.send("ab" * 32, "sandbox", request)

    assert result.delivered
    assert str(seen[0].url) == f"https://api.sandbox.push.apple.com/3/device/{'ab' * 32}"
    assert seen[0].headers["authorization"].startswith("bearer ")
    assert seen[0].headers["apns-topic"] == "b"
    assert json.loads(seen[0].content)["aps"]["alert"]["body"] == "Found something new"
    await client.aclose()


@pytest.mark.asyncio
async def test_production_tokens_go_to_production():
    seen: List[httpx.Request] = []
    client = _client_with([httpx.Response(200)], seen)
    await client.send("ab" * 32, "production", rules.ApnsRequest(headers={}, body={}))
    assert seen[0].url.host == "api.push.apple.com"


@pytest.mark.asyncio
async def test_a_dead_token_is_reported_and_not_retried():
    seen: List[httpx.Request] = []
    client = _client_with([httpx.Response(410, json={"reason": "Unregistered"})], seen)
    result = await client.send("ab" * 32, "sandbox", rules.ApnsRequest(headers={}, body={}))
    assert result.token_dead and not result.delivered and len(seen) == 1


@pytest.mark.asyncio
async def test_a_bad_device_token_is_dead():
    seen: List[httpx.Request] = []
    client = _client_with([httpx.Response(400, json={"reason": "BadDeviceToken"})], seen)
    assert (await client.send("ab" * 32, "sandbox", rules.ApnsRequest(headers={}, body={}))).token_dead


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [429, 500, 503])
async def test_a_throttle_or_server_error_is_retried_once(status):
    seen: List[httpx.Request] = []
    client = _client_with([httpx.Response(status), httpx.Response(200)], seen)
    assert (await client.send("ab" * 32, "sandbox", rules.ApnsRequest(headers={}, body={}))).delivered
    assert len(seen) == 2


@pytest.mark.asyncio
async def test_a_stale_provider_token_is_re_signed_once():
    seen: List[httpx.Request] = []
    client = _client_with(
        [httpx.Response(403, json={"reason": "ExpiredProviderToken"}), httpx.Response(200)], seen
    )
    assert (await client.send("ab" * 32, "sandbox", rules.ApnsRequest(headers={}, body={}))).delivered
    assert len(seen) == 2


@pytest.mark.asyncio
async def test_an_unknown_environment_sends_nothing():
    seen: List[httpx.Request] = []
    client = _client_with([], seen)
    assert (await client.send("ab" * 32, "staging", rules.ApnsRequest(headers={}, body={}))).status == 0
    assert seen == []


# ─── sender ──────────────────────────────────────────────────────────


class _User:
    user_id = "user-1"


class FakeUsers:
    def __init__(self, user: Any = _User()):
        self.user = user

    async def get_user_by_email(self, email: str) -> Any:
        return self.user


class FakeSessions:
    def __init__(self, pointers: List[DevicePointer], live: set[str]):
        self.pointers = pointers
        self.live = live
        self.cleared: List[tuple] = []
        #: ``PUSHDAY#`` counts by local day, and every slot asked for.
        self.push_days: Dict[str, int] = {}
        self.slots: List[tuple] = []
        self.count_fails = False

    async def list_device_pointers(self, user_id: str) -> List[DevicePointer]:
        return self.pointers

    async def live_session_ids(self, session_ids: List[str]) -> set[str]:
        return {s for s in session_ids if s in self.live}

    async def clear_device_push(self, user_id: str, device_id: str, *, only_token: Optional[str] = None) -> bool:
        self.cleared.append((user_id, device_id, only_token))
        return True

    async def take_push_slot(self, user_id: str, day: str, *, limit: int, ttl: int) -> bool:
        self.slots.append((user_id, day, limit, ttl))
        if self.count_fails:
            raise RuntimeError("throttled")
        if self.push_days.get(day, 0) >= limit:
            return False
        self.push_days[day] = self.push_days.get(day, 0) + 1
        return True


class FakeInbox:
    def __init__(self) -> None:
        self.filters: List[Any] = []

    def unread_count(self, email: str, *, counts: Any = None) -> int:
        self.filters.append(counts)
        return 4


class FakePrefs:
    def __init__(self, prefs: Optional[NotificationPrefs] = None, *, fails: bool = False):
        self.prefs = prefs or NotificationPrefs()
        self.fails = fails

    async def get(self, user_id: str) -> NotificationPrefs:
        if self.fails:
            raise RuntimeError("throttled")
        return self.prefs


class FakeApns:
    def __init__(self, results: Dict[str, ApnsResult]):
        self.results = results
        self.sent: List[tuple] = []

    async def send(self, device_token: str, environment: str, request: rules.ApnsRequest) -> ApnsResult:
        self.sent.append((device_token, environment, request))
        return self.results.get(device_token, ApnsResult(status=200))


def _pointer(session_id: str, token: Optional[str], *, kind: str = DEVICE_KIND_NATIVE, env: str = "sandbox") -> DevicePointer:
    return DevicePointer(
        device_id=f"dev-{session_id}",
        session_id=session_id,
        user_id="user-1",
        kind=kind,
        created_at=0,
        ttl=0,
        apns_token=token,
        apns_environment=env if token else None,
    )


#: 2026-11-28 15:00 UTC: 08:00 in America/Denver, a Saturday.
AFTERNOON_UTC = 1_795_878_000.0


def _sender(
    sessions: FakeSessions,
    apns: FakeApns,
    users: Any = None,
    *,
    prefs: Optional[FakePrefs] = None,
    inbox: Optional[FakeInbox] = None,
    at: float = AFTERNOON_UTC,
) -> PushSender:
    return PushSender(
        settings=SETTINGS,
        apns=apns,
        users=users or FakeUsers(),
        sessions=sessions,
        inbox=inbox or FakeInbox(),
        prefs=prefs or FakePrefs(),
        clock=lambda: at,
    )


@pytest.mark.asyncio
async def test_a_waiting_run_goes_to_every_signed_in_phone_and_nowhere_else():
    sessions = FakeSessions(
        [
            _pointer("phone", "aa" * 32),
            _pointer("ipad", "bb" * 32, env="production"),
            _pointer("signed-out", "cc" * 32),
            _pointer("no-token", None),
            _pointer("terminal", "dd" * 32, kind=DEVICE_KIND_TERMINAL),
        ],
        live={"phone", "ipad", "terminal", "no-token"},
    )
    apns = FakeApns({})

    summary = await _sender(sessions, apns).handle(_row("agent_needs_approval", APPROVAL))

    assert summary.sent == 2 and summary.failed == 0
    assert sorted((token, env) for token, env, _ in apns.sent) == [("aa" * 32, "sandbox"), ("bb" * 32, "production")]
    assert apns.sent[0][2].body["aps"]["badge"] == 4


@pytest.mark.asyncio
async def test_an_fyi_row_sends_nothing_by_default_and_reads_no_devices():
    sessions = FakeSessions([_pointer("phone", "aa" * 32)], live={"phone"})
    sessions.list_device_pointers = None  # type: ignore[assignment]  # never called
    summary = await _sender(sessions, FakeApns({})).handle(_row("project_invited"))
    assert summary.skipped == "channel"


@pytest.mark.asyncio
async def test_an_unknown_recipient_or_no_phone_sends_nothing():
    apns = FakeApns({})
    assert (await _sender(FakeSessions([], set()), apns, users=FakeUsers(None)).handle(_row("agent_needs_input"))).skipped == "no_user"
    assert (await _sender(FakeSessions([], set()), apns).handle(_row("agent_needs_input"))).skipped == "no_device"
    assert (await _sender(FakeSessions([_pointer("p", "aa" * 32)], set()), apns).handle(_row("agent_needs_input"))).skipped == "no_live_device"
    assert apns.sent == []


@pytest.mark.asyncio
async def test_a_dead_token_is_cleared_on_condition_it_is_still_that_token():
    sessions = FakeSessions([_pointer("phone", "aa" * 32), _pointer("ipad", "bb" * 32)], live={"phone", "ipad"})
    apns = FakeApns({"aa" * 32: ApnsResult(status=410, reason="Unregistered"), "bb" * 32: ApnsResult(status=500)})

    summary = await _sender(sessions, apns).handle(_row("agent_item", {"label": "w", "urgency": "now"}))

    assert summary.sent == 0 and summary.failed == 2 and summary.dropped_tokens == 1
    assert sessions.cleared == [("user-1", "dev-phone", "aa" * 32)]


# ─── notification preferences (P.3, proactive-trust §6) ─────────────────

DENVER_NIGHTS = NotificationPrefs.model_validate(
    {"timezone": "America/Denver", "quietHours": {"start": "21:00", "end": "07:00"}}
)
#: 12:00 UTC on the same Saturday: 05:00 in Denver, inside 21:00–07:00.
EARLY_MORNING_UTC = AFTERNOON_UTC - 3 * 3600
#: 14:00 UTC: 07:00 in Denver, the minute quiet hours end.
QUIET_ENDS_UTC = AFTERNOON_UTC - 3600

PHONE = [_pointer("phone", "aa" * 32)]


def _phone() -> FakeSessions:
    return FakeSessions(list(PHONE), live={"phone"})


@pytest.mark.asyncio
async def test_a_today_row_inside_quiet_hours_is_held_and_one_after_they_end_is_sent():
    apns = FakeApns({})
    item = _row("agent_item", {"label": "w", "urgency": "today"})

    held = await _sender(_phone(), apns, prefs=FakePrefs(DENVER_NIGHTS), at=EARLY_MORNING_UTC).handle(item)
    assert held.skipped == "quiet_hours" and apns.sent == []

    # Held means dropped, not queued (push-notifications §3.4 step 2): the next row once
    # quiet hours end goes out, and the badge it carries counts the one held back.
    sent = await _sender(_phone(), apns, prefs=FakePrefs(DENVER_NIGHTS), at=QUIET_ENDS_UTC).handle(item)
    assert sent.sent == 1 and len(apns.sent) == 1


@pytest.mark.asyncio
async def test_a_now_row_breaks_through_quiet_hours_unless_the_user_turned_that_off():
    approval = _row("agent_needs_approval", APPROVAL)
    apns = FakeApns({})
    through = await _sender(_phone(), apns, prefs=FakePrefs(DENVER_NIGHTS), at=EARLY_MORNING_UTC).handle(approval)
    assert through.sent == 1

    strict = DENVER_NIGHTS.model_copy(update={"now_breaks_through": False})
    held = await _sender(_phone(), apns, prefs=FakePrefs(strict), at=EARLY_MORNING_UTC).handle(approval)
    assert held.skipped == "quiet_hours" and len(apns.sent) == 1

    outside = await _sender(_phone(), apns, prefs=FakePrefs(strict), at=AFTERNOON_UTC).handle(approval)
    assert outside.sent == 1


@pytest.mark.asyncio
async def test_channels_decide_which_urgencies_push():
    prefs = NotificationPrefs.model_validate(
        {"channels": {"now": ["bell", "push"], "today": ["bell"], "fyi": ["bell", "push"]}}
    )
    apns = FakeApns({})
    assert (await _sender(_phone(), apns, prefs=FakePrefs(prefs)).handle(_row("handoff_needs_input"))).skipped == "channel"
    assert (await _sender(_phone(), apns, prefs=FakePrefs(prefs)).handle(_row("project_invited"))).sent == 1


@pytest.mark.asyncio
async def test_unreadable_preferences_push_only_now_rows():
    apns = FakeApns({})
    broken = FakePrefs(fails=True)
    assert (await _sender(_phone(), apns, prefs=broken).handle(_row("handoff_needs_input"))).skipped == "channel"
    assert (await _sender(_phone(), apns, prefs=broken).handle(_row("agent_needs_input"))).sent == 1


@pytest.mark.asyncio
async def test_the_app_badge_follows_the_bell_rule():
    inbox = FakeInbox()
    await _sender(_phone(), FakeApns({}), inbox=inbox).handle(_row("agent_needs_input"))
    assert inbox.filters == [None]  # the default: a plain count

    quiet_fyi = NotificationPrefs.model_validate({"channels": {"now": ["bell", "push"], "today": ["bell", "push"], "fyi": []}})
    inbox = FakeInbox()
    await _sender(_phone(), FakeApns({}), inbox=inbox, prefs=FakePrefs(quiet_fyi)).handle(_row("agent_needs_input"))
    (counts,) = inbox.filters
    assert counts("project_invited", {}) is False
    assert counts("agent_item", {"urgency": "fyi"}) is False
    assert counts("agent_item", {"urgency": "today"}) is True
    assert counts("agent_needs_input", {}) is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sessions, users, prefs, reason",
    [
        (lambda: FakeSessions([], set()), FakeUsers(None), None, "no_user"),
        (lambda: FakeSessions([], set()), None, None, "no_device"),
        (lambda: FakeSessions([_pointer("p", "aa" * 32)], set()), None, None, "no_live_device devices=1"),
        (_phone, None, FakePrefs(DENVER_NIGHTS), "quiet_hours"),
    ],
)
async def test_every_skip_says_why_in_ids_and_enums(caplog, sessions, users, prefs, reason):
    caplog.set_level("INFO", logger="apis.shared.push.sender")
    sender = _sender(sessions(), FakeApns({}), users=users, prefs=prefs, at=EARLY_MORNING_UTC)
    await sender.handle(_row("agent_item", {"label": "w", "urgency": "today"}))
    (line,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Push skipped")]
    assert line == f"Push skipped: kind=agent_item notification=0001732800000000-abc urgency=today reason={reason}"
    assert "user@example.edu" not in caplog.text and "aa" * 32 not in caplog.text


# ─── the daily push limit (hold-for-brief-and-daily-limit.md §4) ──────

LIMIT_TWO = NotificationPrefs.model_validate({"timezone": "America/Denver", "dailyPushLimit": 2})
FINDING = _row("agent_item", {"label": "w", "urgency": "today"})


@pytest.mark.asyncio
async def test_findings_past_the_daily_limit_are_held():
    sessions, apns = _phone(), FakeApns({})
    sender = _sender(sessions, apns, prefs=FakePrefs(LIMIT_TWO))

    assert [(await sender.handle(FINDING)).sent for _ in range(2)] == [1, 1]
    held = await sender.handle(FINDING)

    assert held.skipped == "daily_limit" and len(apns.sent) == 2
    # Counted on the user's local day: 08:00 Saturday in Denver.
    assert sessions.push_days == {"2026-11-28": 2}
    assert {(user, day, limit) for user, day, limit, _ in sessions.slots} == {("user-1", "2026-11-28", 2)}


@pytest.mark.asyncio
async def test_now_items_and_waiting_runs_are_never_limited_and_use_no_slot():
    sessions, apns = _phone(), FakeApns({})
    sessions.push_days = {"2026-11-28": 2}  # the day's limit is already used
    sender = _sender(sessions, apns, prefs=FakePrefs(LIMIT_TWO))

    assert (await sender.handle(_row("agent_item", {"label": "w", "urgency": "now"}))).sent == 1
    assert (await sender.handle(_row("agent_needs_approval", APPROVAL))).sent == 1
    assert (await sender.handle(_row("agent_needs_input"))).sent == 1
    assert (await sender.handle(_row("schedule_paused", {"label": "w"}))).sent == 1
    assert sessions.slots == [] and sessions.push_days == {"2026-11-28": 2}


@pytest.mark.asyncio
async def test_a_row_held_for_another_reason_uses_no_slot():
    prefs = LIMIT_TWO.model_copy(update={"quiet_hours": DENVER_NIGHTS.quiet_hours})
    sessions = _phone()
    # Inside quiet hours, and an fyi finding that doesn't push by default.
    assert (await _sender(sessions, FakeApns({}), prefs=FakePrefs(prefs), at=EARLY_MORNING_UTC).handle(FINDING)).skipped == "quiet_hours"
    assert (await _sender(sessions, FakeApns({}), prefs=FakePrefs(LIMIT_TWO)).handle(_row("agent_item", {"urgency": "fyi"}))).skipped == "channel"
    assert sessions.slots == []


@pytest.mark.asyncio
async def test_no_phone_to_buzz_uses_no_slot():
    signed_out = FakeSessions([_pointer("phone", "aa" * 32)], live=set())
    assert (await _sender(signed_out, FakeApns({}), prefs=FakePrefs(LIMIT_TWO)).handle(FINDING)).skipped == "no_live_device"
    no_phone = FakeSessions([], set())
    assert (await _sender(no_phone, FakeApns({}), prefs=FakePrefs(LIMIT_TWO)).handle(FINDING)).skipped == "no_device"
    assert signed_out.slots == [] and no_phone.slots == []


@pytest.mark.asyncio
async def test_no_limit_writes_no_count():
    sessions = _phone()
    for _ in range(3):
        assert (await _sender(sessions, FakeApns({})).handle(FINDING)).sent == 1
    assert sessions.slots == []


@pytest.mark.asyncio
async def test_a_count_that_cant_be_written_pushes_anyway():
    sessions = _phone()
    sessions.count_fails = True
    assert (await _sender(sessions, FakeApns({}), prefs=FakePrefs(LIMIT_TWO)).handle(FINDING)).sent == 1
    assert len(sessions.slots) == 1


@pytest.mark.asyncio
async def test_a_push_held_by_the_daily_limit_says_so(caplog):
    caplog.set_level("INFO", logger="apis.shared.push.sender")
    sessions = _phone()
    sessions.push_days = {"2026-11-28": 2}
    await _sender(sessions, FakeApns({}), prefs=FakePrefs(LIMIT_TWO)).handle(FINDING)
    (line,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Push skipped")]
    assert line == "Push skipped: kind=agent_item notification=0001732800000000-abc urgency=today reason=daily_limit limit=2"
