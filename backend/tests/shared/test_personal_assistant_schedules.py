"""A personal assistant's schedules, PA.5 (docs/specs/personal-assistants.md §4.4, §7).

Pinned here: setup makes each blueprint schedule a personal watch schedule on the copy
(no project, ``postToThread``, no ``enabledTools`` snapshot, the blueprint's budget, run
window and switches, the brief at the user's hour in their zone) carrying its blueprint
link; setup refuses before writing anything when it can't make them, and undoes itself
when a write fails; scheduled runs are turned on from setup; adoption brings a schedule's
prompt and standing instructions to the new version only where the user left them, each
text judged apart, under a condition that a concurrent edit wins; ``DELETE`` removes them.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Dict

import boto3
import pytest

from apis.app_api.agent_designer.services import binding_validation
from apis.app_api.personal_assistant import service as pa_service
from apis.app_api.personal_assistant.service import PersonalAssistantError, PersonalAssistantService
from apis.app_api.runs import grant_access
from apis.shared.auth.models import User
from apis.shared.personal_assistants import copies
from apis.shared.personal_assistants import schedules as pa_schedules
from apis.shared.personal_assistants.adoption import read_copy_item
from apis.shared.personal_assistants.models import (
    AddScheduleRequest,
    AssistantAccess,
    AssistantSetupRequest,
    AssistantUpdateRequest,
    BlueprintContent,
    BlueprintSchedule,
    StartThreadRequest,
)
from apis.shared.personal_assistants.hello import first_name
from apis.shared.personal_assistants.repository import BlueprintRepository, reset_blueprint_repository
from apis.shared.personal_assistants.schedules import (
    apply_sync,
    plan_sync,
    setup_schedule_args,
    sync_before_run,
    text_hash,
)
from apis.shared.scheduled_prompts import service as sched_service
from apis.shared.scheduled_prompts.models import ScheduledPrompt
from apis.shared.scheduled_prompts.service import (
    create_scheduled_prompt,
    list_scheduled_prompts,
    read_scheduled_prompt,
    update_scheduled_prompt,
)
from apis.shared.threads import ThreadRepository
from apis.shared.threads.posting import ThreadPostStore

AWS_REGION = "us-east-1"
TEMPLATES = "test-agent-templates"
ROLES = "test-app-roles"
BP = "bp-aaaaaaaaaaaa"
USER = User(email="member@example.edu", user_id="user-1", name="Member", roles=["Staff"])

BRIEF = {
    "id": "s-0000000b",
    "role": "brief",
    "promptText": "Write the morning brief.",
    "cadence": "daily",
    "hourLocal": 7,
    "includeHeld": True,
    "maxCostPerDay": "0.25",
}
WATCH = {
    "id": "s-0000000a",
    "role": "watch",
    "promptText": "Check what changed.",
    "cadence": "interval",
    "intervalValue": 30,
    "intervalUnit": "minutes",
    "maxCostPerDay": "0.75",
    "activeHours": {"start": "07:00", "end": "22:00"},
    "actWithoutAsking": ["calendar/create_event"],
}
WATCH_B = {
    "id": "s-0000000c",
    "role": "watch",
    "promptText": "Send the weekly digest.",
    "cadence": "weekly",
    "hourLocal": 8,
    "maxCostPerDay": "0.25",
}


def _content(**overrides) -> BlueprintContent:
    base: Dict[str, Any] = dict(
        name="Chief of staff",
        instructions="Brief the user each morning.",
        model_id="us.example.model-a",
        tools={"required": ["calendar"]},
        schedules=[BRIEF, WATCH],
        standing_instructions="Only what needs me.",
    )
    base.update(overrides)
    return BlueprintContent(**base)


def _version_item(content: BlueprintContent, version: int = 1) -> Dict[str, Any]:
    return {"version": version, "content": content.to_item()}


# ── pure ────────────────────────────────────────────────────────────────────


class TestBlueprintSchedule:
    def test_a_run_window_is_for_an_interval_only(self):
        with pytest.raises(ValueError):
            BlueprintSchedule(**{**BRIEF, "activeHours": {"start": "07:00", "end": "22:00"}})
        assert BlueprintSchedule(**WATCH).active_hours.start == "07:00"

    def test_a_weekday_is_kept_for_a_weekly_cadence_only(self):
        assert BlueprintSchedule(**{**BRIEF, "weekday": 3}).weekday is None
        assert BlueprintSchedule(**{**BRIEF, "cadence": "weekly", "weekday": 3}).weekday == 3

    def test_an_interval_under_fifteen_minutes_is_refused(self):
        with pytest.raises(ValueError):
            BlueprintSchedule(**{**WATCH, "intervalValue": 1})
        assert BlueprintSchedule(**{**WATCH, "intervalValue": 15}).interval_value == 15

    def test_ids_are_assigned_once_and_kept(self):
        content = _content(schedules=[{**BRIEF, "id": None}, WATCH])
        named = content.with_schedule_ids()
        assert named.schedules[1].id == WATCH["id"] and named.schedules[0].id.startswith("s-")
        assert named.with_schedule_ids() is named

    def test_a_save_without_ids_keeps_the_drafts_ids_in_place(self):
        draft = _content(schedules=[BRIEF, WATCH])
        resent = _content(schedules=[{**BRIEF, "id": None}, {**WATCH, "id": None}])
        assert [s.id for s in resent.with_schedule_ids(previous=draft).schedules] == [BRIEF["id"], WATCH["id"]]
        # A different role in that place is a different schedule.
        swapped = _content(schedules=[{**WATCH, "id": None}, {**BRIEF, "id": None}])
        ids = [s.id for s in swapped.with_schedule_ids(previous=draft).schedules]
        assert not set(ids) & {BRIEF["id"], WATCH["id"]} and len(set(ids)) == 2

    def test_ids_are_unique_within_a_blueprint(self):
        with pytest.raises(ValueError):
            _content(schedules=[WATCH, {**WATCH, "role": "watch"}])


def test_the_assistant_service_reaches_grants_through_no_route_module():
    """Setup turns runs on through ``runs.grant_access``, never ``runs.routes`` (review #7)."""
    import inspect

    source = inspect.getsource(pa_service)
    assert "runs.routes" not in source and "runs import routes" not in source
    from apis.shared.personal_assistants import schedules as pa_schedules

    assert "_get_table" not in inspect.getsource(pa_schedules)


class TestSetupArgs:
    def test_labels_count_within_a_role(self):
        args = setup_schedule_args(
            _version_item(_content(schedules=[WATCH, BRIEF, WATCH_B])),
            assistant_id="A",
            assistant_name="Ada",
            timezone_name="UTC",
        )
        assert [a["label"] for a in args] == ["Ada: check-in", "Ada: brief", "Ada: check-in 2"]
        assert [a["blueprint_link"]["blueprintScheduleId"] for a in args] == [WATCH["id"], BRIEF["id"], WATCH_B["id"]]

    def test_each_schedule_is_a_personal_watch_schedule_on_the_copy(self):
        brief, watch = setup_schedule_args(
            _version_item(_content()),
            assistant_id="AST-1",
            assistant_name="Ada",
            timezone_name="America/Boise",
            brief_hour=6,
            default_budget=Decimal("0.50"),
        )
        for args in (brief, watch):
            assert args["assistant_id"] == "AST-1" and args["mode"] == "watch" and args["post_to_thread"] is True
            assert args["enabled_tools"] is None and args["timezone_name"] == "America/Boise"
            assert args["standing_instructions"] == "Only what needs me."
            assert "project_id" not in args
        assert brief["hour_local"] == 6 and brief["include_held"] is True and brief["active_hours"] is None
        assert brief["max_cost_per_day"] == Decimal("0.25")
        assert watch["interval_value"] == 30 and watch["active_hours"].end == "22:00"
        assert watch["include_held"] is False and watch["act_without_asking"] == ["calendar/create_event"]
        assert brief["blueprint_link"] == {
            "blueprintScheduleId": BRIEF["id"],
            "blueprintScheduleRole": "brief",
            "blueprintVersion": 1,
            "blueprintPromptHash": text_hash("Write the morning brief."),
            "blueprintPromptVersion": 1,
            "blueprintInstructionsHash": text_hash("Only what needs me."),
            "blueprintInstructionsVersion": 1,
        }

    def test_exemptions_the_role_lacks_are_left_out(self):
        _brief, watch = setup_schedule_args(
            _version_item(_content()),
            assistant_id="A",
            assistant_name="Ada",
            timezone_name="UTC",
            may_exempt=lambda entry: False,
        )
        assert watch["act_without_asking"] is None

    def test_a_version_without_ids_makes_schedules_that_dont_follow(self):
        item = _version_item(_content())
        for schedule in item["content"]["schedules"]:
            schedule.pop("id")
        brief, _ = setup_schedule_args(item, assistant_id="A", assistant_name="Ada", timezone_name="UTC")
        assert brief["blueprint_link"] == {"blueprintScheduleRole": "brief", "blueprintVersion": 1}

    def test_the_blueprint_hour_stands_without_a_choice_and_weekly_defaults_to_monday(self):
        weekly = {**BRIEF, "cadence": "weekly"}
        (args,) = setup_schedule_args(
            _version_item(_content(schedules=[weekly])),
            assistant_id="AST-1",
            assistant_name="Ada",
            timezone_name="UTC",
        )
        assert args["hour_local"] == 7 and args["weekday"] == 0

    def test_a_missing_budget_is_filled_in_only_where_one_is_required(self):
        item = _version_item(_content(schedules=[{**BRIEF, "maxCostPerDay": None}]))
        item["content"]["schedules"].append({**WATCH, "maxCostPerDay": None})  # data, past the model's check
        brief, watch = setup_schedule_args(
            item, assistant_id="A", assistant_name="Ada", timezone_name="UTC", default_budget=Decimal("0.5")
        )
        assert brief["max_cost_per_day"] is None and watch["max_cost_per_day"] == Decimal("0.5")

    def test_line_endings_dont_count_as_an_edit(self):
        assert text_hash("one\r\ntwo") == text_hash("one\ntwo") and text_hash(None) == text_hash("")


def _linked(prompt: str = "Write the morning brief.", instructions: str = "Only what needs me.", **over) -> ScheduledPrompt:
    fields = dict(
        scheduleId="sched-000000000001",
        userId=USER.user_id,
        label="Ada: brief",
        promptText=prompt,
        cadence="daily",
        hourLocal=7,
        timezone="UTC",
        standingInstructions=instructions or None,
        blueprintScheduleId=BRIEF["id"],
        blueprintScheduleRole="brief",
        blueprintVersion=1,
        blueprintPromptHash=text_hash("Write the morning brief."),
        blueprintPromptVersion=1,
        blueprintInstructionsHash=text_hash("Only what needs me."),
        blueprintInstructionsVersion=1,
        createdAt="2026-12-08T00:00:00Z",
        updatedAt="2026-12-08T00:00:00Z",
    )
    fields.update(over)
    return ScheduledPrompt.model_validate(fields)


class TestPlanSync:
    V2 = _content(
        schedules=[{**BRIEF, "promptText": "Write a shorter brief."}, WATCH],
        standing_instructions="Only what needs me today.",
    ).to_item()

    def test_untouched_texts_follow_the_version(self):
        plan = plan_sync(_linked(), 2, self.V2)
        assert plan.prompt_text == "Write a shorter brief." and plan.prompt_hash == text_hash("Write a shorter brief.")
        assert plan.standing_instructions == "Only what needs me today." and plan.kept == []

    def test_an_edited_prompt_is_kept_while_the_instructions_still_follow(self):
        plan = plan_sync(_linked(prompt="My own brief."), 2, self.V2)
        assert plan.prompt_text is None and plan.prompt_hash is None and plan.kept == ["promptText"]
        assert plan.standing_instructions == "Only what needs me today."

    def test_edited_instructions_are_kept(self):
        plan = plan_sync(_linked(instructions="Everything, please."), 2, self.V2)
        assert plan.standing_instructions is None and plan.kept == ["standingInstructions"]
        assert plan.prompt_text == "Write a shorter brief."

    def test_cleared_blueprint_instructions_clear_untouched_ones(self):
        plan = plan_sync(_linked(), 2, _content(standing_instructions="").to_item())
        assert plan.standing_instructions == "" and plan.instructions_hash == text_hash("")

    def test_a_reordered_blueprint_follows_by_id(self):
        v2 = _content(schedules=[WATCH, {**BRIEF, "promptText": "Brief, moved."}]).to_item()
        assert plan_sync(_linked(), 2, v2).prompt_text == "Brief, moved."

    def test_a_dropped_schedule_detaches_and_never_takes_another_text(self):
        v2 = _content(schedules=[{**WATCH, "role": "watch"}]).to_item()
        plan = plan_sync(_linked(), 2, v2)
        assert plan.detach and not plan.changes_text and plan.prompt_hash is None

    def test_a_reverted_edit_follows_on_the_next_read(self):
        # v2 kept the user's edit; they then put v1's text back while the copy is on v2.
        reverted = _linked(blueprintVersion=2)
        plan = plan_sync(reverted, 2, self.V2)
        assert plan.prompt_text == "Write a shorter brief."
        assert plan_sync(_linked(blueprintVersion=2, blueprintPromptVersion=2, blueprintInstructionsVersion=2), 2, self.V2) is None

    def test_exemptions_the_new_version_took_away_are_taken_away(self):
        v1 = _content(schedules=[BRIEF, {**WATCH, "actWithoutAsking": ["calendar/create_event", "drive/move"]}]).to_item()
        v2 = _content(schedules=[BRIEF, {**WATCH, "actWithoutAsking": ["drive/move"]}]).to_item()
        watch = _linked(
            blueprintScheduleId=WATCH["id"],
            blueprintScheduleRole="watch",
            promptText=WATCH["promptText"],
            blueprintPromptHash=text_hash(WATCH["promptText"]),
            actWithoutAsking=["calendar/create_event", "drive/move", "gmail/label"],
        )
        plan = plan_sync(watch, 2, v2, v1)
        assert plan.act_without_asking == ["drive/move", "gmail/label"]
        # Without the version it was reconciled with, nothing is narrowed.
        assert plan_sync(watch, 2, v2).act_without_asking is None

    def test_nothing_for_a_current_or_unlinked_schedule(self):
        assert plan_sync(_linked(blueprintVersion=2, blueprintPromptVersion=2, blueprintInstructionsVersion=2), 2, self.V2) is None
        assert plan_sync(_linked(blueprintScheduleRole=None), 2, self.V2) is None


# ── the service (moto) ──────────────────────────────────────────────────────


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


@pytest.fixture()
def svc(assistants_table, sessions_metadata_table, monkeypatch):
    _create_table(TEMPLATES)
    _create_table(ROLES)
    monkeypatch.setenv("DYNAMODB_AGENT_TEMPLATES_TABLE_NAME", TEMPLATES)
    monkeypatch.setenv("DYNAMODB_APP_ROLES_TABLE_NAME", ROLES)
    monkeypatch.setenv("AWS_REGION", AWS_REGION)
    monkeypatch.delenv("SCHEDULED_RUNS_ENABLED", raising=False)
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    monkeypatch.setenv("STANDING_THREADS_ENABLED", "true")
    reset_blueprint_repository()
    repo = BlueprintRepository(TEMPLATES, ROLES, AWS_REGION)
    state = SimpleNamespace(version=0, repo=repo, grant=True, grant_requests=[], tools={"*"})

    async def offered(_user):
        return BP

    async def access(_user, _model_id, refs):
        return AssistantAccess()

    async def validate(_user, *, bindings=None, **_kw):
        return None

    async def delete_thread(user_id, assistant_id):
        return None

    async def grant(request, user):
        state.grant_requests.append((request, user.user_id))
        return object() if state.grant else None

    def publish(content: BlueprintContent) -> None:
        if state.version == 0:
            repo.create(BP, content, "admin-1")
        state.version += 1
        repo.publish(BP, content, state.version, "admin-1", "admin@example.edu", model_provider="bedrock")

    monkeypatch.setattr(pa_service, "resolve_blueprint_for_user", offered)
    monkeypatch.setattr(pa_service, "_access", access)
    monkeypatch.setattr(binding_validation, "validate_agent_write", validate)
    monkeypatch.setattr(pa_service, "_delete_thread_pointer", delete_thread)
    monkeypatch.setattr(grant_access, "enable_grant_if_possible", grant)

    class Grants:
        async def get_active_grant(self, user_id):
            state.grant_reads.append(user_id)
            if state.grant_read_fails:
                raise RuntimeError("grant table unreachable")
            return object() if state.grant else None

    state.grant_reads = []
    state.grant_read_fails = False
    monkeypatch.setattr(grant_access, "get_headless_grant_service", lambda: Grants())

    async def granted(_user):
        return state.tools

    monkeypatch.setattr(pa_service, "_granted_tools", granted)
    state.publish = publish
    state.service = PersonalAssistantService()
    yield state
    reset_blueprint_repository()


def _setup(**overrides) -> AssistantSetupRequest:
    body: Dict[str, Any] = dict(blueprint_id=BP, timezone="America/Boise", brief={"hourLocal": 6})
    body.update(overrides)
    return AssistantSetupRequest(**body)


def _raw(schedule_id: str) -> Dict[str, Any]:
    return (
        boto3.resource("dynamodb", region_name=AWS_REGION)
        .Table("test-sessions-metadata")
        .get_item(Key={"PK": f"USER#{USER.user_id}", "SK": f"SCHEDPROMPT#{schedule_id}"})["Item"]
    )


REQUEST = object()


@pytest.mark.asyncio
class TestSetup:
    async def test_setup_creates_the_blueprints_schedules(self, svc):
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup(), REQUEST)
        assistant_id = state.assistant.assistant_id
        assert [(v.role, v.cadence, v.hour_local) for v in state.schedules] == [
            ("brief", "daily", 6),
            ("watch", "interval", None),
        ]
        assert not any(v.customized for v in state.schedules)
        assert state.scheduled_runs_enabled is True and svc.grant_requests == [(REQUEST, USER.user_id)]

        brief = _raw(state.schedules[0].schedule_id)
        assert brief["assistantId"] == assistant_id and brief["mode"] == "watch" and brief["postToThread"] is True
        assert brief["includeHeld"] is True and brief["timezone"] == "America/Boise" and brief["hourLocal"] == 6
        assert "projectId" not in brief and "enabledTools" not in brief and "modelId" not in brief
        assert brief["ownerEmail"] == "member@example.edu" and brief["maxCostPerDay"] == Decimal("0.25")
        assert brief["blueprintScheduleRole"] == "brief" and brief["blueprintVersion"] == 1
        assert brief["blueprintPromptHash"] == text_hash(brief["promptText"])
        assert brief["label"] == "Chief of staff: brief"
        watch = _raw(state.schedules[1].schedule_id)
        assert watch["activeHours"] == {"start": "07:00", "end": "22:00"}
        assert watch["actWithoutAsking"] == ["calendar/create_event"]
        assert watch["standingInstructions"] == "Only what needs me."

    async def test_setup_says_when_scheduled_runs_arent_on(self, svc):
        svc.grant = False
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup(), REQUEST)
        assert state.scheduled_runs_enabled is False and len(state.schedules) == 2

    async def test_a_blueprint_without_schedules_makes_none_and_needs_no_zone(self, svc):
        svc.publish(_content(schedules=[]))
        state = await svc.service.set_up(USER, _setup(timezone=None), REQUEST)
        assert state.schedules == [] and state.scheduled_runs_enabled is None and svc.grant_requests == []

    async def test_a_read_and_an_edit_say_whether_scheduled_runs_are_on(self, svc):
        """§8.1: ``GET`` and ``PATCH`` read the grant, so a client can offer to turn runs on."""
        svc.publish(_content())
        await svc.service.set_up(USER, _setup(), REQUEST)
        assert svc.grant_reads == [], "setup knows from the grant it made"

        assert (await svc.service.get(USER)).scheduled_runs_enabled is True
        svc.grant = False
        assert (await svc.service.get(USER)).scheduled_runs_enabled is False
        edited = await svc.service.update(USER, AssistantUpdateRequest(name="Renamed"))
        assert edited.scheduled_runs_enabled is False
        assert svc.grant_reads == [USER.user_id] * 3

    async def test_an_unreadable_grant_reads_as_unknown(self, svc):
        svc.publish(_content())
        await svc.service.set_up(USER, _setup(), REQUEST)
        svc.grant_read_fails = True
        state = await svc.service.get(USER)
        assert state.scheduled_runs_enabled is None and len(state.schedules) == 2

    async def test_a_copy_without_schedules_reads_no_grant(self, svc):
        svc.publish(_content(schedules=[]))
        await svc.service.set_up(USER, _setup(timezone=None), REQUEST)
        state = await svc.service.get(USER)
        assert state.scheduled_runs_enabled is None and svc.grant_reads == []

    async def test_no_schedules_while_scheduled_runs_are_switched_off(self, svc, monkeypatch):
        monkeypatch.setenv("SCHEDULED_RUNS_ENABLED", "false")
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup(), REQUEST)
        assert state.schedules == [] and await list_scheduled_prompts(USER.user_id) == []

    async def test_no_schedules_while_proactive_runs_are_off(self, svc, monkeypatch):
        monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "")
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup(), REQUEST)
        assert state.schedules == [] and await list_scheduled_prompts(USER.user_id) == []

    async def test_a_copy_made_without_schedules_gets_none_on_adoption(self, svc, monkeypatch):
        """A copy with no schedules (PA.2, or made while the chain was off) stays without them.

        Adoption never creates schedules: it can't tell "never had them" from "the user
        deleted them", and a deleted brief must stay deleted (§7). PA.7's "add it back"
        is the path, and the PR says so.
        """
        monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "")
        svc.publish(_content())
        await svc.service.set_up(USER, _setup(), REQUEST)
        monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
        svc.publish(_v2())
        state = await svc.service.get(USER)
        assert state.schedules == [] and await list_scheduled_prompts(USER.user_id) == []
        # …and says what it could add back (PA.7).
        assert [m.id for m in state.missing_schedules] == ["s-0000000b", "s-0000000a"]

    async def test_exemptions_the_users_role_lacks_are_left_out(self, svc):
        svc.tools = {"drive"}
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup(), REQUEST)
        assert "actWithoutAsking" not in _raw(state.schedules[1].schedule_id)

    async def test_create_refuses_an_interval_under_the_floor(self, svc):
        with pytest.raises(ValueError):
            await create_scheduled_prompt(
                user_id=USER.user_id,
                label="Hot",
                prompt_text="x",
                cadence="interval",
                hour_local=0,
                timezone_name="UTC",
                interval_value=1,
                interval_unit="minutes",
            )

    async def test_a_time_zone_is_required_and_nothing_is_written_without_one(self, svc):
        svc.publish(_content())
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.set_up(USER, _setup(timezone=None), REQUEST)
        assert e.value.status_code == 400 and copies.read_pointer(USER.user_id) is None

    async def test_an_unknown_time_zone_is_refused_by_the_body(self):
        with pytest.raises(ValueError):
            _setup(timezone="Mars/Olympus")

    async def test_no_room_for_the_schedules_refuses_before_writing(self, svc, monkeypatch):
        monkeypatch.setenv("SCHEDULED_RUNS_MAX_PER_USER", "2")
        await create_scheduled_prompt(
            user_id=USER.user_id, label="Mine", prompt_text="x", cadence="daily", hour_local=9, timezone_name="UTC"
        )
        svc.publish(_content())
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.set_up(USER, _setup(), REQUEST)
        assert e.value.status_code == 400 and "room for 1" in e.value.message
        assert copies.read_pointer(USER.user_id) is None and len(await list_scheduled_prompts(USER.user_id)) == 1

    async def test_a_failed_schedule_write_undoes_the_setup(self, svc, monkeypatch):
        svc.publish(_content())
        real = sched_service.create_scheduled_prompt
        calls = []

        async def flaky(**kwargs):
            calls.append(kwargs["label"])
            if len(calls) == 2:
                raise RuntimeError("throttled")
            return await real(**kwargs)

        monkeypatch.setattr(sched_service, "create_scheduled_prompt", flaky)
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.set_up(USER, _setup(), REQUEST)
        assert e.value.status_code == 503
        assert copies.read_pointer(USER.user_id) is None and await list_scheduled_prompts(USER.user_id) == []
        assert svc.repo.get(BP).copies == {}
        # Undone, so the user can try again.
        monkeypatch.setattr(sched_service, "create_scheduled_prompt", real)
        assert len((await svc.service.set_up(USER, _setup(), REQUEST)).schedules) == 2

    async def test_a_failed_schedule_write_also_removes_the_memory_space(self, svc, monkeypatch):
        """PA.3 with PA.5: an undone setup takes its space too, and only after the copy is gone."""
        svc.publish(_content())
        purged = []

        async def made(_user, _assistant_id, _name, _template):
            return "space-1"

        async def purge(_user, assistant_id, space_id):
            purged.append((space_id, copies.read_pointer(USER.user_id)))

        async def down(**_kwargs):
            raise RuntimeError("throttled")

        monkeypatch.setattr(pa_service, "_create_space", made)
        monkeypatch.setattr(pa_service, "_purge_space", purge)
        monkeypatch.setattr(sched_service, "create_scheduled_prompt", down)
        with pytest.raises(PersonalAssistantError):
            await svc.service.set_up(USER, _setup(), REQUEST)
        assert purged == [("space-1", None)]

    async def test_delete_removes_the_space_and_the_schedules_after_the_copy(self, svc, monkeypatch):
        svc.publish(_content())
        steps = []

        async def made(_user, _assistant_id, _name, _template):
            return "space-1"

        async def purge(_user, _assistant_id, space_id):
            steps.append(("space", space_id, copies.read_pointer(USER.user_id)))

        monkeypatch.setattr(pa_service, "_create_space", made)
        monkeypatch.setattr(pa_service, "_purge_space", purge)
        state = await svc.service.set_up(USER, _setup(), REQUEST)
        assert state.assistant.personal_space_id == "space-1" and len(state.schedules) == 2
        assert await svc.service.delete(USER) is True
        assert steps == [("space", "space-1", None)]
        assert await list_scheduled_prompts(USER.user_id) == []

    async def test_schedules_a_failed_delete_left_are_swept(self, svc, monkeypatch):
        svc.publish(_content())
        await svc.service.set_up(USER, _setup(), REQUEST)

        async def broken(user_id, assistant_id):
            raise RuntimeError("throttled")

        # The copy goes, its schedules don't.
        real = pa_service._delete_copy_schedules
        monkeypatch.setattr(pa_service, "_delete_copy_schedules", broken)
        with pytest.raises(RuntimeError):
            await svc.service.delete(USER)
        assert len(await list_scheduled_prompts(USER.user_id)) == 2
        monkeypatch.setattr(pa_service, "_delete_copy_schedules", real)
        mine = await create_scheduled_prompt(
            user_id=USER.user_id, label="Mine", prompt_text="x", cadence="daily", hour_local=9, timezone_name="UTC"
        )
        # A retried delete finds no copy, and still sweeps them; the user's own schedule stays.
        assert await svc.service.delete(USER) is False
        assert [s.schedule_id for s in await list_scheduled_prompts(USER.user_id)] == [mine.schedule_id]

    async def test_setup_sweeps_leftovers_before_counting_room(self, svc, monkeypatch):
        monkeypatch.setenv("SCHEDULED_RUNS_MAX_PER_USER", "2")
        svc.publish(_content())
        for args in setup_schedule_args(
            _version_item(_content()), assistant_id="AST-gone", assistant_name="Old", timezone_name="UTC"
        ):
            await create_scheduled_prompt(user_id=USER.user_id, **args)
        state = await svc.service.set_up(USER, _setup(), REQUEST)
        schedules = await list_scheduled_prompts(USER.user_id)
        assert len(schedules) == 2 and {s.assistant_id for s in schedules} == {state.assistant.assistant_id}

    async def test_delete_removes_the_copys_schedules_and_no_others(self, svc):
        svc.publish(_content())
        await svc.service.set_up(USER, _setup(), REQUEST)
        mine = await create_scheduled_prompt(
            user_id=USER.user_id, label="Mine", prompt_text="x", cadence="daily", hour_local=9, timezone_name="UTC"
        )
        assert await svc.service.delete(USER) is True
        assert [s.schedule_id for s in await list_scheduled_prompts(USER.user_id)] == [mine.schedule_id]


