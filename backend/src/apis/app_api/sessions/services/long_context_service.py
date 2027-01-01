"""Let one conversation go past a model's long-prompt price line.

``docs/specs/compaction-threshold-settings.md`` §3.11. The choice is a string set of model ids on
the session's metadata row; the Runtime reads it after each turn, with the row it re-reads anyway.

Runs in app-api under the session's single-flight lease, as rewind does: opting in also clears a
parked cut, which a streaming turn could otherwise write back.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Dict, Optional, Tuple

from agents.main_agent.session.compaction_models import CompactionConfig
from apis.app_api.admin.services.model_access import get_model_access_service
from apis.shared.auth.models import User
from apis.shared.aws_clients import get_dynamodb_table
from apis.shared.compaction_settings.long_context import opted_in_model_ids, passes_line
from apis.shared.compaction_settings.repository import load_settings
from apis.shared.compaction_settings.resolve import resolve_compaction_config
from apis.shared.compaction_settings.user_prefs import load_user_level
from apis.shared.models.long_context import long_context_window
from apis.shared.models.models import ManagedModel
from apis.shared.models.retirement import resolve_effective_model
from apis.shared.scheduled_prompts.models import is_headless_session
from apis.shared.sessions.metadata import _get_session_by_gsi, _row_is_deleted
from apis.shared.sessions.models import LONG_CONTEXT_ATTRIBUTE, SessionLongContext
from apis.shared.sessions.session_lease import SessionBusyError, acquire_session_lease, release_session_lease

logger = logging.getLogger(__name__)

_NOT_OFFERED = "This model doesn't offer long context for a conversation"
_UNAVAILABLE = "This setting is unavailable right now. Try again."


class LongContextRefused(Exception):
    """The choice cannot be saved. ``status`` is the HTTP status to answer with."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


async def _allowed_config(user: User) -> Optional[CompactionConfig]:
    """What an opted-in conversation of this user's runs on, or ``None`` while no one may opt in."""
    try:
        level = await load_user_level(user.user_id)
    except Exception:
        # The level only ever raises the opt-in's own numbers.
        logger.warning("Saved compaction level unavailable", exc_info=True)
        level = None
    resolved = await resolve_compaction_config(CompactionConfig.from_env(), user_level=level)
    if not resolved.settings_read:
        raise LongContextRefused(503, _UNAVAILABLE)
    return resolved.long_context


async def _usable_model(user: User, model_id: str) -> Tuple[str, Optional[ManagedModel]]:
    """The id a turn on ``model_id`` would run, and its row when the user may use it."""
    effective = await resolve_effective_model(model_id)
    if effective is None:
        return model_id, None
    if not effective.catalog_read:
        raise LongContextRefused(503, _UNAVAILABLE)
    if effective.denied or effective.record is None:
        return effective.model_id, None
    if not await get_model_access_service().can_access_model(user, effective.record):
        return effective.model_id, None
    return effective.model_id, effective.record


def _offers(record: Optional[ManagedModel], config: Optional[CompactionConfig]) -> bool:
    window = long_context_window(record)
    return bool(
        config is not None
        and record is not None
        and window
        and passes_line(config, window, record.long_context_threshold_tokens)
    )


def _state(
    model_ids: Any, model_id: Optional[str], record: Optional[ManagedModel], offered: bool
) -> SessionLongContext:
    return SessionLongContext(
        modelIds=sorted(model_ids),
        modelId=model_id,
        offered=offered,
        thresholdTokens=record.long_context_threshold_tokens if record else None,
        inputMultiplier=record.long_context_input_multiplier if record else None,
        outputMultiplier=record.long_context_output_multiplier if record else None,
    )


async def describe_long_context(
    session_id: str, user: User, model_ids: Any, model_id: Optional[str]
) -> SessionLongContext:
    """The session's stored choice, and whether its current model offers the opt-in."""
    if not model_id or is_headless_session(session_id):
        return _state(model_ids, model_id, None, False)
    config, (effective_id, record) = await asyncio.gather(_allowed_config(user), _usable_model(user, model_id))
    return _state(model_ids, effective_id, record, _offers(record, config))


def _write_choice(table: Any, key: Dict[str, str], *, add: Optional[str], remove: Tuple[str, ...]) -> Dict[str, Any]:
    """The one write, under the caller's lease. Returns the row's new attributes. Blocking."""
    names = {"#ids": LONG_CONTEXT_ATTRIBUTE}
    values: Dict[str, Any] = {":ids": {add} if add else set(remove)}
    expression = ("ADD" if add else "DELETE") + " #ids :ids"
    if add:
        # Consistent: a turn that ended just before the lease was taken may have parked a cut.
        row = table.get_item(Key=key, ConsistentRead=True).get("Item") or {}
        compaction = row.get("compaction")
        if isinstance(compaction, dict) and compaction.get("pendingCheckpoint") is not None:
            # That cut was computed at the level's ceiling and would remove the messages the user
            # is asking to keep. It also disarmed the trigger, so arm it again.
            fields = ("pendingCheckpoint", "pendingSummary", "pendingHardCeiling", "pendingSince")
            names.update({"#c": "compaction", "#armed": "armed", **{f"#p{i}": f for i, f in enumerate(fields)}})
            values.update({":none": None, ":armed": True})
            cleared = ", ".join(f"#c.#p{i} = :none" for i in range(len(fields)))
            expression += f" SET {cleared}, #c.#armed = :armed"
    return table.update_item(
        Key=key,
        UpdateExpression=expression,
        ConditionExpression="attribute_exists(PK)",
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
        ReturnValues="ALL_NEW",
    ).get("Attributes") or {}


async def set_long_context(session_id: str, user: User, model_id: str, enabled: bool) -> SessionLongContext:
    """Opt this conversation in to long context on ``model_id``, or back out.

    Raises ``LongContextRefused`` with the status to answer. Opting out needs neither the admin's
    switch nor a model that still offers it.
    """
    table_name = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not table_name:
        raise LongContextRefused(503, _UNAVAILABLE)
    table = get_dynamodb_table(table_name)
    row = await _get_session_by_gsi(session_id, user.user_id, table)
    if not row or not row.get("SK") or _row_is_deleted(row):
        raise LongContextRefused(404, "Session not found")

    if enabled:
        try:
            await load_settings(fresh=True)
        except ValueError:
            pass  # an item that does not parse allows nothing, which the resolver says below
        except Exception as e:
            raise LongContextRefused(503, _UNAVAILABLE) from e
    config = await _allowed_config(user)
    if enabled and config is None:
        raise LongContextRefused(403, "Your organization doesn't allow this choice")
    effective_id, record = await _usable_model(user, model_id)
    offered = not is_headless_session(session_id) and _offers(record, config)
    if enabled and not offered:
        raise LongContextRefused(409, _NOT_OFFERED)

    try:
        lease = await acquire_session_lease(session_id, user.user_id)
    except SessionBusyError as e:
        raise LongContextRefused(409, "Wait for the response to finish before changing this") from e
    try:
        updated = await asyncio.to_thread(
            _write_choice,
            table,
            {"PK": f"USER#{user.user_id}", "SK": row["SK"]},
            add=effective_id if enabled else None,
            # The id as sent too: a model retired since is stored under its old one.
            remove=(effective_id, model_id),
        )
    finally:
        await release_session_lease(lease)
    logger.info("Long context %s for a conversation", "allowed" if enabled else "turned off")
    return _state(opted_in_model_ids(updated), effective_id, record, offered)
