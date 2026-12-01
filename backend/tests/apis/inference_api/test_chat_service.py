"""Tests for ``apis.inference_api.chat.service.get_agent`` cache behavior.

Covers the OAuth-resume cache fix (#207):

1. Cache key alignment — when ``system_prompt`` is ``None`` on the original
   turn and the persisted snapshot also stores ``None``, the resume call
   hashes to the same cache slot and reuses the paused agent.
2. Defense-in-depth eviction — a non-resume request that lands on a cached
   agent whose ``_interrupt_state.activated`` is True must drop the cached
   instance and build a fresh one.
3. Resume requests must NOT trigger the eviction path; the whole point of
   resuming is to reuse the paused agent.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apis.inference_api.chat import service


@pytest.fixture(autouse=True)
def _clear_cache():
    """Each test starts with an empty agent cache."""
    service.clear_agent_cache()
    yield
    service.clear_agent_cache()


def _fake_agent(*, system_prompt=None, activated: bool = False) -> MagicMock:
    """Build a stand-in for BaseAgent that exposes the attrs ``get_agent`` reads.

    Mirrors the real shape: ``BaseAgent.agent`` is the wrapped Strands agent
    and Strands stores interrupt state on ``agent._interrupt_state``. The
    construction snapshot mirrors ``BaseAgent.__init__`` post-fix — it stores
    the *unbuilt* ``system_prompt`` so resume hashes back to the same cache
    slot.
    """
    inner = SimpleNamespace(_interrupt_state=SimpleNamespace(activated=activated))
    wrapper = MagicMock(spec=["agent", "_construction_snapshot"])
    wrapper.agent = inner
    wrapper._construction_snapshot = {"system_prompt": system_prompt}
    return wrapper


@pytest.fixture
def mock_create_agent():
    """Patch out the agent factory so ``get_agent`` returns a fresh fake each call.

    The fake's snapshot mirrors the real ``BaseAgent`` post-fix: it stores
    the unbuilt ``system_prompt`` parameter (not a rendered output).
    """
    with patch.object(service, "create_agent") as mock:
        mock.side_effect = lambda **kwargs: _fake_agent(
            system_prompt=kwargs.get("system_prompt")
        )
        yield mock


@pytest.fixture
def mock_freshness_hash():
    """Stable freshness hash so cache keys depend only on the inputs we care about.

    Also stands in for the disabled-tool snapshot, the other catalog read
    `get_agent` makes, with nothing disabled.
    """
    with patch(
        "apis.shared.tools.freshness.get_freshness_hash",
        new=AsyncMock(return_value="fresh"),
    ) as mock, patch(
        "apis.shared.tools.freshness.get_disabled_tool_ids",
        new=AsyncMock(return_value=frozenset()),
    ):
        yield mock


@pytest.mark.asyncio
async def test_resume_replay_from_snapshot_hits_same_cache_slot(
    mock_create_agent, mock_freshness_hash
):
    """The regression fixed in #207. Original turn with ``system_prompt=None``
    pauses on OAuth consent; ``stream_coordinator`` writes the construction
    snapshot to DynamoDB; the resume request reads ``snapshot.system_prompt``
    and feeds it back into ``get_agent``. With the fix, the snapshot stores
    the unbuilt prompt (``None``), which hashes to the same cache key as the
    original turn — so resume reuses the paused agent. With the bug
    (snapshot stored the rendered base+date string), the cache key would
    diverge and resume would rebuild, orphaning the paused agent.
    """
    # Original turn: system_prompt=None
    first = await service.get_agent(
        session_id="s1",
        user_id="u1",
        system_prompt=None,
        is_resume=False,
    )
    first.agent._interrupt_state.activated = True

    # Production replay: stream_coordinator persists _construction_snapshot
    # and the resume request feeds snapshot.system_prompt back into get_agent.
    snapshot_system_prompt = first._construction_snapshot["system_prompt"]
    assert snapshot_system_prompt is None, (
        "post-fix snapshot must store the unbuilt prompt (None), not a "
        "rendered string — otherwise resume hashes to a different cache slot"
    )

    second = await service.get_agent(
        session_id="s1",
        user_id="u1",
        system_prompt=snapshot_system_prompt,
        is_resume=True,
    )

    assert second is first, "resume should return the same cached (paused) agent"
    assert mock_create_agent.call_count == 1


@pytest.mark.asyncio
async def test_non_resume_evicts_paused_cached_agent(
    mock_create_agent, mock_freshness_hash
):
    """If a paused agent ever ends up cached on a non-resume cache lookup
    (the bug we're hardening against), evict it and build fresh. Strands would
    otherwise reject the next plain user message with ``must resume from
    interrupt with list of interruptResponse's``.
    """
    paused = await service.get_agent(
        session_id="s1",
        user_id="u1",
        is_resume=False,
    )
    paused.agent._interrupt_state.activated = True

    rebuilt = await service.get_agent(
        session_id="s1",
        user_id="u1",
        is_resume=False,
    )

    assert rebuilt is not paused, "non-resume must not be served the paused agent"
    assert mock_create_agent.call_count == 2


@pytest.mark.asyncio
async def test_resume_does_not_evict_paused_cached_agent(
    mock_create_agent, mock_freshness_hash
):
    """The eviction path is gated on ``is_resume=False``. A genuine resume
    request must reuse the paused agent so Strands' ``_interrupt_state.resume``
    receives the original interrupt entry list — otherwise we'd rebuild the
    agent and the resume would have nothing to resume against.
    """
    paused = await service.get_agent(
        session_id="s1",
        user_id="u1",
        is_resume=False,
    )
    paused.agent._interrupt_state.activated = True

    resumed = await service.get_agent(
        session_id="s1",
        user_id="u1",
        is_resume=True,
    )

    assert resumed is paused
    assert mock_create_agent.call_count == 1


@pytest.mark.asyncio
async def test_non_resume_keeps_non_paused_cached_agent(
    mock_create_agent, mock_freshness_hash
):
    """Sanity check: the eviction path only fires when ``activated`` is True.
    A normal cache hit on a healthy agent stays a cache hit.
    """
    first = await service.get_agent(
        session_id="s1",
        user_id="u1",
        is_resume=False,
    )
    second = await service.get_agent(
        session_id="s1",
        user_id="u1",
        is_resume=False,
    )

    assert second is first
    assert mock_create_agent.call_count == 1


def test_create_cache_key_includes_skills_hash():
    """Two skill sets must not collide in the agent cache (skills_hash)."""
    base = dict(
        session_id="s",
        user_id="u",
        enabled_tools=["t"],
        model_id="m",
        inference_params={},
        system_prompt=None,
        caching_enabled=False,
        provider="bedrock",
        freshness_hash="f",
        agent_type="skill",
    )
    k1 = service._create_cache_key(**base, skills_hash="aaa")
    k2 = service._create_cache_key(**base, skills_hash="bbb")
    assert k1 != k2
    assert k1[-1] == "aaa"
    # Default (chat) callers omit it → stable empty trailing element.
    assert service._create_cache_key(**base)[-1] == ""


@pytest.mark.asyncio
async def test_skills_hash_separates_skill_agent_cache_slots(
    mock_create_agent, mock_freshness_hash
):
    """Same session+user but different accessible skills → different agents;
    identical skills → cache hit. Verifies skills_hash is threaded into the key.
    """
    with patch(
        "apis.shared.skills.freshness.get_freshness_hash",
        new=AsyncMock(side_effect=lambda ids: "|".join(sorted(ids))),
    ):
        a1 = await service.get_agent(
            session_id="s", user_id="u", agent_type="skill",
            accessible_skill_ids=["pdf"],
        )
        a1_again = await service.get_agent(
            session_id="s", user_id="u", agent_type="skill",
            accessible_skill_ids=["pdf"],
        )
        a2 = await service.get_agent(
            session_id="s", user_id="u", agent_type="skill",
            accessible_skill_ids=["pdf", "docx"],
        )

    assert a1 is a1_again            # same skills → cache hit
    assert a1 is not a2             # different skills → distinct slot
    assert mock_create_agent.call_count == 2
    # The skill path forwards the resolved ids to the factory.
    forwarded = [c.kwargs.get("accessible_skill_ids") for c in mock_create_agent.call_args_list]
    assert ["pdf"] in forwarded and ["pdf", "docx"] in forwarded


@pytest.mark.asyncio
async def test_chat_path_unaffected_by_skills_hash(mock_create_agent, mock_freshness_hash):
    """The default chat path passes no accessible skills → skills_hash empty and
    cache behaves exactly as before. Skills v2: ChatAgent (the target of both
    "chat" and "skill" types) accepts accessible_skill_ids, so it is forwarded —
    as None on the chat path, which adds no AgentSkills plugin.
    """
    a = await service.get_agent(session_id="s", user_id="u")
    a_again = await service.get_agent(session_id="s", user_id="u")
    assert a is a_again
    assert mock_create_agent.call_count == 1
    assert mock_create_agent.call_args.kwargs.get("accessible_skill_ids") is None


# ---------------------------------------------------------------------------
# Issue #741 — conversation continuity across cache keys
# ---------------------------------------------------------------------------
#
# The cache key intentionally varies with the agent's *configuration* (system
# prompt, tools, model, skills). The conversation is not configuration: one
# session is one conversation, whichever agent ran a given turn.
#
# An `@`-mention (Marketplace D11) is the first path that changes agent identity
# mid-thread, so it is the first to violate that: the mention turn misses the
# cache and builds a second Agent, then the next plain turn reverts the key and
# cache-HITs the original instance, whose in-memory `agent.messages` still ends
# before the mention. `initialize()` never re-runs on a hit, so the stale list
# wins silently and the model answers "NOT IN HISTORY" about a turn the user can
# see on screen. Measured on dev session e5e8b259-1780-4179-8ebe-38c57d3709a5.


def _fake_agent_with_messages(*, system_prompt=None, restored=None) -> MagicMock:
    """Fake whose inner Strands agent carries a `messages` list, like the real one.

    ``restored`` models what ``TurnBasedSessionManager.initialize()`` loads from
    AgentCore Memory when a *fresh* instance is built — a copy, because each real
    instance owns its own list. That detail is the whole bug: a cache **hit**
    skips this entirely and keeps whatever the instance last saw.
    """
    inner = SimpleNamespace(
        _interrupt_state=SimpleNamespace(activated=False),
        messages=list(restored or []),
    )
    wrapper = MagicMock(spec=["agent", "_construction_snapshot"])
    wrapper.agent = inner
    wrapper._construction_snapshot = {"system_prompt": system_prompt}
    return wrapper


@pytest.mark.asyncio
async def test_second_cache_key_for_a_session_shares_the_conversation(mock_freshness_hash):
    """Turn 3 runs under a different config; turn 4 reverts and must still see turn 3.

    Models the `@`-mention round trip: plain → plain → mention → plain, where the
    mention swaps the system prompt (any cache-key component would do). ``store``
    stands in for AgentCore Memory: every turn flushes into it, and every *freshly
    built* agent restores from it. That is why the mention turn sees the earlier
    history in production — it is a cache miss, so it restores. The plain turn
    after it is a cache **hit**, restores nothing, and is therefore stale.

    The assertion is deliberately about the *conversation*, not instance identity:
    a fix may reuse one instance, hand the message list between instances, or
    re-restore on a stale hit, and this test should pass either way.
    """
    store: list[dict] = []

    def _turn(agent, *messages):
        """Run a turn: the agent appends, and the session flushes to Memory."""
        agent.agent.messages.extend(messages)
        store.extend(messages)

    with patch.object(service, "create_agent") as mock:
        mock.side_effect = lambda **kwargs: _fake_agent_with_messages(
            system_prompt=kwargs.get("system_prompt"), restored=store
        )

        plain = await service.get_agent(session_id="s", user_id="u")
        _turn(plain, {"role": "user", "t": 1}, {"role": "assistant", "t": 2})

        # The mention turn: same session, different configuration → cache miss,
        # so it restores and legitimately sees the first exchange.
        mentioned = await service.get_agent(
            session_id="s", user_id="u", system_prompt="You are the mentioned Agent."
        )
        assert len(mentioned.agent.messages) == 2, "mention turn lost the prior history"
        _turn(mentioned, {"role": "user", "t": 3}, {"role": "assistant", "t": 4})

        # The next plain turn reverts the key → cache hit on the original
        # instance, which never saw turns 3-4.
        plain_again = await service.get_agent(session_id="s", user_id="u")

    assert len(plain_again.agent.messages) == 4, (
        "the plain turn cache-hit a stale instance and cannot see the mention exchange"
    )


@pytest.mark.asyncio
async def test_adoption_keeps_the_longer_history_when_the_live_instance_trails(
    mock_freshness_hash,
):
    """A live instance behind what Memory restored must not drag the new agent back.

    Separate runtime replicas share no cache, so this is not the mention case —
    it is the guard against *losing* turns if a cached instance ever trails the
    persisted conversation. Note the comparison only fires in this direction:
    compaction legitimately makes a restored list shorter than the live one, so
    "restored is shorter" is normal and must still adopt.
    """
    stale_live = [{"role": "user", "t": 1}]
    restored = [{"role": "user", "t": 1}, {"role": "assistant", "t": 2}]

    with patch.object(service, "create_agent") as mock:
        mock.side_effect = lambda **kwargs: _fake_agent_with_messages(
            system_prompt=kwargs.get("system_prompt"),
            restored=stale_live if kwargs.get("system_prompt") is None else restored,
        )
        await service.get_agent(session_id="s", user_id="u")
        ahead = await service.get_agent(
            session_id="s", user_id="u", system_prompt="different config"
        )

    assert len(ahead.agent.messages) == 2, "adoption clobbered a longer restored history"


@pytest.mark.asyncio
async def test_adoption_does_not_reach_across_sessions(mock_freshness_hash):
    """Sharing is scoped to one session id — never between two conversations."""
    with patch.object(service, "create_agent") as mock:
        mock.side_effect = lambda **kwargs: _fake_agent_with_messages(
            system_prompt=kwargs.get("system_prompt")
        )
        a = await service.get_agent(session_id="s1", user_id="u")
        a.agent.messages.extend([{"role": "user"}, {"role": "assistant"}])
        b = await service.get_agent(session_id="s2", user_id="u")

    assert b.agent.messages == [], "a different session adopted someone else's conversation"
    assert a.agent.messages is not b.agent.messages


# ============================================================
# #834 — narrowing the `extra_tools` agent-cache bypass
# ============================================================


class TestInjectedToolCacheEligibility:
    """`get_agent` used to refuse the cache for *any* per-request tool.

    That predicate stands for "this agent captured something the key doesn't
    describe" — true for spreadsheets (`assistant_id`) and Memory Spaces (the
    resolved binding), and false for the rest, which close over only session and
    user. Both are already key elements, so the cached closures are equivalent
    and the bypass was pure cost: 76% of sessions paid a full `initialize()` +
    AgentCore Memory restore every turn
    (docs/specs/agent-cache-extra-tools-bypass.md §1–§2).

    These pin the narrowed predicate, one builder at a time per that spec's §6.
    """

    @pytest.mark.asyncio
    async def test_an_artifact_turn_now_caches_and_the_next_turn_hits(
        self, mock_create_agent, mock_freshness_hash
    ):
        first = await service.get_agent(
            session_id="s", user_id="u",
            enabled_tools=["create_artifact"],
            extra_tools=[object()],
            extra_tools_key_described=True,
        )
        second = await service.get_agent(
            session_id="s", user_id="u",
            enabled_tools=["create_artifact"],
            extra_tools=[object()],
            extra_tools_key_described=True,
        )

        assert second is first, "the artifact turn rebuilt its agent"
        assert mock_create_agent.call_count == 1, "initialize() ran twice for one session"

    @pytest.mark.asyncio
    async def test_a_turn_that_captured_something_unkeyed_still_bypasses(
        self, mock_create_agent, mock_freshness_hash
    ):
        """Spreadsheet tools close over `assistant_id`, which is not in the key —
        a cached agent could answer against the wrong assistant's corpus."""
        for _ in range(2):
            await service.get_agent(
                session_id="s", user_id="u",
                enabled_tools=["analyze_spreadsheet"],
                extra_tools=[object()],
                extra_tools_key_described=False,
            )

        assert mock_create_agent.call_count == 2, "cached an agent with unkeyed captures"

    @pytest.mark.asyncio
    async def test_callers_that_do_not_declare_get_the_old_safe_behavior(
        self, mock_create_agent, mock_freshness_hash
    ):
        """The parameter defaults to False: a caller that has not reasoned about
        its closures must not be opted in by omission."""
        for _ in range(2):
            await service.get_agent(
                session_id="s", user_id="u", extra_tools=[object()]
            )

        assert mock_create_agent.call_count == 2

    @pytest.mark.asyncio
    async def test_the_kill_switch_restores_the_blanket_bypass(
        self, mock_create_agent, mock_freshness_hash, monkeypatch
    ):
        monkeypatch.setenv("AGENT_CACHE_INJECTED_TOOLS_ENABLED", "false")
        for _ in range(2):
            await service.get_agent(
                session_id="s", user_id="u",
                enabled_tools=["create_artifact"],
                extra_tools=[object()],
                extra_tools_key_described=True,
            )

        assert mock_create_agent.call_count == 2

    @pytest.mark.asyncio
    async def test_an_empty_flag_value_stays_enabled(
        self, mock_create_agent, mock_freshness_hash, monkeypatch
    ):
        # Workflow env vars can materialize as "" — that must not read as off.
        monkeypatch.setenv("AGENT_CACHE_INJECTED_TOOLS_ENABLED", "")
        for _ in range(2):
            await service.get_agent(
                session_id="s", user_id="u",
                enabled_tools=["create_artifact"],
                extra_tools=[object()],
                extra_tools_key_described=True,
            )

        assert mock_create_agent.call_count == 1

    @pytest.mark.asyncio
    async def test_a_partial_toolset_caller_may_read_the_slot_but_never_seed_it(
        self, mock_create_agent, mock_freshness_hash
    ):
        """The regression this narrowing would otherwise introduce.

        The MCP App dispatch paths call `get_agent` with NO injected tools but
        the same cache key as the session's real turns. Before the narrowing they
        could not collide, because artifact turns never cached. Now they share a
        slot — so if an App call seeded it first, the next real turn would
        cache-hit an agent with no `create_artifact` and silently lose the tool
        for the rest of the session.
        """
        app_call = await service.get_agent(
            session_id="s", user_id="u",
            enabled_tools=["create_artifact"],
            cache_write=False,
        )
        real_turn = await service.get_agent(
            session_id="s", user_id="u",
            enabled_tools=["create_artifact"],
            extra_tools=[object()],
            extra_tools_key_described=True,
        )

        assert real_turn is not app_call, "a real turn inherited the App path's toolless agent"

        # …and once a real turn owns the slot, the App path reuses it rather
        # than building a throwaway.
        assert await service.get_agent(
            session_id="s", user_id="u",
            enabled_tools=["create_artifact"],
            cache_write=False,
        ) is real_turn

    @pytest.mark.asyncio
    async def test_a_newly_cacheable_agent_still_shares_the_session_conversation(
        self, mock_freshness_hash
    ):
        """#741's invariant, under more concurrent siblings.

        Caching agents that never cached before means more instances alive per
        session, so the aliasing guard gets *more* load, not less — §5 hazard 2.
        """
        store: list[dict] = []

        with patch.object(service, "create_agent") as mock:
            mock.side_effect = lambda **kwargs: _fake_agent_with_messages(
                system_prompt=kwargs.get("system_prompt"), restored=store
            )

            artifact_turn = await service.get_agent(
                session_id="s", user_id="u",
                enabled_tools=["create_artifact"],
                extra_tools=[object()],
                extra_tools_key_described=True,
            )
            artifact_turn.agent.messages.append({"role": "user", "t": 1})
            store.append({"role": "user", "t": 1})

            # An `@`-mention: different system prompt → different slot, second
            # live Agent for the same session.
            mentioned = await service.get_agent(
                session_id="s", user_id="u",
                enabled_tools=["create_artifact"],
                system_prompt="You are the mentioned Agent.",
                extra_tools=[object()],
                extra_tools_key_described=True,
            )

        assert mentioned.agent.messages, "the second live Agent forked the conversation"


