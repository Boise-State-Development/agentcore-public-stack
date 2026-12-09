"""The eval world's simulator: PA.8's simulated users, acting in the app as their scripts say.

``docs/specs/personal-assistants.md`` §14 (PA.8b-2). An EventBridge rule runs this three times
a day. For each simulated user it finds a ``SIM`` / ``PERSONA#<key>`` row in the eval world's
table (written by ``backend/scripts/pa8_personas.py simulate``), signs in to the app the way a
person does (the Hosted UI, a BFF session cookie), and reacts to what the user's assistant
posted, through the same routes the web app calls:

- **Useful / Not useful** on each new finding (``POST /notifications/{id}/feedback``), judged
  against the world's truth at the moment it was posted: an item the user still owed is
  Useful, an item already handled is Not useful (a stale reminder), and a notice, an event or
  a finding that names no world item gets no answer, as most people leave most of them.
- **Decline** every approval or question a run waits on (``POST /notifications/{id}/respond``):
  the simulated users never let an assistant write.
- **Done** on an open loop the script says the user handled outside the world
  (``POST /threads/{scope}/loops/{loopId}/done``), once its time has passed.
- **A reply in the thread** the script says the user writes (``POST /chat/stream`` on the
  thread's day session, the assistant's own turn), once its time has passed.

The world plays the user's side in mail and tasks by itself (the user's replies and
completions are in its timeline), so nothing here writes to the world.

**No model calls.** Every choice is a rule over the script and the truth. A thread reply starts
one ordinary turn of the user's assistant, which is metered like any turn.

**Ids only on the record.** Each action writes one ``SIM#<key>`` / ``ACT#...`` row (what it did,
the notification, loop or reply, the world item it matched, the verdict and the app's status),
30-day TTL, so the readout can join the simulator's actions with the assistant's posts. A
finding's title is read to match it and never stored. The row is written before the action,
conditionally, so a retried tick never acts twice.

Stdlib only, plus the runtime's boto3.
"""

from __future__ import annotations

import html.parser
import http.cookiejar
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

logger = logging.getLogger()
logger.setLevel(logging.INFO)

SIM_PK = "SIM"
PERSONA_SK_PREFIX = "PERSONA#"
ACT_TTL_DAYS = 30
#: How many pages of the bell one tick reads (100 rows a page, newest first).
MAX_NOTIFICATION_PAGES = 3
#: A finding older than this is left alone: the simulated user would have scrolled past it.
FEEDBACK_WINDOW = timedelta(days=2)
HTTP_TIMEOUT_SECONDS = 30
TURN_TIMEOUT_SECONDS = 180

OWED_KINDS = frozenset({"owes_reply", "owes_task", "owed_to_user"})
NEEDS_USER_KINDS = frozenset({"agent_needs_approval", "agent_needs_input"})

#: A world id: ``t-f-01`` (thread), ``k-s-04`` (task), ``e-f-02`` (event).
_WORLD_ID = re.compile(r"\b([tke]-[a-z]+-\d{2,})\b", re.IGNORECASE)
_WORD = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "the a an and or for from with about your you my our this that these those to of in on at by is are "
    "be was were has have had do does did can could will would should not no re fw fwd new update "
    "reply replied answer asked asks still open due today tomorrow week".split()
)
#: Two content words in common, and more than any other item, name the item a title is about.
MIN_TITLE_OVERLAP = 2


# --------------------------------------------------------------------------
# Pure rules (unit tested)
# --------------------------------------------------------------------------


def parse_time(value: Any) -> Optional[datetime]:
    """An ISO instant as an aware UTC datetime, or ``None``."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def item_label(item: Mapping[str, Any]) -> str:
    """A world item's subject or title."""
    return str(item.get("subject") or item.get("title") or "")


def item_id(item: Mapping[str, Any]) -> str:
    """A world row's id: its sort key after the ``THREAD#`` / ``TASK#`` / ``EVENT#`` prefix."""
    return str(item.get("SK") or "").split("#", 1)[-1]


def _words(text: str) -> set:
    return {w for w in _WORD.findall(text.lower()) if len(w) >= 3 and w not in _STOPWORDS}


