"""One month's spend per Agent (docs/specs/turn-spend-guard-and-admin-cost-views.md §5.2).

Pure: ledger rows and Agent labels in, table rows out. The per-turn figures come
from ``ledger_kpis.group_kpis``, the one place a ledger KPI is computed.

The rows always add up to the ledger's total for the month:

* every Agent that still exists and a user can see is a row of its own, the
  largest ``limit`` of them;
* the Agents past ``limit`` are one ``other`` row;
* deleted Agents are one ``deleted`` row. They have no name left to show, and
  one row each would push Agents that still exist past ``limit``. A deleted
  hidden Agent is in it too, since the record that said it was hidden is gone;
* hidden Agents (a project's harness, a personal assistant's copy) are one
  ``hidden`` row, because no surface lists them by name;
* what ran under no Agent is the ``no_agent`` row: the fleet's counters less
  every Agent's. It holds API-key, voice and side calls as well as plain chat
  turns, so a figure per turn over it would be wrong and is not given. Its waste
  in dollars is, on every row, because that is where most of it can be.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List, Literal, Mapping, Optional, Sequence, Tuple

from apis.shared.assistants.service import is_hidden_agent
from apis.shared.costs import ledger_kpis
from apis.shared.costs.ledger_reader import group_rows, totals

RowKind = Literal["agent", "deleted", "unresolved", "other", "hidden", "no_agent"]

#: The counters a table row shows, all on both ``LEDGER#AGENT`` and ``LEDGER#VERSION``.
COUNTERS = ("calls", "turns", "cost", "wastedUsd", "toolCalls", "toolErrors")

_NOT_GIVEN: Dict[str, Any] = {"value": None, "n": 0}

Row = Mapping[str, Any]


def _counters(rows: Sequence[Row]) -> Dict[str, float]:
    summed = totals(rows)
    return {name: summed.get(name, 0.0) for name in COUNTERS}


def _less(fleet: Mapping[str, float], agents: Mapping[str, float]) -> Dict[str, float]:
    """What the Agents don't account for, floored at zero (a backfill can cover one family first)."""
    return {name: round(max(0.0, fleet[name] - agents[name]), 10) for name in COUNTERS}


def _daily(rows: Sequence[Row]) -> List[Dict[str, Any]]:
    by_day = group_rows(rows, lambda r: str(r.get("date") or ""))
    points = []
    for day in sorted(by_day):
        summed = _counters(by_day[day])
        points.append({"date": day, "cost": summed["cost"], "turns": int(summed["turns"])})
    return points


def _daily_less(fleet: Sequence[Row], agents: Sequence[Row]) -> List[Dict[str, Any]]:
    agent_days = group_rows(agents, lambda r: str(r.get("date") or ""))
    fleet_days = group_rows(fleet, lambda r: str(r.get("date") or ""))
    points = []
    for day in sorted(fleet_days):
        left = _less(_counters(fleet_days[day]), _counters(agent_days.get(day, [])))
        points.append({"date": day, "cost": left["cost"], "turns": int(left["turns"])})
    return points


def _table_row(
    kind: RowKind,
    counters: Mapping[str, float],
    daily: List[Dict[str, Any]],
    total_cost: float,
    **labels: Any,
) -> Dict[str, Any]:
    kpis = ledger_kpis.group_kpis(counters)
    if kind == "no_agent":
        kpis = {**kpis, "costPerTurn": _NOT_GIVEN, "wastePerTurn": _NOT_GIVEN}
    return {
        "kind": kind,
        "turns": int(counters["turns"]),
        "calls": int(counters["calls"]),
        "cost": counters["cost"],
        "wastedUsd": counters["wastedUsd"],
        "costShare": counters["cost"] / total_cost if total_cost > 0 else None,
        "kpis": kpis,
        "daily": daily,
        **labels,
    }


def agent_spend_table(
    agent_rows: Sequence[Row],
    version_rows: Sequence[Row],
    labels: Optional[Mapping[str, Mapping[str, Any]]],
    *,
    limit: int,
) -> Dict[str, Any]:
    """``{"totalCost", "rows"}``: Agents by cost, then the grouped rows.

    ``labels`` is the Agent records by id. An id missing from it is a deleted
    Agent, counted in the ``deleted`` row. ``None`` means the lookup failed: every Agent is then ``unresolved``
    and shows its id, because nothing can say which were deleted or hidden.
    """
    by_agent = group_rows(agent_rows, lambda r: str(r.get("agentId") or "unknown"))
    hidden: List[Row] = []
    deleted: List[Row] = []
    visible: List[Dict[str, Any]] = []
    for agent_id, rows in by_agent.items():
        label = labels.get(agent_id) if labels is not None else None
        if label and is_hidden_agent(SimpleNamespace(kind=label.get("kind"))):
            hidden.extend(rows)
            continue
        if labels is not None and not label:
            deleted.extend(rows)
            continue
        kind: RowKind = "unresolved" if labels is None else "agent"
        visible.append({
            "kind": kind,
            "id": agent_id,
            "label": label or {},
            "rows": rows,
            "counters": _counters(rows),
        })
    visible.sort(key=lambda a: (-a["counters"]["cost"], a["id"]))

    agents_total = _counters(agent_rows)
    no_agent = _less(_counters(version_rows), agents_total)
    total_cost = round(agents_total["cost"] + no_agent["cost"], 10)

    table = [
        _table_row(
            a["kind"], a["counters"], _daily(a["rows"]), total_cost,
            agentId=a["id"], name=a["label"].get("name"), ownerName=a["label"].get("ownerName"), agents=1,
        )
        for a in visible[:limit]
    ]
    rest = visible[limit:]
    if rest:
        rest_rows = [r for a in rest for r in a["rows"]]
        table.append(_table_row("other", _counters(rest_rows), _daily(rest_rows), total_cost, agents=len(rest)))
    groups: List[Tuple[RowKind, List[Row]]] = [("deleted", deleted), ("hidden", hidden)]
    for group, rows in groups:
        if rows:
            count = len({str(r.get("agentId")) for r in rows})
            table.append(_table_row(group, _counters(rows), _daily(rows), total_cost, agents=count))
    if no_agent["calls"] > 0 or no_agent["cost"] > 0:
        table.append(_table_row("no_agent", no_agent, _daily_less(version_rows, agent_rows), total_cost, agents=0))
    return {"totalCost": total_cost, "rows": table}
