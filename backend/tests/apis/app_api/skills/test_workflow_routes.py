"""The saved-workflow routes, ``/workflows`` (``docs/specs/workflow-designer.md`` §9.2, PR-D.1).

What these pin, in order of what would hurt:

* auth runs before the flag, and every route 404s while it is off;
* the workflow check runs on the generic skill upload whatever the flag says;
* a carrying skill is never active on a turn by itself (opt-in, like every user skill);
* a no-op save writes nothing and leaves ``version`` alone; ``?validate=true`` writes nothing;
* ``fromRun`` fills the steps from the run's row, recording each Agent's published version;
* access is the skill's, and each Agent step is judged as the caller.
"""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace
from typing import Dict, List, Optional

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apis.app_api.skills import routes as my_skill_routes
from apis.app_api.workflows import agent_shares as workflow_agent_shares
from apis.app_api.workflows import routes as workflow_routes
from apis.shared.auth import get_current_user_from_session
from apis.shared.handoff.runs import WorkflowRun, WorkflowRunStep
from apis.shared.auth.models import User
from apis.shared.workflows import sharing as workflow_sharing
from apis.shared.workflows import sheet as workflow_sheet

BROKEN = b"---\ntitle: T\n---\n\n| step | kind | worker | reads |\n|---|---|---|---|\n| a | agent | AST-1 | a |\n"

DEFINITION = {
    "title": "Proposal review",
    "request": "Review this proposal",
    "steps": [
        {"name": "generalist", "agentId": "AST-gen", "agentVersion": 2},
        {"name": "fiscal", "agentId": "AST-fis", "reads": ["files", "request"], "request": "Check the budget"},
    ],
}


def _agent(name: str, *, published: Optional[int] = None, owner: str = "someone-else", model: Optional[str] = None):
    return SimpleNamespace(
        name=name,
        emoji="🤖",
        image_url=None,
        icon_key=None,
        owner_id=owner,
        listing=SimpleNamespace(published_version=published) if published is not None else None,
        model_settings=SimpleNamespace(model_id=model) if model else None,
    )


class World:
    """The agents each user can see, the skills shared with them, and the runs they own."""

    def __init__(self, repository) -> None:
        self.repository = repository
        self.agents: Dict[str, Dict[str, SimpleNamespace]] = {}
        self.shared: Dict[str, List[str]] = {}
        self.runs: Dict[str, WorkflowRun] = {}
        #: Agents by id as their owner reads them (``get_assistant``), their share rows, and the
        #: skills sharing each exposes: what ``agent_shares`` reads and writes.
        self.owned: Dict[str, SimpleNamespace] = {}
        self.agent_rows: Dict[str, Dict[str, str]] = {}
        self.exposed: Dict[str, List[str]] = {}
        self.widened: List[str] = []

    def own(self, agent_id: str, owner, *, visibility: str = "SHARED", name: str = "Mine", kind=None):
        """An Agent ``owner`` owns, which they can also open (``agent_lookup``)."""
        agent = SimpleNamespace(
            assistant_id=agent_id, owner_id=owner.user_id, visibility=visibility, name=name, emoji="🧭", kind=kind
        )
        self.owned[agent_id] = agent
        self.agents.setdefault(owner.user_id, {})[agent_id] = _agent(name, owner=owner.user_id)
        return agent

    async def get_assistant(self, assistant_id, owner_id):
        agent = self.owned.get(assistant_id)
        return agent if agent is not None and agent.owner_id == owner_id else None

    async def list_assistant_shares(self, assistant_id, owner_id):
        return [{"email": e, "permission": p} for e, p in self.agent_rows.get(assistant_id, {}).items()]

    async def share_assistant(self, assistant_id, owner_id, emails, permission="viewer"):
        rows = self.agent_rows.setdefault(assistant_id, {})
        for email in emails:
            rows[email] = permission
        return True

    async def update_assistant(self, assistant_id, owner_id, visibility=None, **_ignored):
        self.owned[assistant_id].visibility = visibility
        self.widened.append(assistant_id)
        return self.owned[assistant_id]

    async def skills_exposed(self, assistant):
        return [SimpleNamespace(label=label) for label in self.exposed.get(assistant.assistant_id, [])]

    async def accessible(self, user) -> List[str]:
        owned = [s.skill_id for s in await self.repository.list_skills_by_owner(user.user_id)]
        return owned + [s for s in self.shared.get(user.user_id, []) if s not in owned]

    async def agent_lookup(self, assistant_id, user_id, user_email=None):
        agent = self.agents.get(user_id, {}).get(assistant_id)
        return (agent, "viewer") if agent is not None else (None, None)

    def run_store(self):
        world = self

        class _Store:
            def get(self, user_id, run_id):
                run = world.runs.get(run_id)
                return run if run is not None and run.user_id == user_id else None

        return _Store()


@pytest.fixture(autouse=True)
def _fresh_share_store():
    """The share store holds a boto3 Table; each moto context needs its own."""
    workflow_sharing._reset_for_tests()
    yield
    workflow_sharing._reset_for_tests()


@pytest.fixture()
def world(user_skill_service, monkeypatch):
    w = World(user_skill_service.repository)

    async def step_model(agent):
        model = getattr(getattr(agent, "model_settings", None), "model_id", None)
        return (model, 3.0) if model else (None, None)

    for module in (workflow_routes, workflow_sheet):
        monkeypatch.setattr(module, "get_user_skill_service", lambda: user_skill_service)
        monkeypatch.setattr(module, "get_skill_catalog_repository", lambda: user_skill_service.repository)
        monkeypatch.setattr(module, "resolve_accessible_skill_ids", w.accessible)
        monkeypatch.setattr(module, "get_assistant_with_access_check", w.agent_lookup)
    monkeypatch.setattr(workflow_sheet, "step_model", step_model)
    monkeypatch.setattr(workflow_routes, "get_workflow_run_store", w.run_store)
    monkeypatch.setattr(my_skill_routes, "get_user_skill_service", lambda: user_skill_service)
    monkeypatch.setattr(workflow_agent_shares, "get_assistant", w.get_assistant)
    monkeypatch.setattr(workflow_agent_shares, "get_assistant_with_access_check", w.agent_lookup)
    monkeypatch.setattr(workflow_agent_shares, "list_assistant_shares", w.list_assistant_shares)
    monkeypatch.setattr(workflow_agent_shares, "share_assistant", w.share_assistant)
    monkeypatch.setattr(workflow_agent_shares, "update_assistant", w.update_assistant)
    monkeypatch.setattr(workflow_agent_shares, "skills_exposed_by_sharing", w.skills_exposed)
    return w


def _app(user=None) -> FastAPI:
    app = FastAPI()
    app.include_router(workflow_routes.router)
    app.include_router(my_skill_routes.router)
    if user is not None:
        app.dependency_overrides[get_current_user_from_session] = lambda: user
    return app


def _flags(monkeypatch, *, on: bool = True) -> None:
    monkeypatch.setenv("HANDOFFS_ENABLED", "true")
    monkeypatch.setenv("WORKFLOW_RUNS_ENABLED", "true")
    monkeypatch.setenv("WORKFLOWS_ENABLED", "true" if on else "")


@pytest.fixture()
def client(world, author_user, monkeypatch):
    _flags(monkeypatch)
    world.agents[author_user.user_id] = {
        "AST-gen": _agent("Generalist", published=2, model="us.model-a"),
        "AST-fis": _agent("Fiscal reader", published=4),
    }
    with TestClient(_app(author_user)) as c:
        yield c