V2_BRIEF = "Write a shorter brief."


def _v2() -> BlueprintContent:
    return _content(
        schedules=[{**BRIEF, "promptText": V2_BRIEF}, {**WATCH, "promptText": "Check again."}],
        standing_instructions="Only what needs me today.",
    )


@pytest.mark.asyncio
class TestAdoption:
    async def test_get_brings_untouched_schedules_to_the_new_version(self, svc):
        svc.publish(_content())
        setup = await svc.service.set_up(USER, _setup(), REQUEST)
        brief_id, watch_id = (v.schedule_id for v in setup.schedules)
        # The user edits the watcher's prompt and the brief's hour; the hour is theirs either way.
        await update_scheduled_prompt(USER.user_id, watch_id, prompt_text="My own check.", hour_local=5)
        svc.publish(_v2())

        state = await svc.service.get(USER)
        assert state.assistant.blueprint_version == 2
        brief = read_scheduled_prompt(USER.user_id, brief_id)
        assert brief.prompt_text == V2_BRIEF and brief.blueprint_version == 2
        assert brief.standing_instructions == "Only what needs me today." and brief.hour_local == 6
        watch = read_scheduled_prompt(USER.user_id, watch_id)
        assert watch.prompt_text == "My own check." and watch.blueprint_version == 2
        assert watch.standing_instructions == "Only what needs me today."
        assert [v.customized for v in state.schedules] == [False, True]

    async def test_an_edit_reverted_after_a_version_kept_it_follows_again(self, svc):
        svc.publish(_content())
        setup = await svc.service.set_up(USER, _setup(), REQUEST)
        brief_id = setup.schedules[0].schedule_id
        await update_scheduled_prompt(USER.user_id, brief_id, prompt_text="Mine.")
        svc.publish(_v2())
        state = await svc.service.get(USER)
        assert read_scheduled_prompt(USER.user_id, brief_id).prompt_text == "Mine."
        assert state.schedules[0].customized is True
        # The user puts the blueprint's text back: it isn't left on an old version's prompt.
        await update_scheduled_prompt(USER.user_id, brief_id, prompt_text=BRIEF["promptText"])
        state = await svc.service.get(USER)
        assert read_scheduled_prompt(USER.user_id, brief_id).prompt_text == V2_BRIEF
        assert state.schedules[0].customized is False

    async def test_removing_a_schedule_never_hands_its_copy_another_ones_text(self, svc):
        svc.publish(_content(schedules=[BRIEF, WATCH, WATCH_B]))
        setup = await svc.service.set_up(USER, _setup(), REQUEST)
        _brief, watch_a, watch_b = (v.schedule_id for v in setup.schedules)
        svc.publish(_content(schedules=[BRIEF, {**WATCH_B, "promptText": "Send the digest, shorter."}]))
        state = await svc.service.get(USER)
        a = read_scheduled_prompt(USER.user_id, watch_a)
        assert a.prompt_text == WATCH["promptText"] and a.cadence == "interval"
        assert a.blueprint_prompt_hash is None and a.blueprint_version == 2
        assert read_scheduled_prompt(USER.user_id, watch_b).prompt_text == "Send the digest, shorter."
        follows = {v.schedule_id: v.follows_blueprint for v in state.schedules}
        assert follows == {_brief: True, watch_a: False, watch_b: True}

    async def test_reordering_the_blueprint_keeps_each_copy_on_its_own_schedule(self, svc):
        svc.publish(_content(schedules=[BRIEF, WATCH, WATCH_B]))
        setup = await svc.service.set_up(USER, _setup(), REQUEST)
        _brief, watch_a, watch_b = (v.schedule_id for v in setup.schedules)
        svc.publish(
            _content(
                schedules=[
                    {**WATCH_B, "promptText": "B, moved."},
                    BRIEF,
                    {**WATCH, "promptText": "A, moved."},
                ]
            )
        )
        await svc.service.get(USER)
        assert read_scheduled_prompt(USER.user_id, watch_a).prompt_text == "A, moved."
        assert read_scheduled_prompt(USER.user_id, watch_b).prompt_text == "B, moved."

    async def test_a_withdrawn_exemption_is_withdrawn_from_the_copy(self, svc):
        svc.publish(_content())
        setup = await svc.service.set_up(USER, _setup(), REQUEST)
        watch_id = setup.schedules[1].schedule_id
        await update_scheduled_prompt(
            USER.user_id, watch_id, act_without_asking=["calendar/create_event", "gmail/label"]
        )
        svc.publish(_content(schedules=[BRIEF, {**WATCH, "actWithoutAsking": []}]))
        await svc.service.get(USER)
        assert read_scheduled_prompt(USER.user_id, watch_id).act_without_asking == ["gmail/label"]

    async def test_instructions_the_user_cleared_stay_cleared(self, svc):
        svc.publish(_content())
        setup = await svc.service.set_up(USER, _setup(), REQUEST)
        brief_id = setup.schedules[0].schedule_id
        await update_scheduled_prompt(USER.user_id, brief_id, standing_instructions="")
        assert "standingInstructions" not in _raw(brief_id)
        svc.publish(_v2())
        await svc.service.get(USER)
        brief = read_scheduled_prompt(USER.user_id, brief_id)
        assert brief.standing_instructions is None and brief.prompt_text == V2_BRIEF and brief.blueprint_version == 2

    async def test_instructions_the_blueprint_cleared_are_removed(self, svc):
        svc.publish(_content())
        setup = await svc.service.set_up(USER, _setup(), REQUEST)
        svc.publish(_content(standing_instructions=""))
        await svc.service.get(USER)
        assert "standingInstructions" not in _raw(setup.schedules[0].schedule_id)

    async def test_patch_syncs_too(self, svc):
        svc.publish(_content())
        setup = await svc.service.set_up(USER, _setup(), REQUEST)
        svc.publish(_v2())
        await svc.service.update(USER, AssistantUpdateRequest(name="Ada"))
        assert read_scheduled_prompt(USER.user_id, setup.schedules[0].schedule_id).prompt_text == V2_BRIEF

    async def test_an_edit_that_lands_mid_sync_wins(self, svc):
        svc.publish(_content())
        setup = await svc.service.set_up(USER, _setup(), REQUEST)
        brief_id = setup.schedules[0].schedule_id
        stale = read_scheduled_prompt(USER.user_id, brief_id)
        await update_scheduled_prompt(USER.user_id, brief_id, prompt_text="Edited meanwhile.")
        plan = plan_sync(stale, 2, _v2().to_item())
        assert apply_sync(stale, plan) is False
        fresh = read_scheduled_prompt(USER.user_id, brief_id)
        assert fresh.prompt_text == "Edited meanwhile." and fresh.blueprint_version == 1

    async def test_the_worker_syncs_the_schedule_it_runs(self, svc):
        svc.publish(_content())
        setup = await svc.service.set_up(USER, _setup(), REQUEST)
        svc.publish(_v2())
        copy_item = read_copy_item(setup.assistant.assistant_id)
        from apis.shared.personal_assistants.adoption import adopt_latest_sync

        adopted = adopt_latest_sync(copy_item).item
        brief = read_scheduled_prompt(USER.user_id, setup.schedules[0].schedule_id)
        ran = await sync_before_run(brief, adopted)
        assert ran.prompt_text == V2_BRIEF and ran.blueprint_version == 2
        assert read_scheduled_prompt(USER.user_id, brief.schedule_id).prompt_text == V2_BRIEF
        # The other schedule waits for its own run, or the next GET.
        assert read_scheduled_prompt(USER.user_id, setup.schedules[1].schedule_id).blueprint_version == 1

    async def test_the_worker_runs_on_the_old_text_when_the_sync_fails(self, svc, monkeypatch):
        schedule = _linked()

        def broken(*_a, **_k):
            raise RuntimeError("table unavailable")

        monkeypatch.setattr(pa_schedules, "sync_schedules", broken)
        copy_item = {"kind": "personal", "blueprintId": BP, "blueprintVersion": 2}
        assert await sync_before_run(schedule, copy_item) is schedule
        assert await sync_before_run(schedule, None) is schedule


