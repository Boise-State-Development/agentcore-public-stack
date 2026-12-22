"""Every outcome of the shared API-key guard, driven through /chat/api-converse.

``authorize_api_key_call`` is the one place that decides whether an API-key
call may run (docs/specs/api-key-coding-tool-gateway.md §5.3). Each test
turns one step to "refuse" and checks the status, that Bedrock was never
called, and that no in-flight slot was left behind.
"""

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agents.main_agent.quota.checker import QuotaChecker
from agents.main_agent.quota.models import QuotaCheckResult, QuotaTier
from apis.app_api.chat import bedrock_offload
from apis.app_api.chat.converse_routes import router
from apis.shared.auth.api_keys.models import ValidatedApiKey
from apis.shared.models.retirement import EffectiveModel

API_KEY = "test-api-key"
MOCK_KEY = ValidatedApiKey(key_id="k-guard", user_id="user-001", name="Guard")
MODEL_ID = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
TIER = QuotaTier(
    tierId="standard",
    tierName="Standard",
    monthlyCostLimit=Decimal("10.00"),
    createdAt="2026-01-01T00:00:00Z",
    updatedAt="2026-01-01T00:00:00Z",
    createdBy="admin",
)
BODY = {"model_id": MODEL_ID, "messages": [{"role": "user", "content": "hi"}]}


def _converse_response() -> dict:
    return {
        "output": {"message": {"role": "assistant", "content": [{"text": "ok"}]}},
        "usage": {"inputTokens": 3, "outputTokens": 1},
        "stopReason": "end_turn",
    }


@pytest.fixture
def env():
    """A guard that lets everything through; each test flips one step."""
    key_service = MagicMock()
    key_service.validate_key = AsyncMock(return_value=MOCK_KEY)
    limiter = MagicMock()
    limiter.check_rate_limit = AsyncMock(return_value=True)
    quota_checker = MagicMock()
    quota_checker.check_quota = AsyncMock(
        return_value=QuotaCheckResult(allowed=True, message="ok", tier=TIER)
    )
    role_service = MagicMock()
    role_service.can_access_model = AsyncMock(return_value=True)
    bedrock = MagicMock()
    bedrock.converse.return_value = _converse_response()
    mocks = MagicMock(
        key_service=key_service,
        limiter=limiter,
        quota_checker=quota_checker,
        role_service=role_service,
        bedrock=bedrock,
    )
    bedrock_offload.reset_for_tests()
    with (
        patch("apis.shared.auth.api_keys.service.get_api_key_service", return_value=key_service),
        patch("apis.shared.rate_limit.get_rate_limiter", return_value=limiter),
        patch("apis.shared.quota.is_quota_enforcement_enabled", return_value=True),
        patch("apis.shared.quota.get_quota_checker", side_effect=lambda: mocks.quota_checker),
        patch("apis.app_api.chat.api_key_guard.get_app_role_service", return_value=role_service),
        patch("apis.app_api.chat.converse_routes._get_bedrock_client", return_value=bedrock),
        patch("apis.app_api.chat.converse_routes._record_cost", AsyncMock()),
    ):
        yield mocks
    bedrock_offload.reset_for_tests()


def _post(body: dict = BODY):
    app = FastAPI()
    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False).post(
        "/chat/api-converse", headers={"X-API-Key": API_KEY}, json=body
    )


def _assert_refused_cleanly(env, resp, status_code: int) -> None:
    assert resp.status_code == status_code, resp.text
    env.bedrock.converse.assert_not_called()
    assert bedrock_offload.get_in_flight_cap().in_flight == 0