def _create(client, **body) -> dict:
    resp = client.post("/workflows", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()["workflow"]


def _resources(client, skill_id) -> list:
    return client.get(f"/skills/mine/{skill_id}/resources").json()["resources"]


class TestFlag:
    def test_auth_runs_before_the_flag(self, world, monkeypatch):
        _flags(monkeypatch, on=False)
        with TestClient(_app()) as anonymous:
            assert anonymous.get("/workflows").status_code == 401
            assert anonymous.post("/workflows", json={}).status_code == 401
            assert anonymous.get("/workflows/s/review").status_code == 401

    def test_off_is_404_for_every_route(self, world, author_user, monkeypatch):
        _flags(monkeypatch, on=False)
        with TestClient(_app(author_user)) as off:
            assert off.get("/workflows").status_code == 404
            assert off.post("/workflows", json={}).status_code == 404
            assert off.get("/workflows/s/review").status_code == 404
            assert off.put("/workflows/s/review", json=DEFINITION).status_code == 404
            assert off.delete("/workflows/s/review").status_code == 404

    def test_needs_workflow_runs_too(self, world, author_user, monkeypatch):
        _flags(monkeypatch)
        monkeypatch.setenv("WORKFLOW_RUNS_ENABLED", "")
        with TestClient(_app(author_user)) as c:
            assert c.get("/workflows").status_code == 404

    def test_the_generic_upload_refuses_a_broken_workflow_with_the_flag_off(
        self, world, author_user, monkeypatch
    ):
        """The flag takes away the routes, never the check (§9.1)."""
        _flags(monkeypatch, on=False)
        with TestClient(_app(author_user)) as off:
            skill_id = off.post("/skills/mine", json={"displayName": "Hand built", "description": "d"}).json()["skillId"]
            resp = off.post(
                f"/skills/mine/{skill_id}/resources",
                files={"file": ("workflow.review.md", BROKEN, "text/markdown")},
                data={"kind": "reference"},
            )
            assert resp.status_code == 400
            assert "reads its own result" in resp.json()["detail"]
            assert _resources(off, skill_id) == []


class TestCreate:
    def test_blank(self, client):
        wf = _create(client)

        assert wf["title"] == "Untitled workflow"
        assert wf["name"] == "untitled-workflow"
        assert wf["version"] == 1 and wf["steps"] == []
        assert [r["filename"] for r in _resources(client, wf["skillId"])] == ["workflow.untitled-workflow.md"]

    def test_the_carrier_is_marked_and_private(self, client, user_skill_service):
        wf = _create(client, title="Proposal review")
        skill = client.get("/skills/mine").json()["skills"][0]

        assert skill["skillId"] == wf["skillId"]
        assert skill["kind"] == "workflow"
        assert skill["displayName"] == "Proposal review"
        assert "Proposal review" not in skill["instructions"]  # never lists the steps (§12)

    # --- The link is the skill id and the name, both made from the title at create (#2861) ---

    def test_a_title_names_the_skill_id_and_the_file(self, client):
        wf = _create(client, title="Deep Research")

        assert (wf["skillId"], wf["name"]) == ("deep_research", "deep-research")
        assert [r["filename"] for r in _resources(client, wf["skillId"])] == ["workflow.deep-research.md"]

    def test_two_untitled_creates_do_not_collide(self, client):
        first, second = _create(client), _create(client)

        assert first["skillId"] != second["skillId"]
        for wf in (first, second):
            resp = client.get(f"/workflows/{wf['skillId']}/{wf['name']}")
            assert resp.status_code == 200, resp.text
            assert resp.json()["workflow"]["skillId"] == wf["skillId"]

    def test_a_title_already_taken_gets_its_own_skill_id(self, client):
        first, second = _create(client, title="Deep Research"), _create(client, title="Deep Research")

        assert first["skillId"] == "deep_research"
        assert second["skillId"].startswith("deep_research_") and second["skillId"] != first["skillId"]
        assert first["name"] == second["name"] == "deep-research"

    def test_a_title_of_only_symbols_still_makes_a_valid_link(self, client):
        wf = _create(client, title="!!! ???")

        assert wf["title"] == "!!! ???"
        assert wf["name"] == "workflow"
        assert re.fullmatch(r"[a-z][a-z0-9_]{2,49}", wf["skillId"])
        assert client.get(f"/workflows/{wf['skillId']}/{wf['name']}").status_code == 200

    def test_a_retitle_keeps_the_link_it_was_created_with(self, client):
        """An untitled workflow retitled later (Deep Research) still opens at its first link, twice over."""
        wf = _create(client)
        path = f"/workflows/{wf['skillId']}/{wf['name']}"

        for title in ("Deep Research", "Deep Research, again"):
            resp = client.put(path, json=dict(DEFINITION, title=title))
            assert resp.status_code == 200, resp.text
            saved = resp.json()["workflow"]
            assert (saved["skillId"], saved["name"]) == (wf["skillId"], "untitled-workflow")

        opened = client.get(path)
        assert opened.status_code == 200
        assert opened.json()["workflow"]["title"] == "Deep Research, again"
        assert [r["filename"] for r in _resources(client, wf["skillId"])] == ["workflow.untitled-workflow.md"]

    @pytest.mark.parametrize("title", [None, "   "])
    def test_from_run_without_a_title_is_named_after_its_agents(self, client, world, author_user, title):
        """Step 2 is the shape a run started from a saved workflow records: a snake_case step name too."""
        world.runs["run-t"] = WorkflowRun(
            run_id="run-t",
            user_id=author_user.user_id,
            session_id="sess-t",
            status="approved",
            request="Review this proposal",
            steps=[
                WorkflowRunStep(step_id="1", handoff_id="h1", agent_id="AST-gen", agent_name="Generalist", request=""),
                WorkflowRunStep(
                    step_id="2", handoff_id="h2", agent_id="AST-fis", agent_name="Fiscal reader", step_name="fiscal_reader", request=""
                ),
                WorkflowRunStep(step_id="3", handoff_id="h3", agent_id="AST-x", agent_name="Removed", request="", removed=True),
            ],
            created_at="2026-11-20T00:00:00+00:00",
            updated_at="2026-11-20T00:00:00+00:00",
        )

        body = {"fromRun": {"sessionId": "sess-t", "runId": "run-t"}}
        if title is not None:
            body["title"] = title
        wf = _create(client, **body)

        assert wf["title"] == "Generalist, Fiscal reader"
        assert (wf["skillId"], wf["name"]) == ("generalist_fiscal_reader", "generalist-fiscal-reader")

    def test_from_run_names_a_step_with_no_agent_by_its_step_name(self):
        """No Agent name: the step name, spaced. A prompt step's ``agent_name`` is its model's, so its step name wins."""
        run = WorkflowRun(
            run_id="r", user_id="u", session_id="s", status="approved",
            steps=[
                WorkflowRunStep(step_id="1", handoff_id="h1", agent_id="AST-fis", agent_name="", step_name="fiscal_reader", request=""),
                WorkflowRunStep(
                    step_id="2", handoff_id="h2", agent_id="", agent_name="Claude Sonnet", step_name="final_summary",
                    kind="prompt", model_id="us.model-a", request="",
                ),
            ],
            created_at="2026-11-20T00:00:00+00:00", updated_at="2026-11-20T00:00:00+00:00",
        )
        assert workflow_routes._title_from_run(run) == "fiscal reader, final summary"

    def test_from_run_names_cap_at_the_steps_that_fit(self):
        long = "x" * 50
        run = WorkflowRun(
            run_id="r", user_id="u", session_id="s", status="approved",
            steps=[
                WorkflowRunStep(step_id="1", handoff_id="h1", agent_id="A", agent_name="Generalist", request=""),
                WorkflowRunStep(step_id="2", handoff_id="h2", agent_id="B", agent_name=long, request=""),
                WorkflowRunStep(step_id="3", handoff_id="h3", agent_id="C", agent_name=long + "y", request=""),
            ],
            created_at="2026-11-20T00:00:00+00:00", updated_at="2026-11-20T00:00:00+00:00",
        )
        assert workflow_routes._title_from_run(run) == f"Generalist, {long}"
        one = run.model_copy(update={"steps": [run.steps[0].model_copy(update={"agent_name": "z" * 120})]})
        assert workflow_routes._title_from_run(one) == "z" * 80

    def test_from_run_fills_the_steps(self, client, world, author_user):
        world.runs["run-1"] = WorkflowRun(
            run_id="run-1",
            user_id=author_user.user_id,
            session_id="sess-1",
            status="approved",
            request="Review this proposal",
            steps=[
                WorkflowRunStep(step_id="1", handoff_id="h1", agent_id="AST-gen", agent_name="Generalist", request="Review this proposal"),
                WorkflowRunStep(step_id="2", handoff_id="h2", agent_id="AST-fis", agent_name="Fiscal reader", request="Check the budget"),
                WorkflowRunStep(step_id="3", handoff_id="h3", agent_id="AST-x", agent_name="Removed", request="", removed=True),
            ],
            created_at="2026-11-20T00:00:00+00:00",
            updated_at="2026-11-20T00:00:00+00:00",
        )

        wf = _create(client, title="From a run", fromRun={"sessionId": "sess-1", "runId": "run-1"})

        assert wf["request"] == "Review this proposal"
        assert [(s["name"], s["agentId"], s.get("agentVersion"), s["reads"], s.get("request")) for s in wf["steps"]] == [
            ("generalist", "AST-gen", 2, ["request", "files"], None),
            ("fiscal_reader", "AST-fis", 4, ["request", "files"], "Check the budget"),
        ]
        assert all(s["agent"]["changed"] is False for s in wf["steps"])
        # No checklist step: nothing but the workflow file is written.
        assert [r["filename"] for r in _resources(client, wf["skillId"])] == ["workflow.from-a-run.md"]

    def test_from_run_is_the_callers_own(self, client, world, other_user):
        world.runs["run-2"] = WorkflowRun(
            run_id="run-2", user_id=other_user.user_id, session_id="s", status="approved",
            created_at="2026-11-20T00:00:00+00:00", updated_at="2026-11-20T00:00:00+00:00",
        )
        assert client.post("/workflows", json={"fromRun": {"sessionId": "s", "runId": "run-2"}}).status_code == 404

    def test_from_a_run_never_started_is_409(self, client, world, author_user):
        world.runs["run-3"] = WorkflowRun(
            run_id="run-3", user_id=author_user.user_id, session_id="s", status="open",
            created_at="2026-11-20T00:00:00+00:00", updated_at="2026-11-20T00:00:00+00:00",
        )
        assert client.post("/workflows", json={"fromRun": {"sessionId": "s", "runId": "run-3"}}).status_code == 409


class TestNotActiveOnATurn:
    def test_a_carrier_is_listed_off_and_a_turn_without_it_selected_loads_no_skill(
        self, client, world, author_user
    ):
        """A user skill is opt-in (Skills v2 D6): reachable, never active until chosen or bound."""
        import asyncio

        from apis.inference_api.chat.routes import _apply_enabled_skills_filter

        wf = _create(client, title="Proposal review")
        accessible = asyncio.run(world.accessible(author_user))

        assert wf["skillId"] in accessible
        assert _apply_enabled_skills_filter(accessible, None) == []
        assert _apply_enabled_skills_filter(accessible, []) == []

    def test_kind_is_not_a_snapshot_field_and_is_written_only_when_set(self):
        from apis.shared.skills.models import SkillDefinition
        from apis.shared.skills.versions import SNAPSHOT_FIELDS

        plain = SkillDefinition(skill_id="plain", display_name="P", description="d", instructions="")
        assert "kind" not in SNAPSHOT_FIELDS
        assert "kind" not in plain.to_dynamo_item()
        marked = plain.model_copy(update={"kind": "workflow"})
        assert SkillDefinition.from_dynamo_item(marked.to_dynamo_item()).kind == "workflow"


class TestWrite:
    def test_save_then_a_no_op_save_writes_nothing(self, client, user_skill_service):
        wf = _create(client, title="Proposal review")
        path = f"/workflows/{wf['skillId']}/{wf['name']}"

        first = client.put(path, json=DEFINITION)
        assert first.status_code == 200, first.text
        assert first.json()["written"] is True
        assert first.json()["workflow"]["version"] == 2
        before = _resources(client, wf["skillId"])

        calls = []
        original = user_skill_service.add_resource

        async def spy(*args, **kwargs):
            calls.append(args)
            return await original(*args, **kwargs)

        user_skill_service.add_resource = spy
        # Same definition, reads in another order and the body's own version ignored.
        again = dict(DEFINITION, steps=[dict(DEFINITION["steps"][0], reads=["files", "request"]), DEFINITION["steps"][1]])
        second = client.put(path, json=again)

        assert second.status_code == 200
        assert second.json()["written"] is False
        assert second.json()["workflow"]["version"] == 2
        assert calls == []
        assert _resources(client, wf["skillId"]) == before

    def test_a_change_moves_version_by_one(self, client):
        wf = _create(client, title="Proposal review")
        path = f"/workflows/{wf['skillId']}/{wf['name']}"
        client.put(path, json=DEFINITION)

        changed = client.put(path, json=dict(DEFINITION, request="Review it again"))

        assert changed.json()["written"] is True
        assert changed.json()["workflow"]["version"] == 3

    def test_a_save_against_the_stored_version_writes(self, client):
        wf = _create(client, title="Proposal review")
        path = f"/workflows/{wf['skillId']}/{wf['name']}"

        resp = client.put(path, json=dict(DEFINITION, expectedVersion=wf["version"]))

        assert resp.status_code == 200, resp.text
        assert resp.json()["written"] is True
        assert resp.json()["workflow"]["version"] == wf["version"] + 1

    def test_a_stale_save_is_409_with_the_current_document_and_writes_nothing(self, client, user_skill_service):
        wf = _create(client, title="Proposal review")
        path = f"/workflows/{wf['skillId']}/{wf['name']}"
        # Another tab saves first, moving the stored version on.
        other_tab = client.put(path, json=dict(DEFINITION, expectedVersion=wf["version"]))
        assert other_tab.json()["workflow"]["version"] == 2
        before = _resources(client, wf["skillId"])

        calls = []
        original = user_skill_service.add_resource

        async def spy(*args, **kwargs):
            calls.append(args)
            return await original(*args, **kwargs)

        user_skill_service.add_resource = spy
        stale = client.put(path, json=dict(DEFINITION, request="Mine instead", expectedVersion=wf["version"]))

        assert stale.status_code == 409
        body = stale.json()
        assert body["code"] == "version_conflict"
        assert "version 2" in body["detail"]
        assert body["document"]["workflow"]["version"] == 2
        assert body["document"]["workflow"]["request"] == DEFINITION["request"]
        assert body["document"]["sheet"]["startable"] is True
        assert calls == []
        assert _resources(client, wf["skillId"]) == before

    def test_a_stale_no_op_save_is_409_too(self, client):
        wf = _create(client, title="Proposal review")
        path = f"/workflows/{wf['skillId']}/{wf['name']}"
        client.put(path, json=DEFINITION)

        stale = client.put(path, json=dict(DEFINITION, expectedVersion=wf["version"]))

        assert stale.status_code == 409
        assert stale.json()["document"]["workflow"]["version"] == 2

    def test_without_expected_version_a_save_replaces_whatever_is_stored(self, client):
        wf = _create(client, title="Proposal review")
        path = f"/workflows/{wf['skillId']}/{wf['name']}"
        client.put(path, json=DEFINITION)

        resp = client.put(path, json=dict(DEFINITION, request="Last write wins"))

        assert resp.status_code == 200
        assert resp.json()["workflow"]["version"] == 3

    def test_validate_never_checks_the_version(self, client):
        wf = _create(client, title="Proposal review")
        path = f"/workflows/{wf['skillId']}/{wf['name']}"
        client.put(path, json=DEFINITION)

        resp = client.put(path, json=dict(DEFINITION, expectedVersion=1), params={"validate": "true"})

        assert resp.status_code == 200
        assert resp.json()["written"] is False

    def test_a_save_against_a_deleted_workflow_is_409(self, client):
        skill_id = client.post("/skills/mine", json={"displayName": "Hand built", "description": "d"}).json()["skillId"]

        resp = client.put(f"/workflows/{skill_id}/review", json=dict(DEFINITION, expectedVersion=3))

        assert resp.status_code == 409
        assert resp.json()["code"] == "workflow_deleted"
        assert resp.json()["document"] is None
        assert all(not r["filename"].startswith("workflow.") for r in _resources(client, skill_id))

    def test_validate_writes_nothing_and_returns_the_sheet(self, client):
        wf = _create(client, title="Proposal review")
        path = f"/workflows/{wf['skillId']}/{wf['name']}"
        before = _resources(client, wf["skillId"])

        resp = client.put(path, json=DEFINITION, params={"validate": "true"})

        body = resp.json()
        assert resp.status_code == 200 and body["written"] is False
        assert _resources(client, wf["skillId"]) == before
        assert client.get(path).json()["workflow"]["steps"] == []
        gen, fis = body["workflow"]["steps"]
        assert gen["agent"] == {
            "canRun": True,
            "name": "Generalist",
            "emoji": "🤖",
            "hasIcon": False,
            "modelId": "us.model-a",
            "inputPricePerMillionTokens": 3.0,
            "publishedVersion": 2,
            "changed": False,
            "runsDraft": False,
        }
        assert gen["effectiveRequest"] == "Review this proposal"
        assert fis["effectiveRequest"] == "Check the budget"
        # Recorded no version, and version 4 is published now: "this Agent has changed" (§10).
        assert fis["agent"]["changed"] is True
        assert body["sheet"] == {"startable": True, "blockers": []}

    def test_validate_refuses_what_the_envelope_refuses(self, client):
        wf = _create(client)
        bad = dict(DEFINITION, steps=[{"name": "a", "agentId": "AST-gen", "reads": ["a"]}])
        resp = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=bad, params={"validate": "true"})

        assert resp.status_code == 400
        assert "reads its own result" in resp.json()["detail"]

    def test_a_checklist_step_that_names_an_agent_is_refused(self, client):
        wf = _create(client)
        bad = dict(DEFINITION, steps=[{"name": "a", "kind": "checklist", "agentId": "m", "fieldSets": ["x"], "reads": ["files"]}])
        resp = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=bad)
        assert resp.status_code == 400
        assert "a checklist step has no Agent" in resp.json()["detail"]

    def test_the_sheet_names_what_blocks_start(self, client):
        wf = _create(client)
        body = {
            "title": "T",
            "steps": [
                {"name": "a", "agentId": "AST-gen"},
                {"name": "b", "agentId": "AST-gen", "reads": ["a"]},
                {"name": "c", "agentId": "AST-nobody"},
            ],
            "result": {"mode": "merge"},
        }
        sheet = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=body, params={"validate": "true"}).json()["sheet"]

        assert sheet["startable"] is False
        assert [(b["code"], b.get("step")) for b in sheet["blockers"]] == [
            ("same_agent_twice", "b"),
            ("step_unavailable", "c"),
        ]
        # A merge no longer blocks (PR-D.5b); the sheet names what the merge turn will ask.
        assert sheet["mergeInstruction"] == "Combine these results into one answer."

    def test_a_card_sheet_names_no_merge(self, client):
        wf = _create(client)
        sheet = client.put(
            f"/workflows/{wf['skillId']}/{wf['name']}", json=DEFINITION, params={"validate": "true"}
        ).json()["sheet"]
        assert sheet.get("mergeInstruction") is None

    def test_a_hand_written_note_survives_a_structured_save(self, client, user_skill_service):
        skill_id = client.post("/skills/mine", json={"displayName": "Hand built", "description": "d"}).json()["skillId"]
        hand = (
            b"---\ntitle: Review\nversion: 4\naudience: reviewers\n---\n\nRead me first.\n\n"
            b"| step | kind | worker | reads | note |\n|---|---|---|---|---|\n"
            b"| generalist | agent | AST-gen @ 2 | request | ask first |\n"
        )
        assert client.post(
            f"/skills/mine/{skill_id}/resources",
            files={"file": ("workflow.review.md", hand, "text/markdown")},
            data={"kind": "reference"},
        ).status_code == 200

        resp = client.put(f"/workflows/{skill_id}/review", json=DEFINITION)
        assert resp.json()["workflow"]["version"] == 5

        import asyncio

        _ref, content = asyncio.run(user_skill_service.bundle_files.read_resource(skill_id, "workflow.review.md"))
        text = content.decode()
        assert "audience: reviewers" in text and "Read me first." in text
        assert "| generalist | agent | AST-gen @ 2 | request, files | ask first |" in text
        assert "| fiscal | agent | AST-fis | request, files | |" in text


