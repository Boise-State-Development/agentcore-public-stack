"""``scripts/seed_personal_assistant_blueprints.py``: committed behaviour, deployment overlay, idempotent seeding."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "seed_personal_assistant_blueprints.py"
_spec = importlib.util.spec_from_file_location("seed_pa_blueprints", _SCRIPT)
assert _spec and _spec.loader
mod = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = mod  # dataclasses look their module up
_spec.loader.exec_module(mod)

MODEL = "us.anthropic.claude-haiku-5-5"


@pytest.mark.parametrize("persona", mod.PERSONAS)
def test_every_seed_is_a_valid_blueprint(persona: str) -> None:
    content = mod.build_content(persona, {}, MODEL)
    assert content.instructions.strip() and content.about_prompt and content.description
    assert [s.role for s in content.schedules] == ["brief", "watch"]
    watch = content.schedules[1]
    assert watch.cadence == "interval" and watch.active_hours is not None
    for s in content.schedules:
        # DynamoDB stores 0.10 as 0.1, and a draft that differs from its stored copy is never a no-op.
        assert str(s.max_cost_per_day) == str(s.max_cost_per_day.normalize())
    total = sum(s.max_cost_per_day for s in content.schedules)
    assert total == pytest.approx(0.25)
    assert content.memory_template == "chief-of-staff"


@pytest.mark.parametrize("persona", mod.PERSONAS)
def test_seeds_name_no_institution_and_carry_no_deployment_data(persona: str) -> None:
    raw = (mod.SEED_DIR / f"{persona}.json").read_text()
    for word in ("Boise", "Bronco", "myBoiseState", "Canvas", "Gmail", "@"):
        assert word not in raw, word
    assert not set(json.loads(raw)) & (mod.DEPLOYMENT_KEYS | {"modelId"})


def test_the_three_share_one_core_and_differ_in_focus() -> None:
    texts = {p: mod.build_content(p, {}, MODEL).instructions for p in mod.PERSONAS}
    core = "## Ask before acting"
    assert all(core in t for t in texts.values())
    assert len(set(texts.values())) == 3


def test_the_deployment_file_supplies_tools_loop_sources_and_roles(tmp_path: Path) -> None:
    path = tmp_path / "d.json"
    path.write_text(json.dumps({
        "modelId": MODEL,
        "personas": {"faculty": {
            "tools": {"recommended": ["mail"]},
            "loopSources": [{"source": "mail", "readTool": "mail::get_thread"}],
            "roles": ["faculty_role"],
        }},
    }))
    deployment = mod.load_deployment(path)
    faculty = mod.build_content("faculty", deployment, None)
    assert faculty.tools.recommended == ["mail"] and faculty.loop_sources[0].read_tool == "mail::get_thread"
    assert mod.roles_for("faculty", deployment) == ["faculty_role"]
    staff = mod.build_content("staff", deployment, "other-model")
    assert staff.model_id == "other-model" and staff.tools.recommended == [] and mod.roles_for("staff", deployment) is None


@pytest.mark.parametrize("bad", [{"personas": {"dean": {}}}, {"personas": {"staff": {"instructions": "x"}}}])
def test_a_deployment_file_cannot_rewrite_behaviour(tmp_path: Path, bad: Dict[str, Any]) -> None:
    path = tmp_path / "d.json"
    path.write_text(json.dumps(bad))
    with pytest.raises(ValueError):
        mod.load_deployment(path)


def test_a_model_is_required() -> None:
    with pytest.raises(ValueError, match="no model"):
        mod.build_content("staff", {}, None)


# ── seed_one against a fake service ──────────────────────────────────────────


class FakeService:
    def __init__(self, blocking: bool = False) -> None:
        self.store: Dict[str, Any] = {}
        self.live: Dict[str, Any] = {}
        self.blocking = blocking
        self.calls: List[str] = []
        self._n = 0

    def _bp(self, bid: str) -> Any:
        return self.store[bid]

    def _detail(self, bid: str) -> Any:
        bp = self._bp(bid)
        issues = [SimpleNamespace(field="tools", message="unknown tool", blocking=True)] if self.blocking else []
        changed = self.live.get(bid) != bp.draft.canonical()
        return SimpleNamespace(blueprint=bp, issues=issues, has_unpublished_changes=changed)

    async def list(self) -> Any:
        return SimpleNamespace(blueprints=list(self.store.values()))

    async def get(self, bid: str) -> Any:
        return self._detail(bid)

    async def create(self, content: Any, actor: Any) -> Any:
        self.calls.append("create")
        self._n += 1
        bid = f"bp-{self._n:012d}"
        self.store[bid] = SimpleNamespace(
            blueprint_id=bid, name=content.name, draft=content, updated_at="t0", latest_version=0, roles=[]
        )
        return self._detail(bid)

    async def save_draft(self, bid: str, content: Any, actor: Any) -> Any:
        bp = self._bp(bid)
        if bp.draft.canonical() != content.canonical():
            self.calls.append("save")
            bp.draft, bp.updated_at = content, bp.updated_at + "'"
        return self._detail(bid)

    async def publish(self, bid: str, actor: Any) -> Any:
        self.calls.append("publish")
        bp = self._bp(bid)
        bp.latest_version += 1
        self.live[bid] = bp.draft.canonical()
        return self._detail(bid)

    async def set_roles(self, bid: str, roles: Any, actor: Any) -> Any:
        self.calls.append("roles")
        self._bp(bid).roles = list(roles)
        return self._detail(bid)


def _seed(service: FakeService, content: Any, *, roles: Optional[List[str]] = None, publish: bool = True) -> Any:
    return asyncio.run(
        mod.seed_one(service, "staff", content, roles=roles, publish=publish, blueprint_id=None, actor=object())
    )


def test_seeding_twice_creates_publishes_and_assigns_once() -> None:
    service = FakeService()
    content = mod.build_content("staff", {}, MODEL)
    first = _seed(service, content, roles=["r1"])
    assert first.steps == ["created", "published v1", "roles set to ['r1']"] and not first.blocking
    second = _seed(service, content, roles=["r1"])
    assert second.steps == ["draft unchanged", "v1 is current", "roles unchanged"]
    assert service.calls == ["create", "publish", "roles"]


def test_a_changed_seed_saves_and_publishes_a_new_version() -> None:
    service = FakeService()
    _seed(service, mod.build_content("staff", {}, MODEL))
    out = _seed(service, mod.build_content("staff", {}, "another-model"))
    assert out.steps == ["draft saved", "published v2"]


def test_a_blocking_finding_stops_publish_and_assignment() -> None:
    service = FakeService(blocking=True)
    out = _seed(service, mod.build_content("staff", {}, MODEL), roles=["r1"])
    assert out.steps == ["created"] and out.blocking == ["tools: unknown tool"]
    assert service.calls == ["create"]


def test_roles_wait_for_a_published_version() -> None:
    service = FakeService()
    out = _seed(service, mod.build_content("staff", {}, MODEL), roles=["r1"], publish=False)
    assert out.blocking == ["roles: publish before assigning roles"] and "roles" not in service.calls


def test_two_blueprints_with_the_seed_name_are_refused() -> None:
    service = FakeService()
    content = mod.build_content("staff", {}, MODEL)
    asyncio.run(service.create(content, None))
    asyncio.run(service.create(content, None))
    out = _seed(service, content)
    assert out.blocking and "--blueprint-id" in out.blocking[0]
