"""The server's half of the data-handling notice (apis/shared/model_notices/gate.py)."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from apis.shared.model_notices import ModelNoticeAcknowledgement, model_notice_message, unconfirmed_model_notice
from apis.shared.models.models import ManagedModel


def _row(model_id: str, **kw) -> ManagedModel:
    return ManagedModel(
        id=f"row-{model_id}", modelId=model_id, modelName="Some Model", provider="bedrock",
        providerName="Anthropic", inputModalities=["TEXT"], outputModalities=["TEXT"],
        maxInputTokens=200_000, enabled=True, inputPricePerMillionTokens=1.0,
        outputPricePerMillionTokens=5.0, createdAt=datetime(2026, 12, 13),
        updatedAt=datetime(2026, 12, 13), **kw,
    )


REVIEW = _row("us.anthropic.claude-haiku-5-5", dataHandling="provider_review")
STANDARD = _row("us.anthropic.claude-haiku-5-5")


def _repo(acks=None, *, enabled=True, fails=False) -> MagicMock:
    repo = MagicMock()
    repo.enabled = enabled
    repo.get = AsyncMock(side_effect=RuntimeError("down") if fails else None, return_value=acks or {})
    return repo


@pytest.mark.asyncio
@pytest.mark.parametrize("model", [None, STANDARD])
async def test_a_standard_or_unknown_model_does_no_io(model):
    repo = _repo()
    assert await unconfirmed_model_notice("u-1", model, repository=repo) is None
    repo.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_unconfirmed_is_required():
    required = await unconfirmed_model_notice("u-1", REVIEW, repository=_repo())
    assert required is not None
    assert required.notice_digest == REVIEW.data_handling_notice_digest
    assert required.metadata()["error_kind"] == "model_notice_required"


@pytest.mark.asyncio
async def test_confirmed_at_the_current_digest_passes():
    ack = ModelNoticeAcknowledgement(acknowledged_at="t", notice_digest=REVIEW.data_handling_notice_digest)
    assert await unconfirmed_model_notice("u-1", REVIEW, repository=_repo({REVIEW.model_id: ack})) is None


@pytest.mark.asyncio
async def test_a_reworded_notice_asks_again():
    ack = ModelNoticeAcknowledgement(acknowledged_at="t", notice_digest=REVIEW.data_handling_notice_digest)
    reworded = _row(REVIEW.model_id, dataHandling="provider_review", dataHandlingNotice="New words.")
    assert await unconfirmed_model_notice("u-1", reworded, repository=_repo({REVIEW.model_id: ack})) is not None


@pytest.mark.asyncio
async def test_a_covered_model_is_gated_whatever_its_row_says():
    fable = _row("global.anthropic.claude-fable-5-2")
    assert await unconfirmed_model_notice("u-1", fable, repository=_repo()) is not None


@pytest.mark.asyncio
async def test_an_unreadable_store_asks_again():
    assert await unconfirmed_model_notice("u-1", REVIEW, repository=_repo(fails=True)) is not None


@pytest.mark.asyncio
async def test_no_table_means_no_gate():
    assert await unconfirmed_model_notice("u-1", REVIEW, repository=_repo(enabled=False)) is None


def test_the_message_quotes_every_line_of_the_notice():
    required = MagicMock(model_name="Some Model", notice_text="Line one.\n\nLine two.")
    text = model_notice_message(required, via_agent=True)
    assert "This conversation runs on **Some Model**" in text
    assert "> Line one.\n>\n> Line two." in text