class TestAccess:
    def test_another_users_unshared_workflow_is_not_found(self, client, world, other_user, monkeypatch):
        wf = _create(client, title="Proposal review")
        with TestClient(_app(other_user)) as other:
            assert other.get(f"/workflows/{wf['skillId']}/{wf['name']}").status_code == 404
            assert other.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=DEFINITION).status_code == 404
            assert other.delete(f"/workflows/{wf['skillId']}/{wf['name']}").status_code == 404
            assert other.get("/workflows").json()["workflows"] == []

    def test_a_shared_workflow_reads_but_its_agents_are_judged_as_the_caller(
        self, client, world, other_user
    ):
        wf = _create(client, title="Proposal review")
        client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=DEFINITION)
        world.shared[other_user.user_id] = [wf["skillId"]]
        world.agents[other_user.user_id] = {"AST-gen": _agent("Generalist", published=2)}

        with TestClient(_app(other_user)) as other:
            doc = other.get(f"/workflows/{wf['skillId']}/{wf['name']}").json()
            listed = other.get("/workflows").json()["workflows"]
            put = other.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=DEFINITION)

        gen, fis = doc["workflow"]["steps"]
        assert doc["workflow"]["isOwned"] is False
        assert gen["agent"]["canRun"] is True
        assert fis["agent"] == {"canRun": False, "hasIcon": False, "changed": False, "runsDraft": False}
        assert doc["sheet"]["blockers"] == [
            {
                "code": "step_unavailable",
                "step": "fiscal",
                "message": "You can't use this step's Agent. Remove the step, or ask its owner to share it",
            }
        ]
        assert doc["workflow"]["permission"] == "viewer"
        assert [w["name"] for w in listed] == ["proposal-review"]
        assert listed[0]["permission"] == "viewer"
        # A role grant is Can use: the caller can see it, so a save is 403, never a 404.
        assert put.status_code == 403

    def test_the_owner_runs_their_draft(self, client, world, author_user):
        world.agents[author_user.user_id]["AST-gen"] = _agent("Generalist", published=2, owner=author_user.user_id)
        wf = _create(client)
        doc = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=DEFINITION, params={"validate": "true"}).json()
        assert doc["workflow"]["steps"][0]["agent"]["runsDraft"] is True