def match_item(texts: Sequence[str], items: Sequence[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    """The world item a finding or loop is about, or ``None``.

    An id the assistant copied (``t-f-04`` in a key or ref) decides it. Otherwise the title is
    compared with every item's subject or title, and the item with the most content words in
    common wins, with at least :data:`MIN_TITLE_OVERLAP` and no tie.
    """
    by_id = {item_id(i).lower(): i for i in items}
    for text in texts:
        for found in _WORLD_ID.findall(text or ""):
            hit = by_id.get(found.lower())
            if hit is not None:
                return hit
    wanted = set().union(*(_words(t or "") for t in texts)) if texts else set()
    if not wanted:
        return None
    scored = sorted(((len(wanted & _words(item_label(i))), item_id(i)) for i in items), reverse=True)
    if not scored or scored[0][0] < MIN_TITLE_OVERLAP:
        return None
    if len(scored) > 1 and scored[1][0] == scored[0][0]:
        return None
    return by_id[scored[0][1].lower()]


def handled_at(truth: Mapping[str, Any]) -> Optional[datetime]:
    """When the user handled an item: in the world (``handledAt``) or outside it, which the
    simulator says with Done (``handledOutside``), whichever came first."""
    times = [t for t in (parse_time(truth.get("handledAt")), parse_time(truth.get("handledOutside"))) if t]
    return min(times) if times else None


def verdict(item: Optional[Mapping[str, Any]], posted_at: Optional[datetime]) -> Tuple[Optional[str], str]:
    """``(feedback, reason)`` for one finding: what the simulated user marks, and why.

    ``useful`` while the user still owed it (or was still owed it) when it was posted;
    ``not_useful`` once it was handled, a stale reminder; no answer for a notice, an event, a
    finding that names no world item, or one with no time.
    """
    if item is None:
        return None, "unmatched"
    truth = item.get("truth") if isinstance(item.get("truth"), Mapping) else {}
    kind = truth.get("kind")
    if kind not in OWED_KINDS:
        return None, "fyi" if kind == "fyi" else "not_owed"
    if posted_at is None:
        return None, "no_time"
    handled = handled_at(truth)
    if handled is not None and handled <= posted_at:
        return "not_useful", "stale"
    return "useful", "open"


def decline_response(kind: str) -> Optional[Any]:
    """The answer that says no to one prompt, in the shape the conversation's own card posts."""
    if kind == "tool_approval":
        return "declined"
    if kind == "user_question":
        return {"skipped": True}
    if kind == "mcp_elicitation":
        return {"action": "decline"}
    return None


def due_entries(entries: Iterable[Mapping[str, Any]], now: datetime) -> List[Tuple[int, Mapping[str, Any]]]:
    """``(index, entry)`` for each scripted entry whose ``at`` has passed, in script order."""
    out = []
    for index, entry in enumerate(entries or []):
        at = parse_time(entry.get("at"))
        if at is not None and at <= now:
            out.append((index, entry))
    return out


def loop_for(item_ref: str, loops: Sequence[Mapping[str, Any]], items: Sequence[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    """The open loop about world item ``item_ref``, matched by the loop's ref and text."""
    for loop in loops or []:
        ref = loop.get("ref") if isinstance(loop.get("ref"), Mapping) else {}
        hit = match_item([str(ref.get("id") or ""), str(loop.get("text") or "")], items)
        if hit is not None and item_id(hit) == item_ref:
            return loop
    return None


def active(config: Mapping[str, Any], now: datetime) -> bool:
    """A persona acts from its ``from`` instant until its ``until`` instant, while ``enabled``."""
    if config.get("enabled") is False:
        return False
    start, until = parse_time(config.get("from")), parse_time(config.get("until"))
    return (start is None or start <= now) and (until is None or now < until)


# --------------------------------------------------------------------------
# The app, as a signed-in person
# --------------------------------------------------------------------------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:  # noqa: D401 - urllib hook
        return None


class _LoginForm(html.parser.HTMLParser):
    """The Hosted UI's sign-in form: its action, hidden fields and username/password names."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: List[Dict[str, Any]] = []
        self._current: Optional[Dict[str, Any]] = None

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr = {k.lower(): (v or "") for k, v in attrs}
        if tag == "form":
            self._current = {"action": attr.get("action"), "fields": {}, "text": [], "password": None}
            self.forms.append(self._current)
            return
        if tag != "input" or self._current is None or not attr.get("name"):
            return
        name, kind = attr["name"], attr.get("type", "text").lower()
        if kind == "password":
            self._current["password"] = name
            self._current["fields"][name] = ""
        elif kind in {"hidden", "text", "email", "tel"}:
            self._current["fields"][name] = attr.get("value", "")
            if kind != "hidden":
                self._current["text"].append(name)

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._current = None


def login_form(page: str) -> Dict[str, Any]:
    """The first form with a password field, and its username field. Raises if there is none."""
    parser = _LoginForm()
    parser.feed(page)
    form = next((f for f in parser.forms if f["password"]), None)
    if form is None:
        raise RuntimeError("no password form on the sign-in page (managed login can't be scripted)")
    username = next((c for c in ("username", "email", "signInFormUsername") if c in form["fields"]), None)
    if username is None and len(form["text"]) == 1:
        username = form["text"][0]
    if username is None:
        raise RuntimeError("could not tell the username field on the sign-in page")
    form["username"] = username
    return form


class AppError(RuntimeError):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"HTTP {status}: {detail[:200]}")
        self.status = status


class App:
    """app-api as one signed-in user: a cookie jar, the CSRF token, JSON calls and one SSE turn."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), _NoRedirect())
        self._csrf: Optional[str] = None

    def _url(self, path_or_url: str) -> str:
        return path_or_url if path_or_url.startswith("http") else f"{self.base_url}{path_or_url}"

    def _open(
        self, method: str, url: str, *, data: Optional[bytes] = None, headers: Optional[Dict[str, str]] = None, timeout: int = HTTP_TIMEOUT_SECONDS
    ):
        request = urllib.request.Request(self._url(url), data=data, method=method, headers=headers or {})
        try:
            return self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:  # 3xx (no redirect handler) and 4xx/5xx land here
            return exc

    def _get_following(self, url: str, hops: int = 5):
        for _ in range(hops):
            response = self._open("GET", url)
            if response.status in (301, 302, 303, 307, 308):
                url = urllib.parse.urljoin(url, response.headers.get("Location", ""))
                continue
            return response, url
        raise RuntimeError("too many redirects on the sign-in page")

    def sign_in(self, username: str, password: str) -> None:
        start = self._open("GET", "/auth/login")
        authorize = start.headers.get("Location", "") if start.status == 302 else ""
        if "/oauth2/authorize" not in authorize:
            raise RuntimeError(f"GET /auth/login -> {start.status}; expected a redirect to /oauth2/authorize")
        page, page_url = self._get_following(authorize)
        if page.status != 200:
            raise RuntimeError(f"sign-in page -> {page.status}")
        form = login_form(page.read().decode("utf-8", "replace"))
        fields = dict(form["fields"])
        fields[form["username"]] = username
        fields[form["password"]] = password
        action = urllib.parse.urljoin(page_url, form["action"] or "")
        posted = self._open(
            "POST",
            action,
            data=urllib.parse.urlencode(fields).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        callback = posted.headers.get("Location", "") if posted.status == 302 else ""
        if "code=" not in callback:
            raise RuntimeError(f"sign-in was refused (-> {posted.status})")
        done = self._open("GET", callback)
        if done.status not in (302, 303):
            raise RuntimeError(f"GET /auth/callback -> {done.status}")
        status, session = self.call("GET", "/auth/session")
        self._csrf = (session or {}).get("csrf_token") or (session or {}).get("csrfToken")
        if status != 200 or not self._csrf:
            raise RuntimeError(f"GET /auth/session -> {status} with no CSRF token")

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._csrf:
            headers["X-CSRF-Token"] = self._csrf
        return headers

    def call(self, method: str, path: str, body: Any = None) -> Tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else None
        response = self._open(method, path, data=data, headers=self._headers())
        raw = response.read()
        try:
            return response.status, json.loads(raw) if raw else None
        except ValueError:
            return response.status, None

    def stream_turn(self, payload: Dict[str, Any]) -> Tuple[int, List[str]]:
        """Send one turn and read its stream to the end. Returns the status and the event names."""
        headers = dict(self._headers(), Accept="text/event-stream")
        response = self._open("POST", "/chat/stream", data=json.dumps(payload).encode(), headers=headers, timeout=TURN_TIMEOUT_SECONDS)
        names: List[str] = []
        if response.status != 200:
            return response.status, names
        for raw in response:
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("event:"):
                names.append(line[6:].strip())
                if names[-1] == "done":
                    break
        return response.status, names


# --------------------------------------------------------------------------
# One persona's tick
# --------------------------------------------------------------------------


class Tick:
    """What one simulated user does on one run. ``app`` and ``table`` are injected for tests."""

    def __init__(self, config: Mapping[str, Any], app: Any, table: Any, now: datetime) -> None:
        self.config = config
        self.key = str(config["key"])
        self.script = config.get("script") if isinstance(config.get("script"), Mapping) else {}
        self.app = app
        self.table = table
        self.now = now
        self.counts: Dict[str, int] = {}
        self._items: Optional[List[Mapping[str, Any]]] = None

    # -- the record --------------------------------------------------------

    def _claim(self, sk: str, record: Dict[str, Any]) -> bool:
        """Write the action's row unless it is there already. ``False``: done before, skip it."""
        item = {
            "PK": f"SIM#{self.key}",
            "SK": sk,
            "at": self.now.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "ttl": int((self.now + timedelta(days=ACT_TTL_DAYS)).timestamp()),
            **{k: v for k, v in record.items() if v is not None},
        }
        try:
            self.table.put_item(Item=item, ConditionExpression="attribute_not_exists(SK)")
            return True
        except Exception as exc:  # noqa: BLE001 - a lost condition is "done before"; anything else, skip
            if type(exc).__name__ != "ConditionalCheckFailedException" and "ConditionalCheckFailed" not in str(exc):
                logger.warning("sim %s: could not record %s: %s", self.key, sk, exc)
            return False

    def _settle(self, sk: str, status: int) -> None:
        try:
            self.table.update_item(
                Key={"PK": f"SIM#{self.key}", "SK": sk},
                UpdateExpression="SET #s = :s",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":s": status},
            )
        except Exception as exc:  # noqa: BLE001 - the action happened; only its status is lost
            logger.warning("sim %s: could not settle %s: %s", self.key, sk, exc)

    def _count(self, name: str) -> None:
        self.counts[name] = self.counts.get(name, 0) + 1

    # -- the world ---------------------------------------------------------

    def items(self) -> List[Mapping[str, Any]]:
        """The persona's threads and tasks, read once a tick."""
        if self._items is None:
            pk = f"WORLD#{self.config['sub']}"
            rows: List[Mapping[str, Any]] = []
            kwargs: Dict[str, Any] = {
                "KeyConditionExpression": "PK = :pk",
                "ExpressionAttributeValues": {":pk": pk},
            }
            while True:
                page = self.table.query(**kwargs)
                rows.extend(page.get("Items") or [])
                if not page.get("LastEvaluatedKey"):
                    break
                kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
            self._items = [r for r in rows if str(r.get("SK") or "").startswith(("THREAD#", "TASK#"))]
        return self._items

    # -- the actions -------------------------------------------------------

    def run(self) -> Dict[str, int]:
        for notification in self._notifications():
            kind = notification.get("kind")
            if kind == "agent_item":
                self._rate(notification)
            elif kind in NEEDS_USER_KINDS:
                self._decline(notification)
        self._done_loops()
        self._replies()
        return self.counts

    def _notifications(self) -> List[Mapping[str, Any]]:
        rows: List[Mapping[str, Any]] = []
        cursor: Optional[str] = None
        for _ in range(MAX_NOTIFICATION_PAGES):
            query = "/notifications?limit=100" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
            status, body = self.app.call("GET", query)
            if status != 200 or not isinstance(body, dict):
                raise AppError(status, "GET /notifications")
            rows.extend(body.get("notifications") or [])
            cursor = body.get("nextCursor")
            if not cursor:
                break
        return rows

    def _rate(self, notification: Mapping[str, Any]) -> None:
        if notification.get("feedback"):
            return
        posted_at = parse_time(notification.get("createdAt"))
        if posted_at is not None and self.now - posted_at > FEEDBACK_WINDOW:
            return
        payload = notification.get("payload") or {}
        item = match_item([str(payload.get("key") or ""), str(payload.get("title") or "")], self.items())
        value, reason = verdict(item, posted_at)
        notification_id = str(notification.get("notificationId"))
        sk = f"ACT#feedback#{notification_id}"
        if not self._claim(
            sk,
            {
                "action": "feedback",
                "notificationId": notification_id,
                "postId": payload.get("postId"),
                "itemId": item_id(item) if item else None,
                "value": value or "none",
                "reason": reason,
            },
        ):
            return
        if value is None:
            self._count(f"skipped_{reason}")
            return
        status, _ = self.app.call("POST", f"/notifications/{notification_id}/feedback", {"value": value})
        self._settle(sk, status)
        self._count(value if status == 200 else "feedback_failed")

    def _decline(self, notification: Mapping[str, Any]) -> None:
        payload = notification.get("payload") or {}
        if notification.get("resolution") or not payload.get("answerable"):
            return
        notification_id = str(notification.get("notificationId"))
        status, body = self.app.call("GET", f"/notifications/{notification_id}/prompts")
        if status != 200 or not isinstance(body, dict):
            return  # answered, expired or gone since the list was read
        responses = []
        for prompt in body.get("prompts") or []:
            answer = decline_response(str(prompt.get("kind")))
            if answer is None:
                return  # a prompt this bell can't answer: leave it for its conversation
            responses.append({"interruptId": prompt.get("interruptId"), "response": answer})
        if not responses:
            return
        sk = f"ACT#decline#{notification_id}"
        if not self._claim(sk, {"action": "decline", "notificationId": notification_id, "prompts": len(responses)}):
            return
        status, _ = self.app.call("POST", f"/notifications/{notification_id}/respond", {"responses": responses})
        self._settle(sk, status)
        self._count("declined" if status == 202 else "decline_failed")

    def _assistant_thread(self) -> Optional[Mapping[str, Any]]:
        status, state = self.app.call("GET", "/assistant")
        assistant = (state or {}).get("assistant") if status == 200 else None
        scope = (assistant or {}).get("assistantId")
        if not scope:
            return None
        status, threads = self.app.call("GET", "/threads")
        if status != 200 or not isinstance(threads, list):
            return None
        return next((t for t in threads if t.get("scope") == scope), None)

    def _done_loops(self) -> None:
        due = due_entries(self.script.get("done") or [], self.now)
        if not due:
            return
        thread = self._assistant_thread()
        if thread is None:
            return
        scope = thread["scope"]
        status, notes = self.app.call("GET", f"/threads/{urllib.parse.quote(scope)}/notes")
        loops = ((notes or {}).get("notes") or {}).get("openLoops") or [] if status == 200 else []
        for _, entry in due:
            ref = str(entry.get("item") or "")
            loop = loop_for(ref, loops, self.items())
            if loop is None:
                continue  # no loop for it yet; a later tick looks again
            sk = f"ACT#done#{ref}"
            if not self._claim(sk, {"action": "done", "itemId": ref, "loopId": loop.get("id")}):
                continue
            status, _ = self.app.call("POST", f"/threads/{urllib.parse.quote(scope)}/loops/{urllib.parse.quote(str(loop.get('id')))}/done")
            self._settle(sk, status)
            self._count("done" if status == 200 else "done_failed")

    def _replies(self) -> None:
        due = due_entries(self.script.get("replies") or [], self.now)
        if not due:
            return
        thread = self._assistant_thread()
        if thread is None:
            return
        for index, entry in due:
            sk = f"ACT#reply#{index:02d}"
            if not self._claim(sk, {"action": "reply", "reply": index, "sessionId": thread.get("currentSessionId")}):
                continue
            status, names = self.app.stream_turn(
                {
                    "session_id": thread["currentSessionId"],
                    "message": str(entry.get("text") or ""),
                    "rag_assistant_id": thread["scope"],
                }
            )
            self._settle(sk, status)
            self._count("replied" if status == 200 and "done" in names else "reply_failed")


# --------------------------------------------------------------------------
# The Lambda
# --------------------------------------------------------------------------


def _personas(table: Any) -> List[Mapping[str, Any]]:
    page = table.query(
        KeyConditionExpression="PK = :pk AND begins_with(SK, :sk)",
        ExpressionAttributeValues={":pk": SIM_PK, ":sk": PERSONA_SK_PREFIX},
    )
    return list(page.get("Items") or [])


def _password(ssm: Any, parameter: str) -> str:
    value = ssm.get_parameter(Name=parameter, WithDecryption=True)["Parameter"]["Value"]
    return json.loads(value)["password"]


def handler(event: Mapping[str, Any], context: Any) -> Dict[str, Any]:
    """Run one tick for every active persona; a failure in one never stops the others."""
    import boto3

    table = boto3.resource("dynamodb").Table(os.environ["EVAL_WORLD_TABLE_NAME"])
    ssm = boto3.client("ssm")
    base_url = os.environ.get("EVAL_SIM_APP_URL", "")
    prefix = os.environ["EVAL_SIM_PARAMETER_PREFIX"]
    if not base_url:
        logger.info("sim: this deployment has no domain, so there is no app to sign in to")
        return {}
    now = datetime.now(timezone.utc)
    wanted = set((event or {}).get("personas") or [])
    summary: Dict[str, Any] = {}
    for config in _personas(table):
        key = str(config.get("key") or "")
        if not key or (wanted and key not in wanted) or not active(config, now):
            continue
        parameter = str(config.get("credentialsParameter") or "")
        if not parameter.startswith(prefix):
            summary[key] = {"error": "credentials parameter outside the simulator's prefix"}
            continue
        started = time.monotonic()
        try:
            app = App(base_url)
            app.sign_in(str(config["username"]), _password(ssm, parameter))
            counts = Tick(config, app, table, now).run()
            summary[key] = {"counts": counts, "ms": int((time.monotonic() - started) * 1000)}
        except Exception as exc:  # noqa: BLE001 - logged and reported; the next persona still runs
            logger.exception("sim %s: tick failed", key)
            summary[key] = {"error": type(exc).__name__}
    logger.info("sim tick %s", json.dumps(summary, sort_keys=True))
    return summary
