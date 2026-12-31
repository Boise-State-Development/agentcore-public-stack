"""The daily check of our models against AWS's own retirement schedule.

docs/specs/model-retirement.md §11. ``ListFoundationModels`` publishes each model's state and,
once it is Legacy, the dates that follow: when higher extended-access prices may start and when
requests begin to fail. Nobody read them, so a model could reach end of life unnoticed.

Two halves, kept apart on purpose:

- **Facts** (what AWS says) are fetched once a day by whichever app-api task claims the run, and
  stored in one item, ``PK = SK = SYSTEM#MODEL_LIFECYCLE``, in the managed-models table. Catalog
  scans match ``begins_with(PK, "MODEL#")``, so it never appears as a model row.
- **Notices** (what an admin should do) are derived from the facts and the live catalog on every
  read. Marking a model deprecated clears its notice at once, not at the next check.

"AWS lists no lifecycle for this id" is its own state, ``untracked``, never read as healthy: some
Mantle ids are missing from ``ListFoundationModels``, and direct OpenAI and Gemini models are not
AWS's to list.

It changes no model. Retiring one is an admin's decision (§5).
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence

from . import task_model_defaults
from .managed_models import list_all_managed_models
from .models import ManagedModel, ModelStatus
from .retirement import format_retires_on

logger = logging.getLogger(__name__)

LIFECYCLE_KEY = "SYSTEM#MODEL_LIFECYCLE"

CHECK_EVERY_SECONDS = 24 * 3600
#: How often each task looks at the stored facts and re-sends the metric.
TICK_SECONDS = 3600.0
TICK_JITTER_SECONDS = 120.0
#: One task's hold on a run. A run that fails is free to retry after it.
CLAIM_SECONDS = 600

#: A planned retirement still raises a notice this close to AWS's date.
EOL_WARNING_DAYS = 30
#: Extended-access prices make our catalog rates wrong, around the day they start.
PRICE_WARNING_DAYS = 14

#: Providers whose models Bedrock publishes a lifecycle for.
AWS_PROVIDERS = frozenset({"bedrock", "bedrock-responses", "mantle"})

#: Models code calls directly, with what each one does. Several have no catalog row, so the
#: catalog's own retirement redirect cannot reach them (§8). The two that live in ``agents/``
#: are copied because ``apis.shared`` may not import it; ``test_model_lifecycle_watch.py``
#: holds them equal.
CODE_MODELS: tuple[tuple[str, str], ...] = (
    ("us.anthropic.claude-haiku-4-5-20251001-v1:0", "Last-resort chat model"),
    ("amazon.nova-2-sonic-v1:0", "Voice mode"),
    (task_model_defaults.SESSION_TITLE_DEFAULT_MODEL_ID, "Conversation titles default"),
    (task_model_defaults.TOOL_SUMMARY_DEFAULT_MODEL_ID, "Tool summaries default"),
    (task_model_defaults.COMPACTION_SUMMARY_DEFAULT_MODEL_ID, "Conversation compaction default"),
    (task_model_defaults.THREAD_SWEEP_DEFAULT_MODEL_ID, "Thread notes default"),
    ("amazon.titan-embed-text-v2:0", "Knowledge base embeddings"),
)

_GEO_PREFIX = re.compile(r"^(?:us-gov|us|eu|apac|au|ca|jp|global)\.")


class LifecycleState(str, Enum):
    ACTIVE = "active"
    LEGACY = "legacy"
    END_OF_LIFE = "end_of_life"
    UNTRACKED = "untracked"


def base_model_id(model_id: str) -> str:
    """``us.anthropic.claude-…`` → ``anthropic.claude-…``: AWS lists base ids, our rows name profiles."""
    return _GEO_PREFIX.sub("", model_id)


# ---------------------------------------------------------------------------
# What we use
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WatchedModel:
    model_id: str
    name: str
    provider: str
    #: The catalog row, or None for a model only code names.
    record: Optional[ManagedModel] = None


def watched_models(catalog: Iterable[ManagedModel]) -> List[WatchedModel]:
    """Every model that can still be called: catalog rows not yet retired, then code's own.

    Disabled rows count. Voice and the task defaults run from disabled rows. A retired row does
    not: the runtime no longer calls it.
    """
    rows = list(catalog)
    watched = [
        WatchedModel(m.model_id, m.model_name or m.model_id, str(m.provider), m)
        for m in rows
        if m.status != ModelStatus.RETIRED
    ]
    cataloged = {m.model_id for m in rows}
    purposes: Dict[str, List[str]] = {}
    for model_id, purpose in CODE_MODELS:
        if model_id not in cataloged:
            purposes.setdefault(model_id, []).append(purpose)
    watched.extend(WatchedModel(i, ", ".join(p), "bedrock") for i, p in purposes.items())
    return watched


# ---------------------------------------------------------------------------
# What AWS says
# ---------------------------------------------------------------------------


def _day(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value.date().isoformat()
    return None


def _fact(lifecycle: Optional[Mapping[str, Any]]) -> Dict[str, str]:
    lifecycle = lifecycle or {}
    legacy = str(lifecycle.get("status", "")).upper() == "LEGACY"
    fact = {"state": (LifecycleState.LEGACY if legacy else LifecycleState.ACTIVE).value}
    for field, source in (
        ("legacyOn", "legacyTime"),
        ("extendedAccessOn", "publicExtendedAccessTime"),
        ("endOfLifeOn", "endOfLifeTime"),
    ):
        day = _day(lifecycle.get(source))
        if day:
            fact[field] = day
    return fact


def _lookup_unlisted(client: Any, base_id: str, previous: Optional[Mapping[str, str]]) -> Dict[str, str]:
    """A model missing from the list is either gone or never listed; only a direct ask tells which."""
    from botocore.exceptions import ClientError

    from apis.shared.errors import is_model_end_of_life_error

    try:
        details = client.get_foundation_model(modelIdentifier=base_id)["modelDetails"]
        return _fact(details.get("modelLifecycle"))
    except ClientError as exc:
        if is_model_end_of_life_error(str(exc).lower()):
            fact = {k: v for k, v in (previous or {}).items() if k != "state"}
            return {**fact, "state": LifecycleState.END_OF_LIFE.value}
        code = exc.response.get("Error", {}).get("Code", "")
        if code in ("ResourceNotFoundException", "ValidationException"):
            return {"state": LifecycleState.UNTRACKED.value}
        # Throttled or denied: that says nothing about the model, so keep what we knew.
        logger.warning("Could not look up the lifecycle of %s (%s)", base_id, code)
        return dict(previous) if previous else {"state": LifecycleState.UNTRACKED.value}


def fetch_facts(
    client: Any, models: Sequence[WatchedModel], previous: Mapping[str, Mapping[str, str]]
) -> Dict[str, Dict[str, str]]:
    """Lifecycle facts keyed by base id. Blocking. Raises when the list itself can't be read."""
    listed = {
        m["modelId"]: m.get("modelLifecycle")
        for m in client.list_foundation_models().get("modelSummaries", [])
        if m.get("modelId")
    }
    facts: Dict[str, Dict[str, str]] = {}
    for model in models:
        base_id = base_model_id(model.model_id)
        if base_id in facts:
            continue
        if model.provider not in AWS_PROVIDERS:
            facts[base_id] = {"state": LifecycleState.UNTRACKED.value}
        elif base_id in listed:
            facts[base_id] = _fact(listed[base_id])
        else:
            facts[base_id] = _lookup_unlisted(client, base_id, previous.get(base_id))
    return facts