class TestReadAndList:
    def test_list_reads_titles_and_reports_a_broken_file(self, client, user_skill_service):
        wf = _create(client, title="Proposal review")
        client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=DEFINITION)
        hand = client.post("/skills/mine", json={"displayName": "Hand built", "description": "d"}).json()["skillId"]
        # A file stored before every write path checked workflows.
        import asyncio

        asyncio.run(
            user_skill_service.bundle_files.repository.update_skill(
                hand,
                {
                    "resources": [
                        _store_raw(user_skill_service, hand, "workflow.old.md", BROKEN),
                    ]
                },
                admin_user_id="x",
            )
        )

        listed = client.get("/workflows").json()["workflows"]

        assert [(w["name"], w.get("title"), w.get("stepCount"), w["designerMade"]) for w in listed] == [
            ("old", None, None, False),
            ("proposal-review", "Proposal review", 2, True),
        ]
        assert "reads its own result" in listed[0]["problem"]
        broken = client.get(f"/workflows/{hand}/old")
        assert broken.status_code == 400
        assert broken.json()["markdown"] == BROKEN.decode()

    def test_a_bad_name_is_400(self, client):
        assert client.get("/workflows/s/Not_A_Name").status_code == 400


class TestDelete:
    def test_deletes_the_carrier_with_its_last_file(self, client):
        wf = _create(client, title="Proposal review")
        assert client.delete(f"/workflows/{wf['skillId']}/{wf['name']}").status_code == 204
        assert client.get("/skills/mine").json()["skills"] == []

    def test_a_carrier_holding_another_file_stays(self, client):
        wf = _create(client, title="Proposal review")
        client.post(
            f"/skills/mine/{wf['skillId']}/resources",
            files={"file": ("notes.md", b"notes", "text/markdown")},
            data={"kind": "reference"},
        )
        assert client.delete(f"/workflows/{wf['skillId']}/{wf['name']}").status_code == 204
        assert [r["filename"] for r in _resources(client, wf["skillId"])] == ["notes.md"]

    def test_a_hand_built_skill_stays(self, client):
        skill_id = client.post("/skills/mine", json={"displayName": "Hand built", "description": "d"}).json()["skillId"]
        client.put(f"/workflows/{skill_id}/review", json=DEFINITION)
        assert client.delete(f"/workflows/{skill_id}/review").status_code == 204
        assert len(client.get("/skills/mine").json()["skills"]) == 1


def _store_raw(service, skill_id: str, filename: str, content: bytes):
    """Put bytes in the bundle bypassing every check, as an old write path once could."""
    from apis.shared.skills.models import SkillResourceRef
    from apis.shared.skills.resource_store import compute_content_hash

    key = service.bundle_files.resource_store.put(
        skill_id=skill_id, filename=filename, content=content, content_type="text/markdown", kind="reference", path=filename
    )
    return SkillResourceRef(
        filename=filename,
        content_hash=compute_content_hash(content),
        size=len(content),
        content_type="text/markdown",
        s3_key=key,
        kind="reference",
        path=filename,
    )


HAIKU = "us.anthropic.claude-haiku-5-5-v1:0"
SONNET = "us.anthropic.claude-sonnet-5-5-v1:0"

WITH_PROMPTS = dict(
    DEFINITION,
    steps=[
        *DEFINITION["steps"],
        {"name": "budget", "kind": "prompt", "modelId": HAIKU, "reads": ["files"], "request": "List the budget lines"},
        {"name": "summary", "kind": "prompt", "modelId": SONNET, "reads": ["files", "generalist", "budget"]},
    ],
)


class TestPromptSteps:
    """A prompt step (workflow-designer §21.3): a model as its worker, judged as the caller."""

    @pytest.fixture(autouse=True)
    def _on(self, monkeypatch, prompt_models):
        monkeypatch.setenv("PROMPT_STEPS_ENABLED", "true")
        self.models = prompt_models

    def test_a_prompt_step_saves_and_reads_back_with_its_model(self, client):
        wf = _create(client)
        resp = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=WITH_PROMPTS)

        assert resp.status_code == 200, resp.text
        doc = resp.json()
        budget = doc["workflow"]["steps"][2]
        assert budget["kind"] == "prompt"
        assert budget["modelId"] == HAIKU
        assert budget["agentId"] == ""
        assert budget["request"] == "List the budget lines"
        assert budget["model"] == {
            "canRun": True,
            "modelId": HAIKU,
            "name": "Claude Haiku 5.5",
            "inputPricePerMillionTokens": 1.1,
        }
        # The worker slot every reader names a step by carries the model, never an Agent lookup.
        assert budget["agent"]["name"] == "Claude Haiku 5.5"
        assert budget["agent"]["canRun"] is True
        assert doc["workflow"]["steps"][3]["reads"] == ["files", "generalist", "budget"]
        assert doc["sheet"] == {"startable": True, "blockers": []}

    def test_saving_it_again_writes_nothing(self, client):
        wf = _create(client)
        first = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=WITH_PROMPTS).json()
        again = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=WITH_PROMPTS).json()

        assert again["written"] is False
        assert again["workflow"]["version"] == first["workflow"]["version"]
        assert again["workflow"]["fingerprint"] == first["workflow"]["fingerprint"]

    def test_it_is_saved_while_the_flag_is_off_and_the_sheet_says_so(self, client, monkeypatch):
        monkeypatch.setenv("PROMPT_STEPS_ENABLED", "")
        wf = _create(client)
        resp = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=WITH_PROMPTS)

        assert resp.status_code == 200
        assert [(b["code"], b["step"]) for b in resp.json()["sheet"]["blockers"]] == [
            ("prompt_steps_off", "budget"),
            ("prompt_steps_off", "summary"),
        ]

    def test_a_model_the_caller_cant_use_or_with_no_catalog_row_blocks_start(self, client):
        self.models.allowed.discard(SONNET)
        body = dict(WITH_PROMPTS, steps=[*WITH_PROMPTS["steps"][:3], dict(WITH_PROMPTS["steps"][3], modelId="us.vendor.unlisted-v1:0")])
        body["steps"].append({"name": "second", "kind": "prompt", "modelId": SONNET, "reads": ["files"]})
        wf = _create(client)
        sheet = client.put(
            f"/workflows/{wf['skillId']}/{wf['name']}", json=body, params={"validate": "true"}
        ).json()["sheet"]

        assert sheet["startable"] is False
        assert [(b["code"], b["step"]) for b in sheet["blockers"]] == [
            ("model_unavailable", "summary"),
            ("model_unavailable", "second"),
        ]
        assert "isn't offered on this platform" in sheet["blockers"][0]["message"]
        assert "You can't use this step's model" in sheet["blockers"][1]["message"]

    def test_the_same_model_twice_is_not_the_same_agent_twice(self, client):
        body = dict(WITH_PROMPTS, steps=[*WITH_PROMPTS["steps"][:3], dict(WITH_PROMPTS["steps"][3], modelId=HAIKU)])
        wf = _create(client)
        sheet = client.put(
            f"/workflows/{wf['skillId']}/{wf['name']}", json=body, params={"validate": "true"}
        ).json()["sheet"]

        assert sheet == {"startable": True, "blockers": []}

    def test_a_prompt_step_that_names_an_agent_is_refused(self, client):
        bad = dict(DEFINITION, steps=[{"name": "a", "kind": "prompt", "agentId": "AST-gen", "modelId": HAIKU}])
        wf = _create(client)
        resp = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=bad)

        assert resp.status_code == 400
        assert "a prompt step has no Agent" in resp.json()["detail"]

    def test_save_as_workflow_from_a_run_keeps_its_prompt_steps(self, client, world, author_user):
        from apis.shared.handoff.runs import WorkflowRun, WorkflowRunStep

        world.runs["run-1"] = WorkflowRun(
            run_id="run-1",
            user_id=author_user.user_id,
            session_id="sess-1",
            status="approved",
            request="Review this",
            steps=[
                WorkflowRunStep(step_id="s1", handoff_id="h1", agent_id="AST-gen", agent_name="Generalist", request="Review this"),
                WorkflowRunStep(
                    step_id="s2",
                    handoff_id="h2",
                    kind="prompt",
                    model_id=HAIKU,
                    agent_name="Claude Haiku 5.5",
                    request="List the budget lines",
                    step_name="budget",
                ),
            ],
            created_at="2026-11-21T00:00:00+00:00",
            updated_at="2026-11-21T00:00:00+00:00",
        )
        resp = client.post("/workflows", json={"fromRun": {"sessionId": "sess-1", "runId": "run-1"}})

        assert resp.status_code == 201, resp.text
        steps = resp.json()["workflow"]["steps"]
        assert [(s["name"], s["kind"]) for s in steps] == [("generalist", "agent"), ("budget", "prompt")]
        assert steps[1]["modelId"] == HAIKU
        assert steps[1]["request"] == "List the budget lines"


