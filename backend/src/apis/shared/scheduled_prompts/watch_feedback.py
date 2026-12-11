"""A quiet watcher's standing instructions and what the user taught it (proactive-trust §3).

Three things live here:

- **Standing instructions** (§3.1): what matters to the user, a field on the schedule
  (``standingInstructions``), validated by :func:`normalize_standing_instructions` for both
  ``PATCH /schedules/{id}`` and an accepted suggestion. :func:`instructions_hash` is what a
  full run stores beside its probe, so an edit forces the next run to be full
  (``skip_reason``'s ``instructions_changed``) without a write that could race the run's save.
- **Feedback counts** (§3.2): one item beside the watcher's state, in the sessions-metadata table::

      PK: USER#{user_id} | SK: SCHEDFEEDBACK#{schedule_id}
      sources: {source: {useful, notUseful, lastAt}}   at most 20, least recently marked dropped
      rev, updatedAt
      pendingSuggestion: {suggestionId, text, reason, at, runId}
      lastSuggestionAt

  Its own item, so "Start over" (which deletes ``SCHEDSTATE#``) keeps what the user taught the
  watcher, and a feedback write never moves the state's ``version`` and so can never fail an
  in-flight run's save. ``rev`` guards the counts' read-modify-write; the suggestion's
  attributes are written apart from it, so neither write clobbers the other. Counts and ids
  only: no title, summary or key is stored here.
- **The suggestion** (§3.3): the model may propose new instructions in ``report``'s
  ``state.instructionSuggestion``. The worker keeps at most one, at most once in seven days
  (:func:`record_suggestion`, enforced in its condition), and only the user's Accept applies it
  (:func:`accept_suggestion`). Its text is never rendered into any run's prompt.

``source`` is untrusted text the model wrote from content it read, and it is replayed into
later runs' ``<watch_state>``, so :func:`normalize_source` keeps it to a short, plain token.

Every I/O function here is blocking; app-api and the worker call them with ``asyncio.to_thread``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import service as _service
from .watch_state import STATE_SK_PREFIX, WatchState

logger = logging.getLogger(__name__)

FEEDBACK_SK_PREFIX = "SCHEDFEEDBACK#"

#: The longest standing instructions, and the longest suggested replacement.
MAX_INSTRUCTIONS_CHARS = 2_000
#: The longest reason a suggestion carries.
MAX_REASON_CHARS = 200
#: The most sources whose counts are kept; the least recently marked is dropped past it.
MAX_SOURCES = 20
#: The most sources the prompt shows, most marked first.
FEEDBACK_IN_PROMPT = 10
#: An item the model gave no usable ``source`` counts under this.
NO_SOURCE = "(none)"
MAX_SOURCE_CHARS = 64
#: At most one suggestion in this long (§3.3), enforced by the worker's write.
SUGGESTION_COOLDOWN = timedelta(days=7)

FEEDBACK_VALUES = ("useful", "not_useful")

_SOURCE_RE = re.compile(r"^[a-z0-9._:/@-]+$")
#: How many times a feedback write re-reads after losing a race.
_FEEDBACK_ATTEMPTS = 4


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _key(user_id: str, schedule_id: str) -> Dict[str, str]:
    return {"PK": f"USER#{user_id}", "SK": f"{FEEDBACK_SK_PREFIX}{schedule_id}"}


# ── pure ────────────────────────────────────────────────────────────────


def normalize_source(value: Any) -> str:
    """The stored form of an item's ``source``: lowercased and trimmed, at most 64 characters of
    ``[a-z0-9._:/@-]``, or :data:`NO_SOURCE` for anything else (§3.2).

    Never strips characters out: a value with any other character is ``(none)`` whole, so text
    injected into a source can't survive in part.
    """
    if not isinstance(value, str):
        return NO_SOURCE
    text = value.strip().lower()
    if not text or len(text) > MAX_SOURCE_CHARS or not _SOURCE_RE.match(text):
        return NO_SOURCE
    return text


def normalize_standing_instructions(value: Any) -> Optional[str]:
    """Standing instructions as stored: trimmed, ``None`` when empty. Raises ``ValueError`` past
    :data:`MAX_INSTRUCTIONS_CHARS` (never truncated: half an instruction is a different one)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("standingInstructions is text")
    text = value.strip()
    if not text:
        return None
    if len(text) > MAX_INSTRUCTIONS_CHARS:
        raise ValueError(f"standingInstructions is at most {MAX_INSTRUCTIONS_CHARS} characters")
    return text