# ---------------------------------------------------------------------------
# What an admin should do
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LifecycleNotice:
    model_id: str
    name: str
    in_catalog: bool
    state: LifecycleState
    needs_action: bool
    message: str
    legacy_on: Optional[str] = None
    extended_access_on: Optional[str] = None
    end_of_life_on: Optional[str] = None


def _parse(day: Optional[str]) -> Optional[date]:
    try:
        return date.fromisoformat(day) if day else None
    except ValueError:
        return None


def _judge(model: WatchedModel, fact: Mapping[str, str], today: date) -> tuple[bool, str]:
    """(needs action, the sentence shown to the admin) for a Legacy or end-of-life model."""
    eol = _parse(fact.get("endOfLifeOn"))
    eol_text = format_retires_on(fact.get("endOfLifeOn"))
    remedy = (
        "Set its status to retired and choose a replacement."
        if model.record
        else "It is named in code, so replacing it needs a code change or a task model assignment."
    )
    if fact.get("state") == LifecycleState.END_OF_LIFE.value or (eol and eol <= today):
        return True, f"AWS has ended this model, and requests to it fail. {remedy}"

    lead = f"AWS ends this model on {eol_text}." if eol_text else "AWS is retiring this model."
    if model.record is None:
        return True, f"{lead} {remedy}"
    if model.record.status == ModelStatus.ACTIVE:
        return True, f"{lead} Mark it deprecated and choose a replacement."

    cutover = _parse(model.record.retires_on)
    if eol and cutover and cutover >= eol:
        return True, f"{lead} Our own retirement date is not before that. Move it earlier."
    if eol and (eol - today).days <= EOL_WARNING_DAYS:
        return True, f"{lead} {remedy}"
    pricing = _parse(fact.get("extendedAccessOn"))
    if pricing and abs((pricing - today).days) <= PRICE_WARNING_DAYS:
        verb = "may rise" if pricing > today else "may have risen"
        return True, (
            f"{lead} Its prices {verb} on {format_retires_on(fact.get('extendedAccessOn'))}. "
            "Check them against the catalog, or retire it."
        )
    return False, lead