def _field_set_md(name: str, *types: str) -> bytes:
    rows = "".join(f"| f{i} | F{i} | {t} | the value | {'a, b' if t == 'enum' else ''} | |\n" for i, t in enumerate(types))
    return (
        f"---\ntitle: {name.title()}\nversion: 2\n---\n\n| name | title | type | find | enum | optional |\n"
        f"|---|---|---|---|---|---|\n{rows}"
    ).encode()


def _add_field_set(client, skill_id: str, name: str, *types: str):
    return client.post(
        f"/skills/mine/{skill_id}/resources",
        files={"file": (f"field-set.{name}.md", _field_set_md(name, *types), "text/markdown")},
        data={"kind": "reference"},
    )


WITH_CHECKLIST = dict(
    DEFINITION,
    steps=[
        *DEFINITION["steps"],
        {
            "name": "audit",
            "kind": "checklist",
            "modelId": HAIKU,
            "reads": ["files"],
            "fieldSets": ["budget-caps", "compliance"],
            "request": "Treat a missing page as cant_tell",
        },
    ],
)


class TestChecklistSteps:
    """A checklist step (workflow-designer §22.3): a model, and field sets from the same skill."""

    @pytest.fixture(autouse=True)
    def _on(self, monkeypatch, prompt_models):
        monkeypatch.setenv("PROMPT_STEPS_ENABLED", "true")
        monkeypatch.setenv("CHECKLIST_STEPS_ENABLED", "true")
        self.models = prompt_models

    def _with_sets(self, client) -> dict:
        wf = _create(client)
        assert _add_field_set(client, wf["skillId"], "budget-caps", "currency", "number").status_code == 200
        assert _add_field_set(client, wf["skillId"], "compliance", "enum").status_code == 200
        return wf

    def test_a_checklist_step_saves_and_reads_back_with_its_sets(self, client):
        wf = self._with_sets(client)
        resp = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=WITH_CHECKLIST)

        assert resp.status_code == 200, resp.text
        doc = resp.json()
        audit = doc["workflow"]["steps"][2]
        assert audit["kind"] == "checklist"
        assert audit["modelId"] == HAIKU and audit["agentId"] == ""
        assert audit["request"] == "Treat a missing page as cant_tell"
        # Guidance only: a checklist step never takes the shared request as its own.
        assert audit["effectiveRequest"] == "Treat a missing page as cant_tell"
        assert audit["calls"] == 2
        assert audit["fieldSets"] == [
            {"name": "budget-caps", "canRun": True, "title": "Budget-Caps", "version": "2", "fieldCount": 2},
            {"name": "compliance", "canRun": True, "title": "Compliance", "version": "2", "fieldCount": 1},
        ]
        assert audit["agent"]["name"] == "Claude Haiku 5.5"
        assert doc["sheet"] == {"startable": True, "blockers": []}
        assert doc["workflow"]["steps"][0].get("calls") is None

    def test_saving_it_again_writes_nothing(self, client):
        wf = self._with_sets(client)
        first = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=WITH_CHECKLIST).json()
        again = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=WITH_CHECKLIST).json()

        assert again["written"] is False
        assert again["workflow"]["version"] == first["workflow"]["version"]

    def test_a_set_missing_from_the_skill_is_refused_on_save_and_on_validate(self, client):
        wf = _create(client)
        _add_field_set(client, wf["skillId"], "compliance", "enum")
        for params in ({}, {"validate": "true"}):
            resp = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=WITH_CHECKLIST, params=params)
            assert resp.status_code == 400
            assert "the field set 'budget-caps' is not in this skill" in resp.json()["detail"]

    def test_a_set_with_a_list_field_is_accepted(self, client):
        wf = _create(client)
        _add_field_set(client, wf["skillId"], "budget-caps", "string", "list")
        _add_field_set(client, wf["skillId"], "compliance", "enum")
        resp = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=WITH_CHECKLIST)

        assert resp.status_code == 200, resp.text

    def test_the_generic_upload_checks_the_sets_whatever_the_flag(self, client, monkeypatch):
        monkeypatch.setenv("CHECKLIST_STEPS_ENABLED", "")
        monkeypatch.setenv("WORKFLOWS_ENABLED", "")
        skill_id = client.post("/skills/mine", json={"displayName": "Hand built", "description": "d"}).json()["skillId"]
        text = (
            f"---\ntitle: T\nversion: 1\n---\n\n| step | kind | worker | reads |\n|---|---|---|---|\n"
            f"| a | checklist | {HAIKU} | files |\n\n## Step: a\n\nField sets: ghost\n"
        ).encode()
        resp = client.post(
            f"/skills/mine/{skill_id}/resources",
            files={"file": ("workflow.review.md", text, "text/markdown")},
            data={"kind": "reference"},
        )
        assert resp.status_code == 400
        assert "the field set 'ghost' is not in this skill" in resp.json()["detail"]
        assert _add_field_set(client, skill_id, "ghost", "string").status_code == 200
        ok = client.post(
            f"/skills/mine/{skill_id}/resources",
            files={"file": ("workflow.review.md", text, "text/markdown")},
            data={"kind": "reference"},
        )
        assert ok.status_code == 200, ok.text

    def test_a_set_that_goes_after_the_save_blocks_start(self, client):
        wf = self._with_sets(client)
        client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=WITH_CHECKLIST)
        refs = _resources(client, wf["skillId"])
        compliance = next(r for r in refs if r["filename"] == "field-set.compliance.md")
        assert client.delete(f"/skills/mine/{wf['skillId']}/resources/{compliance['path']}").status_code in (200, 204)

        doc = client.get(f"/workflows/{wf['skillId']}/{wf['name']}").json()

        assert doc["sheet"]["startable"] is False
        assert [(b["code"], b["step"]) for b in doc["sheet"]["blockers"]] == [("field_set_unavailable", "audit")]
        assert "'compliance' is no longer in the workflow's skill" in doc["sheet"]["blockers"][0]["message"]
        assert doc["workflow"]["steps"][2]["fieldSets"][1] == {"name": "compliance", "canRun": False, "reason": "missing"}

    def test_it_is_saved_while_the_flag_is_off_and_the_sheet_says_so(self, client, monkeypatch):
        monkeypatch.setenv("CHECKLIST_STEPS_ENABLED", "")
        wf = self._with_sets(client)
        resp = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=WITH_CHECKLIST)

        assert resp.status_code == 200
        assert [(b["code"], b["step"]) for b in resp.json()["sheet"]["blockers"]] == [("checklist_steps_off", "audit")]

    def test_it_needs_prompt_steps_on_too(self, client, monkeypatch):
        monkeypatch.setenv("PROMPT_STEPS_ENABLED", "")
        wf = self._with_sets(client)
        resp = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=WITH_CHECKLIST)

        assert [b["code"] for b in resp.json()["sheet"]["blockers"]] == ["checklist_steps_off"]

    def test_a_model_the_caller_cant_use_blocks_start(self, client):
        self.models.allowed.discard(HAIKU)
        wf = self._with_sets(client)
        sheet = client.put(
            f"/workflows/{wf['skillId']}/{wf['name']}", json=WITH_CHECKLIST, params={"validate": "true"}
        ).json()["sheet"]

        assert [(b["code"], b["step"]) for b in sheet["blockers"]] == [("model_unavailable", "audit")]

    def _checklist_run(self, world, user, source: Optional[dict], *, sets=("budget-caps", "compliance"), run_id="run-2"):
        from apis.shared.handoff.runs import WorkflowRunSource

        world.runs[run_id] = WorkflowRun(
            run_id=run_id,
            user_id=user.user_id,
            session_id="sess-1",
            status="approved",
            request="Review this proposal",
            steps=[
                WorkflowRunStep(
                    step_id="s1", handoff_id="h1", agent_id="AST-gen", agent_name="Generalist", request="Review this proposal"
                ),
                WorkflowRunStep(
                    step_id="s2",
                    handoff_id="h2",
                    kind="checklist",
                    model_id=HAIKU,
                    agent_name="Claude Haiku 5.5",
                    field_sets=list(sets),
                    request="Treat a missing page as cant_tell",
                    reads=["files"],
                    step_name="audit",
                ),
            ],
            workflow=WorkflowRunSource(skill_id=source["skillId"], name=source["name"]) if source else None,
            created_at="2026-11-22T00:00:00+00:00",
            updated_at="2026-11-22T00:00:00+00:00",
        )
        return {"fromRun": {"sessionId": "sess-1", "runId": run_id}}

    def _saved_source(self, client) -> dict:
        wf = self._with_sets(client)
        assert client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=WITH_CHECKLIST).status_code == 200
        return wf

    def test_save_as_workflow_copies_the_field_sets_into_the_new_skill(self, client, world, author_user):
        source = self._saved_source(client)
        before = _resources(client, source["skillId"])

        resp = client.post("/workflows", json={"title": "Copy", **self._checklist_run(world, author_user, source)})

        assert resp.status_code == 201, resp.text
        doc = resp.json()
        copy_id = doc["workflow"]["skillId"]
        assert copy_id != source["skillId"]
        audit = doc["workflow"]["steps"][1]
        assert (audit["name"], audit["kind"], audit["modelId"]) == ("audit", "checklist", HAIKU)
        assert audit["reads"] == ["files"]
        assert audit["request"] == "Treat a missing page as cant_tell"
        assert [(f["name"], f["canRun"]) for f in audit["fieldSets"]] == [("budget-caps", True), ("compliance", True)]
        assert doc["sheet"] == {"startable": True, "blockers": []}
        # The same bytes, under the same names, beside the workflow file.
        hashes = {r["filename"]: r["contentHash"] for r in before}
        copied = {r["filename"]: r["contentHash"] for r in _resources(client, copy_id)}
        for filename in ("field-set.budget-caps.md", "field-set.compliance.md"):
            assert copied[filename] == hashes[filename]
        assert "workflow.copy.md" in copied
        # The original is untouched.
        assert _resources(client, source["skillId"]) == before

    def test_a_set_is_copied_as_it_is_now(self, client, world, author_user):
        source = self._saved_source(client)
        body = self._checklist_run(world, author_user, source)
        assert _add_field_set(client, source["skillId"], "compliance", "enum", "string").status_code == 200

        copy_id = client.post("/workflows", json=body).json()["workflow"]["skillId"]

        fresh = {r["filename"]: r["contentHash"] for r in _resources(client, source["skillId"])}
        copied = {r["filename"]: r["contentHash"] for r in _resources(client, copy_id)}
        assert copied["field-set.compliance.md"] == fresh["field-set.compliance.md"]

    def test_a_set_that_is_gone_is_refused_by_name_and_nothing_is_created(self, client, world, author_user):
        source = self._saved_source(client)
        body = self._checklist_run(world, author_user, source, sets=("budget-caps", "ghost"))
        skills_before = len(client.get("/skills/mine").json()["skills"])

        resp = client.post("/workflows", json=body)

        assert resp.status_code == 409
        assert "'ghost' is no longer in the workflow this run started from" in resp.json()["detail"]
        assert len(client.get("/skills/mine").json()["skills"]) == skills_before

    def test_a_set_that_no_longer_parses_is_refused_by_name(self, client, world, author_user, user_skill_service):
        source = self._saved_source(client)
        body = self._checklist_run(world, author_user, source)
        import asyncio

        stored = asyncio.run(user_skill_service.repository.get_skill(source["skillId"]))
        ref = next(r for r in stored.resources if r.path == "field-set.compliance.md")
        store = user_skill_service.bundle_files.resource_store
        store._s3.put_object(Bucket=store.bucket_name, Key=ref.s3_key, Body=b"not a field set")

        resp = client.post("/workflows", json=body)

        assert resp.status_code == 409
        assert "'compliance'" in resp.json()["detail"]

    def test_a_skill_shared_with_the_caller_is_copied_from(self, world, author_user, other_user, monkeypatch, prompt_models):
        _flags(monkeypatch)
        world.agents[author_user.user_id] = {"AST-gen": _agent("Generalist", published=2, model="us.model-a")}
        world.agents[other_user.user_id] = dict(world.agents[author_user.user_id])
        with TestClient(_app(other_user)) as owner:
            source = self._saved_source(owner)
        world.shared[author_user.user_id] = [source["skillId"]]
        with TestClient(_app(author_user)) as caller:
            resp = caller.post("/workflows", json=self._checklist_run(world, author_user, source))
            assert resp.status_code == 201, resp.text
            names = {r["filename"] for r in _resources(caller, resp.json()["workflow"]["skillId"])}
        assert {"field-set.budget-caps.md", "field-set.compliance.md"} <= names

    def test_a_skill_the_caller_cant_use_is_refused_and_nothing_is_created(
        self, world, author_user, other_user, monkeypatch, prompt_models
    ):
        _flags(monkeypatch)
        world.agents[author_user.user_id] = {"AST-gen": _agent("Generalist", published=2, model="us.model-a")}
        world.agents[other_user.user_id] = dict(world.agents[author_user.user_id])
        with TestClient(_app(other_user)) as owner:
            source = self._saved_source(owner)
        with TestClient(_app(author_user)) as caller:
            resp = caller.post("/workflows", json=self._checklist_run(world, author_user, source))
            assert resp.status_code == 409
            assert "no longer one you can use" in resp.json()["detail"]
            assert caller.get("/skills/mine").json()["skills"] == []

    def test_a_checklist_run_with_no_saved_workflow_is_refused(self, client, world, author_user):
        resp = client.post("/workflows", json=self._checklist_run(world, author_user, None))

        assert resp.status_code == 409
        assert "didn't start from a saved workflow" in resp.json()["detail"]


