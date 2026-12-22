"""``GET /messages`` replays a standing thread's posts as ``threadPosts`` (chief-of-staff-thread.md §4.5, ST.2).

First page only, nothing while the flag is off, and a post with no messages yet (the user hasn't
replied) still comes back, since a day session can hold posts before any turn.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

POSTS = [{"postId": "post-1", "postedAt": "2026-11-30T14:00:00Z", "kind": "brief", "text": "Morning."}]


def _patches(store):
    mgr = MagicMock()
    mgr.list_messages.return_value = []
    return [
        patch("apis.shared.sessions.messages.AgentCoreMemorySessionManager", return_value=mgr),
        patch("apis.shared.sessions.messages.AgentCoreMemoryConfig"),
        patch("apis.shared.sessions.messages.AGENTCORE_MEMORY_AVAILABLE", True),
        patch("apis.shared.sessions.messages._get_archived_messages", new_callable=AsyncMock, return_value=None),
        patch("apis.shared.sessions.metadata.get_all_message_metadata", new_callable=AsyncMock, return_value={}),
        patch("apis.shared.sessions.metadata.get_pending_interrupts", new_callable=AsyncMock, return_value=[]),
        patch("apis.shared.threads.posting.ThreadPostStore", return_value=store),
    ]


async def _get(monkeypatch, *, flag: bool, next_token=None):
    monkeypatch.setenv("AGENTCORE_MEMORY_ID", "test-memory")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    if flag:
        monkeypatch.setenv("STANDING_THREADS_ENABLED", "true")
    else:
        monkeypatch.delenv("STANDING_THREADS_ENABLED", raising=False)
    store = MagicMock()
    store.list_for_session.return_value = POSTS
    patches = _patches(store)
    for p in patches:
        p.start()
    try:
        from apis.shared.sessions.messages import get_messages_from_cloud

        return await get_messages_from_cloud("s-thread", "u1", next_token=next_token), store
    finally:
        for p in patches:
            p.stop()


@pytest.mark.asyncio
async def test_posts_are_replayed_on_the_first_page(monkeypatch):
    result, store = await _get(monkeypatch, flag=True)
    assert result.thread_posts == POSTS
    store.list_for_session.assert_called_once_with(session_id="s-thread", user_id="u1")
    assert result.model_dump(by_alias=True)["threadPosts"] == POSTS


@pytest.mark.asyncio
async def test_nothing_is_read_while_the_flag_is_off(monkeypatch):
    result, store = await _get(monkeypatch, flag=False)
    assert result.thread_posts == []
    store.list_for_session.assert_not_called()