def test_adopting_the_conversation_also_adopts_the_compaction_offset(monkeypatch):
    """The live list's coordinate system travels with it (thresholds spec §3.5).

    Compaction expresses its checkpoint as ``_live_offset + index into the
    list`` and the pending-cut apply slices the list in place at that offset,
    so an instance that adopts another instance's list must adopt its offset.
    """
    live_inner = SimpleNamespace(messages=[{"role": "user", "t": 1}, {"role": "assistant", "t": 2}])
    live_wrapper = SimpleNamespace(agent=live_inner, session_manager=SimpleNamespace(_live_offset=7))
    monkeypatch.setattr(service, "_agent_cache", {("s", "u", "key-a"): live_wrapper})

    fresh_inner = SimpleNamespace(messages=[{"role": "user", "t": 1}])
    fresh = SimpleNamespace(agent=fresh_inner, session_manager=SimpleNamespace(_live_offset=0))

    service._adopt_session_conversation(fresh, "s", "u")

    assert fresh.agent.messages is live_inner.messages
    assert fresh.session_manager._live_offset == 7


@pytest.mark.asyncio
async def test_adoption_never_crosses_users_on_one_session_id(mock_freshness_hash):
    """Two users, one session id, one container: neither may see the other's thread.

    The dev leak of 2026-08-31. User A's agent is warm with A's conversation;
    user B sends a turn on the same session id (a fork from before #906 let
    that happen, and runtime affinity then hashed the session id alone, so B
    landed in A's container). Affinity now pins per user, but the cache must
    stay safe without that. B's key differs in its user element → cache miss → B
    restores from B's own Memory actor, which is empty. Adoption matched on the
    session id alone, found A's live agent, and aliased A's list onto B's agent.
    The model then answered B from A's history.

    ``stores`` stands in for AgentCore Memory, scoped by actor exactly as it is.
    """
    stores: dict[str, list[dict]] = {"user-a": [], "user-b": []}

    def _build(**kwargs):
        return _fake_agent_with_messages(
            system_prompt=kwargs.get("system_prompt"),
            restored=stores[kwargs["user_id"]],
        )

    with patch.object(service, "create_agent") as mock:
        mock.side_effect = _build

        a = await service.get_agent(session_id="shared", user_id="user-a")
        a.agent.messages.extend([{"role": "user", "t": "my memo: EXAMPLE-0001"}])
        stores["user-a"].extend(a.agent.messages)

        b = await service.get_agent(session_id="shared", user_id="user-b")

    assert b is not a
    assert b.agent.messages == [], "user B's agent inherited user A's conversation"
    assert b.agent.messages is not a.agent.messages

    # And the other direction: B's turn must not write into A's thread.
    b.agent.messages.append({"role": "user", "t": "B's own question"})
    assert a.agent.messages == [{"role": "user", "t": "my memo: EXAMPLE-0001"}]


