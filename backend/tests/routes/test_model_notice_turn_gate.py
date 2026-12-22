"""No turn runs on a provider_review model before its user confirms the notice.

The SPA asks in the picker; the server asks wherever nobody opens the picker:
an Agent or project binding, a saved default, a scheduled run, the terminal and
iOS clients (``/invocations``), and API keys (``api_key_guard``).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apis.shared.auth.dependencies import get_current_user_trusted
from apis.shared.auth.models import User
from apis.shared.model_notices import ModelNoticeRequired
from apis.shared.models.models import ManagedModel
from apis.shared.models.retirement import resolve_from_catalog

NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)
ROUTES = "apis.inference_api.chat.routes"


def _row(model_id: str, **kw) -> ManagedModel:
    return ManagedModel(
        id=f"uuid-{model_id}", modelId=model_id, modelName=f"Name of {model_id}", provider="bedrock",
        providerName="Amazon Bedrock", inputModalities=["text"], outputModalities=["text"],
        maxInputTokens=200000, enabled=True, inputPricePerMillionTokens=1.0,
        outputPricePerMillionTokens=5.0, createdAt=NOW, updatedAt=NOW, **kw,
    )


REVIEW = _row("review-model", dataHandling="provider_review")
STANDARD = _row("standard-model")
CATALOG = [REVIEW, STANDARD]


async def _resolve(model_id):
    return resolve_from_catalog(model_id, CATALOG) if model_id else None


async def _find(model_id):
    return next((m for m in CATALOG if m.model_id == model_id), None)


def _required(model: ManagedModel) -> ModelNoticeRequired:
    return ModelNoticeRequired(
        model_id=model.model_id, model_name=model.model_name,
        notice_text=model.data_handling_notice_text, notice_digest=model.data_handling_notice_digest,
    )


async def _gate_unconfirmed(user_id, model, **_):
    return _required(model) if model is not None and model.data_handling.value == "provider_review" else None


def _user() -> User:
    return User(email="t@example.com", user_id="user-001", name="T", roles=["User"], raw_token="t")


class TestInvocations:
    def test_an_unconfirmed_notice_streams_a_refusal_with_the_notice(self):
        svc = MagicMock()
        svc.can_access_model = AsyncMock(return_value=True)
        from apis.inference_api.chat.routes import router

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_current_user_trusted] = _user
        with patch(f"{ROUTES}.resolve_effective_model", _resolve), \
             patch(f"{ROUTES}.get_app_role_service", return_value=svc), \
             patch(f"{ROUTES}.is_quota_enforcement_enabled", return_value=False), \
             patch("apis.shared.model_notices.unconfirmed_model_notice", _gate_unconfirmed), \
             patch("apis.shared.sessions.session_lease.acquire_session_lease") as lease:
            resp = TestClient(app, raise_server_exceptions=False).post(
                "/invocations",
                json={"session_id": "s-1", "message": "hi", "model_id": REVIEW.model_id, "provider": "bedrock"},
            )

        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        events = [
            json.loads(line[len("data: "):])
            for block in resp.text.split("\n\n")
            if "event: stream_error" in block
            for line in block.splitlines()
            if line.startswith("data: ")
        ]
        assert len(events) == 1, resp.text
        event = events[0]
        assert event["code"] == "model_notice_required"
        assert event["recoverable"] is True
        assert event["metadata"]["model_id"] == REVIEW.model_id
        assert event["metadata"]["notice_digest"] == REVIEW.data_handling_notice_digest
        assert "Nothing was sent to the model." in resp.text
        lease.assert_not_called()


class TestPrecedence:
    """The model checked is the one ``_resolve_turn_model`` would run."""

    async def _refusal(self, *, model_id=None, agent=None, default=None):
        from apis.inference_api.chat import routes

        input_data = SimpleNamespace(session_id="s-1", message="hi", rag_assistant_id=None, incognito=False)
        with patch(f"{ROUTES}._find_managed_model", side_effect=_find), \
             patch("apis.shared.model_notices.unconfirmed_model_notice", _gate_unconfirmed), \
             patch(f"{ROUTES}._resolve_user_default_model", AsyncMock(return_value=(default, None))), \
             patch(f"{ROUTES}._refuse_turn", side_effect=lambda *a, **kw: kw) as refuse:
            out = await routes._model_notice_refusal(
                input_data,
                "user-001",
                requested_model=await _resolve(model_id),
                agent_model_override=SimpleNamespace(model_id=agent) if agent else None,
                user_settings={},
            )
        return out, refuse

    @pytest.mark.asyncio
    async def test_the_agent_binding_wins_over_the_request(self):
        out, _ = await self._refusal(model_id=STANDARD.model_id, agent=REVIEW.model_id)
        assert out["metadata_event"].metadata["model_id"] == REVIEW.model_id
        assert "This conversation runs on" in out["message"]

    @pytest.mark.asyncio
    async def test_a_standard_agent_binding_passes_whatever_the_request_names(self):
        out, refuse = await self._refusal(model_id=REVIEW.model_id, agent=STANDARD.model_id)
        assert out is None
        refuse.assert_not_called()

    @pytest.mark.asyncio
    async def test_the_request_model(self):
        out, _ = await self._refusal(model_id=REVIEW.model_id)
        assert out["persist"] is False

    @pytest.mark.asyncio
    async def test_the_saved_default_when_nothing_names_a_model(self):
        out, _ = await self._refusal(default=REVIEW.model_id)
        assert out["metadata_event"].code == "model_notice_required"

    @pytest.mark.asyncio
    async def test_a_standard_default_passes(self):
        out, _ = await self._refusal(default=STANDARD.model_id)
        assert out is None


class TestApiKeys:
    @pytest.mark.asyncio
    async def test_an_unconfirmed_notice_is_a_409(self):
        from apis.app_api.chat import api_key_guard

        svc = MagicMock()
        svc.can_access_model = AsyncMock(return_value=True)
        with patch.object(api_key_guard, "resolve_effective_model", _resolve), \
             patch.object(api_key_guard, "get_app_role_service", return_value=svc), \
             patch("apis.shared.model_notices.unconfirmed_model_notice", _gate_unconfirmed):
            with pytest.raises(api_key_guard.ApiKeyCallRefused) as refused:
                await api_key_guard.check_model_access(_user(), REVIEW.model_id)
            assert refused.value.status_code == 409
            assert refused.value.kind == "model_notice_required"
            assert "web app" in refused.value.message
            assert await api_key_guard.check_model_access(_user(), STANDARD.model_id) == (
                STANDARD.model_id, STANDARD,
            )