# ── add it back (PA.7, §7) ───────────────────────────────────────────────────


class TestSummaries:
    def test_each_schedule_is_summarized_as_setup_labels_it(self):
        content = _content(schedules=[BRIEF, WATCH, WATCH_B]).to_item()
        summaries = pa_schedules.schedule_summaries(content, "Ada")
        assert [(s["id"], s["label"]) for s in summaries] == [
            ("s-0000000b", "Ada: brief"),
            ("s-0000000a", "Ada: check-in"),
            ("s-0000000c", "Ada: check-in 2"),
        ]
        brief, watch, weekly = summaries
        assert brief["hourLocal"] == 7 and brief["intervalValue"] is None and brief["weekday"] is None
        assert watch["hourLocal"] is None and watch["intervalValue"] == 30
        assert watch["activeHours"] == {"start": "07:00", "end": "22:00"}
        assert weekly["weekday"] == pa_schedules.DEFAULT_WEEKDAY

    def test_only_schedules_with_no_linked_copy_are_missing(self):
        content = _content(schedules=[BRIEF, WATCH]).to_item()
        linked = _linked()  # the brief
        assert pa_schedules.missing_schedule_ids(content, [linked]) == ["s-0000000a"]
        assert pa_schedules.missing_schedule_ids(content, []) == ["s-0000000b", "s-0000000a"]

    def test_a_version_without_ids_reports_nothing_missing(self):
        content = {"schedules": [{k: v for k, v in BRIEF.items() if k != "id"}]}
        assert pa_schedules.missing_schedule_ids(content, []) == []

    def test_setup_args_for_one_id_keep_its_label(self):
        item = _version_item(_content(schedules=[BRIEF, WATCH, WATCH_B]))
        args = setup_schedule_args(
            item, assistant_id="ast-1", assistant_name="Ada", timezone_name="UTC", only_id="s-0000000c"
        )
        assert [a["label"] for a in args] == ["Ada: check-in 2"]