# --- Sharing: Can use and Can edit (§11.1) ----------------------------------------------------------


@pytest.fixture()
def third_user() -> User:
    return User(user_id="user-third", email="third@example.com", name="Third", roles=["user"], raw_token="t")


def _shared(client, world, recipient, *, permission: str) -> dict:
    """A saved two-step workflow, shared with ``recipient``, who can use its first Agent only."""
    wf = _create(client, title="Proposal review")
    assert client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=DEFINITION).status_code == 200
    resp = client.post(
        f"/workflows/{wf['skillId']}/{wf['name']}/shares",
        json={"emails": [recipient.email.upper()], "permission": permission},
    )
    assert resp.status_code == 200, resp.text
    world.agents[recipient.user_id] = {"AST-gen": _agent("Generalist", published=2)}
    return wf


class TestSharing:
    def test_auth_runs_before_the_flag_and_off_is_404(self, world, author_user, monkeypatch):
        _flags(monkeypatch, on=False)
        with TestClient(_app()) as anonymous:
            assert anonymous.get("/workflows/s/review/shares").status_code == 401
            assert anonymous.post("/workflows/s/review/shares", json={"emails": ["a@b.co"]}).status_code == 401
        with TestClient(_app(author_user)) as off:
            assert off.get("/workflows/s/review/shares").status_code == 404
            assert off.post("/workflows/s/review/shares", json={"emails": ["a@b.co"]}).status_code == 404
            assert off.patch("/workflows/s/review/shares", json={"email": "a@b.co", "permission": "editor"}).status_code == 404
            assert off.request("DELETE", "/workflows/s/review/shares", json={"emails": ["a@b.co"]}).status_code == 404

    def test_the_owner_shares_and_reads_the_list(self, client, world, other_user):
        wf = _shared(client, world, other_user, permission="viewer")
        shares = client.get(f"/workflows/{wf['skillId']}/{wf['name']}/shares").json()

        assert shares == {
            "skillId": wf["skillId"],
            "name": wf["name"],
            "sharedWith": [{"email": "other@example.com", "permission": "viewer"}],
            "canManage": True,
            # Neither step's Agent is the author's own, so the dialog can only name them.
            "agents": [
                {
                    "agentId": "AST-gen",
                    "name": "Generalist",
                    "emoji": "🤖",
                    "runsIn": False,
                    "steps": ["generalist"],
                    "canShare": False,
                    "reason": "not_yours",
                    "visibility": None,
                    "missing": [],
                    "skills": [],
                },
                {
                    "agentId": "AST-fis",
                    "name": "Fiscal reader",
                    "emoji": "🤖",
                    "runsIn": False,
                    "steps": ["fiscal"],
                    "canShare": False,
                    "reason": "not_yours",
                    "visibility": None,
                    "missing": [],
                    "skills": [],
                },
            ],
        }
        assert client.get(f"/workflows/{wf['skillId']}/{wf['name']}").json()["workflow"]["permission"] == "owner"

    def test_can_use_lists_opens_and_previews_but_never_saves(self, client, world, other_user):
        wf = _shared(client, world, other_user, permission="viewer")
        path = f"/workflows/{wf['skillId']}/{wf['name']}"
        with TestClient(_app(other_user)) as other:
            listed = other.get("/workflows").json()["workflows"]
            doc = other.get(path).json()
            preview = other.put(path, json=DEFINITION, params={"validate": "true"})
            save = other.put(path, json=dict(DEFINITION, title="Changed"))
            shares = other.get(f"{path}/shares")
            delete = other.delete(path)

        assert [(w["name"], w["permission"], w["isOwned"], w["sharedBy"]) for w in listed] == [
            ("proposal-review", "viewer", False, "Author")
        ]
        assert doc["workflow"]["permission"] == "viewer" and doc["workflow"]["isOwned"] is False
        # Its Agents were not shared: the step whose Agent they can't use blocks, as theirs.
        assert [b["step"] for b in doc["sheet"]["blockers"]] == ["fiscal"]
        assert preview.status_code == 200 and preview.json()["written"] is False
        assert save.status_code == 403
        assert shares.status_code == 403
        assert delete.status_code == 404
        assert client.get(path).json()["workflow"]["title"] == "Proposal review"

    def test_can_edit_saves_as_the_owners_file(self, client, world, other_user):
        wf = _shared(client, world, other_user, permission="editor")
        path = f"/workflows/{wf['skillId']}/{wf['name']}"
        with TestClient(_app(other_user)) as other:
            saved = other.put(path, json=dict(DEFINITION, title="Edited by a collaborator", expectedVersion=2))
            shares = other.get(f"{path}/shares").json()
            manage = other.post(f"{path}/shares", json={"emails": ["x@example.com"]})

        assert saved.status_code == 200, saved.text
        assert saved.json()["written"] is True
        assert saved.json()["workflow"]["permission"] == "editor"
        owners = client.get(path).json()["workflow"]
        assert owners["title"] == "Edited by a collaborator" and owners["version"] == 3
        assert shares["canManage"] is False and shares["sharedWith"][0]["permission"] == "editor"
        assert manage.status_code == 404  # sharing is the owner's

    def test_can_edit_meets_the_same_version_check(self, client, world, other_user):
        wf = _shared(client, world, other_user, permission="editor")
        path = f"/workflows/{wf['skillId']}/{wf['name']}"
        client.put(path, json=dict(DEFINITION, title="The owner moved on"))
        with TestClient(_app(other_user)) as other:
            stale = other.put(path, json=dict(DEFINITION, title="Mine", expectedVersion=2))
        assert stale.status_code == 409
        assert stale.json()["code"] == "version_conflict"
        assert stale.json()["document"]["workflow"]["permission"] == "editor"

    def test_can_edit_never_adds_a_workflow_to_the_skill(self, client, world, other_user):
        wf = _shared(client, world, other_user, permission="editor")
        with TestClient(_app(other_user)) as other:
            assert other.put(f"/workflows/{wf['skillId']}/another", json=DEFINITION).status_code == 403
        assert [r["filename"] for r in _resources(client, wf["skillId"])] == ["workflow.proposal-review.md"]

    def test_the_owner_changes_and_removes_a_share(self, client, world, other_user):
        wf = _shared(client, world, other_user, permission="viewer")
        path = f"/workflows/{wf['skillId']}/{wf['name']}"

        changed = client.patch(f"{path}/shares", json={"email": "Other@Example.com", "permission": "editor"})
        assert changed.json()["sharedWith"] == [{"email": "other@example.com", "permission": "editor"}]
        missing = client.patch(f"{path}/shares", json={"email": "nobody@example.com", "permission": "editor"})
        assert missing.status_code == 404

        removed = client.request("DELETE", f"{path}/shares", json={"emails": ["other@example.com"]})
        assert removed.json()["sharedWith"] == []
        with TestClient(_app(other_user)) as other:
            assert other.get(path).status_code == 404
            assert other.get("/workflows").json()["workflows"] == []

    def test_addresses_are_checked_and_the_owner_is_skipped(self, client, world, author_user):
        wf = _create(client, title="Proposal review")
        path = f"/workflows/{wf['skillId']}/{wf['name']}/shares"
        assert client.post(path, json={"emails": ["not an address"]}).status_code == 422
        assert client.post(path, json={"emails": [author_user.email]}).status_code == 422
        both = client.post(path, json={"emails": ["a@example.com", "A@example.com ", author_user.email]}).json()
        assert both["sharedWith"] == [{"email": "a@example.com", "permission": "viewer"}]

    def test_only_the_owner_manages_shares(self, client, world, other_user, third_user):
        wf = _shared(client, world, other_user, permission="editor")
        path = f"/workflows/{wf['skillId']}/{wf['name']}/shares"
        with TestClient(_app(third_user)) as stranger:
            assert stranger.get(path).status_code == 404
            assert stranger.post(path, json={"emails": ["third@example.com"]}).status_code == 404
            assert stranger.patch(path, json={"email": "other@example.com", "permission": "viewer"}).status_code == 404
            assert stranger.request("DELETE", path, json={"emails": ["other@example.com"]}).status_code == 404
        with TestClient(_app(other_user)) as editor:
            assert editor.patch(path, json={"email": "other@example.com", "permission": "viewer"}).status_code == 404
            assert editor.request("DELETE", path, json={"emails": ["other@example.com"]}).status_code == 404
        assert client.get(path).json()["sharedWith"] == [{"email": "other@example.com", "permission": "editor"}]

    def test_deleting_the_workflow_deletes_its_shares(self, client, world, other_user):
        wf = _shared(client, world, other_user, permission="viewer")
        assert client.delete(f"/workflows/{wf['skillId']}/{wf['name']}").status_code == 204
        assert asyncio.run(workflow_sharing.get_workflow_share_store().list_for_email(other_user.email)) == []

    def test_a_share_made_by_someone_who_no_longer_owns_the_skill_opens_nothing(
        self, client, world, author_user, other_user, user_skill_service
    ):
        """A reused skill id, or any other owner change, never inherits an old share."""
        wf = _shared(client, world, other_user, permission="editor")
        asyncio.run(
            user_skill_service.repository.update_skill(wf["skillId"], {"owner_id": "someone-new"}, admin_user_id="x")
        )
        with TestClient(_app(other_user)) as other:
            assert other.get(f"/workflows/{wf['skillId']}/{wf['name']}").status_code == 404
            assert other.get("/workflows").json()["workflows"] == []

    def test_a_shared_carrier_never_reaches_the_recipients_skills(self, client, world, other_user):
        """Shares are read by the workflow surfaces only, never by the skill picker or a turn."""
        wf = _shared(client, world, other_user, permission="editor")
        with TestClient(_app(other_user)) as other:
            assert other.get("/skills/mine").json()["skills"] == []
        assert wf["skillId"] not in asyncio.run(world.accessible(other_user))