def test_adoption_matches_only_the_callers_own_cached_agents(monkeypatch):
    """Unit-level pin on the match: a cached agent for the same session id under
    another user is invisible to adoption, while the caller's own one (any
    configuration) is adopted. Guards against a refactor back to ``key[0]``."""
    other_user = SimpleNamespace(agent=SimpleNamespace(messages=[{"t": "theirs"}]))
    own = SimpleNamespace(agent=SimpleNamespace(messages=[{"t": "mine"}, {"t": "mine-2"}]))
    monkeypatch.setattr(
        service,
        "_agent_cache",
        {
            ("s", "user-b", "cfg-1"): own,
            ("s", "user-a", "cfg-1"): other_user,  # newest, so a session-only match would pick it
        },
    )

    fresh = SimpleNamespace(agent=SimpleNamespace(messages=[]))
    service._adopt_session_conversation(fresh, "s", "user-b")
    assert fresh.agent.messages is own.agent.messages

    stranger = SimpleNamespace(agent=SimpleNamespace(messages=[]))
    service._adopt_session_conversation(stranger, "s", "user-c")
    assert stranger.agent.messages == []


def test_cache_key_opens_with_session_and_user():
    """``_adopt_session_conversation`` reads ``key[:2]`` as the conversation's
    owner, so the key must keep opening with exactly ``(session, user)``."""
    key = service._create_cache_key(
        session_id="s", user_id="u", enabled_tools=None, model_id=None,
        inference_params=None, system_prompt=None, caching_enabled=None,
        provider=None, freshness_hash="f", agent_type=None,
    )
    assert key[:2] == ("s", "u")
    assert key[:2] == service._conversation_owner_key("s", "u")