@pytest.mark.asyncio
class TestAddBack:
    async def test_the_offer_lists_what_setup_will_make(self, svc):
        svc.publish(_content())
        state = await svc.service.get(USER)
        assert [(s.role, s.hour_local) for s in state.offer.schedules] == [("brief", 7), ("watch", None)]

    async def test_the_offer_lists_no_schedules_while_runs_cant_make_them(self, svc, monkeypatch):
        monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "")
        svc.publish(_content())
        assert (await svc.service.get(USER)).offer.schedules == []

    async def test_a_deleted_brief_is_missing_and_can_be_added_back(self, svc):
        svc.publish(_content())
        setup = await svc.service.set_up(USER, _setup(), REQUEST)
        assert setup.missing_schedules == []
        brief_id = setup.schedules[0].schedule_id
        await sched_service.delete_scheduled_prompt(USER.user_id, brief_id)

        state = await svc.service.get(USER)
        assert [m.id for m in state.missing_schedules] == ["s-0000000b"]
        assert state.missing_schedules[0].label == "Chief of staff: brief"

        svc.grant_requests.clear()
        body = AddScheduleRequest(blueprint_schedule_id="s-0000000b", timezone="America/Boise", hour_local=5)
        added = await svc.service.add_schedule(USER, body, REQUEST)
        assert added.missing_schedules == [] and added.scheduled_runs_enabled is True
        assert [(v.role, v.hour_local) for v in added.schedules] == [("brief", 5), ("watch", None)]
        assert svc.grant_requests == [(REQUEST, USER.user_id)]
        raw = _raw(added.schedules[0].schedule_id)
        assert raw["blueprintScheduleId"] == "s-0000000b" and raw["timezone"] == "America/Boise"
        assert raw["assistantId"] == setup.assistant.assistant_id and raw["postToThread"] is True
        assert raw["label"] == "Chief of staff: brief"

    async def test_a_schedule_the_copy_has_is_refused(self, svc):
        svc.publish(_content())
        await svc.service.set_up(USER, _setup(), REQUEST)
        body = AddScheduleRequest(blueprint_schedule_id="s-0000000a", timezone="UTC")
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.add_schedule(USER, body, REQUEST)
        assert e.value.status_code == 409
        assert len(await list_scheduled_prompts(USER.user_id)) == 2

    async def test_an_unknown_schedule_is_404(self, svc):
        svc.publish(_content())
        await svc.service.set_up(USER, _setup(), REQUEST)
        body = AddScheduleRequest(blueprint_schedule_id="s-ffffffff", timezone="UTC")
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.add_schedule(USER, body, REQUEST)
        assert e.value.status_code == 404

    async def test_without_a_copy_is_404(self, svc):
        svc.publish(_content())
        body = AddScheduleRequest(blueprint_schedule_id="s-0000000b", timezone="UTC")
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.add_schedule(USER, body, REQUEST)
        assert e.value.status_code == 404

    async def test_refused_while_scheduled_runs_cant_make_it(self, svc, monkeypatch):
        svc.publish(_content())
        await svc.service.set_up(USER, _setup(), REQUEST)
        monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "")
        assert (await svc.service.get(USER)).missing_schedules == []
        body = AddScheduleRequest(blueprint_schedule_id="s-0000000b", timezone="UTC")
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.add_schedule(USER, body, REQUEST)
        assert e.value.status_code == 400

    async def test_no_room_is_refused_before_writing(self, svc, monkeypatch):
        svc.publish(_content())
        setup = await svc.service.set_up(USER, _setup(), REQUEST)
        await sched_service.delete_scheduled_prompt(USER.user_id, setup.schedules[0].schedule_id)
        monkeypatch.setattr(sched_service, "max_schedules_per_user", lambda: 1)
        body = AddScheduleRequest(blueprint_schedule_id="s-0000000b", timezone="UTC")
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.add_schedule(USER, body, REQUEST)
        assert e.value.status_code == 400
        assert len(await list_scheduled_prompts(USER.user_id)) == 1

    async def test_an_unreadable_schedule_list_reports_nothing_missing(self, svc, monkeypatch):
        svc.publish(_content())
        await svc.service.set_up(USER, _setup(), REQUEST)

        async def down(_user_id, _assistant_id):
            raise RuntimeError("down")

        monkeypatch.setattr(pa_service, "_copy_schedule_list", down)
        state = await svc.service.get(USER)
        assert state.schedules == [] and state.missing_schedules == []

    async def test_an_unknown_time_zone_is_refused_by_the_body(self):
        with pytest.raises(ValueError):
            AddScheduleRequest(blueprint_schedule_id="s-0000000b", timezone="Mars/Olympus")