def instructions_hash(prompt_text: Optional[str], standing_instructions: Optional[str]) -> str:
    """SHA-256 of what a run was told to check and what matters (§3.1), as stored with its probe."""
    payload = json.dumps([prompt_text or "", standing_instructions or ""], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class SourceCounts(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    useful: int = 0
    not_useful: int = Field(0, alias="notUseful")
    last_at: Optional[str] = Field(None, alias="lastAt")

    @field_validator("useful", "not_useful", mode="before")
    @classmethod
    def _int(cls, value: object) -> int:
        try:
            return max(int(value), 0) if value is not None else 0
        except (TypeError, ValueError):
            return 0


class PendingSuggestion(BaseModel):
    """The one suggestion waiting on the user. Its text never reaches a run's prompt."""

    model_config = ConfigDict(populate_by_name=True)

    suggestion_id: str = Field(..., alias="suggestionId")
    text: str
    reason: str = ""
    at: str
    run_id: Optional[str] = Field(None, alias="runId")


class WatchFeedback(BaseModel):
    """The ``SCHEDFEEDBACK#`` item."""

    model_config = ConfigDict(populate_by_name=True)

    sources: Dict[str, SourceCounts] = Field(default_factory=dict)
    rev: int = 0
    updated_at: Optional[str] = Field(None, alias="updatedAt")
    pending_suggestion: Optional[PendingSuggestion] = Field(None, alias="pendingSuggestion")
    last_suggestion_at: Optional[str] = Field(None, alias="lastSuggestionAt")

    @field_validator("rev", mode="before")
    @classmethod
    def _int_rev(cls, value: object) -> int:
        return int(value) if value is not None else 0

    @field_validator("sources", mode="before")
    @classmethod
    def _sources(cls, value: object) -> Dict[str, Any]:
        return value if isinstance(value, dict) else {}

    @field_validator("pending_suggestion", mode="before")
    @classmethod
    def _pending(cls, value: object) -> Optional[Any]:
        return value if isinstance(value, dict) and value.get("suggestionId") and value.get("text") else None


def may_suggest(feedback: Optional[WatchFeedback], now: datetime) -> bool:
    """Whether a run may raise a suggestion now: none in the last seven days (§3.3)."""
    last = _parse_iso(feedback.last_suggestion_at) if feedback is not None else None
    return last is None or now - last >= SUGGESTION_COOLDOWN


def feedback_summary(feedback: Optional[WatchFeedback]) -> List[Dict[str, Any]]:
    """``<watch_state>``'s ``feedback``: at most 10 sources with any mark, most marked first.

    Deterministic for a given item: ties go by source name.
    """
    if feedback is None:
        return []
    marked = [
        (source, counts) for source, counts in feedback.sources.items() if counts.not_useful or counts.useful
    ]
    marked.sort(key=lambda entry: (-(entry[1].not_useful + entry[1].useful), entry[0]))
    return [
        {"source": source, "notUseful": counts.not_useful, "useful": counts.useful}
        for source, counts in marked[:FEEDBACK_IN_PROMPT]
    ]


def apply_feedback(
    sources: Dict[str, SourceCounts],
    source: str,
    previous: Optional[str],
    value: Optional[str],
    now: str,
) -> Dict[str, SourceCounts]:
    """The counts after one row's answer moved from ``previous`` to ``value`` (§3.2). Pure.

    Changing an answer moves one count, never adds a second. A count never goes below zero
    (its source may have been dropped since). A source with no marks left is removed, and past
    :data:`MAX_SOURCES` the least recently marked is dropped.
    """
    out = {name: counts.model_copy() for name, counts in sources.items()}
    if previous == value:
        return out
    counts = out.get(source, SourceCounts())
    if previous == "useful":
        counts.useful = max(counts.useful - 1, 0)
    elif previous == "not_useful":
        counts.not_useful = max(counts.not_useful - 1, 0)
    if value == "useful":
        counts.useful += 1
    elif value == "not_useful":
        counts.not_useful += 1
    counts.last_at = now
    if counts.useful or counts.not_useful:
        out[source] = counts
    else:
        out.pop(source, None)
    if len(out) > MAX_SOURCES:
        newest = sorted(out.items(), key=lambda entry: (entry[1].last_at or "", entry[0]), reverse=True)
        out = dict(newest[:MAX_SOURCES])
    return out


def suggestion_from_report(state: Any) -> Optional[Dict[str, str]]:
    """``report``'s ``state.instructionSuggestion`` as ``{text, reason}``, or ``None``.

    The text goes through the same validation as an edit, so a suggestion over the limit is
    dropped rather than cut. The reason is clamped.
    """
    if not isinstance(state, dict):
        return None
    raw = state.get("instructionSuggestion")
    if not isinstance(raw, dict):
        return None
    try:
        text = normalize_standing_instructions(raw.get("text"))
    except ValueError:
        return None
    if text is None:
        return None
    reason = " ".join(str(raw.get("reason") or "").split())[:MAX_REASON_CHARS].rstrip()
    return {"text": text, "reason": reason}


# ── I/O ─────────────────────────────────────────────────────────────────


def _from_item(item: Optional[Dict[str, Any]]) -> Optional[WatchFeedback]:
    if not item:
        return None
    return WatchFeedback.model_validate(item)


def get_watch_feedback(user_id: str, schedule_id: str, *, consistent: bool = False) -> Optional[WatchFeedback]:
    item = _service._get_table().get_item(Key=_key(user_id, schedule_id), ConsistentRead=consistent).get("Item")
    return _from_item(item)


def get_watch_state_and_feedback(
    user_id: str, schedule_id: str
) -> Tuple[Optional[WatchState], Optional[WatchFeedback]]:
    """The watcher's state and its feedback in one ``BatchGetItem`` (§3.2), so a run reads both
    in the round trip it already made for the state alone."""
    state, feedback, _thread = get_watch_reads(user_id, schedule_id)
    return state, feedback


def get_watch_reads(
    user_id: str, schedule_id: str, *, thread_scope: Optional[str] = None
) -> Tuple[Optional[WatchState], Optional[WatchFeedback], Optional[Any]]:
    """The watcher's state, its feedback and, with ``thread_scope``, its standing thread
    (chief-of-staff-thread.md §8.1), all in the one ``BatchGetItem`` a run already makes.

    The thread is a ``StandingThread`` or ``None``; an item that won't parse reads as ``None``,
    so a run never fails for its thread.
    """
    table = _service._get_table()
    keys = [
        {"PK": f"USER#{user_id}", "SK": f"{STATE_SK_PREFIX}{schedule_id}"},
        _key(user_id, schedule_id),
    ]
    if thread_scope:
        from apis.shared.threads.models import THREAD_SK_PREFIX

        keys.append({"PK": f"USER#{user_id}", "SK": f"{THREAD_SK_PREFIX}{thread_scope}"})
    request: Dict[str, Any] = {table.name: {"Keys": keys}}
    items: List[Dict[str, Any]] = []
    for _ in range(3):
        response = table.meta.client.batch_get_item(RequestItems=request)
        items.extend(response.get("Responses", {}).get(table.name, []))
        request = response.get("UnprocessedKeys") or {}
        if not request:
            break
    by_sk = {item.get("SK"): item for item in items}
    state_item = by_sk.get(keys[0]["SK"])
    thread = None
    if thread_scope:
        thread_item = by_sk.get(keys[2]["SK"])
        if thread_item:
            from apis.shared.threads.repository import ThreadRepository

            try:
                thread = ThreadRepository._parse(thread_item)
            except ValueError:
                thread = None
    return (
        WatchState.model_validate(state_item) if state_item else None,
        _from_item(by_sk.get(keys[1]["SK"])),
        thread,
    )


def delete_watch_feedback(user_id: str, schedule_id: str) -> None:
    """Remove the item; only a deleted schedule does this. "Start over" never does."""
    _service._get_table().delete_item(Key=_key(user_id, schedule_id))


class FeedbackConflict(Exception):
    """The row's feedback changed under the caller more times than a retry absorbs."""


def set_item_feedback(
    *,
    user_id: str,
    schedule_id: str,
    inbox_table_name: str,
    inbox_key: Dict[str, str],
    source: str,
    previous: Optional[str],
    value: Optional[str],
    read_previous,
) -> Optional[str]:
    """Write one ``agent_item`` row's answer and its source's counts in one transaction (§3.2).

    The row's condition is its ``previous`` feedback, so two clicks can't both count; the counts'
    condition is the item's ``rev``. Losing either race re-reads (``read_previous()`` returns the
    row's current feedback) and tries again. Returns the feedback now on the row.
    """
    from botocore.exceptions import ClientError

    table = _service._get_table()
    client = table.meta.client
    for _ in range(_FEEDBACK_ATTEMPTS):
        if previous == value:
            return value
        now = _now_iso()
        current = get_watch_feedback(user_id, schedule_id, consistent=True)
        sources = apply_feedback(current.sources if current else {}, source, previous, value, now)
        rev = current.rev if current else 0

        row_update: Dict[str, Any] = {
            "TableName": inbox_table_name,
            "Key": inbox_key,
            "ExpressionAttributeNames": {"#f": "feedback"},
        }
        row_values: Dict[str, Any] = {}
        if value is None:
            row_update["UpdateExpression"] = "REMOVE #f, feedbackAt"
        else:
            row_update["UpdateExpression"] = "SET #f = :value, feedbackAt = :at"
            row_values.update({":value": value, ":at": now})
        if previous is None:
            row_update["ConditionExpression"] = "attribute_exists(PK) AND attribute_not_exists(#f)"
        else:
            row_update["ConditionExpression"] = "attribute_exists(PK) AND #f = :previous"
            row_values[":previous"] = previous
        if row_values:
            row_update["ExpressionAttributeValues"] = row_values

        counts_values: Dict[str, Any] = {
            ":sources": {name: c.model_dump(by_alias=True, exclude_none=True) for name, c in sources.items()},
            ":rev": rev + 1,
            ":now": now,
        }
        if rev == 0:
            # No counts yet: the item may not exist, or hold only a suggestion (no ``rev``).
            counts_condition = "attribute_not_exists(#rev)"
        else:
            counts_condition = "#rev = :expected"
            counts_values[":expected"] = rev
        counts_update = {
            "TableName": table.name,
            "Key": _key(user_id, schedule_id),
            "UpdateExpression": "SET sources = :sources, #rev = :rev, updatedAt = :now",
            "ConditionExpression": counts_condition,
            "ExpressionAttributeNames": {"#rev": "rev"},
            "ExpressionAttributeValues": counts_values,
        }
        try:
            client.transact_write_items(TransactItems=[{"Update": row_update}, {"Update": counts_update}])
            return value
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "TransactionCanceledException":
                raise
            previous = read_previous()
    raise FeedbackConflict("the row's feedback kept changing")


def _new_suggestion_id() -> str:
    return f"sugg-{uuid.uuid4().hex[:12]}"


def record_suggestion(
    user_id: str,
    schedule_id: str,
    *,
    text: str,
    reason: str,
    run_id: str,
    now: datetime,
) -> Optional[str]:
    """Keep a run's suggestion as the pending one, unless one was kept in the last seven days.

    The seven-day rule is the write's condition, so the model's word isn't trusted for it and
    two runs can't both keep one. A newer suggestion replaces an older one outright. Leaves the
    counts and ``rev`` alone. Returns the new ``suggestionId``, or ``None`` when refused.
    """
    from botocore.exceptions import ClientError

    at = now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    cutoff = (now - SUGGESTION_COOLDOWN).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    suggestion = PendingSuggestion(suggestion_id=_new_suggestion_id(), text=text, reason=reason, at=at, run_id=run_id)
    try:
        _service._get_table().update_item(
            Key=_key(user_id, schedule_id),
            UpdateExpression="SET pendingSuggestion = :pending, lastSuggestionAt = :at",
            ConditionExpression="attribute_not_exists(lastSuggestionAt) OR lastSuggestionAt <= :cutoff",
            ExpressionAttributeValues={
                ":pending": suggestion.model_dump(by_alias=True, exclude_none=True),
                ":at": at,
                ":cutoff": cutoff,
            },
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return None
        raise
    return suggestion.suggestion_id


class SuggestionReplaced(Exception):
    """The suggestion the caller answered is no longer the pending one (§3.3: 409)."""


def dismiss_suggestion(user_id: str, schedule_id: str, suggestion_id: str) -> None:
    """Remove the pending suggestion if it is still ``suggestion_id``; raises :class:`SuggestionReplaced`."""
    from botocore.exceptions import ClientError

    try:
        _service._get_table().update_item(
            Key=_key(user_id, schedule_id),
            UpdateExpression="REMOVE pendingSuggestion",
            ConditionExpression="pendingSuggestion.suggestionId = :id",
            ExpressionAttributeValues={":id": suggestion_id},
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise SuggestionReplaced(suggestion_id) from e
        raise


def accept_suggestion(user_id: str, schedule_id: str, suggestion_id: str) -> str:
    """Apply the pending suggestion to the schedule's ``standingInstructions`` (§3.3).

    One transaction: the schedule's field is set and the suggestion removed only while it is
    still ``suggestion_id``, so an Accept for a replaced one changes nothing and raises
    :class:`SuggestionReplaced`. The text is re-validated as an edit would be. Returns it.
    """
    from botocore.exceptions import ClientError

    feedback = get_watch_feedback(user_id, schedule_id, consistent=True)
    pending = feedback.pending_suggestion if feedback is not None else None
    if pending is None or pending.suggestion_id != suggestion_id:
        raise SuggestionReplaced(suggestion_id)
    text = normalize_standing_instructions(pending.text)
    if text is None:
        raise ValueError("the suggestion is empty")

    table = _service._get_table()
    now = _now_iso()
    try:
        table.meta.client.transact_write_items(
            TransactItems=[
                {
                    "Update": {
                        "TableName": table.name,
                        "Key": {"PK": f"USER#{user_id}", "SK": f"SCHEDPROMPT#{schedule_id}"},
                        "UpdateExpression": "SET standingInstructions = :text, updatedAt = :now",
                        "ConditionExpression": "attribute_exists(PK)",
                        "ExpressionAttributeValues": {":text": text, ":now": now},
                    }
                },
                {
                    "Update": {
                        "TableName": table.name,
                        "Key": _key(user_id, schedule_id),
                        "UpdateExpression": "REMOVE pendingSuggestion",
                        "ConditionExpression": "pendingSuggestion.suggestionId = :id",
                        "ExpressionAttributeValues": {":id": suggestion_id},
                    }
                },
            ]
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "TransactionCanceledException":
            raise SuggestionReplaced(suggestion_id) from e
        raise
    return text


__all__ = [
    "FEEDBACK_IN_PROMPT",
    "FEEDBACK_SK_PREFIX",
    "FEEDBACK_VALUES",
    "FeedbackConflict",
    "MAX_INSTRUCTIONS_CHARS",
    "MAX_REASON_CHARS",
    "MAX_SOURCES",
    "MAX_SOURCE_CHARS",
    "NO_SOURCE",
    "PendingSuggestion",
    "SUGGESTION_COOLDOWN",
    "SourceCounts",
    "SuggestionReplaced",
    "WatchFeedback",
    "accept_suggestion",
    "apply_feedback",
    "delete_watch_feedback",
    "dismiss_suggestion",
    "feedback_summary",
    "get_watch_feedback",
    "get_watch_state_and_feedback",
    "instructions_hash",
    "may_suggest",
    "normalize_source",
    "normalize_standing_instructions",
    "record_suggestion",
    "set_item_feedback",
    "suggestion_from_report",
]
