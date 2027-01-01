"""Spend per Agent for one month (docs/specs/turn-spend-guard-and-admin-cost-views.md §5.2).

    GET /admin/costs/agents?period=YYYY-MM

Scope ``admin.costs``, read-only, and **404 while ``RELEASE_LEDGER_ENABLED`` is
off, with auth checked first**: it reads the ledger's rollups. It is not one of
the ``/costs/ledger`` routes because those carry ids and numbers only
(release-ledger spec D7), and an Agent's name and its owner's are neither.

Two ledger queries and one batched key read of the Agents named in them, never
a scan. Nothing here is on the turn path.
"""

from __future__ import annotations

import asyncio
import calendar
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from apis.shared.assistants.listing_repository import batch_get_agent_labels
from apis.shared.auth import User, require_admin_scope
from apis.shared.costs.ledger_reader import LedgerStore, today_utc
from apis.shared.feature_flags import release_ledger_enabled

from .agent_spend import RowKind, agent_spend_table
from .ledger_models import LedgerKpi
from .ledger_routes import get_ledger_store

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/costs", tags=["admin-costs"])

require_costs_admin = require_admin_scope("admin.costs")


async def require_agent_spend_admin(user: User = Depends(require_costs_admin)) -> User:
    """``admin.costs``, then the flag: auth fails first, so the 404 never hides a 401/403."""
    if not release_ledger_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    return user


class _Model(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class AgentSpendDay(_Model):
    date: str
    cost: float
    turns: int


class AgentSpendRow(_Model):
    kind: RowKind
    agent_id: Optional[str] = Field(None, alias="agentId")
    name: Optional[str] = None
    owner_name: Optional[str] = Field(None, alias="ownerName")
    #: How many Agents the row covers: 1, a grouped row's count, or 0 for ``no_agent``.
    agents: int = 1
    turns: int
    calls: int
    cost: float
    #: Dollars, on every row; ``kpis.wastePerTurn`` is absent where turns are not the right denominator.
    wasted_usd: float = Field(0.0, alias="wastedUsd")
    cost_share: Optional[float] = Field(None, alias="costShare")
    kpis: Dict[str, LedgerKpi] = Field(default_factory=dict)
    daily: List[AgentSpendDay] = Field(default_factory=list)


class AgentSpendResponse(_Model):
    period: str
    total_cost: float = Field(..., alias="totalCost")
    #: False when the Agents table could not be read: rows show ids, and hidden Agents are not grouped.
    names_resolved: bool = Field(True, alias="namesResolved")
    rows: List[AgentSpendRow] = Field(default_factory=list)


async def _labels(agent_ids: List[str]) -> Optional[Dict[str, Dict[str, Any]]]:
    try:
        return await asyncio.to_thread(batch_get_agent_labels, agent_ids)
    except Exception:
        logger.warning("Agent spend: Agent names unreadable, showing ids", exc_info=True)
        return None


@router.get("/agents", response_model=AgentSpendResponse, response_model_by_alias=True)
async def get_agent_spend(
    period: Optional[str] = Query(
        None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="Month (YYYY-MM, UTC), defaults to the current one",
    ),
    limit: int = Query(100, ge=1, le=200, description="Existing Agents with a row of their own, largest first"),
    _: User = Depends(require_agent_spend_admin),
    store: LedgerStore = Depends(get_ledger_store),
) -> AgentSpendResponse:
    """Every Agent's cost, turns, waste and tool errors for a month, adding up to the ledger's total."""
    month = period or today_utc().strftime("%Y-%m")
    year, number = int(month[:4]), int(month[5:])
    if year < 1:
        raise HTTPException(status_code=400, detail="Invalid period")
    start, end = f"{month}-01", f"{month}-{calendar.monthrange(year, number)[1]:02d}"
    try:
        agent_rows, version_rows = await asyncio.gather(
            asyncio.to_thread(store.family_rows, "AGENT", start, end),
            asyncio.to_thread(store.version_rows, start, end),
        )
    except Exception:
        logger.error("Agent spend: ledger read failed", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to retrieve spend by Agent")

    labels = await _labels(sorted({str(r["agentId"]) for r in agent_rows if r.get("agentId")}))
    table = agent_spend_table(agent_rows, version_rows, labels, limit=limit)
    return AgentSpendResponse.model_validate({"period": month, "namesResolved": labels is not None, **table})
