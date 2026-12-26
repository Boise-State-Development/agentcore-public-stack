"""Tests for session management routes.

Endpoints under test:
- GET    /sessions                        → 200 with paginated session list
- GET    /sessions                        → 401 for unauthenticated request
- GET    /sessions?limit=N                → at most N sessions
- GET    /sessions/{session_id}/metadata  → 200 with session metadata
- PUT    /sessions/{session_id}/metadata  → 200 with updated metadata
- DELETE /sessions/{session_id}           → 204
- POST   /sessions/bulk-delete            → 200 with deletion results
- GET    /sessions/{session_id}/messages  → 200 with message history
- POST   /sessions/{session_id}/steer      → 200 (mid-turn steering)
- DELETE /sessions/{session_id}/steer/{id} → 204

Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8
"""

from unittest.mock import AsyncMock, patch, MagicMock, call

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apis.app_api.sessions.routes import router
from apis.shared.sessions.models import (
    SessionMetadata,
    MessagesListResponse,
    MessageResponse,
    MessageContent,
)

from tests.routes.conftest import mock_auth_user, mock_no_auth


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_session_metadata(session_id: str = "sess-001", user_id: str = "user-001") -> SessionMetadata:
    """Create a minimal SessionMetadata for mocking."""
    return SessionMetadata(
        session_id=session_id,
        user_id=user_id,
        title="Test Session",
        status="active",
        created_at="2025-01-01T00:00:00Z",
        last_message_at="2025-01-01T01:00:00Z",
        message_count=5,
        starred=False,
        tags=[],
    )