@pytest.mark.asyncio
class TestHello:
    """Setup starts the thread with a hello, and opening it starts one that is missing (§8.2)."""

    @staticmethod
    def _posts(session_id: str):
        return ThreadPostStore().list_for_session(session_id=session_id, user_id=USER.user_id)

    async def test_setup_starts_the_thread_with_a_hello(self, svc):
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup(name="Robin"), REQUEST)
        thread = await ThreadRepository().get(USER.user_id, state.assistant.assistant_id)
        assert thread.title == "Robin" and thread.timezone == "America/Boise"
        (post,) = self._posts(thread.current_session_id)
        assert post["kind"] == "hello"
        assert post["text"] == (
            "Hi Member, I'm Robin, your personal assistant. Your brief arrives daily at 6:00 AM, and "
            "I'll check in when something needs you. What's on your plate today?"
        )
        opened = await svc.service.start_thread(USER, StartThreadRequest())
        assert not opened.created and opened.session_id == thread.current_session_id

    async def test_a_hello_promises_nothing_that_cant_run(self, svc):
        svc.grant = None
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup(), REQUEST)
        thread = await ThreadRepository().get(USER.user_id, state.assistant.assistant_id)
        assert "brief" not in self._posts(thread.current_session_id)[0]["text"]

    async def test_a_thread_that_cant_start_doesnt_stop_setup_and_opening_it_starts_it(self, svc, monkeypatch):
        async def fail(*_a, **_kw):
            raise RuntimeError("table unreachable")

        svc.publish(_content())
        with monkeypatch.context() as patched:
            patched.setattr(pa_service, "_start_thread", fail)
            state = await svc.service.set_up(USER, _setup(), REQUEST)
        assert await ThreadRepository().get(USER.user_id, state.assistant.assistant_id) is None
        opened = await svc.service.start_thread(USER, StartThreadRequest(timezone="UTC"))
        assert opened.created and self._posts(opened.session_id)[0]["kind"] == "hello"
        # The schedules' zone, not the caller's guess, so days turn over when the brief does.
        thread = await ThreadRepository().get(USER.user_id, state.assistant.assistant_id)
        assert thread.timezone == "America/Boise"

    async def test_without_an_assistant_there_is_no_thread_to_open(self, svc):
        with pytest.raises(PersonalAssistantError) as refused:
            await svc.service.start_thread(USER, StartThreadRequest())
        assert refused.value.status_code == 404


@pytest.mark.parametrize(
    "name,expected",
    [("Ada Lovelace", "Ada"), ("Lovelace, Ada M.", "Ada"), ("ada@example.edu", ""), ("user-1", ""), ("", ""), (None, "")],
)
def test_the_hello_greets_by_name_only_when_it_is_one(name, expected):
    assert first_name(name) == expected
