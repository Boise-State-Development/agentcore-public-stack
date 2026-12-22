"""The chat agent must not run under Strands' default 40-message window.

docs/specs/compaction-model-relative-thresholds.md §3.0: compaction owns
history size; the SDK window would slide the front of the list every turn
past 40 messages (a prefix re-write per turn) and move the coordinates the
compaction checkpoint is expressed in.
"""

from strands.agent.conversation_manager import SlidingWindowConversationManager

from agents.main_agent.config.constants import Defaults
from agents.main_agent.core.agent_factory import AgentFactory


def test_default_window_is_large_not_forty(monkeypatch):
    monkeypatch.delenv("AGENTCORE_CONVERSATION_WINDOW_MESSAGES", raising=False)
    cm = AgentFactory.build_conversation_manager()
    assert isinstance(cm, SlidingWindowConversationManager)
    assert cm.window_size == Defaults.CONVERSATION_WINDOW_MESSAGES
    assert cm.window_size >= 1000
    # Overflow recovery keeps tool-result truncation on.
    assert cm.should_truncate_results is True


def test_env_override_restores_sdk_default(monkeypatch):
    monkeypatch.setenv("AGENTCORE_CONVERSATION_WINDOW_MESSAGES", "40")
    assert AgentFactory.build_conversation_manager().window_size == 40


def test_garbage_env_falls_back(monkeypatch):
    monkeypatch.setenv("AGENTCORE_CONVERSATION_WINDOW_MESSAGES", "lots")
    assert AgentFactory.build_conversation_manager().window_size == Defaults.CONVERSATION_WINDOW_MESSAGES


# --- Media-count limits are not context overflow (strands-agents 1.70.0, #6959) ---

import copy
from types import SimpleNamespace

import pytest
from strands.models.bedrock import BEDROCK_CONTEXT_WINDOW_OVERFLOW_MESSAGES
from strands.types.exceptions import ContextWindowOverflowException

from agents.main_agent.core.agent_factory import MediaLimitAwareConversationManager
from apis.shared.errors import ErrorCode, build_conversational_error_event

_MEDIA_LIMIT_TEXT = (
    "An error occurred (ValidationException) when calling the ConverseStream operation: "
    "too many images and documents: 25 + 0 > 20"
)


def _history() -> list:
    big = "x" * 5000
    return [
        {"role": "user", "content": [{"text": "look this up"}]},
        {"role": "assistant", "content": [{"toolUse": {"toolUseId": "t1", "name": "search", "input": {}}}]},
        {"role": "user", "content": [{"toolResult": {"toolUseId": "t1", "status": "success", "content": [{"text": big}]}}]},
        {"role": "assistant", "content": [{"text": "found it"}]},
        {"role": "user", "content": [{"text": "and these images"}]},
    ]


@pytest.mark.parametrize(
    "text",
    [
        _MEDIA_LIMIT_TEXT,
        "ValidationException: Too much media in the request",
        "ValidationException: 25 image inputs but this model supports at most 20",
    ],
)
def test_media_limit_overflow_is_re_raised_without_trimming(text):
    cm = MediaLimitAwareConversationManager(window_size=1000, should_truncate_results=True)
    agent = SimpleNamespace(messages=_history())
    before = copy.deepcopy(agent.messages)
    err = ContextWindowOverflowException(text)
    with pytest.raises(ContextWindowOverflowException) as raised:
        cm.reduce_context(agent, e=err)
    assert raised.value is err
    assert agent.messages == before
    assert cm.removed_message_count == 0


def test_a_real_overflow_keeps_the_stock_recovery():
    cm = MediaLimitAwareConversationManager(window_size=1000, should_truncate_results=True)
    agent = SimpleNamespace(messages=_history())
    cm.reduce_context(agent, e=ContextWindowOverflowException("Input is too long for requested model"))
    truncated = agent.messages[2]["content"][0]["toolResult"]["content"][0]["text"]
    assert truncated != "x" * 5000


def test_every_media_marker_is_one_strands_maps_to_overflow():
    """If upstream drops one, the stock path stops sending it here; the copy still matches it."""
    upstream = [m.lower() for m in BEDROCK_CONTEXT_WINDOW_OVERFLOW_MESSAGES]
    for marker in ("too much media", "too many images and documents", "image inputs but this model supports at most"):
        assert marker in upstream


def test_state_keeps_the_parent_name_both_ways():
    """Every persisted session says SlidingWindowConversationManager; restore must accept it."""
    cm = MediaLimitAwareConversationManager(window_size=1000)
    assert cm.get_state()["__name__"] == "SlidingWindowConversationManager"
    stock_state = SlidingWindowConversationManager().get_state()
    stock_state["removed_message_count"] = 3
    assert cm.restore_from_session(stock_state) is None
    assert cm.removed_message_count == 3
    assert stock_state["__name__"] == "SlidingWindowConversationManager"
    assert SlidingWindowConversationManager().restore_from_session(cm.get_state()) is None


def test_media_limit_reaches_the_user_as_a_non_recoverable_error():
    event = build_conversational_error_event(
        code=ErrorCode.MODEL_ERROR,
        error=ContextWindowOverflowException(_MEDIA_LIMIT_TEXT),
        recoverable=True,
    )
    assert "more images and files than the model can take" in event.message
    assert _MEDIA_LIMIT_TEXT in event.message
    assert event.recoverable is False