def test_create_cache_key_includes_assistant_id():
    """Spreadsheet-analysis tools close over the assistant, so two assistants
    must not share a cache slot; no assistant hashes to a stable empty element
    so pre-field keys are unchanged."""
    base = dict(
        session_id="s",
        user_id="u",
        enabled_tools=["analyze_spreadsheet"],
        model_id="m",
        inference_params={},
        system_prompt=None,
        caching_enabled=False,
        provider="bedrock",
        freshness_hash="f",
        agent_type="chat",
    )
    k_a = service._create_cache_key(**base, assistant_id="asst-a")
    k_b = service._create_cache_key(**base, assistant_id="asst-b")
    k_none = service._create_cache_key(**base)
    assert k_a != k_b
    assert k_a != k_none
    assert "asst-a" in k_a
    assert "" in k_none and "asst-a" not in k_none
    # skills_hash stays the trailing element (other tests index it as [-1]).
    assert k_none[-1] == ""


@pytest.mark.asyncio
async def test_assistant_id_is_stamped_on_the_construction_snapshot(
    mock_create_agent, mock_freshness_hash
):
    agent = await service.get_agent(
        session_id="s1", user_id="u1", is_resume=False, assistant_id="asst-a"
    )
    assert agent._construction_snapshot["assistant_id"] == "asst-a"

    bare = await service.get_agent(session_id="s2", user_id="u1", is_resume=False)
    assert bare._construction_snapshot["assistant_id"] is None


