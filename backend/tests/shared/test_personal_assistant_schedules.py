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
from apis.app_api.runs import routes as runs_routes
from apis.shared.auth.models import User
from apis.shared.personal_assistants import copies
from apis.shared.personal_assistants import schedules as pa_schedules
from apis.shared.personal_assistants.adoption import read_copy_item
from apis.shared.personal_assistants.models import (
    AssistantAccess,
    AssistantSetupRequest,
    AssistantUpdateRequest,
    BlueprintContent,
    BlueprintSchedule,
)
from apis.shared.personal_assistants.repository import BlueprintRepository, reset_blueprint_repository
from apis.shared.personal_assistants.schedules import (
    apply_sync,
    blueprint_slots,
    plan_sync,
    schedule_label,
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

AWS_REGION = "us-east-1"
TEMPLATES = "test-agent-templates"
ROLES = "test-app-roles"
BP = "bp-aaaaaaaaaaaa"
USER = User(email="member@example.edu", user_id="user-1", name="Member", roles=["Staff"])

BRIEF = {
    "role": "brief",
    "promptText": "Write the morning brief.",
    "cadence": "daily",
    "hourLocal": 7,
    "includeHeld": True,
    "maxCostPerDay": "0.25",
}
WATCH = {
    "role": "watch",
    "promptText": "Check what changed.",
    "cadence": "interval",
    "intervalValue": 30,
    "intervalUnit": "minutes",
    "maxCostPerDay": "0.75",
    "activeHours": {"start": "07:00", "end": "22:00"},
    "actWithoutAsking": ["calendar/create_event"],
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


class TestSetupArgs:
    def test_slots_count_within_a_role(self):
        content = _content(schedules=[WATCH, BRIEF, WATCH]).to_item()
        assert [(r, s) for r, s, _ in blueprint_slots(content)] == [("watch", 0), ("brief", 0), ("watch", 1)]
        assert schedule_label("Ada", "watch", 1) == "Ada: check-in 2"
        assert schedule_label("Ada", "brief", 0) == "Ada: brief"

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
            "blueprintScheduleRole": "brief",
            "blueprintScheduleSlot": 0,
            "blueprintVersion": 1,
            "blueprintPromptHash": text_hash("Write the morning brief."),
            "blueprintInstructionsHash": text_hash("Only what needs me."),
        }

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
        blueprintScheduleRole="brief",
        blueprintScheduleSlot=0,
        blueprintVersion=1,
        blueprintPromptHash=text_hash("Write the morning brief."),
        blueprintInstructionsHash=text_hash("Only what needs me."),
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

    def test_a_dropped_schedule_only_moves_the_version(self):
        plan = plan_sync(_linked(), 2, _content(schedules=[WATCH]).to_item())
        assert plan.version == 2 and not plan.changes_text and plan.prompt_hash is None

    def test_nothing_for_a_current_or_unlinked_schedule(self):
        assert plan_sync(_linked(blueprintVersion=2), 2, self.V2) is None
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
    reset_blueprint_repository()
    repo = BlueprintRepository(TEMPLATES, ROLES, AWS_REGION)
    state = SimpleNamespace(version=0, repo=repo, grant=True, grant_requests=[])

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
    monkeypatch.setattr(runs_routes, "enable_grant_if_possible", grant)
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

    async def test_no_schedules_while_scheduled_runs_are_switched_off(self, svc, monkeypatch):
        monkeypatch.setenv("SCHEDULED_RUNS_ENABLED", "false")
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup(), REQUEST)
        assert state.schedules == [] and await list_scheduled_prompts(USER.user_id) == []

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

    async def test_a_reverted_edit_follows_again(self, svc):
        svc.publish(_content())
        setup = await svc.service.set_up(USER, _setup(), REQUEST)
        brief_id = setup.schedules[0].schedule_id
        await update_scheduled_prompt(USER.user_id, brief_id, prompt_text="Mine.")
        await update_scheduled_prompt(USER.user_id, brief_id, prompt_text=BRIEF["promptText"])
        svc.publish(_v2())
        await svc.service.get(USER)
        assert read_scheduled_prompt(USER.user_id, brief_id).prompt_text == V2_BRIEF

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