def build_notices(
    models: Sequence[WatchedModel], facts: Mapping[str, Mapping[str, str]], today: date
) -> List[LifecycleNotice]:
    """One notice per model that is leaving. Active and untracked models have none."""
    notices: List[LifecycleNotice] = []
    leaving = (LifecycleState.LEGACY.value, LifecycleState.END_OF_LIFE.value)
    for model in models:
        fact = facts.get(base_model_id(model.model_id)) or {}
        if fact.get("state") not in leaving:
            continue
        needs_action, message = _judge(model, fact, today)
        notices.append(
            LifecycleNotice(
                model_id=model.model_id,
                name=model.name,
                in_catalog=model.record is not None,
                state=LifecycleState(fact["state"]),
                needs_action=needs_action,
                message=message,
                legacy_on=fact.get("legacyOn"),
                extended_access_on=fact.get("extendedAccessOn"),
                end_of_life_on=fact.get("endOfLifeOn"),
            )
        )
    return notices


def untracked_names(
    models: Sequence[WatchedModel], facts: Mapping[str, Mapping[str, str]]
) -> List[str]:
    """Models a check looked for and AWS publishes nothing about."""
    return [
        m.name
        for m in models
        if (facts.get(base_model_id(m.model_id)) or {}).get("state") == LifecycleState.UNTRACKED.value
    ]


# ---------------------------------------------------------------------------
# Storage and the loop
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredFacts:
    facts: Dict[str, Dict[str, str]]
    checked_at: Optional[int] = None


def _table() -> Optional[Any]:
    name = os.environ.get("DYNAMODB_MANAGED_MODELS_TABLE_NAME")
    if not name:
        return None
    from apis.shared.aws_clients import get_dynamodb_table

    return get_dynamodb_table(name)


def _key() -> Dict[str, str]:
    return {"PK": LIFECYCLE_KEY, "SK": LIFECYCLE_KEY}


def _read(table: Any) -> StoredFacts:
    item = table.get_item(Key=_key()).get("Item") or {}
    checked = item.get("checkedAt")
    return StoredFacts(
        facts={str(k): dict(v) for k, v in (item.get("facts") or {}).items()},
        checked_at=int(checked) if checked is not None else None,
    )


def _claim(table: Any, now: int) -> bool:
    """True for the one task that may run this check."""
    from botocore.exceptions import ClientError

    try:
        table.update_item(
            Key=_key(),
            UpdateExpression="SET claimedAt = :now",
            ConditionExpression="attribute_not_exists(claimedAt) OR claimedAt < :stale",
            ExpressionAttributeValues={":now": now, ":stale": now - CLAIM_SECONDS},
        )
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise


def _write(table: Any, facts: Mapping[str, Mapping[str, str]], now: int) -> None:
    table.update_item(
        Key=_key(),
        UpdateExpression="SET facts = :facts, checkedAt = :now",
        ExpressionAttributeValues={":facts": {k: dict(v) for k, v in facts.items()}, ":now": now},
    )


async def load_facts() -> StoredFacts:
    """The last check's facts, for the admin page. Empty before the first check."""
    table = _table()
    if table is None:
        return StoredFacts(facts={})
    return await asyncio.to_thread(_read, table)


def _default_client() -> Any:
    from apis.shared.aws_clients import get_client

    # Lifecycle dates differ by Region, so ask the one we call.
    return get_client("bedrock", os.environ.get("AWS_REGION") or None)


async def check_once(
    *, client_factory: Callable[[], Any] = _default_client, now: Optional[int] = None
) -> List[LifecycleNotice]:
    """One pass: refresh the facts if they are due, send the metric, return the notices."""
    table = _table()
    if table is None:
        return []
    now = int(time.time()) if now is None else now
    models = watched_models(await list_all_managed_models())
    stored = await asyncio.to_thread(_read, table)

    # Due when a day has passed, or when a model was added since the last check.
    unseen = {base_model_id(m.model_id) for m in models} - stored.facts.keys()
    due = stored.checked_at is None or now - stored.checked_at >= CHECK_EVERY_SECONDS or bool(unseen)
    facts = stored.facts
    if due and await asyncio.to_thread(_claim, table, now):
        client = await asyncio.to_thread(client_factory)
        facts = await asyncio.to_thread(fetch_facts, client, models, stored.facts)
        await asyncio.to_thread(_write, table, facts, now)
        logger.info("Model lifecycle check done: %d models", len(facts))

    today = datetime.fromtimestamp(now, tz=timezone.utc).date()
    notices = build_notices(models, facts, today)
    pending = [n.model_id for n in notices if n.needs_action]

    from apis.shared.observability.emf import emit_models_needing_retirement

    emit_models_needing_retirement(pending)
    return notices


async def run_lifecycle_watch(
    *,
    interval_seconds: float = TICK_SECONDS,
    jitter_seconds: float = TICK_JITTER_SECONDS,
    sleep: Callable[[float], Any] = asyncio.sleep,
) -> None:
    """Check until cancelled. A no-op without the managed-models table."""
    if not os.environ.get("DYNAMODB_MANAGED_MODELS_TABLE_NAME"):
        return
    while True:
        try:
            await check_once()
        except Exception:
            # The stored facts stand, and the next pass tries again.
            logger.warning("Model lifecycle check failed", exc_info=True)
        await sleep(interval_seconds + random.uniform(0, jitter_seconds))


def checked_at_iso(stored: StoredFacts) -> Optional[str]:
    if stored.checked_at is None:
        return None
    return (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=stored.checked_at)).isoformat()