@pytest.mark.asyncio
async def test_resume_replays_assistant_id_onto_the_same_slot(
    mock_create_agent, mock_freshness_hash
):
    """A spreadsheet turn against an assistant pauses; resume feeds the
    snapshot's assistant_id back and must land on the paused agent. A
    different assistant (or none) must NOT."""
    first = await service.get_agent(
        session_id="s1",
        user_id="u1",
        enabled_tools=["analyze_spreadsheet"],
        extra_tools=[object()],
        extra_tools_key_described=True,
        is_resume=False,
        assistant_id="asst-a",
    )
    first.agent._interrupt_state.activated = True
    replay = first._construction_snapshot["assistant_id"]

    same = await service.get_agent(
        session_id="s1",
        user_id="u1",
        enabled_tools=["analyze_spreadsheet"],
        is_resume=True,
        assistant_id=replay,
    )
    assert same is first
    assert mock_create_agent.call_count == 1

    other = await service.get_agent(
        session_id="s1",
        user_id="u1",
        enabled_tools=["analyze_spreadsheet"],
        is_resume=True,
        assistant_id="asst-b",
    )
    assert other is not first
    assert mock_create_agent.call_count == 2


class TestProjectMemoryCacheKey:
    """Shared Projects 2.4b: a project harness's scope-addressed memory tools.

    They close over the project and its two space ids, which reach the key
    through the same ``memory_binding`` element in a second shape. The 2.1
    binding digest must not move, or every memory-bound Agent misses once.
    """

    SCOPES = {"projectId": "prj_1", "sharedSpaceId": "spc_shared", "personalSpaceId": None}

    def test_the_agent_binding_digest_is_unchanged(self):
        # md5(json.dumps(["spc_1", "Brain", "readwrite"]))[:8], as 2.1 shipped it.
        assert service.memory_binding_digest(
            {"spaceId": "spc_1", "spaceName": "Brain", "access": "readwrite"}
        ) == "2f6a3184"

    def test_the_project_digest_separates_project_and_both_spaces(self):
        d = service.memory_binding_digest
        base = d(self.SCOPES)
        assert base and base == d(dict(self.SCOPES))
        assert base != d({**self.SCOPES, "projectId": "prj_2"})
        assert base != d({**self.SCOPES, "sharedSpaceId": None})
        assert base != d({**self.SCOPES, "personalSpaceId": "spc_mine"})

    def test_the_shapes_cannot_collide(self):
        d = service.memory_binding_digest
        as_binding = {"spaceId": "prj_1", "spaceName": "spc_shared", "access": None}
        assert d(as_binding) != d(self.SCOPES)

    @pytest.mark.asyncio
    async def test_a_harness_turn_caches_and_a_new_personal_space_misses(
        self, mock_create_agent, mock_freshness_hash
    ):
        common = dict(session_id="s", user_id="u", extra_tools=[object()], extra_tools_key_described=True)
        first = await service.get_agent(**common, memory_binding=self.SCOPES)
        assert await service.get_agent(**common, memory_binding=dict(self.SCOPES)) is first
        after_save = await service.get_agent(
            **common, memory_binding={**self.SCOPES, "personalSpaceId": "spc_mine"}
        )
        assert after_save is not first
        assert mock_create_agent.call_count == 2


