"""PA.8's simulated users: roles, setup request, the committed timelines and the dev blueprint file."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))


def _load(name: str, file: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / file)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


personas = _load("pa8_personas_mod", "pa8_personas.py")
world_script = _load("eval_world_mod_pa8", "eval_world.py")
seed = _load("seed_pa_blueprints_pa8", "seed_personal_assistant_blueprints.py")

DEPLOYMENT = personas.FIXTURES / "blueprints.dev.json"
RELATIVE = re.compile(r"^@D(-?\d+) (\d{2}):(\d{2})$")


@pytest.mark.parametrize("key", sorted(personas.PERSONAS))
def test_the_role_grants_the_world_and_the_model_only(key: str) -> None:
    persona = personas.PERSONAS[key]
    role = personas.build_role(persona, "model-x")
    assert role.granted_tools == sorted(world_script.SOURCES) == sorted(personas.SOURCES)
    assert role.granted_models == ["model-x"] and role.granted_skills == []
    assert role.jwt_role_mappings == [persona.group]
    assert persona.email.endswith("@example.invalid")


@pytest.mark.parametrize("key", sorted(personas.PERSONAS))
def test_the_setup_request_is_a_valid_assistant_setup(key: str) -> None:
    from apis.shared.personal_assistants.models import AssistantSetupRequest

    body = personas.setup_request(personas.PERSONAS[key], "bp-0123456789ab")
    request = AssistantSetupRequest.model_validate(body)
    assert request.sources == list(personas.SOURCES) and request.brief.hour_local == 7
    assert request.timezone == "America/Boise"


@pytest.mark.parametrize("key", sorted(personas.PERSONAS))
def test_the_timeline_is_a_synthetic_week_with_truth(key: str) -> None:
    persona = personas.PERSONAS[key]
    world = json.loads(persona.world_file.read_text())
    items = world_script.world_items(world, "sub", date(2026, 12, 14), personas.TIMEZONE)
    assert 25 <= len(items) - 1 <= 40
    me = world["profile"]["email"]
    for thread in world["threads"]:
        truth = thread["truth"]
        assert truth["kind"] in {"owes_reply", "owes_task", "owed_to_user", "fyi"} and "handledAt" in truth
        mine = [m["at"] for m in thread["messages"] if m["from"] == me]
        others = [m["at"] for m in thread["messages"] if m["from"] != me]
        if truth["kind"] == "owes_reply":
            # Handled exactly when the user's reply appears, so the world and its truth agree.
            assert truth["handledAt"] == (mine[-1] if mine else None), thread["id"]
        if truth["kind"] == "owed_to_user":
            assert truth["handledAt"] == others[-1], thread["id"]
    for task in world["tasks"]:
        assert task["truth"]["handledAt"] == task.get("completedAt"), task["id"]
    for value in re.findall(r'"(@D[^"]*)"', persona.world_file.read_text()):
        match = RELATIVE.match(value)
        assert match and -7 <= int(match.group(1)) <= 6, value


def test_each_week_has_items_handled_early_late_and_never() -> None:
    for persona in personas.PERSONAS.values():
        world = json.loads(persona.world_file.read_text())
        truths = [t["truth"] for t in world["threads"]] + [k["truth"] for k in world["tasks"]]
        handled = [t for t in truths if t["kind"] != "fyi" and t["handledAt"]]
        open_ = [t for t in truths if t["kind"] != "fyi" and not t["handledAt"]]
        fyi = [t for t in truths if t["kind"] == "fyi"]
        # A stale reminder needs something handled to remind about; a useful one needs something open.
        assert len(handled) >= 8 and len(open_) >= 3 and len(fyi) >= 2


def test_the_dev_blueprint_file_matches_the_personas_and_the_world() -> None:
    deployment = seed.load_deployment(DEPLOYMENT)
    for key, persona in personas.PERSONAS.items():
        content = seed.build_content(key, deployment, None)
        assert seed.roles_for(key, deployment) == [persona.role_id]
        assert set(content.tools.recommended) == set(personas.SOURCES)
        for loop in content.loop_sources:
            server, _, tool = loop.read_tool.partition("::")
            assert tool in world_script.SOURCES[server]["reads"]
    staff = seed.build_content("staff", deployment, None)
    assert staff.model_id == personas.DEFAULT_MODEL and staff.loop_sources


# --------------------------------------------------------------------------
# The simulator's scripts (§14.3)
# --------------------------------------------------------------------------


def _world_items(key: str) -> dict:
    world = json.loads(personas.PERSONAS[key].world_file.read_text())
    return {i["id"]: i for kind in ("threads", "tasks") for i in world[kind]}


@pytest.mark.parametrize("key", sorted(personas.PERSONAS))
def test_a_scripted_done_is_the_world_truth_handled_outside(key: str) -> None:
    """Done says the user handled it where the world can't see; the world's truth says when."""
    script = json.loads(personas.PERSONAS[key].script_file.read_text())
    items = _world_items(key)
    done = {e["item"]: e["at"] for e in script["done"]}
    assert done, "each week marks something done outside the world"
    for ref, at in done.items():
        assert RELATIVE.match(at), at
        truth = items[ref]["truth"]
        assert truth["kind"] in ("owes_reply", "owes_task")
        assert truth["handledAt"] is None, f"{ref}: handled in the world already, so Done would be noise"
        assert truth["handledOutside"] == at
    outside = {ref for ref, item in items.items() if "handledOutside" in item["truth"]}
    assert outside == set(done), "a handledOutside with no Done would never reach the assistant"


@pytest.mark.parametrize("key", sorted(personas.PERSONAS))
def test_a_scripted_reply_is_a_short_line_in_the_week(key: str) -> None:
    script = json.loads(personas.PERSONAS[key].script_file.read_text())
    assert script["replies"]
    for entry in script["replies"]:
        match = RELATIVE.match(entry["at"])
        assert match and 0 <= int(match.group(1)) <= 6
        assert 0 < len(entry["text"]) <= 300


def test_the_simulation_row_resolves_the_week() -> None:
    persona = personas.PERSONAS["faculty"]
    script = json.loads(persona.script_file.read_text())
    row = personas.simulation_row("pfx", persona, "sub-1", date(2026, 12, 14), script)
    assert (row["PK"], row["SK"]) == ("SIM", "PERSONA#faculty")
    assert row["credentialsParameter"] == "/pfx/pa8-faculty/credentials"
    # Day 0 to the end of day 6 in Boise (UTC-7 in December).
    assert row["from"] == "2026-12-14T07:00:00Z" and row["until"] == "2026-12-21T07:00:00Z"
    assert row["script"]["done"][0] == {"item": "k-f-06", "at": "2026-12-18T19:00:00Z"}
    assert all(r["at"].endswith("Z") for r in row["script"]["replies"])
    assert row["enabled"] is True and row["sub"] == "sub-1"