class TestSharePermissionRule:
    """``workflow_skill_permission``: the one rule the sheet, run create and the Runtime share."""

    @staticmethod
    def _skill(owner: str = "owner-1", status: str = "active"):
        return SimpleNamespace(skill_id="s-1", owner_id=owner, status=status)

    @staticmethod
    def _store(share=None, *, fails: bool = False):
        class _Store:
            async def get(self, skill_id, email):
                if fails:
                    raise RuntimeError("down")
                return share

        return _Store()

    @staticmethod
    def _share(permission="editor", owner="owner-1"):
        return workflow_sharing.WorkflowShare(skill_id="s-1", email="u@example.com", permission=permission, owner_id=owner)

    @staticmethod
    def _user(user_id="u-1"):
        return User(user_id=user_id, email="U@example.com", name="U", roles=[])

    @staticmethod
    async def _none(user):
        return []

    @staticmethod
    async def _granted(user):
        return ["s-1"]

    def _rule(self, skill, *, store=None, accessible=None, user=None):
        return asyncio.run(
            workflow_sharing.workflow_skill_permission(
                skill, user or self._user(), store=store or self._store(), accessible=accessible or self._none
            )
        )

    def test_the_owner(self):
        assert self._rule(self._skill(owner="u-1", status="disabled")) == "owner"

    def test_a_share_gives_its_permission(self):
        assert self._rule(self._skill(), store=self._store(self._share("editor"))) == "editor"
        assert self._rule(self._skill(), store=self._store(self._share("viewer"))) == "viewer"

    def test_a_role_grant_is_can_use(self):
        assert self._rule(self._skill(), accessible=self._granted) == "viewer"

    def test_a_share_outranks_a_role_grant(self):
        assert self._rule(self._skill(), store=self._store(self._share("editor")), accessible=self._granted) == "editor"

    def test_an_inactive_skill_is_nobody_elses(self):
        skill = self._skill(status="disabled")
        assert self._rule(skill, store=self._store(self._share("editor")), accessible=self._granted) is None

    def test_a_share_from_a_former_owner_counts_for_nothing(self):
        assert self._rule(self._skill(), store=self._store(self._share(owner="someone-else"))) is None

    def test_a_failed_share_read_is_no_share(self):
        assert self._rule(self._skill(), store=self._store(fails=True)) is None
        assert self._rule(self._skill(), store=self._store(fails=True), accessible=self._granted) == "viewer"

    def test_no_skill(self):
        assert self._rule(None) is None


# --- The Agents a shared workflow needs (§11.2) ---------------------------------------------------

#: DEFINITION with its own Agent, which the author owns.
WITH_AGENT = dict(DEFINITION, agentId="AST-home")


def _saved(client, definition=WITH_AGENT) -> str:
    wf = _create(client, title="Proposal review")
    path = f"/workflows/{wf['skillId']}/{wf['name']}"
    resp = client.put(path, json=definition)
    assert resp.status_code == 200, resp.text
    return path