class TestMemoryBindingCacheKey:
    """Shared Projects 2.1: agents bound to a Memory Space are cacheable.

    The memory tools close over the resolved binding (space id, name, access),
    so it is a key element instead of a cache veto. A resume replays it from
    ``PausedTurnSnapshot`` and never populates the slot.
    """

    RW = {"spaceId": "space-1", "spaceName": "Team notes", "access": "readwrite"}

    def test_the_digest_separates_space_name_and_access(self):
        d = service.memory_binding_digest
        assert d(None) == "" and d({}) == ""
        assert d(self.RW) == d(dict(self.RW))
        assert d(self.RW) != d({**self.RW, "spaceId": "space-2"})
        assert d(self.RW) != d({**self.RW, "access": "read"})
        assert d(self.RW) != d({**self.RW, "spaceName": "Renamed"})

    def test_the_key_carries_the_binding_without_moving_other_elements(self):
        base = dict(
            session_id="s", user_id="u", enabled_tools=None, model_id="m",
            inference_params={}, system_prompt=None, caching_enabled=False,
            provider="bedrock", freshness_hash="f", agent_type="chat",
        )
        bound = service._create_cache_key(**base, memory_binding="abc123", skills_hash="k")
        unbound = service._create_cache_key(**base, skills_hash="k")
        assert bound != unbound
        assert bound[-4] == "abc123" and unbound[-4] == ""
        assert bound[-1] == "k"
        assert bound[:-4] == unbound[:-4] and bound[-3:] == unbound[-3:]

    @pytest.mark.asyncio
    async def test_a_memory_bound_turn_caches_and_the_next_turn_hits(
        self, mock_create_agent, mock_freshness_hash
    ):
        kwargs = dict(
            session_id="s", user_id="u", extra_tools=[object()],
            extra_tools_key_described=True, memory_binding=self.RW,
        )
        first = await service.get_agent(**kwargs)
        second = await service.get_agent(**kwargs)
        assert second is first
        assert mock_create_agent.call_count == 1

    @pytest.mark.asyncio
    async def test_a_changed_binding_misses(self, mock_create_agent, mock_freshness_hash):
        common = dict(session_id="s", user_id="u", extra_tools=[object()], extra_tools_key_described=True)
        rw = await service.get_agent(**common, memory_binding=self.RW)
        downgraded = await service.get_agent(**common, memory_binding={**self.RW, "access": "read"})
        unbound = await service.get_agent(**common, memory_binding=None)
        assert downgraded is not rw and unbound is not rw and unbound is not downgraded
        assert mock_create_agent.call_count == 3

    @pytest.mark.asyncio
    async def test_resume_replays_the_binding_onto_the_paused_agent(
        self, mock_create_agent, mock_freshness_hash
    ):
        first = await service.get_agent(
            session_id="s1", user_id="u1", extra_tools=[object()],
            extra_tools_key_described=True, memory_binding=self.RW,
        )
        assert first._construction_snapshot["memory_binding"] == self.RW
        first.agent._interrupt_state.activated = True

        resumed = await service.get_agent(
            session_id="s1", user_id="u1", is_resume=True, cache_write=False,
            memory_binding=first._construction_snapshot["memory_binding"],
        )
        assert resumed is first
        assert mock_create_agent.call_count == 1

    @pytest.mark.asyncio
    async def test_a_resume_miss_never_seeds_the_slot_the_next_turn_hits(
        self, mock_create_agent, mock_freshness_hash
    ):
        # The paused agent was evicted; resume rebuilds without injected tools.
        resumed = await service.get_agent(
            session_id="s1", user_id="u1", is_resume=True, cache_write=False,
            memory_binding=self.RW,
        )
        # The next plain turn (same key) must build its own, fully-tooled agent.
        plain = await service.get_agent(
            session_id="s1", user_id="u1", extra_tools=[object()],
            extra_tools_key_described=True, memory_binding=self.RW,
        )
        assert plain is not resumed
        assert mock_create_agent.call_count == 2


def test_paused_turn_snapshot_round_trips_the_memory_binding():
    from apis.shared.sessions.models import PausedTurnSnapshot

    binding = {"spaceId": "space-1", "spaceName": "Team notes", "access": "read"}
    snap = PausedTurnSnapshot(
        memory_binding=binding, captured_at="2026-01-01T00:00:00+00:00",
        expires_at="2026-01-01T01:00:00+00:00",
    )
    dumped = snap.model_dump(by_alias=True)
    assert dumped["memoryBinding"] == binding
    assert PausedTurnSnapshot.model_validate(dumped).memory_binding == binding
    legacy = {k: v for k, v in dumped.items() if k != "memoryBinding"}
    assert PausedTurnSnapshot.model_validate(legacy).memory_binding is None


