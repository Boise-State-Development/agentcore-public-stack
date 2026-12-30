"""``GET /admin/costs/agents``: one month's spend per Agent.

Pinned here: auth before the flag; the rows add up to the ledger's total; a
project harness and a personal assistant's copy never appear by name or id; a
deleted Agents are one row and never crowd out existing ones; a failed name lookup degrades to ids; and names come
back through the real batched read.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Dict, List

import boto3
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from moto import mock_aws

from apis.app_api.admin.costs import agent_spend_routes, ledger_routes
from apis.shared.assistants.listing_repository import batch_get_agent_labels
from tests.conftest import override_admin_auth

PATH = "/costs/agents"
LABELS = {
    "a-big": {"name": "Rubric Builder", "ownerName": "Owner One"},
    "a-small": {"name": "Course Planner", "ownerName": "Owner Two"},
    "a-harness": {"name": "Secret project", "ownerName": "Owner One", "kind": "project"},
    "a-personal": {"name": "Private copy", "ownerName": "Owner Two", "kind": "personal"},
}


def _row(day: str, agent_id: str | None = None, **counters: Any) -> Dict[str, Any]:
    row: Dict[str, Any] = {"date": day, "appVersion": "1.0.0", "build": "b"}
    if agent_id:
        row["agentId"] = agent_id
    return {**row, **{k: Decimal(str(v)) for k, v in counters.items()}}


AGENT_ROWS = [
    _row("2026-11-01", "a-big", calls=60, turns=30, cost="3.00", wastedUsd="0.30", toolCalls=40, toolErrors=4),
    _row("2026-11-02", "a-big", calls=20, turns=10, cost="1.00", toolCalls=0),
    _row("2026-11-01", "a-small", calls=4, turns=2, cost="0.50", toolCalls=2, toolErrors=1),
    _row("2026-11-02", "a-gone", calls=2, turns=1, cost="0.15"),
    _row("2026-11-01", "a-gone-too", calls=1, turns=1, cost="0.10"),
    _row("2026-11-01", "a-harness", calls=5, turns=5, cost="1.00"),
    _row("2026-11-02", "a-personal", calls=5, turns=5, cost="0.75"),
]
VERSION_ROWS = [
    _row("2026-11-01", calls=100, turns=50, cost="6.50", wastedUsd="0.40", toolCalls=60, toolErrors=6),
    _row("2026-11-02", calls=50, turns=20, cost="3.50"),
]


class FakeStore:
    ranges: List[Any] = []

    def family_rows(self, family, start, end):
        assert family == "AGENT"
        FakeStore.ranges.append((start, end))
        return [r for r in AGENT_ROWS if start <= r["date"] <= end]

    def version_rows(self, start, end):
        return [r for r in VERSION_ROWS if start <= r["date"] <= end]


def _client(*, authorize: bool = True, deny: bool = False) -> TestClient:
    app = FastAPI()
    app.include_router(agent_spend_routes.router)
    if authorize:
        def impl():
            if deny:
                raise HTTPException(status_code=403, detail="Access denied.")
            return SimpleNamespace(user_id="admin", email="a@x", roles=["system_admin"])

        override_admin_auth(app, impl)
    app.dependency_overrides[ledger_routes.get_ledger_store] = FakeStore
    return TestClient(app)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("RELEASE_LEDGER_ENABLED", "true")
    monkeypatch.setattr(
        agent_spend_routes, "batch_get_agent_labels", lambda ids: {i: LABELS[i] for i in ids if i in LABELS}
    )
    FakeStore.ranges = []


def _get(**params: Any) -> Dict[str, Any]:
    response = _client().get(PATH, params={"period": "2026-11", **params})
    assert response.status_code == 200, response.text
    return response.json()


def _by_kind(body: Dict[str, Any], kind: str) -> Dict[str, Any]:
    (row,) = [r for r in body["rows"] if r["kind"] == kind]
    return row


@pytest.mark.parametrize("flag", ["true", "false"])
def test_auth_is_checked_before_the_flag(monkeypatch, flag):
    monkeypatch.setenv("RELEASE_LEDGER_ENABLED", flag)
    assert _client(authorize=False).get(PATH).status_code == 401
    assert _client(deny=True).get(PATH).status_code == 403


def test_it_404s_while_the_ledger_is_off(monkeypatch):
    monkeypatch.setenv("RELEASE_LEDGER_ENABLED", "")
    assert _client().get(PATH).status_code == 404


@pytest.mark.parametrize("period", ["2026-13", "2026-00", "2026", "0000-01"])
def test_a_bad_period_is_refused(period):
    assert _client().get(PATH, params={"period": period}).status_code in (400, 422)


def test_the_month_is_read_to_its_last_day():
    _get(period="2028-02")
    assert FakeStore.ranges == [("2028-02-01", "2028-02-29")]


@pytest.mark.parametrize("limit", [1, 2, 100])
def test_the_rows_add_up_to_the_ledger_total(limit):
    body = _get(limit=limit)
    assert body["totalCost"] == pytest.approx(10.0)
    assert sum(r["cost"] for r in body["rows"]) == pytest.approx(10.0)
    assert sum(r["costShare"] for r in body["rows"]) == pytest.approx(1.0)
    assert sum(r["wastedUsd"] for r in body["rows"]) == pytest.approx(0.40)
    assert sum(r["turns"] for r in body["rows"]) == 70
    for row in body["rows"]:
        assert sum(d["cost"] for d in row["daily"]) == pytest.approx(row["cost"])


def test_agents_are_named_and_ranked_by_cost():
    body = _get()
    assert [(r["kind"], r["name"]) for r in body["rows"]] == [
        ("agent", "Rubric Builder"), ("agent", "Course Planner"), ("deleted", None), ("hidden", None),
        ("no_agent", None),
    ]
    big = body["rows"][0]
    assert big["ownerName"] == "Owner One" and big["turns"] == 40
    assert big["kpis"]["costPerTurn"] == {"value": pytest.approx(0.1), "n": 40}
    assert big["kpis"]["wastePerTurn"]["value"] == pytest.approx(0.0075)
    assert big["kpis"]["toolErrorRate"]["value"] == pytest.approx(0.1)
    # Two tool calls is under the floor: no rate, never 50%.
    assert body["rows"][1]["kpis"]["toolErrorRate"] == {"value": None, "n": 2}


def test_deleted_agents_are_one_row_and_take_no_place_under_the_limit(monkeypatch):
    # The deleted Agent outspends every other one, and still doesn't take the only place.
    monkeypatch.setattr(
        agent_spend_routes, "batch_get_agent_labels",
        lambda ids: {i: LABELS[i] for i in ids if i in LABELS and i != "a-big"},
    )
    body = _get(limit=1)
    assert [r["kind"] for r in body["rows"]] == ["agent", "deleted", "hidden", "no_agent"]
    assert body["rows"][0]["name"] == "Course Planner"
    deleted = _by_kind(body, "deleted")
    assert (deleted["agents"], deleted["agentId"], deleted["cost"]) == (3, None, pytest.approx(4.25))


def test_hidden_agents_are_one_row_with_no_name_or_id():
    response = _client().get(PATH, params={"period": "2026-11"})
    for secret in ("Secret project", "Private copy", "a-harness", "a-personal"):
        assert secret not in response.text
    hidden = _by_kind(response.json(), "hidden")
    assert (hidden["agents"], hidden["turns"], hidden["cost"]) == (2, 10, 1.75)


def test_no_agent_is_the_remainder_with_its_waste_but_nothing_per_turn():
    row = _by_kind(_get(), "no_agent")
    assert row["cost"] == pytest.approx(3.5) and row["turns"] == 16
    assert row["kpis"]["costPerTurn"]["value"] is None and row["kpis"]["wastePerTurn"]["value"] is None
    assert row["wastedUsd"] == pytest.approx(0.10)


def test_agents_past_the_limit_are_one_row():
    other = _by_kind(_get(limit=1), "other")
    assert other["agents"] == 1 and other["cost"] == pytest.approx(0.5)


def test_a_failed_name_lookup_shows_ids_and_says_so(monkeypatch):
    def boom(ids):
        raise RuntimeError("throttled")

    monkeypatch.setattr(agent_spend_routes, "batch_get_agent_labels", boom)
    body = _get()
    assert body["namesResolved"] is False
    assert {r["kind"] for r in body["rows"]} == {"unresolved", "no_agent"}
    assert body["rows"][0]["agentId"] == "a-big"


def test_a_month_with_no_rows_is_empty():
    body = _get(period="2025-01")
    assert body["rows"] == [] and body["totalCost"] == 0


def test_labels_come_from_a_batched_projected_read(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-west-2")
    monkeypatch.setenv("DYNAMODB_ASSISTANTS_TABLE_NAME", "assistants")
    with mock_aws():
        table = boto3.resource("dynamodb", region_name="us-west-2").create_table(
            TableName="assistants", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
        )
        with table.batch_writer() as batch:
            for i in range(120):
                batch.put_item(Item={
                    "PK": f"AST#a{i}", "SK": "METADATA", "assistantId": f"a{i}", "name": f"Agent {i}",
                    "ownerName": "Owner", "ownerId": "u1", "instructions": "private",
                    **({"kind": "project"} if i == 7 else {}),
                })
        labels = batch_get_agent_labels([f"a{i}" for i in range(120)] + ["a1", "missing"])
    assert len(labels) == 120 and "missing" not in labels
    assert labels["a1"] == {"name": "Agent 1", "ownerName": "Owner"}
    assert labels["a7"]["kind"] == "project"