class TestTheWorkflowsAgent:
    def test_it_is_saved_read_back_and_shown_as_the_caller_sees_it(self, client, world, author_user):
        world.own("AST-home", author_user, name="Reviewer")
        path = _saved(client)
        doc = client.get(path).json()

        assert doc["workflow"]["agentId"] == "AST-home"
        assert doc["workflow"]["agent"]["name"] == "Reviewer" and doc["workflow"]["agent"]["canRun"] is True
        assert doc["sheet"]["startable"] is True
        # A save without it clears it.
        cleared = client.put(path, json=dict(DEFINITION, agentId="")).json()
        assert "agentId" not in cleared["workflow"] and "agent" not in cleared["workflow"]

    def test_a_starter_who_cant_use_it_is_blocked(self, client, world, author_user, other_user):
        world.own("AST-home", author_user)
        path = _saved(client)
        client.post(f"{path}/shares", json={"emails": [other_user.email]})
        world.agents[other_user.user_id] = {"AST-gen": _agent("Generalist"), "AST-fis": _agent("Fiscal reader")}
        with TestClient(_app(other_user)) as other:
            sheet = other.get(path).json()["sheet"]

        assert sheet["startable"] is False
        assert [b["code"] for b in sheet["blockers"]] == ["workflow_agent_unavailable"]

    def test_a_bad_id_is_refused(self, client):
        wf = _create(client, title="Proposal review")
        resp = client.put(f"/workflows/{wf['skillId']}/{wf['name']}", json=dict(DEFINITION, agentId="not an id"))
        assert resp.status_code == 400 and "not an Agent id" in resp.json()["detail"]


DESCRIPTION = "Reviews a draft against the solicitation. Not an official review."


class TestTheDescription:
    """``description`` (#2787): saved, read back, and on the list row without a second read."""

    def test_it_is_saved_read_back_and_listed(self, client, world, author_user):
        path = _saved(client, dict(DEFINITION, description=f"  {DESCRIPTION} "))
        doc = client.get(path).json()

        assert doc["workflow"]["description"] == DESCRIPTION
        listed = client.get("/workflows").json()["workflows"]
        assert [w.get("description") for w in listed] == [DESCRIPTION]

    def test_a_save_without_it_clears_it(self, client):
        path = _saved(client, DEFINITION)
        bare = client.get(path).json()["workflow"]["fingerprint"]
        client.put(path, json=dict(DEFINITION, description=DESCRIPTION))
        cleared = client.put(path, json=dict(DEFINITION, description="")).json()

        assert "description" not in cleared["workflow"]
        # The digest goes back to the one it had before the description was added.
        assert cleared["workflow"]["fingerprint"] == bare
        assert "description" not in client.get("/workflows").json()["workflows"][0]

    def test_only_a_description_change_moves_the_version(self, client):
        path = _saved(client, DEFINITION)
        before = client.get(path).json()["workflow"]
        after = client.put(path, json=dict(DEFINITION, description=DESCRIPTION)).json()

        assert after["written"] is True and after["workflow"]["version"] == before["version"] + 1
        assert after["workflow"]["fingerprint"] != before["fingerprint"]

    def test_too_long_or_two_lines_is_refused(self, client):
        wf = _create(client, title="Proposal review")
        path = f"/workflows/{wf['skillId']}/{wf['name']}"

        assert client.put(path, json=dict(DEFINITION, description="x" * 601)).status_code == 422
        # Trimmed before it is measured: 600 characters with spaces around them is saved.
        padded = client.put(path, json=dict(DEFINITION, description=f"  {'x' * 600}  "))
        assert padded.status_code == 200 and padded.json()["workflow"]["description"] == "x" * 600
        resp = client.put(path, json=dict(DEFINITION, description="first\nsecond"))
        assert resp.status_code == 400 and "line break" in resp.json()["detail"]


class TestTheLockedRequest:
    """``requestLocked`` (#2822): saved, read back, cleared, and part of what a run uses."""

    def test_it_is_saved_read_back_and_cleared(self, client):
        path = _saved(client, dict(DEFINITION, requestLocked=True))
        assert client.get(path).json()["workflow"]["requestLocked"] is True

        cleared = client.put(path, json=dict(DEFINITION, requestLocked=False)).json()
        assert "requestLocked" not in cleared["workflow"]

    def test_only_a_lock_change_moves_the_version(self, client):
        path = _saved(client, DEFINITION)
        before = client.get(path).json()["workflow"]
        after = client.put(path, json=dict(DEFINITION, requestLocked=True)).json()

        assert after["written"] is True and after["workflow"]["version"] == before["version"] + 1
        assert after["workflow"]["fingerprint"] != before["fingerprint"]

    def test_it_is_kept_without_a_request(self, client):
        path = _saved(client, dict(DEFINITION, request=None, requestLocked=True))
        doc = client.get(path).json()["workflow"]
        assert doc["requestLocked"] is True and "request" not in doc


class TestSharingTheAgents:
    def _people(self, client, path, *emails, agent_ids=()):
        return client.post(f"{path}/shares", json={"emails": list(emails), "agentIds": list(agent_ids)})

    def test_the_dialog_lists_every_agent_and_who_cant_use_it(self, client, world, author_user):
        world.own("AST-home", author_user, name="Reviewer", visibility="PRIVATE")
        world.exposed["AST-home"] = ["coen_nsf_quick_review"]
        path = _saved(client)
        self._people(client, path, "a@example.com", "b@example.com")
        world.agent_rows["AST-home"] = {"a@example.com": "editor"}

        agents = client.get(f"{path}/shares").json()["agents"]

        home = agents[0]
        # The workflow's own Agent first, then the steps' in table order.
        assert [a["agentId"] for a in agents] == ["AST-home", "AST-gen", "AST-fis"]
        assert home["runsIn"] is True and home["canShare"] is True and home["visibility"] == "PRIVATE"
        # An editor row reaches a PRIVATE Agent; nobody else does.
        assert home["missing"] == ["b@example.com"]
        assert home["skills"] == ["coen_nsf_quick_review"]
        assert agents[2]["reason"] == "not_yours" and agents[2]["steps"] == ["fiscal"]

    def test_sharing_people_with_agent_ids_shares_those_agents_with_everyone(self, client, world, author_user):
        world.own("AST-home", author_user, visibility="PRIVATE")
        path = _saved(client)
        self._people(client, path, "a@example.com")
        world.agent_rows["AST-home"] = {"a@example.com": "editor"}

        resp = self._people(client, path, "b@example.com", agent_ids=["AST-home"])

        assert resp.status_code == 200, resp.text
        # Widened, since a viewer row grants nothing on a PRIVATE Agent, and the editor kept.
        assert world.widened == ["AST-home"]
        assert world.agent_rows["AST-home"] == {"a@example.com": "editor", "b@example.com": "viewer"}
        assert resp.json()["agents"][0]["missing"] == []

    def test_a_public_agent_needs_nothing(self, client, world, author_user):
        world.own("AST-home", author_user, visibility="PUBLIC")
        path = _saved(client)
        resp = self._people(client, path, "a@example.com", agent_ids=["AST-home"])

        assert resp.json()["agents"][0]["missing"] == []
        assert world.agent_rows == {} and world.widened == []

    def test_someone_elses_agent_is_refused_and_nothing_is_written(self, client, world, author_user):
        path = _saved(client, DEFINITION)
        resp = self._people(client, path, "a@example.com", agent_ids=["AST-gen"])

        assert resp.status_code == 422 and resp.json()["detail"] == "You can share only Agents you own"
        assert client.get(f"{path}/shares").json()["sharedWith"] == []

    def test_an_agent_the_workflow_doesnt_use_is_refused(self, client, world, author_user):
        world.own("AST-elsewhere", author_user)
        path = _saved(client, DEFINITION)
        resp = self._people(client, path, "a@example.com", agent_ids=["AST-elsewhere"])
        assert resp.status_code == 422 and resp.json()["detail"] == "This workflow doesn't use that Agent"

    def test_a_projects_harness_is_never_shared(self, client, world, author_user):
        world.own("AST-home", author_user, kind="project")
        path = _saved(client)
        assert client.get(f"{path}/shares").json()["agents"][0]["reason"] == "project"
        assert self._people(client, path, "a@example.com", agent_ids=["AST-home"]).status_code == 422

    def test_share_with_them_backfills_a_workflow_shared_before(self, client, world, author_user):
        world.own("AST-home", author_user)
        path = _saved(client)
        assert client.post(f"{path}/shares/agents", json={"agentIds": ["AST-home"]}).status_code == 422
        self._people(client, path, "a@example.com", "b@example.com")

        resp = client.post(f"{path}/shares/agents", json={"agentIds": ["AST-home"]})

        assert resp.status_code == 200, resp.text
        assert world.agent_rows["AST-home"] == {"a@example.com": "viewer", "b@example.com": "viewer"}
        assert world.widened == []

    def test_only_the_owner_sees_or_shares_the_agents(self, client, world, author_user, other_user):
        world.own("AST-home", author_user)
        path = _saved(client)
        self._people(client, path, other_user.email)
        client.patch(f"{path}/shares", json={"email": other_user.email, "permission": "editor"})
        with TestClient(_app(other_user)) as other:
            shares = other.get(f"{path}/shares").json()
            backfill = other.post(f"{path}/shares/agents", json={"agentIds": ["AST-home"]})

        assert shares["agents"] == [] and shares["canManage"] is False
        assert backfill.status_code == 404
