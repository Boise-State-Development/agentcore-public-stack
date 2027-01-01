"""The quota check and the cost-summary writer agree on the period key (#2947).

Runs the real writer and the real aggregator against moto, because the bug hid
behind a mocked aggregator: a daily tier read a per-day summary row that nothing
wrote, saw $0 spent and never blocked.
"""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from agents.main_agent.quota.checker import QuotaChecker
from agents.main_agent.quota.event_recorder import QuotaEventRecorder
from agents.main_agent.quota.models import QuotaTier, ResolvedQuota
from agents.main_agent.quota.resolver import QuotaResolver
from apis.app_api.admin.quota.models import QuotaTierCreate, QuotaTierUpdate
from apis.shared.auth.models import User
from apis.shared.costs.aggregator import CostAggregator
from apis.shared.sessions.metadata import _update_cost_summary_async
from apis.shared.sessions.models import MessageMetadata

USER_ID = "u-period"


def _stored_tier(period_type: str) -> QuotaTier:
    """A tier as it is read back from its row, which may predate the removal."""
    return QuotaTier.model_validate(
        {
            "tierId": "t1",
            "tierName": "T1",
            "monthlyCostLimit": "1.0",
            "dailyCostLimit": "1.0",
            "periodType": period_type,
            "actionOnLimit": "block",
            "enabled": True,
            "createdAt": "2025-01-01T00:00:00Z",
            "updatedAt": "2025-01-01T00:00:00Z",
            "createdBy": "admin",
        }
    )


async def _check(storage, tier: QuotaTier):
    user = User(user_id=USER_ID, email="t@example.com", name="T", roles=["Student"])
    resolver = Mock(spec=QuotaResolver)
    resolver.resolve_user_quota = AsyncMock(
        return_value=ResolvedQuota(user_id=USER_ID, tier=tier, matched_by="default_tier")
    )
    recorder = Mock(spec=QuotaEventRecorder)
    recorder.record_block = AsyncMock()
    recorder.record_warning_if_needed = AsyncMock()
    aggregator = CostAggregator()
    aggregator.storage = storage
    checker = QuotaChecker(resolver=resolver, cost_aggregator=aggregator, event_recorder=recorder)
    return await checker.check_quota(user)


@pytest.mark.asyncio
@pytest.mark.parametrize("stored_period", ["monthly", "daily"])
async def test_recorded_spend_reaches_the_quota_check(storage, sample_metadata, monkeypatch, stored_period):
    monkeypatch.setattr("apis.shared.storage.get_metadata_storage", lambda: storage)
    now = datetime.now(timezone.utc).isoformat()
    metadata = MessageMetadata.model_validate(sample_metadata(cost=5.0, timestamp=now))
    await _update_cost_summary_async(USER_ID, now, metadata)

    result = await _check(storage, _stored_tier(stored_period))

    assert float(result.current_usage) == pytest.approx(5.0)
    assert float(result.quota_limit) == pytest.approx(1.0)
    assert result.allowed is False


def test_a_tier_stored_as_daily_is_read_as_monthly():
    tier = _stored_tier("daily")

    assert tier.period_type == "monthly"
    assert "dailyCostLimit" not in tier.model_dump(by_alias=True)


def test_admin_cannot_create_or_switch_to_a_daily_tier():
    with pytest.raises(ValidationError):
        QuotaTierCreate(tierId="t", tierName="T", monthlyCostLimit=5.0, periodType="daily")
    with pytest.raises(ValidationError):
        QuotaTierUpdate(periodType="daily")