class TestMemoryContextCacheKey:
    """Shared Projects 2.2: the memory block is no longer inside system_prompt,
    so the key folds it into the prompt hash; resume replays it."""

    BASE = dict(
        session_id="s", user_id="u", enabled_tools=None, model_id="m",
        inference_params={}, system_prompt="PROMPT", caching_enabled=False,
        provider="bedrock", freshness_hash="f", agent_type="chat",
    )

    def test_no_memory_hashes_exactly_as_before(self):
        import hashlib

        key = service._create_cache_key(**self.BASE)
        assert hashlib.md5(b"PROMPT").hexdigest()[:8] in key

    def test_a_memory_edit_changes_the_key(self):
        a = service._create_cache_key(**self.BASE, memory_context="index v1")
        b = service._create_cache_key(**self.BASE, memory_context="index v2")
        none = service._create_cache_key(**self.BASE)
        assert len({a, b, none}) == 3

    @pytest.mark.asyncio
    async def test_memory_context_reaches_the_agent_factory(self, mock_create_agent, mock_freshness_hash):
        await service.get_agent(session_id="s", user_id="u", system_prompt="P", memory_context="MEM")
        assert mock_create_agent.call_args.kwargs["memory_context"] == "MEM"
        await service.get_agent(session_id="s2", user_id="u", system_prompt="P")
        assert "memory_context" not in mock_create_agent.call_args.kwargs

    @pytest.mark.asyncio
    async def test_resume_with_the_snapshot_memory_hits_the_paused_agent(
        self, mock_create_agent, mock_freshness_hash
    ):
        first = await service.get_agent(session_id="s1", user_id="u1", system_prompt="P", memory_context="MEM")
        first.agent._interrupt_state.activated = True
        resumed = await service.get_agent(
            session_id="s1", user_id="u1", system_prompt="P", memory_context="MEM",
            is_resume=True, cache_write=False,
        )
        assert resumed is first
        stale = await service.get_agent(
            session_id="s1", user_id="u1", system_prompt="P", is_resume=True, cache_write=False,
        )
        assert stale is not first


class TestTextOnlyModel:
    """The flag reaches the factory only when set, and is not a key element:
    it follows from ``model_id``, which already is one."""

    @pytest.mark.asyncio
    async def test_flag_reaches_the_agent_factory_only_when_set(self, mock_create_agent, mock_freshness_hash):
        await service.get_agent(session_id="s", user_id="u", model_id="zai.glm-5", text_only_model=True)
        assert mock_create_agent.call_args.kwargs["text_only_model"] is True
        await service.get_agent(session_id="s2", user_id="u", model_id="claude")
        assert "text_only_model" not in mock_create_agent.call_args.kwargs

    @pytest.mark.asyncio
    async def test_dispatch_without_the_flag_still_reads_the_turns_slot(self, mock_create_agent, mock_freshness_hash):
        built = await service.get_agent(session_id="s3", user_id="u", model_id="zai.glm-5", text_only_model=True)
        again = await service.get_agent(session_id="s3", user_id="u", model_id="zai.glm-5", cache_write=False)
        assert again is built


class TestConsentGatedCacheHit:
    """An agent whose build dropped an OAuth-gated server for missing consent is
    cached like any other, and a hit runs no pre-flight. So a user who connected
    the provider kept getting the agent built before they did, without its tools
    — and, with the unconnected-tools note, one that told them to connect an
    account they just had. The hit now asks the vault first."""

    @staticmethod
    def _gated_agent(**kwargs) -> MagicMock:
        agent = _fake_agent_with_messages(
            system_prompt=kwargs.get("system_prompt"), restored=[{"role": "user"}]
        )
        agent.consent_gated_tools = [
            SimpleNamespace(tool_id="github_issues", display_name="Github Issues", provider_id="github")
        ]
        return agent

    @staticmethod
    def _recheck(result: bool):
        integration = SimpleNamespace(recheck_consent=AsyncMock(return_value=result))
        return integration, patch(
            "agents.main_agent.integrations.external_mcp_client.get_external_mcp_integration",
            return_value=integration,
        )

    @pytest.mark.asyncio
    async def test_connecting_rebuilds_on_the_next_turn(self, mock_freshness_hash):
        integration, patched = self._recheck(True)
        with patch.object(service, "create_agent", side_effect=self._gated_agent) as mock, patched:
            first = await service.get_agent(session_id="s", user_id="u")
            first.agent.messages.append({"role": "assistant"})
            second = await service.get_agent(session_id="s", user_id="u")

        assert second is not first
        assert mock.call_count == 2
        integration.recheck_consent.assert_awaited_once_with("u", ["github"])
        # The rebuild adopts the live conversation rather than re-restoring it.
        assert second.agent.messages is first.agent.messages
        # And it took the slot.
        assert await service.get_agent(session_id="s", user_id="u", is_resume=True) is second

    @pytest.mark.asyncio
    async def test_still_unconnected_stays_a_hit(self, mock_freshness_hash):
        integration, patched = self._recheck(False)
        with patch.object(service, "create_agent", side_effect=self._gated_agent) as mock, patched:
            first = await service.get_agent(session_id="s", user_id="u")
            second = await service.get_agent(session_id="s", user_id="u")

        assert second is first
        assert mock.call_count == 1
        integration.recheck_consent.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_resume_never_rechecks(self, mock_freshness_hash):
        """A paused turn must resume on the agent that paused."""
        integration, patched = self._recheck(True)
        with patch.object(service, "create_agent", side_effect=self._gated_agent), patched:
            first = await service.get_agent(session_id="s", user_id="u")
            resumed = await service.get_agent(session_id="s", user_id="u", is_resume=True)

        assert resumed is first
        integration.recheck_consent.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_an_ungated_hit_pays_nothing(self, mock_create_agent, mock_freshness_hash):
        integration, patched = self._recheck(True)
        with patched:
            first = await service.get_agent(session_id="s", user_id="u")
            second = await service.get_agent(session_id="s", user_id="u")

        assert second is first
        integration.recheck_consent.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_failed_recheck_serves_the_cached_agent(self, mock_freshness_hash):
        integration = SimpleNamespace(recheck_consent=AsyncMock(side_effect=RuntimeError("boom")))
        with patch.object(service, "create_agent", side_effect=self._gated_agent), patch(
            "agents.main_agent.integrations.external_mcp_client.get_external_mcp_integration",
            return_value=integration,
        ):
            first = await service.get_agent(session_id="s", user_id="u")
            second = await service.get_agent(session_id="s", user_id="u")

        assert second is first


