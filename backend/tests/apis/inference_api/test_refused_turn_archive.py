"""A turn refused before the model ran (a quota block) still archives its question."""

from types import SimpleNamespace

import pytest

from apis.inference_api.chat import routes
from apis.shared.conversation_archive import drain_pending
from apis.shared.conversation_archive import live


class _Memory:
    """Four stored messages; what the refusal persists lands after them."""

    def __init__(self) -> None:
        self.messages = [SimpleNamespace(created_at="2026-01-01T00:00:00+00:00") for _ in range(4)]

    def create_message(self, session_id, agent_id, message, **kwargs):
        self.messages.append(message)

    def list_messages(self, session_id, agent_id):
        return list(self.messages)


@pytest.mark.asyncio
@pytest.mark.parametrize("persist,expected", [(True, [(4, "one more?", "")]), (False, [])])
async def test_the_question_is_archived_after_the_stored_messages(monkeypatch, persist, expected):
    monkeypatch.setenv("CONVERSATION_INDEX_ENABLED", "true")
    memory, written = _Memory(), []

    async def _write(turn, *, expect_existing):
        written.append((turn.message_index, turn.user_text, turn.assistant_text))
        return True

    monkeypatch.setattr(live, "write_turn_guarded", _write)
    monkeypatch.setattr(routes.SessionFactory, "create_session_manager", lambda **kwargs: memory)

    frames = [
        frame
        async for frame in routes.stream_conversational_message(
            message="You have reached your limit.",
            stop_reason="quota_exceeded",
            metadata_event=None,
            session_id="s1",
            user_id="u1",
            user_input="one more?",
            persist=persist,
            memory_mode="off",
        )
    ]
    await drain_pending()

    assert frames[-1].startswith("event: done")
    assert len(memory.messages) == (6 if persist else 4)
    assert written == expected