def _make_message_response(msg_id: str = "msg-001") -> MessageResponse:
    """Create a minimal MessageResponse for mocking."""
    return MessageResponse(
        id=msg_id,
        role="assistant",
        content=[MessageContent(type="text", text="Hello")],
        created_at="2025-01-01T00:00:00Z",
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def app():
    """Minimal FastAPI app mounting only the sessions router."""
    _app = FastAPI()
    _app.include_router(router)
    return _app


# ---------------------------------------------------------------------------
# Requirement 3.1: GET /sessions returns 200 with paginated session list
# ---------------------------------------------------------------------------

class TestListSessions:
    """GET /sessions returns paginated session list for authenticated user."""

    def test_returns_200_with_session_list(self, app, make_user, authenticated_client):
        """Req 3.1: Should return 200 with a list of sessions."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_sessions = [_make_session_metadata("sess-001"), _make_session_metadata("sess-002")]

        with patch(
            "apis.app_api.sessions.routes.list_user_sessions",
            new_callable=AsyncMock,
            return_value=(mock_sessions, None),
        ):
            resp = client.get("/sessions")

        assert resp.status_code == 200
        body = resp.json()
        assert "sessions" in body
        assert len(body["sessions"]) == 2
        assert body["sessions"][0]["sessionId"] == "sess-001"

    # -------------------------------------------------------------------
    # Requirement 3.2: GET /sessions returns 401 for unauthenticated
    # -------------------------------------------------------------------

    def test_returns_401_for_unauthenticated(self, app, unauthenticated_client):
        """Req 3.2: Should return 401 when no auth is provided."""
        client = unauthenticated_client(app)
        resp = client.get("/sessions")
        assert resp.status_code == 401

    # -------------------------------------------------------------------
    # Requirement 3.3: GET /sessions with limit returns at most N sessions
    # -------------------------------------------------------------------

    def test_returns_at_most_n_sessions_with_limit(self, app, make_user, authenticated_client):
        """Req 3.3: Should return at most N sessions when limit=N."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_sessions = [_make_session_metadata(f"sess-{i:03d}") for i in range(3)]

        with patch(
            "apis.app_api.sessions.routes.list_user_sessions",
            new_callable=AsyncMock,
            return_value=(mock_sessions, None),
        ):
            resp = client.get("/sessions?limit=3")

        assert resp.status_code == 200
        body = resp.json()
        assert len(body["sessions"]) <= 3

    def test_returns_pagination_token(self, app, make_user, authenticated_client):
        """Req 3.1: Should include next_token when more results exist."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_sessions = [_make_session_metadata("sess-001")]

        with patch(
            "apis.app_api.sessions.routes.list_user_sessions",
            new_callable=AsyncMock,
            return_value=(mock_sessions, "next-page-token"),
        ):
            resp = client.get("/sessions?limit=1")

        assert resp.status_code == 200
        body = resp.json()
        assert body["nextToken"] == "next-page-token"


# ---------------------------------------------------------------------------
# Requirement 3.4: GET /sessions/{session_id}/metadata returns 200
# ---------------------------------------------------------------------------

class TestGetSessionMetadata:
    """GET /sessions/{session_id}/metadata returns session metadata."""

    def test_returns_200_with_metadata(self, app, make_user, authenticated_client):
        """Req 3.4: Should return 200 with session metadata."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_meta = _make_session_metadata("sess-001", user.user_id)

        with patch(
            "apis.app_api.sessions.routes.get_session_metadata",
            new_callable=AsyncMock,
            return_value=mock_meta,
        ):
            resp = client.get("/sessions/sess-001/metadata")

        assert resp.status_code == 200
        body = resp.json()
        assert body["sessionId"] == "sess-001"
        assert body["title"] == "Test Session"

    def test_returns_404_when_not_found(self, app, make_user, authenticated_client):
        """Req 3.4: Should return 404 when session does not exist."""
        user = make_user()
        client = authenticated_client(app, user)

        with patch(
            "apis.app_api.sessions.routes.get_session_metadata",
            new_callable=AsyncMock,
            return_value=None,
        ):
            resp = client.get("/sessions/nonexistent/metadata")

        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Requirement 3.5: PUT /sessions/{session_id}/metadata returns 200
# ---------------------------------------------------------------------------

class TestUpdateSessionMetadata:
    """PUT /sessions/{session_id}/metadata updates and returns metadata."""

    def test_returns_200_with_updated_metadata(self, app, make_user, authenticated_client):
        """Req 3.5: Should return 200 with updated session metadata."""
        user = make_user()
        client = authenticated_client(app, user)

        existing = _make_session_metadata("sess-001", user.user_id)

        with patch(
            "apis.app_api.sessions.routes.get_session_metadata",
            new_callable=AsyncMock,
            return_value=existing,
        ), patch(
            "apis.app_api.sessions.routes.store_session_metadata",
            new_callable=AsyncMock,
        ):
            resp = client.put(
                "/sessions/sess-001/metadata",
                json={"title": "Updated Title"},
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["title"] == "Updated Title"
        assert body["sessionId"] == "sess-001"

    def test_creates_new_metadata_when_not_found(self, app, make_user, authenticated_client):
        """Req 3.5: Should create new metadata when session doesn't exist yet."""
        user = make_user()
        client = authenticated_client(app, user)

        with patch(
            "apis.app_api.sessions.routes.get_session_metadata",
            new_callable=AsyncMock,
            return_value=None,
        ), patch(
            "apis.app_api.sessions.routes.session_exists_for_other_user",
            new_callable=AsyncMock,
            return_value=False,
        ), patch(
            "apis.app_api.sessions.routes.store_session_metadata",
            new_callable=AsyncMock,
        ):
            resp = client.put(
                "/sessions/sess-new/metadata",
                json={"title": "Brand New Session"},
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["title"] == "Brand New Session"

    def test_rejects_disabled_prompt(self, app, make_user, authenticated_client):
        """A disabled prompt cannot be selected — 400."""
        user = make_user()
        client = authenticated_client(app, user)

        # Service returns None (None for missing OR disabled).
        mock_service = MagicMock()
        mock_service.get_enabled_prompt = AsyncMock(return_value=None)

        with patch(
            "apis.app_api.sessions.routes.get_system_prompts_service",
            return_value=mock_service,
        ):
            resp = client.put(
                "/sessions/sess-001/metadata",
                json={"selectedPromptId": "disabled-prompt"},
            )

        assert resp.status_code == 400
        assert "not found or not enabled" in resp.json()["detail"]

    def test_null_selected_prompt_clears_selection(self, app, make_user, authenticated_client):
        """Sending selectedPromptId: null clears the persisted selection."""
        from apis.shared.sessions.models import SessionPreferences
        user = make_user()
        client = authenticated_client(app, user)

        existing = _make_session_metadata("sess-001", user.user_id)
        existing.preferences = SessionPreferences(selected_prompt_id="some-old-id")

        captured = {}

        async def capture_store(*, session_id, user_id, session_metadata):
            captured["metadata"] = session_metadata

        with patch(
            "apis.app_api.sessions.routes.get_session_metadata",
            new_callable=AsyncMock,
            return_value=existing,
        ), patch(
            "apis.app_api.sessions.routes.store_session_metadata",
            side_effect=capture_store,
        ):
            resp = client.put(
                "/sessions/sess-001/metadata",
                json={"selectedPromptId": None},
            )

        assert resp.status_code == 200
        # The persisted preferences should have selected_prompt_id cleared.
        assert captured["metadata"].preferences.selected_prompt_id is None

    def test_omitted_selected_prompt_leaves_selection_unchanged(self, app, make_user, authenticated_client):
        """Omitting selectedPromptId entirely must not clear the existing value."""
        from apis.shared.sessions.models import SessionPreferences
        user = make_user()
        client = authenticated_client(app, user)

        existing = _make_session_metadata("sess-001", user.user_id)
        existing.preferences = SessionPreferences(selected_prompt_id="keep-me")

        captured = {}

        async def capture_store(*, session_id, user_id, session_metadata):
            captured["metadata"] = session_metadata

        with patch(
            "apis.app_api.sessions.routes.get_session_metadata",
            new_callable=AsyncMock,
            return_value=existing,
        ), patch(
            "apis.app_api.sessions.routes.store_session_metadata",
            side_effect=capture_store,
        ):
            # Update title only — no selectedPromptId field at all.
            resp = client.put(
                "/sessions/sess-001/metadata",
                json={"title": "New title"},
            )

        assert resp.status_code == 200
        assert captured["metadata"].preferences.selected_prompt_id == "keep-me"

    def test_agent_type_persists_and_merges(self, app, make_user, authenticated_client):
        """agentType (skills-mode) lands in preferences without clobbering others."""
        from apis.shared.sessions.models import SessionPreferences
        user = make_user()
        client = authenticated_client(app, user)

        existing = _make_session_metadata("sess-001", user.user_id)
        existing.preferences = SessionPreferences(selected_prompt_id="keep-me")

        captured = {}

        async def capture_store(*, session_id, user_id, session_metadata):
            captured["metadata"] = session_metadata

        with patch(
            "apis.app_api.sessions.routes.get_session_metadata",
            new_callable=AsyncMock,
            return_value=existing,
        ), patch(
            "apis.app_api.sessions.routes.store_session_metadata",
            side_effect=capture_store,
        ):
            resp = client.put(
                "/sessions/sess-001/metadata",
                json={"agentType": "chat"},
            )

        assert resp.status_code == 200
        prefs = captured["metadata"].preferences
        assert prefs.agent_type == "chat"
        assert prefs.selected_prompt_id == "keep-me"

    def test_agent_type_set_on_brand_new_session(self, app, make_user, authenticated_client):
        """agentType alone is enough to create the preferences object."""
        user = make_user()
        client = authenticated_client(app, user)

        captured = {}

        async def capture_store(*, session_id, user_id, session_metadata):
            captured["metadata"] = session_metadata

        with patch(
            "apis.app_api.sessions.routes.get_session_metadata",
            new_callable=AsyncMock,
            return_value=None,
        ), patch(
            "apis.app_api.sessions.routes.session_exists_for_other_user",
            new_callable=AsyncMock,
            return_value=False,
        ), patch(
            "apis.app_api.sessions.routes.store_session_metadata",
            side_effect=capture_store,
        ):
            resp = client.put(
                "/sessions/sess-new/metadata",
                json={"agentType": "skill"},
            )

        assert resp.status_code == 200
        assert captured["metadata"].preferences.agent_type == "skill"

    def test_agent_type_rejects_unknown_mode(self, app, make_user, authenticated_client):
        """agentType is constrained to the skill/chat mode pair."""
        user = make_user()
        client = authenticated_client(app, user)

        resp = client.put(
            "/sessions/sess-001/metadata",
            json={"agentType": "voice"},
        )
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Session-metadata ownership: PUT cannot land on another user's session
# ---------------------------------------------------------------------------


class TestUpdateSessionMetadataOwnership:
    """PUT /sessions/{session_id}/metadata refuses to write when the session
    already exists for a different user. Behaves like GET in that case —
    returns 404 — so non-owners cannot enumerate session ids by probing."""

    def test_returns_404_when_session_exists_for_another_user(
        self, app, make_user, authenticated_client
    ):
        """The session id is taken; the caller is not its owner. 404."""
        user = make_user(user_id="user-attacker")
        client = authenticated_client(app, user)

        with patch(
            "apis.app_api.sessions.routes.get_session_metadata",
            new_callable=AsyncMock,
            return_value=None,
        ), patch(
            "apis.app_api.sessions.routes.session_exists_for_other_user",
            new_callable=AsyncMock,
            return_value=True,
        ), patch(
            "apis.app_api.sessions.routes.store_session_metadata",
            new_callable=AsyncMock,
        ) as mock_store:
            resp = client.put(
                "/sessions/victim-session-id/metadata",
                json={"title": "IDOR-ATTEMPT"},
            )

        assert resp.status_code == 404
        # And no write must have happened.
        mock_store.assert_not_called()

    def test_persists_no_data_when_existence_check_fails(
        self, app, make_user, authenticated_client
    ):
        """If the existence check returns True the write must not run, even
        if the per-user fetch returned None (the create-new path)."""
        user = make_user(user_id="user-attacker")
        client = authenticated_client(app, user)

        with patch(
            "apis.app_api.sessions.routes.get_session_metadata",
            new_callable=AsyncMock,
            return_value=None,
        ), patch(
            "apis.app_api.sessions.routes.session_exists_for_other_user",
            new_callable=AsyncMock,
            return_value=True,
        ), patch(
            "apis.app_api.sessions.routes.store_session_metadata",
            new_callable=AsyncMock,
        ) as mock_store:
            client.put(
                "/sessions/victim-session-id/metadata",
                json={"title": "anything", "starred": True},
            )

        mock_store.assert_not_called()

    def test_brand_new_session_id_creates_normally(
        self, app, make_user, authenticated_client
    ):
        """When the session id is genuinely free, the create-new branch
        still runs."""
        user = make_user(user_id="u-1")
        client = authenticated_client(app, user)

        with patch(
            "apis.app_api.sessions.routes.get_session_metadata",
            new_callable=AsyncMock,
            return_value=None,
        ), patch(
            "apis.app_api.sessions.routes.session_exists_for_other_user",
            new_callable=AsyncMock,
            return_value=False,
        ), patch(
            "apis.app_api.sessions.routes.store_session_metadata",
            new_callable=AsyncMock,
        ) as mock_store:
            resp = client.put(
                "/sessions/fresh-session-id/metadata",
                json={"title": "First conversation"},
            )

        assert resp.status_code == 200
        mock_store.assert_awaited_once()

    def test_owner_update_does_not_invoke_existence_check(
        self, app, make_user, authenticated_client
    ):
        """When the user already owns the session, the existence-check
        helper is unnecessary — the per-user fetch returned a record."""
        user = make_user(user_id="u-1")
        client = authenticated_client(app, user)

        existing = _make_session_metadata("owned-session", user.user_id)

        with patch(
            "apis.app_api.sessions.routes.get_session_metadata",
            new_callable=AsyncMock,
            return_value=existing,
        ), patch(
            "apis.app_api.sessions.routes.session_exists_for_other_user",
            new_callable=AsyncMock,
            return_value=False,
        ) as exists_check, patch(
            "apis.app_api.sessions.routes.store_session_metadata",
            new_callable=AsyncMock,
        ):
            resp = client.put(
                "/sessions/owned-session/metadata",
                json={"title": "Renamed"},
            )

        assert resp.status_code == 200
        exists_check.assert_not_called()


# ---------------------------------------------------------------------------
# Requirement 3.6: DELETE /sessions/{session_id} returns 204
# ---------------------------------------------------------------------------

class TestDeleteSession:
    """DELETE /sessions/{session_id} deletes a session."""

    def test_returns_204_on_success(self, app, make_user, authenticated_client):
        """Req 3.6: Should return 204 when session is deleted."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_service = AsyncMock()
        mock_service.delete_session = AsyncMock(return_value=True)
        mock_service.delete_agentcore_memory = AsyncMock()
        mock_service.delete_session_files = AsyncMock()

        mock_share_service = AsyncMock()
        mock_share_service.delete_shares_for_session = AsyncMock(return_value=0)

        with patch(
            "apis.app_api.sessions.routes.SessionService",
            return_value=mock_service,
        ), patch(
            "apis.app_api.sessions.routes.get_share_service",
            return_value=mock_share_service,
        ):
            resp = client.delete("/sessions/sess-001")

        assert resp.status_code == 204

    def test_returns_404_when_not_found(self, app, make_user, authenticated_client):
        """Req 3.6: Should return 404 when session does not exist."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_service = AsyncMock()
        mock_service.delete_session = AsyncMock(return_value=False)

        with patch(
            "apis.app_api.sessions.routes.SessionService",
            return_value=mock_service,
        ):
            resp = client.delete("/sessions/nonexistent")

        assert resp.status_code == 404

    def test_queues_share_cleanup_on_delete(self, app, make_user, authenticated_client):
        """Deleting a session should queue share snapshot cleanup as a background task."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_service = AsyncMock()
        mock_service.delete_session = AsyncMock(return_value=True)
        mock_service.delete_agentcore_memory = AsyncMock()
        mock_service.delete_session_files = AsyncMock()

        mock_share_service = AsyncMock()
        mock_share_service.delete_shares_for_session = AsyncMock(return_value=2)

        with patch(
            "apis.app_api.sessions.routes.SessionService",
            return_value=mock_service,
        ), patch(
            "apis.app_api.sessions.routes.get_share_service",
            return_value=mock_share_service,
        ):
            resp = client.delete("/sessions/sess-001")

        assert resp.status_code == 204
        # Background task should have been called with the session id
        mock_share_service.delete_shares_for_session.assert_called_once_with("sess-001")

    def test_queues_artifact_share_cleanup_on_delete(
        self, app, make_user, authenticated_client
    ):
        """Artifacts outlive the chat that produced them, so deleting a
        conversation must also revoke the share links pointing at its
        artifacts — otherwise they keep resolving forever."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_service = AsyncMock()
        mock_service.delete_session = AsyncMock(return_value=True)
        mock_service.delete_agentcore_memory = AsyncMock()
        mock_service.delete_session_files = AsyncMock()

        mock_share_service = AsyncMock()
        mock_share_service.delete_shares_for_session = AsyncMock(return_value=0)

        mock_artifact_shares = MagicMock()
        mock_artifact_shares.delete_for_session = MagicMock(return_value=1)

        with patch(
            "apis.app_api.sessions.routes.SessionService",
            return_value=mock_service,
        ), patch(
            "apis.app_api.sessions.routes.get_share_service",
            return_value=mock_share_service,
        ), patch(
            "apis.app_api.sessions.routes.get_artifact_share_service",
            return_value=mock_artifact_shares,
        ):
            resp = client.delete("/sessions/sess-001")

        assert resp.status_code == 204
        # Scoped to the caller: SessionIndex is not user-partitioned, so
        # the owner id is what keeps the cascade off other users' shares.
        mock_artifact_shares.delete_for_session.assert_called_once_with(
            "sess-001", user.user_id
        )

    def test_queues_conversation_archive_cleanup_on_delete(
        self, app, make_user, authenticated_client
    ):
        """The session's archived turns go with it; the S3 deletions are what
        tell the search index to drop them (conversation-search.md §4)."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_service = AsyncMock()
        mock_service.delete_session = AsyncMock(return_value=True)
        mock_service.delete_agentcore_memory = AsyncMock()
        mock_service.delete_session_files = AsyncMock()
        mock_share_service = AsyncMock()
        mock_share_service.delete_shares_for_session = AsyncMock(return_value=0)
        mock_archive_delete = MagicMock(return_value=3)

        with patch(
            "apis.app_api.sessions.routes.SessionService",
            return_value=mock_service,
        ), patch(
            "apis.app_api.sessions.routes.get_share_service",
            return_value=mock_share_service,
        ), patch(
            "apis.app_api.sessions.routes.get_artifact_share_service",
            return_value=MagicMock(),
        ), patch(
            "apis.app_api.sessions.routes.delete_session_archive",
            mock_archive_delete,
        ):
            resp = client.delete("/sessions/sess-001")

        assert resp.status_code == 204
        mock_archive_delete.assert_called_once_with(user.user_id, "sess-001")

    def test_artifact_share_cleanup_failure_does_not_break_delete(
        self, app, make_user, authenticated_client
    ):
        """The cascade runs after the 204 is sent. A raising task would
        surface as an unhandled background-task error, so the service
        swallows failures — this pins that the route still succeeds."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_service = AsyncMock()
        mock_service.delete_session = AsyncMock(return_value=True)
        mock_service.delete_agentcore_memory = AsyncMock()
        mock_service.delete_session_files = AsyncMock()

        mock_share_service = AsyncMock()
        mock_share_service.delete_shares_for_session = AsyncMock(return_value=0)

        mock_artifact_shares = MagicMock()
        mock_artifact_shares.delete_for_session = MagicMock(return_value=0)

        with patch(
            "apis.app_api.sessions.routes.SessionService",
            return_value=mock_service,
        ), patch(
            "apis.app_api.sessions.routes.get_share_service",
            return_value=mock_share_service,
        ), patch(
            "apis.app_api.sessions.routes.get_artifact_share_service",
            return_value=mock_artifact_shares,
        ):
            resp = client.delete("/sessions/sess-001")

        assert resp.status_code == 204


# ---------------------------------------------------------------------------
# Requirement 3.7: POST /sessions/bulk-delete returns 200
# ---------------------------------------------------------------------------

class TestBulkDeleteSessions:
    """POST /sessions/bulk-delete deletes multiple sessions."""

    def test_returns_200_with_results(self, app, make_user, authenticated_client):
        """Req 3.7: Should return 200 with deletion results."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_service = AsyncMock()
        mock_service.delete_session = AsyncMock(return_value=True)
        mock_service.delete_agentcore_memory = AsyncMock()
        mock_service.delete_session_files = AsyncMock()

        mock_share_service = AsyncMock()
        mock_share_service.delete_shares_for_session = AsyncMock(return_value=0)

        with patch(
            "apis.app_api.sessions.routes.SessionService",
            return_value=mock_service,
        ), patch(
            "apis.app_api.sessions.routes.get_share_service",
            return_value=mock_share_service,
        ):
            resp = client.post(
                "/sessions/bulk-delete",
                json={"sessionIds": ["sess-001", "sess-002"]},
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["deletedCount"] == 2
        assert body["failedCount"] == 0
        assert len(body["results"]) == 2
        assert all(r["success"] for r in body["results"])

    def test_partial_failure(self, app, make_user, authenticated_client):
        """Req 3.7: Should report partial failures in results."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_service = AsyncMock()
        # First succeeds, second fails (not found)
        mock_service.delete_session = AsyncMock(side_effect=[True, False])
        mock_service.delete_agentcore_memory = AsyncMock()
        mock_service.delete_session_files = AsyncMock()

        mock_share_service = AsyncMock()
        mock_share_service.delete_shares_for_session = AsyncMock(return_value=0)

        with patch(
            "apis.app_api.sessions.routes.SessionService",
            return_value=mock_service,
        ), patch(
            "apis.app_api.sessions.routes.get_share_service",
            return_value=mock_share_service,
        ):
            resp = client.post(
                "/sessions/bulk-delete",
                json={"sessionIds": ["sess-001", "sess-missing"]},
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["deletedCount"] == 1
        assert body["failedCount"] == 1

    def test_bulk_delete_queues_share_cleanup(self, app, make_user, authenticated_client):
        """Bulk delete should queue share cleanup for each successfully deleted session."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_service = AsyncMock()
        mock_service.delete_session = AsyncMock(side_effect=[True, True])
        mock_service.delete_agentcore_memory = AsyncMock()
        mock_service.delete_session_files = AsyncMock()

        mock_share_service = AsyncMock()
        mock_share_service.delete_shares_for_session = AsyncMock(return_value=1)

        with patch(
            "apis.app_api.sessions.routes.SessionService",
            return_value=mock_service,
        ), patch(
            "apis.app_api.sessions.routes.get_share_service",
            return_value=mock_share_service,
        ):
            resp = client.post(
                "/sessions/bulk-delete",
                json={"sessionIds": ["sess-001", "sess-002"]},
            )

        assert resp.status_code == 200
        assert mock_share_service.delete_shares_for_session.call_count == 2

    def test_bulk_delete_queues_artifact_share_cleanup(
        self, app, make_user, authenticated_client
    ):
        """Bulk delete must cascade artifact shares too, per session.

        The single-delete path has its own test; this is the one that
        catches the bulk path being wired wrong or not at all — the
        failure mode being live share links surviving the conversations
        that produced them.
        """
        user = make_user()
        client = authenticated_client(app, user)

        mock_service = AsyncMock()
        mock_service.delete_session = AsyncMock(side_effect=[True, True])
        mock_service.delete_agentcore_memory = AsyncMock()
        mock_service.delete_session_files = AsyncMock()

        mock_share_service = AsyncMock()
        mock_share_service.delete_shares_for_session = AsyncMock(return_value=0)

        mock_artifact_shares = MagicMock()
        mock_artifact_shares.delete_for_session = MagicMock(return_value=1)

        with patch(
            "apis.app_api.sessions.routes.SessionService",
            return_value=mock_service,
        ), patch(
            "apis.app_api.sessions.routes.get_share_service",
            return_value=mock_share_service,
        ), patch(
            "apis.app_api.sessions.routes.get_artifact_share_service",
            return_value=mock_artifact_shares,
        ):
            resp = client.post(
                "/sessions/bulk-delete",
                json={"sessionIds": ["sess-001", "sess-002"]},
            )

        assert resp.status_code == 200
        # Once per session, each scoped to the caller — SessionIndex is
        # not user-partitioned, so the owner id is what keeps the cascade
        # off other users' shares.
        assert mock_artifact_shares.delete_for_session.call_args_list == [
            call("sess-001", user.user_id),
            call("sess-002", user.user_id),
        ]

    def test_bulk_delete_queues_conversation_archive_cleanup_for_deleted_sessions_only(
        self, app, make_user, authenticated_client
    ):
        user = make_user()
        client = authenticated_client(app, user)

        mock_service = AsyncMock()
        mock_service.delete_session = AsyncMock(side_effect=[True, False])
        mock_service.delete_agentcore_memory = AsyncMock()
        mock_service.delete_session_files = AsyncMock()
        mock_share_service = AsyncMock()
        mock_share_service.delete_shares_for_session = AsyncMock(return_value=0)
        mock_archive_delete = MagicMock(return_value=1)

        with patch(
            "apis.app_api.sessions.routes.SessionService",
            return_value=mock_service,
        ), patch(
            "apis.app_api.sessions.routes.get_share_service",
            return_value=mock_share_service,
        ), patch(
            "apis.app_api.sessions.routes.get_artifact_share_service",
            return_value=MagicMock(),
        ), patch(
            "apis.app_api.sessions.routes.delete_session_archive",
            mock_archive_delete,
        ):
            resp = client.post(
                "/sessions/bulk-delete",
                json={"sessionIds": ["sess-001", "sess-002"]},
            )

        assert resp.status_code == 200
        assert mock_archive_delete.call_args_list == [call(user.user_id, "sess-001")]

    def test_bulk_delete_skips_artifact_cleanup_for_failed_deletes(
        self, app, make_user, authenticated_client
    ):
        """A session that wasn't deleted keeps its artifacts, so revoking
        its share links would destroy live links to a conversation the
        user still has."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_service = AsyncMock()
        # Second session doesn't exist.
        mock_service.delete_session = AsyncMock(side_effect=[True, False])
        mock_service.delete_agentcore_memory = AsyncMock()
        mock_service.delete_session_files = AsyncMock()

        mock_share_service = AsyncMock()
        mock_share_service.delete_shares_for_session = AsyncMock(return_value=0)

        mock_artifact_shares = MagicMock()
        mock_artifact_shares.delete_for_session = MagicMock(return_value=0)

        with patch(
            "apis.app_api.sessions.routes.SessionService",
            return_value=mock_service,
        ), patch(
            "apis.app_api.sessions.routes.get_share_service",
            return_value=mock_share_service,
        ), patch(
            "apis.app_api.sessions.routes.get_artifact_share_service",
            return_value=mock_artifact_shares,
        ):
            resp = client.post(
                "/sessions/bulk-delete",
                json={"sessionIds": ["sess-001", "sess-missing"]},
            )

        assert resp.status_code == 200
        assert mock_artifact_shares.delete_for_session.call_args_list == [
            call("sess-001", user.user_id)
        ]

    def test_rejects_empty_list(self, app, make_user, authenticated_client):
        """Req 3.7: Should return 422 for empty session_ids list."""
        user = make_user()
        client = authenticated_client(app, user)

        resp = client.post(
            "/sessions/bulk-delete",
            json={"sessionIds": []},
        )

        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Requirement 3.8: GET /sessions/{session_id}/messages returns 200
# ---------------------------------------------------------------------------

class TestGetSessionMessages:
    """GET /sessions/{session_id}/messages returns message history."""

    def test_returns_200_with_messages(self, app, make_user, authenticated_client):
        """Req 3.8: Should return 200 with message history."""
        user = make_user()
        client = authenticated_client(app, user)

        mock_response = MessagesListResponse(
            messages=[_make_message_response("msg-001"), _make_message_response("msg-002")],
            next_token=None,
        )

        with patch(
            "apis.app_api.sessions.routes.get_messages",
            new_callable=AsyncMock,
            return_value=mock_response,
        ):
            resp = client.get("/sessions/sess-001/messages")

        assert resp.status_code == 200
        body = resp.json()
        assert "messages" in body
        assert len(body["messages"]) == 2

    def test_returns_401_for_unauthenticated(self, app, unauthenticated_client):
        """Req 3.8: Should return 401 when no auth is provided."""
        client = unauthenticated_client(app)
        resp = client.get("/sessions/sess-001/messages")
        assert resp.status_code == 401

    def test_returns_503_when_memory_cannot_be_read(self, app, make_user, authenticated_client):
        """Never an empty page: the SPA retries a GET once on a 503."""
        from apis.shared.errors import MemoryReadFailed

        client = authenticated_client(app, make_user())
        with patch(
            "apis.app_api.sessions.routes.get_messages",
            new_callable=AsyncMock,
            side_effect=MemoryReadFailed("ThrottledException"),
        ):
            resp = client.get("/sessions/sess-001/messages")

        assert resp.status_code == 503
        assert "ThrottledException" not in resp.text

    def test_returns_404_when_session_not_found(self, app, make_user, authenticated_client):
        """Req 3.8: Should return 404 when session has no messages."""
        user = make_user()
        client = authenticated_client(app, user)

        with patch(
            "apis.app_api.sessions.routes.get_messages",
            new_callable=AsyncMock,
            side_effect=FileNotFoundError("Session not found"),
        ):
            resp = client.get("/sessions/nonexistent/messages")

        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# POST /sessions/{session_id}/interrupt — client stop signal
# ---------------------------------------------------------------------------


class TestSignalTurnInterrupted:
    """POST /sessions/{session_id}/interrupt records deliberate stop intent.

    This endpoint is the authoritative carrier of `user_stopped` for the
    interrupted-turn flow (the stream-cancellation path can only infer
    `connection_lost`). Cookie-auth via get_current_user_from_session per the
    app-api auth rule.
    """

    def test_returns_204_and_records_user_stopped(self, app, make_user, authenticated_client):
        user = make_user()
        client = authenticated_client(app, user)

        recorder = AsyncMock()
        with patch(
            "apis.app_api.sessions.routes.set_interrupted_turn",
            recorder,
        ):
            resp = client.post(
                "/sessions/sess-001/interrupt",
                json={"reason": "user_stopped"},
            )

        assert resp.status_code == 204
        recorder.assert_awaited_once_with(
            "sess-001",
            user.user_id,
            reason="user_stopped",
            source="client_signal",
        )

    def test_arms_session_cancel_on_stop(self, app, make_user, authenticated_client):
        """Stop also arms a cancel on the session lease so the container running
        the turn can unwind it (distributed cancellation) — a client abort
        doesn't propagate through the AgentCore Runtime data plane."""
        user = make_user()
        client = authenticated_client(app, user)

        cancel = AsyncMock(return_value=True)
        with patch(
            "apis.app_api.sessions.routes.set_interrupted_turn",
            AsyncMock(),
        ), patch(
            # Patched at the source module — the route imports it locally.
            "apis.shared.sessions.session_lease.request_session_cancel",
            cancel,
        ):
            resp = client.post(
                "/sessions/sess-001/interrupt",
                json={"reason": "user_stopped"},
            )

        assert resp.status_code == 204
        cancel.assert_awaited_once_with("sess-001", user.user_id)

    def test_stop_succeeds_even_if_cancel_arm_fails(self, app, make_user, authenticated_client):
        """Arming the cancel is best-effort — a failure never fails the Stop."""
        user = make_user()
        client = authenticated_client(app, user)

        with patch(
            "apis.app_api.sessions.routes.set_interrupted_turn",
            AsyncMock(),
        ), patch(
            "apis.shared.sessions.session_lease.request_session_cancel",
            AsyncMock(side_effect=RuntimeError("dynamo down")),
        ):
            resp = client.post(
                "/sessions/sess-001/interrupt",
                json={"reason": "user_stopped"},
            )

        assert resp.status_code == 204

    def test_rejects_non_client_attested_reason(self, app, make_user, authenticated_client):
        """`connection_lost` is server-inferred only — a client must not be
        able to plant (or downgrade to) it through this endpoint."""
        user = make_user()
        client = authenticated_client(app, user)

        recorder = AsyncMock()
        with patch(
            "apis.app_api.sessions.routes.set_interrupted_turn",
            recorder,
        ):
            resp = client.post(
                "/sessions/sess-001/interrupt",
                json={"reason": "connection_lost"},
            )

        assert resp.status_code == 422
        recorder.assert_not_awaited()

    def test_returns_204_and_records_navigated_away(self, app, make_user, authenticated_client):
        """A departure (refresh / tab close / navigation) is client-attested
        too — it is the one interruption cause only the browser witnesses."""
        user = make_user()
        client = authenticated_client(app, user)

        recorder = AsyncMock()
        with patch(
            "apis.app_api.sessions.routes.set_interrupted_turn",
            recorder,
        ), patch(
            "apis.shared.sessions.session_lease.is_session_lease_held",
            AsyncMock(return_value=True),
        ):
            resp = client.post(
                "/sessions/sess-001/interrupt",
                json={"reason": "navigated_away"},
            )

        assert resp.status_code == 204
        recorder.assert_awaited_once_with(
            "sess-001",
            user.user_id,
            reason="navigated_away",
            source="client_signal",
        )

    def test_ignores_navigated_away_when_no_turn_is_in_flight(
        self, app, make_user, authenticated_client
    ):
        """A departure can only interrupt a turn that is actually running.

        The SPA decides "is a turn in flight" from its own transport state,
        and that has been wrong: a controller left behind after a completed
        stream made every finished turn in the tab eligible, so a later
        refresh marked complete answers as interrupted. The lease is the
        server's own answer to the same question, and old tabs keep running
        the old SPA long after a client fix ships — so assert it here.
        """
        user = make_user()
        client = authenticated_client(app, user)

        recorder = AsyncMock()
        with patch(
            "apis.app_api.sessions.routes.set_interrupted_turn",
            recorder,
        ), patch(
            "apis.shared.sessions.session_lease.is_session_lease_held",
            AsyncMock(return_value=False),
        ):
            resp = client.post(
                "/sessions/sess-001/interrupt",
                json={"reason": "navigated_away"},
            )

        # Still 204: the client never waits on this and a dropped signal is
        # not an error it can act on.
        assert resp.status_code == 204
        recorder.assert_not_awaited()

    def test_user_stopped_is_not_gated_on_the_lease(self, app, make_user, authenticated_client):
        """Stop is never withheld on a lease read.

        The button only exists while a response is streaming, and the same
        request arms distributed cancellation — which must still reach a turn
        whose lease read fails or fails open (`is_session_lease_held` reports
        False for an unconfigured table and for any DynamoDB error).
        """
        user = make_user()
        client = authenticated_client(app, user)

        recorder = AsyncMock()
        cancel = AsyncMock(return_value=True)
        with patch(
            "apis.app_api.sessions.routes.set_interrupted_turn",
            recorder,
        ), patch(
            "apis.shared.sessions.session_lease.is_session_lease_held",
            AsyncMock(return_value=False),
        ), patch(
            "apis.shared.sessions.session_lease.request_session_cancel",
            cancel,
        ):
            resp = client.post(
                "/sessions/sess-001/interrupt",
                json={"reason": "user_stopped"},
            )

        assert resp.status_code == 204
        recorder.assert_awaited_once_with(
            "sess-001",
            user.user_id,
            reason="user_stopped",
            source="client_signal",
        )
        cancel.assert_awaited_once_with("sess-001", user.user_id)

    def test_navigated_away_does_not_cancel_the_turn(self, app, make_user, authenticated_client):
        """Attribution, not instruction.

        Cancelling on a departure would make every refresh kill the turn it
        interrupted — discarding work the reload is about to offer to
        continue. Only a deliberate Stop arms the distributed cancel.
        """
        user = make_user()
        client = authenticated_client(app, user)

        cancel = AsyncMock(return_value=True)
        with patch(
            "apis.app_api.sessions.routes.set_interrupted_turn",
            AsyncMock(),
        ), patch(
            # Held, so the departure is genuinely mid-turn — otherwise this
            # would assert nothing beyond the gate above.
            "apis.shared.sessions.session_lease.is_session_lease_held",
            AsyncMock(return_value=True),
        ), patch(
            "apis.shared.sessions.session_lease.request_session_cancel",
            cancel,
        ):
            resp = client.post(
                "/sessions/sess-001/interrupt",
                json={"reason": "navigated_away"},
            )

        assert resp.status_code == 204
        cancel.assert_not_awaited()

    def test_brief_preempt_arms_cancel_and_writes_no_marker(
        self, app, make_user, authenticated_client, monkeypatch
    ):
        """A send in a conversation whose handoff brief holds the lease.

        The brief is not a turn, so nothing was interrupted: Stop's marker here
        gave the source's next real turn a false "the user deliberately stopped
        your previous response" note. Only the owner-scoped cancel is armed, so
        the user's own send wins the lease (handoffs spec §4.5.1).
        """
        monkeypatch.setenv("HANDOFFS_ENABLED", "true")
        user = make_user()
        client = authenticated_client(app, user)

        recorder = AsyncMock()
        cancel = AsyncMock(return_value=True)
        with patch(
            "apis.app_api.sessions.routes.set_interrupted_turn",
            recorder,
        ), patch(
            "apis.shared.sessions.session_lease.request_session_cancel",
            cancel,
        ):
            resp = client.post(
                "/sessions/sess-001/interrupt",
                json={"reason": "handoff_brief_preempted"},
            )

        assert resp.status_code == 204
        cancel.assert_awaited_once_with("sess-001", user.user_id)
        recorder.assert_not_awaited()

    def test_brief_preempt_is_inert_with_handoffs_off(
        self, app, make_user, authenticated_client, monkeypatch
    ):
        monkeypatch.delenv("HANDOFFS_ENABLED", raising=False)
        user = make_user()
        client = authenticated_client(app, user)

        recorder = AsyncMock()
        cancel = AsyncMock(return_value=True)
        with patch(
            "apis.app_api.sessions.routes.set_interrupted_turn",
            recorder,
        ), patch(
            "apis.shared.sessions.session_lease.request_session_cancel",
            cancel,
        ):
            resp = client.post(
                "/sessions/sess-001/interrupt",
                json={"reason": "handoff_brief_preempted"},
            )

        assert resp.status_code == 204
        cancel.assert_not_awaited()
        recorder.assert_not_awaited()

    def test_brief_preempt_succeeds_even_if_cancel_arm_fails(
        self, app, make_user, authenticated_client, monkeypatch
    ):
        monkeypatch.setenv("HANDOFFS_ENABLED", "true")
        user = make_user()
        client = authenticated_client(app, user)

        recorder = AsyncMock()
        with patch(
            "apis.app_api.sessions.routes.set_interrupted_turn",
            recorder,
        ), patch(
            "apis.shared.sessions.session_lease.request_session_cancel",
            AsyncMock(side_effect=RuntimeError("ddb down")),
        ):
            resp = client.post(
                "/sessions/sess-001/interrupt",
                json={"reason": "handoff_brief_preempted"},
            )

        assert resp.status_code == 204
        recorder.assert_not_awaited()

    def test_returns_401_for_unauthenticated(self, app, unauthenticated_client):
        client = unauthenticated_client(app)
        resp = client.post(
            "/sessions/sess-001/interrupt",
            json={"reason": "user_stopped"},
        )
        assert resp.status_code == 401


class TestSteerRunningTurn:
    """POST /sessions/{session_id}/steer — mid-turn steering.

    See docs/specs/mid-turn-steering.md. On app-api, not inference-api, for
    the same reason ``/interrupt`` is: the AgentCore Runtime data plane
    proxies only ``/invocations`` and ``/ping``. Cookie-auth via
    get_current_user_from_session per the app-api auth rule.
    """

    def test_queues_the_follow_up_against_the_live_turn(self, app, make_user, authenticated_client):
        user = make_user()
        client = authenticated_client(app, user)

        steer = AsyncMock(return_value=True)
        with patch("apis.shared.sessions.session_lease.request_session_steer", steer):
            resp = client.post(
                "/sessions/sess-001/steer",
                json={"text": "use the other file", "entryId": "e1"},
            )

        assert resp.status_code == 200
        assert resp.json() == {"queued": True, "entryId": "e1"}
        steer.assert_awaited_once_with(
            "sess-001",
            user.user_id,
            text="use the other file",
            entry_id="e1",
        )

    def test_reports_not_queued_when_no_turn_is_running(self, app, make_user, authenticated_client):
        """The turn ended between the user typing and this landing.

        Not an error: the SPA leaves the entry in its queue and PR #916's
        end-of-turn flush sends it as a normal turn. 200 either way so the
        client never has to tell a lost race apart from a failure.
        """
        user = make_user()
        client = authenticated_client(app, user)

        with patch(
            "apis.shared.sessions.session_lease.request_session_steer",
            AsyncMock(return_value=False),
        ):
            resp = client.post(
                "/sessions/sess-001/steer",
                json={"text": "too late", "entryId": "e1"},
            )

        assert resp.status_code == 200
        assert resp.json()["queued"] is False

    def test_returns_429_when_the_inbox_is_full(self, app, make_user, authenticated_client):
        from apis.shared.sessions.session_lease import SteerQueueFullError

        user = make_user()
        client = authenticated_client(app, user)

        with patch(
            "apis.shared.sessions.session_lease.request_session_steer",
            AsyncMock(side_effect=SteerQueueFullError("sess-001")),
        ):
            resp = client.post(
                "/sessions/sess-001/steer",
                json={"text": "one too many", "entryId": "e6"},
            )

        assert resp.status_code == 429

    def test_rejects_empty_text(self, app, make_user, authenticated_client):
        user = make_user()
        client = authenticated_client(app, user)

        steer = AsyncMock(return_value=True)
        with patch("apis.shared.sessions.session_lease.request_session_steer", steer):
            resp = client.post(
                "/sessions/sess-001/steer",
                json={"text": "", "entryId": "e1"},
            )

        assert resp.status_code == 422
        steer.assert_not_awaited()

    def test_404_when_the_flag_is_off(self, app, make_user, authenticated_client, monkeypatch):
        monkeypatch.setenv("MID_TURN_STEERING_ENABLED", "false")
        user = make_user()
        client = authenticated_client(app, user)

        steer = AsyncMock(return_value=True)
        with patch("apis.shared.sessions.session_lease.request_session_steer", steer):
            resp = client.post(
                "/sessions/sess-001/steer",
                json={"text": "hi", "entryId": "e1"},
            )

        assert resp.status_code == 404
        steer.assert_not_awaited()

    def test_returns_401_for_unauthenticated(self, app, unauthenticated_client):
        client = unauthenticated_client(app)
        resp = client.post(
            "/sessions/sess-001/steer",
            json={"text": "hi", "entryId": "e1"},
        )
        assert resp.status_code == 401


class TestWithdrawSteer:
    """DELETE /sessions/{session_id}/steer/{entry_id} — the user un-queued it."""

    def test_withdraws_the_entry(self, app, make_user, authenticated_client):
        user = make_user()
        client = authenticated_client(app, user)

        remove = AsyncMock(return_value=True)
        with patch("apis.shared.sessions.session_lease.remove_steer_entry", remove):
            resp = client.delete("/sessions/sess-001/steer/e1")

        assert resp.status_code == 204
        remove.assert_awaited_once_with("sess-001", user.user_id, "e1")

    def test_unknown_entry_still_returns_204(self, app, make_user, authenticated_client):
        """The user's intent — don't send that — is satisfied either way."""
        user = make_user()
        client = authenticated_client(app, user)

        with patch(
            "apis.shared.sessions.session_lease.remove_steer_entry",
            AsyncMock(return_value=False),
        ):
            resp = client.delete("/sessions/sess-001/steer/nope")

        assert resp.status_code == 204

    def test_a_failed_withdrawal_is_not_a_500(self, app, make_user, authenticated_client):
        user = make_user()
        client = authenticated_client(app, user)

        with patch(
            "apis.shared.sessions.session_lease.remove_steer_entry",
            AsyncMock(side_effect=RuntimeError("dynamo down")),
        ):
            resp = client.delete("/sessions/sess-001/steer/e1")

        assert resp.status_code == 204

    def test_returns_401_for_unauthenticated(self, app, unauthenticated_client):
        client = unauthenticated_client(app)
        assert client.delete("/sessions/sess-001/steer/e1").status_code == 401


class TestMarkSessionRead:
    """POST /sessions/{session_id}/read clears the durable unread flag.

    Called by the SPA when the user opens a session that a scheduled
    (unattended) run left unread. Cookie-auth via
    get_current_user_from_session per the app-api auth rule.
    """

    def test_returns_204_and_clears_unread(self, app, make_user, authenticated_client):
        user = make_user()
        client = authenticated_client(app, user)

        recorder = AsyncMock()
        with patch(
            "apis.app_api.sessions.routes.mark_session_read",
            recorder,
        ):
            resp = client.post("/sessions/sess-001/read")

        assert resp.status_code == 204
        recorder.assert_awaited_once_with(session_id="sess-001", user_id=user.user_id)

    def test_returns_401_for_unauthenticated(self, app, unauthenticated_client):
        client = unauthenticated_client(app)
        resp = client.post("/sessions/sess-001/read")
        assert resp.status_code == 401


class TestMarkSessionUnread:
    """POST /sessions/{session_id}/unread sets the durable unread flag.

    The manual counterpart to /read — lets a user re-flag a conversation so
    the sidebar dot returns. Cookie-auth via get_current_user_from_session.
    """

    def test_returns_204_and_sets_unread(self, app, make_user, authenticated_client):
        user = make_user()
        client = authenticated_client(app, user)

        recorder = AsyncMock()
        with patch(
            "apis.app_api.sessions.routes.mark_session_unread",
            recorder,
        ):
            resp = client.post("/sessions/sess-001/unread")

        assert resp.status_code == 204
        recorder.assert_awaited_once_with(session_id="sess-001", user_id=user.user_id)

    def test_returns_401_for_unauthenticated(self, app, unauthenticated_client):
        client = unauthenticated_client(app)
        resp = client.post("/sessions/sess-001/unread")
        assert resp.status_code == 401