class TestGuardOutcomes:
    def test_allowed_call_runs_and_returns_its_slot(self, env):
        resp = _post()
        assert resp.status_code == 200
        assert resp.json()["content"] == "ok"
        env.bedrock.converse.assert_called_once()
        assert bedrock_offload.get_in_flight_cap().in_flight == 0

    def test_bad_key_is_401(self, env):
        env.key_service.validate_key.return_value = None
        resp = _post()
        _assert_refused_cleanly(env, resp, 401)
        assert resp.json() == {"detail": "Invalid or expired API key"}

    def test_rate_limited_is_429_with_retry_after(self, env):
        env.limiter.check_rate_limit.return_value = False
        resp = _post()
        _assert_refused_cleanly(env, resp, 429)
        # The seconds left in the current minute window, never above 60.
        assert 1 <= int(resp.headers["retry-after"]) <= 60

    def test_no_quota_tier_is_403(self, env):
        # The real checker, with a resolver that finds no tier: the exact
        # result shape production produces for an unassigned user.
        resolver = MagicMock()
        resolver.resolve_user_quota = AsyncMock(return_value=None)
        env.quota_checker = QuotaChecker(resolver, MagicMock(), MagicMock())
        resp = _post()
        _assert_refused_cleanly(env, resp, 403)
        assert resp.json() == {
            "detail": "No quota tier configured. Please contact your administrator."
        }

    def test_quota_exceeded_is_429(self, env):
        env.quota_checker.check_quota.return_value = QuotaCheckResult(
            allowed=False,
            message="Monthly quota exceeded.",
            tier=TIER,
            quota_limit=Decimal("10.00"),
        )
        resp = _post()
        _assert_refused_cleanly(env, resp, 429)
        assert resp.json() == {"detail": "Monthly quota exceeded."}

    def test_unlimited_tier_passes(self, env):
        # quota_limit is None on an allowed unlimited result; that is not "no tier".
        env.quota_checker.check_quota.return_value = QuotaCheckResult(
            allowed=True, message="Unlimited", tier=TIER, quota_limit=None
        )
        assert _post().status_code == 200

    def test_quota_error_fails_open(self, env):
        env.quota_checker.check_quota.side_effect = RuntimeError("quota table down")
        assert _post().status_code == 200
        env.bedrock.converse.assert_called_once()

    def test_retired_model_is_410(self, env):
        retired = MagicMock(model_name="Claude Gone", retirement_note=None)
        effective = EffectiveModel(
            requested_id=MODEL_ID, model_id=MODEL_ID, retired=retired, denied=True
        )
        with patch(
            "apis.app_api.chat.api_key_guard.resolve_effective_model",
            AsyncMock(return_value=effective),
        ):
            resp = _post()
        _assert_refused_cleanly(env, resp, 410)
        assert "Claude Gone" in resp.json()["detail"]

    def test_no_rbac_grant_is_403(self, env):
        env.role_service.can_access_model.return_value = False
        resp = _post()
        _assert_refused_cleanly(env, resp, 403)
        assert resp.json() == {"detail": f"Access denied to model: {MODEL_ID}"}

    def test_in_flight_cap_is_429(self, env):
        cap = bedrock_offload.get_in_flight_cap()
        held = [cap.acquire() for _ in range(cap.limit)]
        try:
            resp = _post()
            assert resp.status_code == 429
            assert resp.headers["retry-after"] == bedrock_offload.RETRY_AFTER_SECONDS
            env.bedrock.converse.assert_not_called()
            assert cap.in_flight == cap.limit  # only ours
        finally:
            for release in held:
                release()

    def test_empty_messages_is_400_before_the_guard(self, env):
        resp = _post({"model_id": MODEL_ID, "messages": []})
        _assert_refused_cleanly(env, resp, 400)
        env.key_service.validate_key.assert_not_called()
        env.limiter.check_rate_limit.assert_not_called()


class TestSlotOwnership:
    def test_failure_after_the_guard_returns_the_slot(self, env):
        """The route owns the slot once the guard returns; a failure before the
        Bedrock call takes it over must not leak it."""
        with patch(
            "apis.app_api.chat.converse_routes._caches_prompt",
            side_effect=RuntimeError("boom"),
        ):
            resp = _post()
        assert resp.status_code == 500
        env.bedrock.converse.assert_not_called()
        assert bedrock_offload.get_in_flight_cap().in_flight == 0