# ---------------------------------------------------------------------------
# A disabled tool never reaches the agent, whatever the request carries
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_disabled_tool_is_dropped_before_the_build(mock_create_agent, mock_freshness_hash):
    """The SPA sends the user's saved toggles, which may still name a tool an
    admin has since disabled (dev, 2026-10-17). It must not load."""
    with patch(
        "apis.shared.tools.freshness.get_disabled_tool_ids",
        new=AsyncMock(return_value=frozenset({"race_test_zoom_search_2"})),
    ):
        await service.get_agent(
            session_id="s",
            user_id="u",
            enabled_tools=["search_web", "race_test_zoom_search_2", "race_test_zoom_search_2::search"],
        )

    assert mock_create_agent.call_args.kwargs["enabled_tools"] == ["search_web"]


class TestAgentChatLongTermMemory:
    """An Agent (assistant) conversation is built with the user's long-term
    memory off; every other turn is built exactly as before."""

    @pytest.mark.asyncio
    async def test_an_agent_turn_builds_without_long_term_memory(self, mock_create_agent, mock_freshness_hash):
        await service.get_agent(session_id="s", user_id="u", assistant_id="ast-1", memory_mode="on")

        kwargs = mock_create_agent.call_args.kwargs

        assert kwargs["memory_retrieval"] is False and kwargs["memory_extraction"] is False

    @pytest.mark.asyncio
    async def test_a_plain_turn_passes_nothing(self, mock_create_agent, mock_freshness_hash):
        await service.get_agent(session_id="s", user_id="u")

        kwargs = mock_create_agent.call_args.kwargs
        assert "memory_retrieval" not in kwargs and "memory_extraction" not in kwargs

    @pytest.mark.asyncio
    async def test_a_mention_turn_does_not_share_the_plain_agents_slot(self, mock_create_agent, mock_freshness_hash):
        """`assistant_id` is already a key element, so the memory-isolated agent
        and the plain one can never be served for each other."""
        plain = await service.get_agent(session_id="s", user_id="u")
        mention = await service.get_agent(session_id="s", user_id="u", assistant_id="ast-1")

        assert plain is not mention
        assert mock_create_agent.call_count == 2

    @pytest.mark.asyncio
    async def test_each_memory_mode_gets_its_own_slot(self, mock_create_agent, mock_freshness_hash):
        agents = [
            await service.get_agent(session_id="s", user_id="u", memory_mode=m)
            for m in ("on", "read_only", "off")
        ]
        assert len({id(a) for a in agents}) == 3
        assert mock_create_agent.call_count == 3
        read_only = mock_create_agent.call_args_list[1].kwargs
        assert read_only["memory_extraction"] is False and "memory_retrieval" not in read_only
        off = mock_create_agent.call_args_list[2].kwargs
        assert off["memory_retrieval"] is False and off["memory_extraction"] is False

class TestClientSurfaceCacheKey:
    """One conversation can be opened from the web app and from the terminal,
    and the surface changes the *built* system prompt, so the two must not
    share a cached agent. The web app is the primary client: its keys must be
    byte-identical to keys built before the field existed."""

    BASE = dict(
        session_id="s", user_id="u", enabled_tools=["t"], model_id="m",
        inference_params={}, system_prompt=None, caching_enabled=False,
        provider="bedrock", freshness_hash="f", agent_type="chat",
    )

    def test_terminal_and_web_do_not_share_a_slot(self):
        web = service._create_cache_key(**self.BASE, client_surface="web")
        terminal = service._create_cache_key(**self.BASE, client_surface="terminal")
        assert web != terminal

    def test_web_keys_are_unchanged_by_the_field(self):
        without = service._create_cache_key(**self.BASE)
        assert service._create_cache_key(**self.BASE, client_surface="web") == without
        assert service._create_cache_key(**self.BASE, client_surface=None) == without

    def test_the_surface_moves_no_tuple_position(self):
        web = service._create_cache_key(**self.BASE, skills_hash="k")
        terminal = service._create_cache_key(**self.BASE, skills_hash="k", client_surface="terminal")
        assert len(web) == len(terminal)
        assert terminal[-1] == "k"
        # Only the prompt-hash element differs.
        assert [i for i, (a, b) in enumerate(zip(web, terminal)) if a != b] == [5]

    @pytest.mark.asyncio
    async def test_web_turns_pass_no_surface_to_the_factory(self, mock_create_agent, mock_freshness_hash):
        await service.get_agent(session_id="s", user_id="u")
        assert "client_surface" not in mock_create_agent.call_args.kwargs
        await service.get_agent(session_id="s2", user_id="u", client_surface="terminal")
        assert mock_create_agent.call_args.kwargs["client_surface"] == "terminal"


# ---------------------------------------------------------------------------
# Quiet watcher §6.2: a watch run's 1h static-prefix TTL
# ---------------------------------------------------------------------------

_KEY_BASE = dict(
    session_id="s",
    user_id="u",
    enabled_tools=["t"],
    model_id="m",
    inference_params={},
    system_prompt=None,
    caching_enabled=True,
    provider="bedrock",
    freshness_hash="f",
    agent_type="chat",
)


def test_static_prefix_ttl_keys_a_separate_agent_without_moving_any_other_key():
    plain = service._create_cache_key(**_KEY_BASE)
    assert service._create_cache_key(**_KEY_BASE, static_prefix_ttl=None) == plain
    assert service._create_cache_key(**_KEY_BASE, static_prefix_ttl="") == plain
    long = service._create_cache_key(**_KEY_BASE, static_prefix_ttl="1h")
    assert long != plain
    # Folded into the caching element: the tuple shape tests index is unchanged.
    assert len(long) == len(plain)
    assert plain[6] is True and long[6] == "True+ttl:1h"


@pytest.mark.asyncio
async def test_get_agent_passes_static_prefix_ttl_only_when_set(mock_create_agent, mock_freshness_hash):
    await service.get_agent(session_id="s1", user_id="u1")
    assert "static_prefix_ttl" not in mock_create_agent.call_args.kwargs

    await service.get_agent(session_id="s2", user_id="u1", static_prefix_ttl="1h")
    assert mock_create_agent.call_args.kwargs["static_prefix_ttl"] == "1h"
