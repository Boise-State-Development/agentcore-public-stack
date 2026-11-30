"""``/v1/messages`` rows feed the prompt-cache classification correctly.

Claude Code mixes its main loop (Sonnet) with Haiku background calls in one
key's pseudo-session, and moves its ``cache_control`` marker to the newest
message every turn (review r1 #3). Each row must be matched only to an earlier
request it extends, so a Haiku call is never read as a Sonnet turn's missed
cache and no row is ``miss_avoidable``.
"""

from datetime import datetime, timedelta, timezone

import pytest

from apis.app_api.v1 import messages
from apis.app_api.v1.upstream_anthropic import UsageTracker
from apis.shared.sessions import metadata as md

from .conftest import HAIKU, KEY, SONNET

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
TOOLS = [{"name": "read_file", "description": "Read a file", "input_schema": {"type": "object"}}]
SYSTEM = [{"type": "text", "text": "You are Claude Code.", "cache_control": {"type": "ephemeral"}}]


def _marked(messages_list):
    """As Claude Code sends it: block content, its marker on the newest message only."""
    out = [{**m, "content": [{"type": "text", "text": m["content"]}]} for m in messages_list]
    out[-1]["content"][0]["cache_control"] = {"type": "ephemeral"}
    return out


TURN1 = [{"role": "user", "content": "Read the README."}]
TURN2 = TURN1 + [
    {"role": "assistant", "content": "I'll read it."},
    {"role": "user", "content": "Now summarise it."},
]


class _FakeTable:
    def __init__(self, items):
        self._items = items

    def query(self, **kwargs):
        return {"Items": list(reversed(self._items))}  # newest first


async def _row(gw, model_id, body, usage):
    from apis.app_api.chat.api_key_guard import ApiKeyCall
    from apis.shared.models.mantle import MantleApiMode

    call = ApiKeyCall(key=KEY, user=None, model_id=model_id, record=None, provider="bedrock",
                      api_mode=MantleApiMode.CHAT_COMPLETIONS, region=None, release_slot=lambda: None)
    tracker = UsageTracker()
    tracker.observe(usage, final=True)
    gw.store.reset_mock()
    await messages._record_cost(call, tracker, await messages._fingerprints(body))
    return gw.store.await_args.kwargs["message_metadata"]


def _as_row(meta, at):
    row = meta.model_dump(by_alias=True, exclude_none=True)
    row["timestamp"] = at.isoformat()
    return row


@pytest.mark.asyncio
async def test_sonnet_haiku_sonnet_has_no_avoidable_miss(gw):
    sonnet1 = await _row(gw, SONNET, {"tools": TOOLS, "system": SYSTEM, "messages": _marked(TURN1)},
                         {"input_tokens": 5, "output_tokens": 40, "cache_creation_input_tokens": 12000,
                          "cache_read_input_tokens": 0})
    haiku = await _row(gw, HAIKU, {"system": [{"type": "text", "text": "Title this chat."}],
                                   "messages": _marked(TURN1)},
                       {"input_tokens": 300, "output_tokens": 8, "cache_creation_input_tokens": 3000,
                        "cache_read_input_tokens": 0})
    sonnet2 = await _row(gw, SONNET, {"tools": TOOLS, "system": SYSTEM, "messages": _marked(TURN2)},
                         {"input_tokens": 5, "output_tokens": 60, "cache_creation_input_tokens": 400,
                          "cache_read_input_tokens": 12000})

    times = [NOW, NOW + timedelta(seconds=5), NOW + timedelta(seconds=20)]
    statuses = []
    earlier: list = []
    for meta, at in zip((sonnet1, haiku, sonnet2), times):
        result = md._derive_cache_observability(
            session_id=f"api-converse-{KEY.key_id}",
            table=_FakeTable(earlier),
            timestamp=at.isoformat(),
            message_metadata=meta,
        )
        statuses.append(result.get("cacheStatus"))
        earlier.append(_as_row(meta, at))

    assert "miss_avoidable" not in statuses, statuses
    # The second Sonnet turn is matched to the first, despite the moved marker.
    assert statuses[2] in ("hit", "partial_miss"), statuses


def test_fingerprints_ignore_cache_control():
    marked = messages.prefix_fingerprints({"tools": TOOLS, "system": SYSTEM, "messages": _marked(TURN2)})
    moved = _marked(TURN2)
    del moved[-1]["content"][0]["cache_control"]
    moved[0]["content"][0]["cache_control"] = {"type": "ephemeral"}
    assert messages.prefix_fingerprints({"tools": TOOLS, "system": SYSTEM, "messages": moved}) == marked
    turn1 = messages.prefix_fingerprints({"tools": TOOLS, "system": SYSTEM, "messages": _marked(TURN1)})
    assert turn1["messagesHash"] in marked["extendsMessagesHashes"]
