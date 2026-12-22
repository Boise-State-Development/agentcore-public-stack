"""Personal-assistant blueprints, PA.1 (docs/specs/personal-assistants.md §3).

Pinned here:
  - the one-assistant-per-user rule (§3.2): role priority, then role id, then the
    blueprint's order within the role, then blueprint id;
  - the store: drafts, numbered immutable versions, a publish that changes nothing
    refused, a publish race lost cleanly, assignments written to both tables in one
    transaction and only for a published blueprint;
  - the checks: a model needs a usable catalog row by ``grants_model_access``, tools
    must be catalog tools and never both forbidden and required, role gaps warn;
  - the flag reader: opt-in, and only while standing threads are on.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Dict, List

import boto3
import pytest

from apis.shared.auth.models import User
from apis.shared.feature_flags import personal_assistants_enabled
from apis.shared.models.retirement import EffectiveModel
from apis.shared.personal_assistants import checks as checks_module
from apis.shared.personal_assistants import service as service_module
from apis.shared.personal_assistants.assignment import (
    Assignment,
    RoleRank,
    list_role_assignments_sync,
    next_order,
    offered_blueprint,
)
from apis.shared.personal_assistants.models import BlueprintContent, BlueprintSchedule
from apis.shared.personal_assistants.repository import BlueprintRepository
from apis.shared.personal_assistants.service import BlueprintError, BlueprintService
from apis.shared.rbac.models import AppRole, EffectivePermissions
from apis.shared.tools.models import ToolStatus

AWS_REGION = "us-east-1"
TEMPLATES = "test-agent-templates"
ROLES = "test-app-roles"
MODEL = "us.example.model-a"
ADMIN = User(email="admin@example.edu", user_id="admin-1", name="Admin", roles=["Admin"])


# ── the rule (§3.2) ─────────────────────────────────────────────────────────


class TestOfferedBlueprint:
    def test_none_without_assignments(self):
        assert offered_blueprint([RoleRank("staff", 10)], []) is None

    def test_ignores_roles_the_user_does_not_hold(self):
        assignments = [Assignment("faculty", "bp-aaaaaaaaaaaa", 0)]
        assert offered_blueprint([RoleRank("staff", 10)], assignments) is None

    def test_highest_priority_role_decides(self):
        roles = [RoleRank("student", 10), RoleRank("faculty", 50)]
        assignments = [
            Assignment("student", "bp-aaaaaaaaaaaa", 0),
            Assignment("faculty", "bp-bbbbbbbbbbbb", 0),
        ]
        assert offered_blueprint(roles, assignments) == "bp-bbbbbbbbbbbb"

    def test_equal_priority_breaks_on_role_id(self):
        roles = [RoleRank("staff", 10), RoleRank("advisor", 10)]
        assignments = [
            Assignment("staff", "bp-aaaaaaaaaaaa", 0),
            Assignment("advisor", "bp-bbbbbbbbbbbb", 5),
        ]
        assert offered_blueprint(roles, assignments) == "bp-bbbbbbbbbbbb"

    def test_a_role_without_assignments_falls_through(self):
        roles = [RoleRank("faculty", 50), RoleRank("student", 10)]
        assignments = [Assignment("student", "bp-aaaaaaaaaaaa", 0)]
        assert offered_blueprint(roles, assignments) == "bp-aaaaaaaaaaaa"

    def test_within_a_role_order_then_blueprint_id(self):
        roles = [RoleRank("staff", 10)]
        assignments = [
            Assignment("staff", "bp-cccccccccccc", 1),
            Assignment("staff", "bp-bbbbbbbbbbbb", 0),
            Assignment("staff", "bp-aaaaaaaaaaaa", 1),
        ]
        assert offered_blueprint(roles, assignments) == "bp-bbbbbbbbbbbb"
        tied = [Assignment("staff", "bp-cccccccccccc", 0), Assignment("staff", "bp-aaaaaaaaaaaa", 0)]
        assert offered_blueprint(roles, tied) == "bp-aaaaaaaaaaaa"

    def test_input_order_never_matters(self):
        roles = [RoleRank("a_role", 5), RoleRank("b_role", 5), RoleRank("c_role", 9)]
        assignments = [
            Assignment("a_role", "bp-aaaaaaaaaaaa", 0),
            Assignment("c_role", "bp-cccccccccccc", 3),
            Assignment("c_role", "bp-bbbbbbbbbbbb", 2),
        ]
        expected = offered_blueprint(roles, assignments)
        assert expected == "bp-bbbbbbbbbbbb"
        assert offered_blueprint(list(reversed(roles)), list(reversed(assignments))) == expected

    def test_next_order_goes_after_existing(self):
        assert next_order([]) == 0
        assert next_order([Assignment("r", "bp-aaaaaaaaaaaa", 0), Assignment("r", "bp-bbbbbbbbbbbb", 4)]) == 5


# ── the flag ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "threads_on,flag,expected",
    [
        (True, None, False),
        (True, "", False),
        (True, "false", False),
        (True, "1", False),
        (True, "true", True),
        (True, " TRUE ", True),
        (False, "true", False),
    ],
)
def test_flag_is_opt_in_and_needs_standing_threads(monkeypatch, threads_on, flag, expected):
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    monkeypatch.setenv("STANDING_THREADS_ENABLED", "true" if threads_on else "")
    if flag is None:
        monkeypatch.delenv("PERSONAL_ASSISTANTS_ENABLED", raising=False)
    else:
        monkeypatch.setenv("PERSONAL_ASSISTANTS_ENABLED", flag)
    assert personal_assistants_enabled() is expected


# ── models ──────────────────────────────────────────────────────────────────


def _content(**overrides) -> BlueprintContent:
    base = dict(
        name="Chief of staff",
        emoji="🗂️",
        instructions="Brief the user each morning. Ask before sending anything.",
        about_prompt="What should your assistant know about your work?",
        model_id=MODEL,
        memory_template="chief-of-staff",
        schedules=[
            BlueprintSchedule(role="brief", prompt_text="Write the brief.", cadence="weekday", hour_local=7, include_held=True),
            BlueprintSchedule(
                role="watch",
                prompt_text="Check for anything new.",
                cadence="interval",
                interval_value=30,
                interval_unit="minutes",
                max_cost_per_day="0.50",
            ),
        ],
    )
    base.update(overrides)
    return BlueprintContent(**base)


class TestContentModel:
    def test_a_short_interval_needs_a_budget(self):
        with pytest.raises(ValueError, match="maxCostPerDay"):
            BlueprintSchedule(role="watch", prompt_text="x", cadence="interval", interval_value=15, interval_unit="minutes")

    def test_a_daily_schedule_needs_an_hour(self):
        with pytest.raises(ValueError, match="hourLocal"):
            BlueprintSchedule(role="brief", prompt_text="x", cadence="daily")

    def test_only_one_brief(self):
        brief = BlueprintSchedule(role="brief", prompt_text="x", cadence="daily", hour_local=7)
        with pytest.raises(ValueError, match="one brief"):
            _content(schedules=[brief, brief])

    def test_tool_lists_are_deduped_in_order(self):
        content = _content(tools={"required": [" b ", "a", "b", ""], "forbidden": []})
        assert content.tools.required == ["b", "a"]

    def test_act_without_asking_entries_name_a_tool(self):
        with pytest.raises(ValueError, match="catalogId"):
            BlueprintSchedule(role="brief", prompt_text="x", cadence="daily", hour_local=7, act_without_asking=["gmail"])

    def test_round_trips_through_camel_case(self):
        content = _content()
        assert BlueprintContent.model_validate(content.to_item()).canonical() == content.canonical()
        assert "aboutPrompt" in content.canonical()


# ── checks ──────────────────────────────────────────────────────────────────


def _role(role_id: str, *, models=(), tools=(), priority=0, enabled=True) -> AppRole:
    return AppRole(
        role_id=role_id,
        display_name=role_id.title(),
        description="",
        effective_permissions=EffectivePermissions(tools=list(tools), models=list(models)),
        priority=priority,
        enabled=enabled,
    )


def _record(enabled: bool = True):
    return SimpleNamespace(enabled=enabled, available_to_roles=[], model_name="Model A")


def _tool(tool_id: str, status=ToolStatus.ACTIVE):
    return SimpleNamespace(tool_id=tool_id, display_name=tool_id, status=status)


@pytest.fixture()
def catalogs(monkeypatch):
    """Fake model and tool catalogs, editable per test."""
    state = SimpleNamespace(
        models={MODEL: _record()},
        retired={},
        catalog_read=True,
        tools={"gmail": _tool("gmail"), "calendar": _tool("calendar"), "send_mail": _tool("send_mail")},
    )

    async def fake_resolve(model_id):
        if not state.catalog_read:
            return EffectiveModel(requested_id=model_id, model_id=model_id, catalog_read=False)
        if model_id in state.retired:
            return EffectiveModel(requested_id=model_id, model_id=state.retired[model_id], record=state.models.get(state.retired[model_id]))
        return EffectiveModel(requested_id=model_id, model_id=model_id, record=state.models.get(model_id))

    async def fake_tools():
        return dict(state.tools)

    monkeypatch.setattr(checks_module, "resolve_effective_model", fake_resolve)
    monkeypatch.setattr(checks_module, "_load_tool_catalog", fake_tools)
    return state


def _codes(issues) -> Dict[str, bool]:
    return {i.code: i.blocking for i in issues}


@pytest.mark.asyncio
class TestChecks:
    async def test_a_complete_draft_has_no_blocking_findings(self, catalogs):
        issues = await checks_module.check_blueprint(_content(tools={"required": ["gmail"], "forbidden": ["send_mail"]}))
        assert not [i for i in issues if i.blocking]

    async def test_missing_pieces_block(self, catalogs):
        codes = _codes(await checks_module.check_blueprint(_content(instructions=" ", model_id=None, memory_template="nope")))
        assert codes["instructions_missing"] and codes["model_missing"] and codes["memory_template_unknown"]

    async def test_an_uncataloged_model_blocks(self, catalogs):
        codes = _codes(await checks_module.check_blueprint(_content(model_id="us.example.unknown")))
        assert codes == {"model_uncataloged": True}

    async def test_a_disabled_model_blocks(self, catalogs):
        catalogs.models[MODEL] = _record(enabled=False)
        assert _codes(await checks_module.check_blueprint(_content()))["model_disabled"] is True

    async def test_a_retired_model_blocks_and_names_its_successor(self, catalogs):
        catalogs.retired["us.example.old"] = MODEL
        issues = await checks_module.check_blueprint(_content(model_id="us.example.old"))
        assert issues[0].code == "model_retired" and MODEL in issues[0].message

    async def test_an_unreadable_catalog_blocks(self, catalogs):
        catalogs.catalog_read = False
        assert _codes(await checks_module.check_blueprint(_content()))["catalog_unavailable"] is True

    async def test_a_role_without_the_model_only_warns(self, catalogs):
        roles = [_role("staff", models=["other"]), _role("faculty", models=["*"])]
        issues = await checks_module.check_blueprint(_content(), roles)
        warnings = [i for i in issues if i.code == "role_model_not_granted"]
        assert len(warnings) == 1 and not warnings[0].blocking and "Staff" in warnings[0].message

    async def test_unknown_and_conflicting_tools_block(self, catalogs):
        content = _content(tools={"required": ["gmail::get_thread", "nope"], "recommended": ["calendar"], "forbidden": ["gmail"]})
        codes = _codes(await checks_module.check_blueprint(content))
        assert codes["tool_unknown"] is True and codes["tool_conflict"] is True

    async def test_a_whole_server_conflicts_with_one_of_its_tools_forbidden(self, catalogs):
        # The copy's rule (PA.4): a whole server would carry the forbidden tool with it.
        whole = _content(tools={"recommended": ["gmail"], "forbidden": ["gmail::send"]})
        assert _codes(await checks_module.check_blueprint(whole))["tool_conflict"] is True
        narrowed = _content(tools={"recommended": ["gmail::get_thread"], "forbidden": ["gmail::send"]})
        assert "tool_conflict" not in _codes(await checks_module.check_blueprint(narrowed))

    async def test_a_scoped_ref_resolves_by_its_base_id(self, catalogs):
        codes = _codes(await checks_module.check_blueprint(_content(tools={"required": ["gmail::get_thread"]})))
        assert "tool_unknown" not in codes

    async def test_a_disabled_tool_blocks_unless_forbidden(self, catalogs):
        catalogs.tools["send_mail"] = _tool("send_mail", ToolStatus.DISABLED)
        assert "tool_disabled" not in _codes(await checks_module.check_blueprint(_content(tools={"forbidden": ["send_mail"]})))
        assert _codes(await checks_module.check_blueprint(_content(tools={"recommended": ["send_mail"]})))["tool_disabled"]

    async def test_a_role_missing_a_required_tool_only_warns(self, catalogs):
        roles = [_role("staff", models=["*"], tools=["calendar"])]
        codes = _codes(await checks_module.check_blueprint(_content(tools={"required": ["gmail"]}), roles))
        assert codes["role_tool_not_granted"] is False

    async def test_act_without_asking_names_a_catalog_tool(self, catalogs):
        schedule = BlueprintSchedule(role="brief", prompt_text="x", cadence="daily", hour_local=7, act_without_asking=["nope/send"])
        assert _codes(await checks_module.check_blueprint(_content(schedules=[schedule])))["tool_unknown"] is True


# ── the store (moto) ────────────────────────────────────────────────────────


def _create_table(name: str) -> None:
    boto3.client("dynamodb", region_name=AWS_REGION).create_table(
        TableName=name,
        KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
        AttributeDefinitions=[
            {"AttributeName": "PK", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )


class _Audit:
    def __init__(self):
        self.records: List[dict] = []

    def record(self, **kw):
        self.records.append(kw)


@pytest.fixture()
def store(aws, monkeypatch, catalogs):
    _create_table(TEMPLATES)
    _create_table(ROLES)
    monkeypatch.setenv("DYNAMODB_AGENT_TEMPLATES_TABLE_NAME", TEMPLATES)
    monkeypatch.setenv("DYNAMODB_APP_ROLES_TABLE_NAME", ROLES)
    monkeypatch.setenv("AWS_REGION", AWS_REGION)

    roles = {
        "staff": _role("staff", models=["*"], tools=["*"], priority=10),
        "faculty": _role("faculty", models=["*"], tools=["*"], priority=50),
    }

    async def fake_load_roles(role_ids):
        return {r: roles[r] for r in role_ids if r in roles}

    audit = _Audit()
    monkeypatch.setattr(service_module, "_load_roles", fake_load_roles)
    monkeypatch.setattr(service_module, "get_audit_service", lambda: audit)
    repo = BlueprintRepository(TEMPLATES, ROLES, AWS_REGION)
    return SimpleNamespace(service=BlueprintService(repo), repo=repo, audit=audit, roles=roles)


@pytest.mark.asyncio
class TestStore:
    async def test_create_starts_a_draft_with_no_version(self, store):
        detail = await store.service.create(_content(), ADMIN)
        blueprint = detail.blueprint
        assert blueprint.blueprint_id.startswith("bp-") and blueprint.status == "draft"
        assert blueprint.latest_version == 0 and detail.versions == [] and detail.has_unpublished_changes
        assert store.audit.records[-1]["action"] == "personal_assistant.blueprint_created"
        assert "instructions" not in str(store.audit.records[-1]["after"])

    async def test_publish_writes_numbered_immutable_versions(self, store):
        bp = (await store.service.create(_content(), ADMIN)).blueprint.blueprint_id
        first = await store.service.publish(bp, ADMIN)
        assert first.blueprint.latest_version == 1 and first.blueprint.status == "published"
        assert not first.has_unpublished_changes

        await store.service.save_draft(bp, _content(instructions="Brief me at noon instead."), ADMIN)
        second = await store.service.publish(bp, ADMIN)
        assert [v.version for v in second.versions] == [2, 1]

        v1 = await store.service.get_version(bp, 1)
        assert v1.content.instructions.startswith("Brief the user each morning")
        assert v1.published_by_email == ADMIN.email
        assert store.audit.records[-1]["after"]["latestVersion"] == 2

    async def test_a_publish_that_changes_nothing_is_refused(self, store):
        bp = (await store.service.create(_content(), ADMIN)).blueprint.blueprint_id
        await store.service.publish(bp, ADMIN)
        with pytest.raises(BlueprintError) as e:
            await store.service.publish(bp, ADMIN)
        assert e.value.status_code == 409

    async def test_a_blocking_finding_refuses_the_publish(self, store):
        bp = (await store.service.create(_content(model_id=None), ADMIN)).blueprint.blueprint_id
        with pytest.raises(BlueprintError) as e:
            await store.service.publish(bp, ADMIN)
        assert e.value.status_code == 400 and e.value.issues[0].code == "model_missing"

    async def test_a_lost_publish_race_is_a_conflict(self, store):
        bp = (await store.service.create(_content(), ADMIN)).blueprint.blueprint_id
        store.repo.publish(bp, _content(), 1, "other-admin", "other@example.edu")
        from apis.shared.personal_assistants.repository import BlueprintConflict

        with pytest.raises(BlueprintConflict):
            store.repo.publish(bp, _content(name="Mine"), 1, ADMIN.user_id, ADMIN.email)
        assert store.repo.get_version(bp, 1).content.name == "Chief of staff"

    async def test_a_no_op_draft_save_writes_nothing(self, store):
        created = (await store.service.create(_content(), ADMIN)).blueprint
        audits = len(store.audit.records)
        again = await store.service.save_draft(created.blueprint_id, _content(), ADMIN)
        assert again.blueprint.updated_at == created.updated_at and len(store.audit.records) == audits

    async def test_a_save_that_changes_only_the_loop_sources_writes(self, store):
        """Every field counts toward the no-op check, not a list kept by hand (PA.6b)."""
        created = (await store.service.create(_content(), ADMIN)).blueprint
        saved = await store.service.save_draft(
            created.blueprint_id, _content(loop_sources=[{"source": "gmail", "readTool": "gmail::get_thread"}]), ADMIN
        )
        assert [loop.read_tool for loop in saved.blueprint.draft.loop_sources] == ["gmail::get_thread"]
        assert store.audit.records[-1]["changes"] == ["loopSources"]

    async def test_a_draft_save_audits_field_names_not_text(self, store):
        bp = (await store.service.create(_content(), ADMIN)).blueprint.blueprint_id
        await store.service.save_draft(bp, _content(instructions="Different."), ADMIN)
        record = store.audit.records[-1]
        assert record["action"] == "personal_assistant.blueprint_updated" and record["changes"] == ["instructions"]
        assert "Different." not in str(record)

    async def test_unknown_or_malformed_ids_are_not_found(self, store):
        for blueprint_id in ("bp-000000000000", "../TEMPLATE#x", "BLUEPRINT#bp"):
            with pytest.raises(BlueprintError) as e:
                await store.service.get(blueprint_id)
            assert e.value.status_code == 404

    async def test_roles_need_a_published_version(self, store):
        bp = (await store.service.create(_content(), ADMIN)).blueprint.blueprint_id
        with pytest.raises(BlueprintError) as e:
            await store.service.set_roles(bp, ["staff"], ADMIN)
        assert e.value.status_code == 400

    async def test_unknown_roles_are_refused(self, store):
        bp = (await store.service.create(_content(), ADMIN)).blueprint.blueprint_id
        await store.service.publish(bp, ADMIN)
        with pytest.raises(BlueprintError) as e:
            await store.service.set_roles(bp, ["staff", "ghost"], ADMIN)
        assert e.value.status_code == 400 and "ghost" in e.value.message

    async def test_assignment_writes_role_items_and_the_projection(self, store):
        first = (await store.service.create(_content(name="First"), ADMIN)).blueprint.blueprint_id
        second = (await store.service.create(_content(name="Second"), ADMIN)).blueprint.blueprint_id
        for bp in (first, second):
            await store.service.publish(bp, ADMIN)

        await store.service.set_roles(first, ["staff"], ADMIN)
        detail = await store.service.set_roles(second, ["staff", "faculty"], ADMIN)
        assert detail.blueprint.roles == ["faculty", "staff"]
        assert store.audit.records[-1]["action"] == "personal_assistant.roles_changed"

        staff = list_role_assignments_sync("staff")
        assert [(a.blueprint_id, a.order) for a in staff] == [(first, 0), (second, 1)]
        # The first blueprint assigned to a role keeps being what it offers.
        by_role = {v.role_id: v for v in detail.assignments}
        assert by_role["staff"].offered_blueprint_id == first
        assert by_role["staff"].shadowed_blueprint_ids == [second]
        assert by_role["faculty"].offered_blueprint_id == second
        # Faculty outranks staff, so someone holding both is offered the faculty one.
        ranks = [RoleRank(r.role_id, r.priority) for r in store.roles.values()]
        assert offered_blueprint(ranks, staff + list_role_assignments_sync("faculty")) == second

        listing = await store.service.list()
        assert [b.name for b in listing.blueprints] == ["First", "Second"]
        assert [v.role_id for v in listing.assignments] == ["faculty", "staff"]

    async def test_unassigning_deletes_the_role_item(self, store):
        bp = (await store.service.create(_content(), ADMIN)).blueprint.blueprint_id
        await store.service.publish(bp, ADMIN)
        await store.service.set_roles(bp, ["staff", "faculty"], ADMIN)
        detail = await store.service.set_roles(bp, ["faculty"], ADMIN)
        assert detail.blueprint.roles == ["faculty"]
        assert list_role_assignments_sync("staff") == []

    async def test_a_deleted_role_can_be_saved_away(self, store):
        # Deleting a role leaves its assignment and its id in the projection;
        # the next save must still go through and drop it.
        bp = (await store.service.create(_content(), ADMIN)).blueprint.blueprint_id
        await store.service.publish(bp, ADMIN)
        await store.service.set_roles(bp, ["staff", "faculty"], ADMIN)
        del store.roles["faculty"]

        detail = await store.service.set_roles(bp, ["staff", "faculty"], ADMIN)
        assert detail.blueprint.roles == ["staff"]
        assert list_role_assignments_sync("faculty") == []
        # A new unknown id is still refused.
        with pytest.raises(BlueprintError) as e:
            await store.service.set_roles(bp, ["staff", "ghost"], ADMIN)
        assert e.value.status_code == 400 and "ghost" in e.value.message

    async def test_role_changes_stay_within_one_transaction(self, store):
        for i in range(100):
            store.roles[f"r{i:03d}"] = _role(f"r{i:03d}", models=["*"], tools=["*"])
        bp = (await store.service.create(_content(), ADMIN)).blueprint.blueprint_id
        await store.service.publish(bp, ADMIN)
        first = [f"r{i:03d}" for i in range(50)]
        await store.service.set_roles(bp, first, ADMIN)

        # 50 puts + 50 deletes + METADATA = 101 items: refused, nothing written.
        with pytest.raises(BlueprintError) as e:
            await store.service.set_roles(bp, [f"r{i:03d}" for i in range(50, 100)], ADMIN)
        assert e.value.status_code == 400
        assert (await store.service.get(bp)).blueprint.roles == sorted(first)

        # 49 puts + 50 deletes + METADATA = exactly 100: one transaction.
        swapped = [f"r{i:03d}" for i in range(50, 99)]
        detail = await store.service.set_roles(bp, swapped, ADMIN)
        assert detail.blueprint.roles == sorted(swapped)
        assert list_role_assignments_sync("r000") == []

    async def test_a_stale_projection_refuses_the_whole_write(self, store):
        bp = (await store.service.create(_content(), ADMIN)).blueprint.blueprint_id
        await store.service.publish(bp, ADMIN)
        from apis.shared.personal_assistants.repository import BlueprintConflict

        with pytest.raises(BlueprintConflict):
            store.repo.replace_roles(
                bp, add=[("staff", 0)], remove=[], roles_after=["staff"], roles_before=["faculty"], actor_id="x"
            )
        assert list_role_assignments_sync("staff") == []

    async def test_the_template_picker_never_lists_a_blueprint(self, store):
        from apis.shared.agent_templates.repository import AgentTemplatesRepository
        from apis.shared.caching import config_cache

        await store.service.create(_content(), ADMIN)
        config_cache.invalidate(config_cache.AGENT_TEMPLATES)
        templates = await AgentTemplatesRepository(table_name=TEMPLATES, region=AWS_REGION).list_templates()
        assert templates == []


# ── the publish preview and copy counts (PA.2, §3.3) ────────────────────────


def _priced(cache_write=None, input_rate=None):
    return SimpleNamespace(
        enabled=True,
        available_to_roles=[],
        model_name="Model A",
        cache_write_price_per_million_tokens=cache_write,
        input_price_per_million_tokens=input_rate,
    )


@pytest.mark.asyncio
class TestPublishPreview:
    def _blueprint(self, copies, instructions="x" * 4_000):
        from apis.shared.personal_assistants.models import Blueprint

        item = {
            "PK": "BLUEPRINT#bp-aaaaaaaaaaaa",
            "SK": "METADATA",
            "blueprintId": "bp-aaaaaaaaaaaa",
            "name": "Chief of staff",
            "draft": _content(instructions=instructions).to_item(),
            "latestVersion": 2,
            "createdAt": "2026-12-07T00:00:00Z",
            "updatedAt": "2026-12-07T00:00:00Z",
            **{f"copiesV{v}": n for v, n in copies.items()},
        }
        return Blueprint.from_item(item)

    async def test_copy_counts_ignore_zero_and_junk(self):
        blueprint = self._blueprint({1: 0, 2: 3})
        assert blueprint.copies == {"2": 3} and blueprint.copy_count == 3

    async def test_priced_at_the_cache_write_rate(self, monkeypatch):
        async def resolve(model_id):
            return EffectiveModel(requested_id=model_id, model_id=model_id, record=_priced(cache_write=3.75))

        monkeypatch.setattr(service_module, "resolve_effective_model", resolve)
        preview = await service_module.publish_preview(self._blueprint({1: 2, 2: 8}))
        assert preview.copies == 10 and preview.instruction_tokens == 1_000
        assert preview.cache_write_usd_per_million == 3.75
        assert preview.estimated_usd == round(10 * 1_000 * 3.75 / 1_000_000, 4)

    async def test_falls_back_to_the_input_rate_times_the_write_premium(self, monkeypatch):
        async def resolve(model_id):
            return EffectiveModel(requested_id=model_id, model_id=model_id, record=_priced(input_rate=4.0))

        monkeypatch.setattr(service_module, "resolve_effective_model", resolve)
        preview = await service_module.publish_preview(self._blueprint({2: 1}))
        assert preview.cache_write_usd_per_million == 5.0

    async def test_an_unreadable_catalog_still_counts_copies(self, monkeypatch):
        async def resolve(model_id):
            raise RuntimeError("catalog down")

        monkeypatch.setattr(service_module, "resolve_effective_model", resolve)
        preview = await service_module.publish_preview(self._blueprint({2: 4}))
        assert preview.copies == 4 and preview.estimated_usd is None


# ── loop sources (PA.6b, §6.4) ─────────────────────────────────────────────


def _mcp_tool(tool_id: str, entries, protocol="mcp_external"):
    from apis.shared.tools.models import MCPToolEntry, ToolProtocol

    config = SimpleNamespace(
        tools=[MCPToolEntry(name=n, read_only=ro) for n, ro in entries], target_name="gw"
    )
    proto = ToolProtocol(protocol)
    return SimpleNamespace(
        tool_id=tool_id,
        display_name=tool_id,
        status=ToolStatus.ACTIVE,
        protocol=proto,
        mcp_config=config if proto == ToolProtocol.MCP_EXTERNAL else None,
        mcp_gateway_config=config if proto == ToolProtocol.MCP_GATEWAY else None,
    )


def _loops(*reads):
    return [{"source": r.split("::")[0], "readTool": r} for r in reads]


class TestLoopSourceModel:
    def test_the_read_call_must_be_a_tool_of_its_source(self):
        with pytest.raises(ValueError):
            _content(loop_sources=[{"source": "gmail", "readTool": "github::get_issue"}])

    def test_a_source_is_a_catalog_id_and_appears_once(self):
        with pytest.raises(ValueError):
            _content(loop_sources=[{"source": "gmail::get_thread", "readTool": "gmail::get_thread"}])
        with pytest.raises(ValueError):
            _content(loop_sources=_loops("gmail::get_thread", "gmail::get_message"))

    def test_refs_are_canonical_and_round_trip(self):
        content = _content(loop_sources=[{"source": " gmail", "readTool": "gmail:: get_thread"}])
        assert content.loop_sources[0].read_tool == "gmail::get_thread"
        assert content.to_item()["loopSources"] == [{"source": "gmail", "readTool": "gmail::get_thread"}]
        assert BlueprintContent.model_validate(content.to_item()).canonical() == content.canonical()

    def test_a_draft_saved_before_loop_sources_still_matches_its_version(self):
        old = {k: v for k, v in _content().canonical().items() if k != "loopSources"}
        assert BlueprintContent.model_validate(old).canonical() == _content().canonical()


@pytest.mark.asyncio
class TestLoopSourceChecks:
    async def test_a_role_granting_a_sibling_but_not_the_read_call_warns(self, catalogs):
        catalogs.tools["gmail"] = _mcp_tool("gmail", [("get_thread", True), ("send_message", False)])
        content = _content(loop_sources=_loops("gmail::get_thread"))
        sibling_only = _role("staff", models=["*"], tools=["gmail::send_message"])
        issues = await checks_module.check_blueprint(content, [sibling_only])
        found = [i for i in issues if i.code == "role_tool_not_granted" and i.field == "loopSources"]
        assert len(found) == 1 and not found[0].blocking
        assert "gmail::get_thread" in found[0].message

    async def test_a_role_granting_the_read_call_or_nothing_of_the_source_is_quiet(self, catalogs):
        catalogs.tools["gmail"] = _mcp_tool("gmail", [("get_thread", True), ("send_message", False)])
        content = _content(loop_sources=_loops("gmail::get_thread"))
        roles = [
            _role("whole", models=["*"], tools=["gmail"]),
            _role("scoped", models=["*"], tools=["gmail::get_thread", "gmail::send_message"]),
            _role("other", models=["*"], tools=["calendar"]),
            _role("admin", models=["*"], tools=["*"]),
        ]
        issues = await checks_module.check_blueprint(content, roles)
        assert not [i for i in issues if i.field == "loopSources"]

    async def test_a_required_source_whose_read_call_a_role_lacks_warns(self, catalogs):
        catalogs.tools["gmail"] = _mcp_tool("gmail", [("get_thread", True), ("send_message", False)])
        content = _content(tools={"required": ["gmail::send_message"]}, loop_sources=_loops("gmail::get_thread"))
        issues = await checks_module.check_blueprint(content, [_role("other", models=["*"], tools=["calendar"])])
        assert [i.field for i in issues if i.code == "role_tool_not_granted"] == ["tools.required", "loopSources"]

    async def test_a_read_call_the_catalog_marks_read_only_passes(self, catalogs):
        catalogs.tools["gmail"] = _mcp_tool("gmail", [("get_thread", True), ("send", False)])
        codes = _codes(await checks_module.check_blueprint(_content(loop_sources=_loops("gmail::get_thread"))))
        assert not any(code.startswith("loop_") or code == "tool_unknown" for code in codes)

    async def test_a_call_not_known_to_be_read_only_blocks(self, catalogs):
        catalogs.tools["gmail"] = _mcp_tool("gmail", [("get_thread", False), ("send", False)])
        issues = await checks_module.check_blueprint(_content(loop_sources=_loops("gmail::send")))
        found = [i for i in issues if i.code == "loop_read_not_read_only"]
        assert found and found[0].blocking and found[0].field == "loopSources"

    async def test_a_gateway_call_is_judged_by_its_entry(self, catalogs):
        catalogs.tools["issues"] = _mcp_tool("issues", [("get_issue", True)], protocol="mcp")
        assert not [i for i in await checks_module.check_blueprint(_content(loop_sources=_loops("issues::get_issue"))) if i.blocking]

    async def test_a_known_read_only_built_in_passes_and_an_unknown_one_blocks(self, catalogs):
        catalogs.tools["fetch_url_content"] = _tool("fetch_url_content")
        assert not [i for i in await checks_module.check_blueprint(_content(loop_sources=_loops("fetch_url_content"))) if i.blocking]
        codes = _codes(await checks_module.check_blueprint(_content(loop_sources=_loops("calendar"))))
        assert codes["loop_read_not_read_only"] is True

    async def test_a_whole_server_unknown_tool_or_unknown_source_blocks(self, catalogs):
        catalogs.tools["gmail"] = _mcp_tool("gmail", [("get_thread", True)])
        assert _codes(await checks_module.check_blueprint(_content(loop_sources=_loops("gmail"))))["loop_read_whole_server"]
        assert _codes(await checks_module.check_blueprint(_content(loop_sources=_loops("gmail::nope"))))["tool_unknown"]
        assert _codes(await checks_module.check_blueprint(_content(loop_sources=_loops("nope::x"))))["tool_unknown"]

    async def test_a_forbidden_read_call_blocks(self, catalogs):
        catalogs.tools["gmail"] = _mcp_tool("gmail", [("get_thread", True)])
        for forbidden in (["gmail::get_thread"], ["gmail"]):
            content = _content(tools={"forbidden": forbidden}, loop_sources=_loops("gmail::get_thread"))
            assert _codes(await checks_module.check_blueprint(content))["tool_conflict"] is True
