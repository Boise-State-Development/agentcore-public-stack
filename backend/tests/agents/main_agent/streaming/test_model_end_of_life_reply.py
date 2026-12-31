"""A model its provider has withdrawn says so, and never says "try again".

The first wording is what Bedrock's Converse returned on dev on 2026-12-30 for Claude 3 Haiku and
Sonnet 4. Before this it reached users as "Something went wrong ... Please try again."
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agents.main_agent.streaming.stream_coordinator import StreamCoordinator
from agents.main_agent.streaming.stream_processor import _handle_completion_events
from apis.shared.errors import (
    ErrorCode,
    build_conversational_error_event,
    is_model_end_of_life_error,
)
from tests.agents.main_agent.streaming.test_provider_outage_reply import (
    _NoopSessionManager,
    _RecordingPersist,
    _stream_error,
    _wrapper,
)

_ENDED = (
    "An error occurred (ResourceNotFoundException) when calling the ConverseStream operation: "
    "This model version has reached the end of its life. Please refer to the AWS documentation "
    "for more details."
)
_IDLE_LEGACY = (
    "An error occurred (ResourceNotFoundException) when calling the ConverseStream operation: "
    "Access denied. This Model is marked by provider as Legacy and you have not been actively "
    "using the model. Please upgrade to an active model on Amazon Bedrock"
)


@pytest.mark.parametrize("raw", [_ENDED, _IDLE_LEGACY])
@pytest.mark.parametrize("code", [ErrorCode.MODEL_ERROR, ErrorCode.STREAM_ERROR, ErrorCode.AGENT_ERROR])
def test_a_raised_error_is_classified(raw, code):
    event = build_conversational_error_event(code=code, error=Exception(raw))
    assert event.code == ErrorCode.MODEL_END_OF_LIFE
    assert event.metadata == {"error_kind": "model_end_of_life"}
    assert event.recoverable is False
    assert "Choose another model" in event.message
    assert "ResourceNotFoundException" not in event.message


@pytest.mark.parametrize("raw", [_ENDED, _IDLE_LEGACY])
def test_a_force_stop_is_classified_and_keeps_the_raw_detail(raw):
    events, _ = _handle_completion_events({"force_stop": True, "force_stop_reason": raw})
    data = events[0]["data"]
    assert data["code"] == "model_end_of_life"
    assert data["recoverable"] is False
    assert data["detail"] == raw


def test_a_mistyped_model_id_is_not_end_of_life():
    assert not is_model_end_of_life_error("resourcenotfoundexception: could not resolve the foundation model")


class _Agent:
    def __init__(self, raises: bool) -> None:
        self.messages = [{"role": "user", "content": [{"text": "hi"}]}]
        self.raises = raises

    async def stream_async(self, prompt):
        if self.raises:
            raise RuntimeError(_ENDED)
        yield {"force_stop": True, "force_stop_reason": _ENDED}


@pytest.mark.asyncio
@pytest.mark.parametrize("raises", [False, True])
async def test_the_reply_names_the_model_live_and_persisted(raises):
    async def _record(model_id: str):
        return SimpleNamespace(model_name="Claude Sonnet 4")

    persist = _RecordingPersist()
    with patch(
        "agents.main_agent.session.session_factory.SessionFactory.create_session_manager",
        return_value=persist,
    ), patch("apis.shared.costs.pricing_config.get_model_by_model_id", _record):
        frames = [
            sse
            async for sse in StreamCoordinator().stream_response(
                agent=_Agent(raises),
                prompt="hello",
                session_manager=_NoopSessionManager(),
                session_id="sess-eol",
                user_id="user-1",
                main_agent_wrapper=_wrapper("us.anthropic.claude-sonnet-4"),
            )
        ]

    event = _stream_error(frames)
    assert event["code"] == "model_end_of_life"
    assert event["metadata"]["model_id"] == "us.anthropic.claude-sonnet-4"
    assert event["message"].startswith("⚠️ **Claude Sonnet 4 is no longer available**")
    assert "Something went wrong" not in event["message"]
    assert persist.texts == [event["message"]]
