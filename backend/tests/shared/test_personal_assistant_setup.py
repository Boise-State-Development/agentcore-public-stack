"""The ``/assistant`` service against moto, PA.2 (docs/specs/personal-assistants.md §4.4).

Pinned here: setup only from the offered blueprint (403 otherwise), one copy per user
(409), forbidden sources refused (400), the caller's own tool access checked on sources,
GET adopting the latest version and showing its notice once, a no-op PATCH writing
nothing, and DELETE removing the copy and its thread. PA.4 adds the blueprint's lists on
every write: a whole server refused when one of its tools is forbidden, a required tool
never stored as a source, recommended tools offered only when granted, the sign-ins a
copy needs, and the Sources listing. The routes are in
``tests/apis/app_api/test_personal_assistant_routes.py``; this lives here for the moto
``assistants_table`` fixture.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict

import boto3
import pytest

from apis.app_api.agent_designer.services import binding_validation
from apis.app_api.personal_assistant import service as pa_service
from apis.app_api.personal_assistant.service import PersonalAssistantError, PersonalAssistantService
from apis.shared.auth.models import User
from apis.shared.personal_assistants import copies
from apis.shared.personal_assistants.adoption import read_copy_item
from apis.shared.personal_assistants.materialize import ABOUT_USER_SEPARATOR
from apis.shared.personal_assistants.models import (
    AssistantAccess,
    AssistantSetupRequest,
    AssistantUpdateRequest,
    BlueprintContent,
)
from apis.shared.personal_assistants.repository import BlueprintRepository, reset_blueprint_repository

AWS_REGION = "us-east-1"
TEMPLATES = "test-agent-templates"
ROLES = "test-app-roles"
BP = "bp-aaaaaaaaaaaa"
USER = User(email="member@example.edu", user_id="user-1", name="Member", roles=["Staff"])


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


def _content(**overrides) -> BlueprintContent:
    base: Dict[str, Any] = dict(
        name="Chief of staff",
        emoji="🗂️",
        instructions="Brief the user each morning.",
        about_prompt="What should your assistant know?",
        model_id="us.example.model-a",
        tools={"required": ["calendar"], "recommended": ["drive"], "forbidden": ["send_mail"]},
    )
    base.update(overrides)
    return BlueprintContent(**base)


@pytest.fixture()
def svc(assistants_table, monkeypatch):
    _create_table(TEMPLATES)
    _create_table(ROLES)
    monkeypatch.setenv("DYNAMODB_AGENT_TEMPLATES_TABLE_NAME", TEMPLATES)
    monkeypatch.setenv("DYNAMODB_APP_ROLES_TABLE_NAME", ROLES)
    monkeypatch.setenv("AWS_REGION", AWS_REGION)
    reset_blueprint_repository()
    repo = BlueprintRepository(TEMPLATES, ROLES, AWS_REGION)
    state = SimpleNamespace(
        offered=BP,
        granted={"calendar", "drive", "gmail"},
        threads_deleted=[],
        version=0,
        repo=repo,
        tools_unreadable=False,
    )

    async def offered(_user):
        return state.offered

    async def access(_user, _model_id, refs):
        return AssistantAccess(model_available=True, unavailable_tools=[r for r in refs if r not in state.granted])

    async def validate(_user, *, bindings=None, **_kw):
        denied = [b.ref for b in bindings or [] if b.ref.split("::")[0] not in state.granted]
        if denied:
            raise binding_validation.BindingValidationError(f"No access to {denied[0]}", status_code=403)

    async def user_tools(_user):
        if state.tools_unreadable:
            return None
        return {t: _tool(t) for t in sorted(state.granted)}

    async def delete_thread(user_id, assistant_id):
        state.threads_deleted.append((user_id, assistant_id))

    def publish(content: BlueprintContent) -> None:
        if state.version == 0:
            repo.create(BP, content, "admin-1")
        state.version += 1
        repo.publish(BP, content, state.version, "admin-1", "admin@example.edu", model_provider="bedrock")

    monkeypatch.setattr(pa_service, "resolve_blueprint_for_user", offered)
    monkeypatch.setattr(pa_service, "_access", access)
    monkeypatch.setattr(pa_service, "_user_tools", user_tools)
    monkeypatch.setattr(binding_validation, "validate_agent_write", validate)
    monkeypatch.setattr(pa_service, "_delete_thread_pointer", delete_thread)
    state.publish = publish
    state.service = PersonalAssistantService()
    yield state
    reset_blueprint_repository()


#: What ``_tool`` gives each granted id: an OAuth connector and an MCP server's tools.
_CATALOG = {
    "gmail": dict(provider="google", server_tools=["get_thread", "send"]),
    "drive": dict(provider="google"),
    "github": dict(provider="github", server_tools=["get_issue", "merge"]),
    "hidden_tool": dict(hidden=True),
}


def _tool(tool_id: str) -> SimpleNamespace:
    spec = _CATALOG.get(tool_id, {})
    return SimpleNamespace(
        tool_id=tool_id,
        display_name=tool_id.title(),
        description=f"{tool_id} tool",
        category="productivity",
        requires_oauth_provider=spec.get("provider"),
        hidden=spec.get("hidden", False),
        server_tools=[SimpleNamespace(name=n, description=f"{n} call") for n in spec.get("server_tools", [])],
    )


def _setup(**overrides) -> AssistantSetupRequest:
    body = dict(blueprint_id=BP, about_user="I teach BIO 101.", sources=["drive"])
    body.update(overrides)
    return AssistantSetupRequest(**body)


@pytest.mark.asyncio
class TestService:
    async def test_get_without_a_copy_returns_the_offer(self, svc):
        svc.publish(_content())
        state = await svc.service.get(USER)
        assert state.assistant is None and state.offer.blueprint_id == BP and state.offer.version == 1
        assert state.offer.required_tools == ["calendar"] and state.offer.forbidden_tools == ["send_mail"]

    async def test_get_with_nothing_offered_returns_nothing(self, svc):
        svc.offered = None
        state = await svc.service.get(USER)
        assert state.assistant is None and state.offer is None

    async def test_set_up_writes_a_materialized_copy(self, svc):
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        view = state.assistant
        assert view.blueprint_version == 1 and view.sources == ["drive"] and view.required_tools == ["calendar"]
        item = read_copy_item(view.assistant_id)
        assert item["kind"] == "personal" and item["ownerId"] == USER.user_id and item["visibility"] == "PRIVATE"
        assert item["instructions"] == f"Brief the user each morning.{ABOUT_USER_SEPARATOR}I teach BIO 101."
        assert [b["ref"] for b in item["bindings"]] == ["calendar", "drive"]
        assert svc.repo.get(BP).copies == {"1": 1}

    async def test_the_copy_carries_its_blueprints_question(self, svc):
        """§8.1: with a copy there is no offer, so the copy's view carries ``aboutPrompt``."""
        svc.publish(_content())
        created = await svc.service.set_up(USER, _setup())
        assert created.assistant.about_prompt == "What should your assistant know?"
        svc.publish(_content(about_prompt="What matters this term?"))
        state = await svc.service.get(USER)
        assert state.offer is None and state.assistant.about_prompt == "What matters this term?"

    async def test_set_up_only_from_the_offered_blueprint(self, svc):
        svc.publish(_content())
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.set_up(USER, _setup(blueprint_id="bp-bbbbbbbbbbbb"))
        assert e.value.status_code == 403

    async def test_one_copy_per_user(self, svc):
        svc.publish(_content())
        await svc.service.set_up(USER, _setup())
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.set_up(USER, _setup())
        assert e.value.status_code == 409

    async def test_a_forbidden_source_is_refused(self, svc):
        svc.publish(_content())
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.set_up(USER, _setup(sources=["send_mail"]))
        assert e.value.status_code == 400 and copies.read_pointer(USER.user_id) is None

    async def test_a_source_the_caller_cant_use_is_refused(self, svc):
        svc.publish(_content())
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.set_up(USER, _setup(sources=["canvas"]))
        assert e.value.status_code == 403 and copies.read_pointer(USER.user_id) is None

    async def test_a_required_tool_the_caller_lacks_is_reported_not_refused(self, svc):
        svc.granted = {"drive"}
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        assert state.access.unavailable_tools == ["calendar"]

    async def test_get_adopts_and_shows_the_notice_once(self, svc):
        svc.publish(_content())
        await svc.service.set_up(USER, _setup(sources=["drive", "gmail"]))
        svc.publish(_content(instructions="Brief at noon.", tools={"required": ["calendar"], "forbidden": ["gmail"]}))

        first = await svc.service.get(USER)
        assert first.assistant.blueprint_version == 2 and first.assistant.sources == ["drive"]
        assert first.notice.from_version == 1 and first.notice.to_version == 2
        assert first.notice.removed_sources == ["gmail"]
        assert (await svc.service.get(USER)).notice is None
        assert svc.repo.get(BP).copies == {"2": 1}

    async def test_a_no_op_patch_writes_nothing(self, svc):
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        before = read_copy_item(state.assistant.assistant_id)
        await svc.service.update(USER, AssistantUpdateRequest(about_user="I teach BIO 101. ", sources=["drive"]))
        assert read_copy_item(state.assistant.assistant_id)["updatedAt"] == before["updatedAt"]

    async def test_patch_rematerializes_about_user_and_sources(self, svc):
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        updated = await svc.service.update(
            USER, AssistantUpdateRequest(name="Mine", about_user="I run the lab.", sources=["drive", "gmail"])
        )
        assert updated.assistant.name == "Mine" and updated.assistant.sources == ["drive", "gmail"]
        item = read_copy_item(state.assistant.assistant_id)
        assert item["instructions"].endswith(f"{ABOUT_USER_SEPARATOR}I run the lab.")
        assert [b["ref"] for b in item["bindings"]] == ["calendar", "drive", "gmail"]

    async def test_patch_checks_only_added_sources(self, svc):
        svc.publish(_content())
        await svc.service.set_up(USER, _setup())
        svc.granted = {"calendar"}
        # drive was checked when it was added; a rename keeps it.
        await svc.service.update(USER, AssistantUpdateRequest(name="Renamed"))
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.update(USER, AssistantUpdateRequest(sources=["drive", "gmail"]))
        assert e.value.status_code == 403

    async def test_patch_without_a_copy_is_404(self, svc):
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.update(USER, AssistantUpdateRequest(name="Mine"))
        assert e.value.status_code == 404

    async def test_delete_removes_the_copy_and_its_thread(self, svc):
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        assert await svc.service.delete(USER) is True
        assert copies.read_pointer(USER.user_id) is None
        assert read_copy_item(state.assistant.assistant_id) is None
        assert svc.threads_deleted == [(USER.user_id, state.assistant.assistant_id)]
        assert svc.repo.get(BP).copies == {}
        assert await svc.service.delete(USER) is False

    async def test_a_dangling_pointer_is_removed_and_setup_offered(self, svc):
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        boto3.resource("dynamodb", region_name=AWS_REGION).Table("test-assistants").delete_item(
            Key={"PK": f"AST#{state.assistant.assistant_id}", "SK": "METADATA"}
        )
        again = await svc.service.get(USER)
        assert again.assistant is None and again.offer is not None
        assert copies.read_pointer(USER.user_id) is None


@pytest.mark.asyncio
class TestSources:
    """PA.4: the blueprint's required, recommended and forbidden lists on every write (§5)."""

    async def test_a_whole_server_is_refused_when_one_of_its_tools_is_forbidden(self, svc):
        svc.publish(_content(tools={"required": ["calendar"], "forbidden": ["gmail::send"]}))
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.set_up(USER, _setup(sources=["gmail"]))
        assert e.value.status_code == 400
        assert e.value.message == "Choose gmail's tools one by one: your assistant can't use gmail::send."
        assert copies.read_pointer(USER.user_id) is None

    async def test_the_servers_other_tools_can_be_picked_one_by_one(self, svc):
        svc.publish(_content(tools={"required": ["calendar"], "forbidden": ["gmail::send"]}))
        state = await svc.service.set_up(USER, _setup(sources=["gmail::get_thread"]))
        assert state.assistant.sources == ["gmail::get_thread"]

    async def test_a_required_tool_is_never_stored_or_checked_as_a_source(self, svc):
        svc.granted = {"drive"}  # the caller's role doesn't grant the required calendar
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup(sources=["calendar", "drive"]))
        assert state.assistant.sources == ["drive"]
        item = read_copy_item(state.assistant.assistant_id)
        assert [b["ref"] for b in item["bindings"]] == ["calendar", "drive"]

    async def test_patch_refuses_a_whole_server_with_a_forbidden_tool(self, svc):
        svc.publish(_content(tools={"required": ["calendar"], "forbidden": ["gmail::send"]}))
        await svc.service.set_up(USER, _setup())
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.update(USER, AssistantUpdateRequest(sources=["drive", "gmail"]))
        assert e.value.status_code == 400 and "one by one" in e.value.message

    async def test_a_spaced_ref_to_a_forbidden_tool_is_refused(self, svc):
        svc.publish(_content(tools={"required": ["calendar"], "forbidden": ["gmail::send"]}))
        for ref in ("gmail:: send", "gmail::"):
            with pytest.raises(PersonalAssistantError) as e:
                await svc.service.set_up(USER, _setup(sources=[ref]))
            assert e.value.status_code == 400
        await svc.service.set_up(USER, _setup())
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.update(USER, AssistantUpdateRequest(sources=["drive", "gmail ::send"]))
        assert e.value.status_code == 400

    async def test_patch_on_a_legacy_copy_drops_its_forbidden_source_with_notice(self, svc):
        """Review #3: a PATCH never drops a forbidden source silently. It adopts first, and
        the one-time ``sourcesRule`` re-check drops it with the notice; re-sending it is 400."""
        svc.publish(_content(tools={"required": ["calendar"], "forbidden": ["gmail::send"]}))
        state = await svc.service.set_up(USER, _setup())
        boto3.resource("dynamodb", region_name=AWS_REGION).Table("test-assistants").update_item(
            Key={"PK": f"AST#{state.assistant.assistant_id}", "SK": "METADATA"},
            UpdateExpression="SET #s = :s REMOVE sourcesRule",
            ExpressionAttributeNames={"#s": "sources"},
            ExpressionAttributeValues={":s": ["drive", "gmail"]},
        )
        updated = await svc.service.update(USER, AssistantUpdateRequest(name="Mine"))
        assert updated.assistant.sources == ["drive"]
        assert (await svc.service.get(USER)).notice.removed_sources == ["gmail"]
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.update(USER, AssistantUpdateRequest(sources=["drive", "gmail"]))
        assert e.value.status_code == 400 and "one by one" in e.value.message

    async def test_a_patch_with_the_same_canonical_sources_writes_nothing(self, svc):
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup(sources=["drive", "gmail::get_thread"]))
        before = read_copy_item(state.assistant.assistant_id)
        await svc.service.update(
            USER, AssistantUpdateRequest(sources=[" drive", "calendar", "gmail ::get_thread"])
        )
        assert read_copy_item(state.assistant.assistant_id)["updatedAt"] == before["updatedAt"]

    async def test_a_patch_writes_only_what_changed(self, svc, monkeypatch):
        svc.publish(_content())
        await svc.service.set_up(USER, _setup())
        written = []
        real = copies.update_copy

        def spy(assistant_id, *, expected_version, sets):
            written.append(sorted(sets))
            return real(assistant_id, expected_version=expected_version, sets=sets)

        monkeypatch.setattr(copies, "update_copy", spy)
        await svc.service.update(USER, AssistantUpdateRequest(about_user="I run the lab."))
        await svc.service.update(USER, AssistantUpdateRequest(sources=["drive", "gmail"]))
        assert written == [["aboutUser", "instructions"], ["bindings", "sources"]]

    async def test_setup_writes_the_current_source_rules(self, svc):
        from apis.shared.personal_assistants.materialize import SOURCES_RULE

        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        assert read_copy_item(state.assistant.assistant_id)["sourcesRule"] == SOURCES_RULE

    async def test_patch_naming_a_required_tool_changes_nothing(self, svc):
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        before = read_copy_item(state.assistant.assistant_id)
        await svc.service.update(USER, AssistantUpdateRequest(sources=["calendar", "drive"]))
        assert read_copy_item(state.assistant.assistant_id)["updatedAt"] == before["updatedAt"]

    async def test_patch_cant_remove_a_required_tool(self, svc):
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        await svc.service.update(USER, AssistantUpdateRequest(sources=[]))
        item = read_copy_item(state.assistant.assistant_id)
        assert item["sources"] == [] and [b["ref"] for b in item["bindings"]] == ["calendar"]

    async def test_recommended_tools_are_offered_only_when_granted(self, svc):
        svc.granted = {"calendar"}
        svc.publish(_content(tools={"required": ["calendar"], "recommended": ["drive", "gmail"]}))
        assert (await svc.service.get(USER)).offer.recommended_tools == []
        svc.granted = {"calendar", "gmail"}
        assert (await svc.service.get(USER)).offer.recommended_tools == ["gmail"]

    async def test_unreadable_access_pre_ticks_nothing(self, svc):
        svc.publish(_content())
        svc.tools_unreadable = True
        assert (await svc.service.get(USER)).offer.recommended_tools == []

    async def test_recommended_tools_are_never_added_unless_picked(self, svc):
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup(sources=[]))
        assert state.assistant.sources == []

    async def test_the_sources_listing_for_the_offer(self, svc):
        svc.granted = {"calendar", "drive", "gmail", "github", "send_mail", "hidden_tool"}
        svc.publish(
            _content(
                tools={
                    "required": ["calendar"],
                    "recommended": ["drive", "github::get_issue"],
                    "forbidden": ["send_mail", "gmail::send"],
                }
            )
        )
        listing = await svc.service.sources(USER)
        assert (listing.blueprint_id, listing.version) == (BP, 1)
        rows = {o.tool_id: o for o in listing.sources}
        assert sorted(rows) == ["calendar", "drive", "github", "gmail"]
        assert rows["calendar"].required and not rows["calendar"].selected
        assert rows["drive"].recommended and rows["drive"].requires_oauth_provider == "google"
        assert not rows["gmail"].whole_server
        assert [t.ref for t in rows["gmail"].server_tools] == ["gmail::get_thread"]
        assert rows["github"].whole_server and not rows["github"].recommended
        github_tools = {t.ref: t for t in rows["github"].server_tools}
        assert github_tools["github::get_issue"].recommended and not github_tools["github::merge"].recommended
        assert listing.unavailable_required == []

    async def test_the_sources_listing_for_a_copy_marks_its_picks(self, svc):
        svc.granted = {"drive", "github"}
        svc.publish(_content())
        await svc.service.set_up(USER, _setup(sources=["drive", "github::get_issue"]))
        listing = await svc.service.sources(USER)
        rows = {o.tool_id: o for o in listing.sources}
        assert rows["drive"].selected and not rows["github"].selected
        assert [t.selected for t in rows["github"].server_tools] == [True, False]
        assert listing.unavailable_required == ["calendar"]

    async def test_the_sources_listing_with_nothing_offered_is_404(self, svc):
        svc.offered = None
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.sources(USER)
        assert e.value.status_code == 404

    async def test_the_sources_listing_without_tool_access_is_503(self, svc):
        svc.publish(_content())
        svc.tools_unreadable = True
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.sources(USER)
        assert e.value.status_code == 503


@pytest.mark.asyncio
class TestAccess:
    """``access`` on every response: what a turn will leave out, and the sign-ins it needs."""

    async def test_names_unavailable_tools_and_each_connector_once(self, monkeypatch):
        granted = {"calendar", "drive", "gmail", "github"}

        async def user_tools(_user):
            return {t: _tool(t) for t in granted}

        async def model_ok(_user, _model_id):
            return True

        monkeypatch.setattr(pa_service, "_user_tools", user_tools)
        monkeypatch.setattr(pa_service, "_model_available", model_ok)
        access = await pa_service._access(
            USER, "m", ["calendar", "gmail::get_thread", "canvas", "drive", "github", "gmail::send"]
        )
        assert access.unavailable_tools == ["canvas"]
        assert [(s.provider_id, s.tool_ids) for s in access.sign_ins] == [
            ("google", ["gmail", "drive"]),
            ("github", ["github"]),
        ]
        dumped = access.model_dump(by_alias=True)
        assert dumped["signIns"][0] == {"providerId": "google", "toolIds": ["gmail", "drive"]}

    async def test_unreadable_tools_report_nothing_missing(self, monkeypatch):
        async def user_tools(_user):
            return None

        async def model_ok(_user, _model_id):
            return False

        monkeypatch.setattr(pa_service, "_user_tools", user_tools)
        monkeypatch.setattr(pa_service, "_model_available", model_ok)
        access = await pa_service._access(USER, "m", ["calendar"])
        assert access.model_available is False and access.unavailable_tools == [] and access.sign_ins == []


class TestSourceOptions:
    def test_a_server_bound_whole_marks_its_tools(self):
        rows = pa_service.source_options(
            [_tool("github"), _tool("gmail")], ["github"], [], [], ["gmail"]
        )
        github, gmail = rows
        assert github.required and all(t.required for t in github.server_tools)
        assert gmail.selected and all(t.selected for t in gmail.server_tools)

    def test_a_server_with_every_listed_tool_forbidden_is_hidden(self):
        rows = pa_service.source_options(
            [_tool("gmail"), _tool("drive")], [], [], ["gmail::get_thread", "gmail::send", "drive::x"], []
        )
        # drive lists no tools, so a forbidden one leaves nothing pickable either.
        assert rows == []


# ── memory (PA.3, §6.1) ─────────────────────────────────────────────────────

MEMORY_BUCKET = "test-assistant-memory"


@pytest.fixture()
def memory(svc, monkeypatch):
    """A moto-backed ``MemorySpaceService`` that setup, GET and DELETE construct by default."""
    from apis.shared.memory.repository import MemorySpaceRepository
    from apis.shared.memory.service import MemorySpaceService
    from apis.shared.memory.store import MemorySpaceStore
    from apis.shared.memory.tokens import TokenCount
    from tests.shared.test_memory_spaces import TABLE as MEMORY_TABLE
    from tests.shared.test_project_memory_spaces import _make_memory_table

    _make_memory_table()
    s3 = boto3.client("s3", region_name=AWS_REGION)
    s3.create_bucket(Bucket=MEMORY_BUCKET)
    service = MemorySpaceService(
        repository=MemorySpaceRepository(table_name=MEMORY_TABLE),
        store=MemorySpaceStore(bucket_name=MEMORY_BUCKET, s3_client=s3),
        token_counter=lambda text: TokenCount(len(text) // 4, "count"),
    )
    monkeypatch.setenv("MEMORY_SPACES_ENABLED", "true")
    monkeypatch.setattr("apis.shared.memory.service.MemorySpaceService", lambda: service)
    return service


@pytest.mark.asyncio
class TestMemory:
    async def test_set_up_creates_the_users_space_from_the_template(self, svc, memory):
        svc.publish(_content(memory_template="chief-of-staff"))
        state = await svc.service.set_up(USER, _setup(name="Max"))
        space_id = state.assistant.personal_space_id
        item = read_copy_item(state.assistant.assistant_id)
        assert space_id and item["personalSpaceId"] == space_id
        space = memory.get_space(space_id, USER.user_id, USER.email)
        assert space.assistant_id == state.assistant.assistant_id and space.owner_id == USER.user_id
        assert space.scope == "personal" and space.file_format == "canonical"
        assert space.template == "chief-of-staff" and space.name == "Max"
        assert "## Key people" in memory.read_index(space_id, USER.user_id, USER.email)
        # It is the user's own: it lists on their Memory page.
        assert [s.space_id for s, role in memory.list_spaces_for_user(USER.user_id, USER.email)] == [space_id]

    async def test_without_memory_spaces_setup_makes_no_space(self, svc, memory, monkeypatch):
        monkeypatch.setenv("MEMORY_SPACES_ENABLED", "false")
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        assert state.assistant.personal_space_id is None
        assert "personalSpaceId" not in read_copy_item(state.assistant.assistant_id)
        assert memory.list_spaces_for_user(USER.user_id, USER.email) == []

    async def test_a_setup_that_loses_its_transaction_takes_its_space_with_it(self, svc, memory, monkeypatch):
        svc.publish(_content())

        def lost(*_a, **_kw):
            raise copies.CopyConflict("You already have an assistant")

        monkeypatch.setattr(copies, "create_copy", lost)
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.set_up(USER, _setup())
        assert e.value.status_code == 409
        assert memory.list_spaces_for_user(USER.user_id, USER.email) == []

    async def test_a_space_that_cant_be_made_doesnt_stop_setup_and_get_makes_it(self, svc, memory, monkeypatch):
        svc.publish(_content(memory_template="research-notebook"))
        real = memory.create_assistant_space

        def down(**_kw):
            raise RuntimeError("bucket unavailable")

        monkeypatch.setattr(memory, "create_assistant_space", down)
        state = await svc.service.set_up(USER, _setup())
        assert state.assistant.personal_space_id is None

        monkeypatch.setattr(memory, "create_assistant_space", real)
        again = await svc.service.get(USER)
        space_id = again.assistant.personal_space_id
        assert space_id and read_copy_item(state.assistant.assistant_id)["personalSpaceId"] == space_id
        assert memory.get_space(space_id, USER.user_id, USER.email).template == "research-notebook"
        # Once named, a later GET makes nothing more.
        await svc.service.get(USER)
        assert len(memory.list_spaces_for_user(USER.user_id, USER.email)) == 1

    async def test_two_backfills_keep_one_space(self, svc, memory, monkeypatch):
        monkeypatch.setenv("MEMORY_SPACES_ENABLED", "false")
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        monkeypatch.setenv("MEMORY_SPACES_ENABLED", "true")
        item = read_copy_item(state.assistant.assistant_id)
        first = await svc.service._ensure_space(USER, item)
        # A second reader that read the copy before the first one wrote.
        second = await svc.service._ensure_space(USER, item)
        assert first["personalSpaceId"] == second["personalSpaceId"]
        assert [s.space_id for s, _ in memory.list_spaces_for_user(USER.user_id, USER.email)] == [
            first["personalSpaceId"]
        ]

    async def test_an_adoption_and_an_edit_keep_the_space(self, svc, memory):
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        space_id = state.assistant.personal_space_id
        svc.publish(_content(instructions="Brief the user twice a day."))
        adopted = await svc.service.get(USER)
        assert adopted.assistant.blueprint_version == 2 and adopted.assistant.personal_space_id == space_id
        edited = await svc.service.update(USER, AssistantUpdateRequest(about_user="I run the lab."))
        assert edited.assistant.personal_space_id == space_id

    async def test_delete_removes_the_space_with_the_copy(self, svc, memory):
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        space_id = state.assistant.personal_space_id
        assert await svc.service.delete(USER) is True
        assert memory.repository.get_space(space_id) is None
        assert memory.list_spaces_for_user(USER.user_id, USER.email) == []

    async def test_a_live_copys_space_cant_be_deleted_from_the_memory_page(self, svc, memory):
        from apis.shared.memory.service import MemorySpaceError

        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        with pytest.raises(MemorySpaceError, match="personal assistant"):
            memory.delete_space(state.assistant.personal_space_id, USER.user_id, USER.email)

    async def test_a_space_left_by_a_failed_delete_can_be_deleted_by_its_owner(self, svc, memory, monkeypatch):
        from apis.shared.memory.service import MemorySpaceError

        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        space_id = state.assistant.personal_space_id

        def down(*_a, **_kw):
            raise RuntimeError("bucket unavailable")

        monkeypatch.setattr(memory, "purge_assistant_space", down)
        assert await svc.service.delete(USER) is True
        assert memory.repository.get_space(space_id) is not None  # orphaned
        # Still nobody else's, and still never shared.
        with pytest.raises(MemorySpaceError, match="personal assistant"):
            memory.delete_space(space_id, "user-2", "other@example.edu")
        with pytest.raises(MemorySpaceError, match="personal assistant"):
            memory.share(space_id, USER.user_id, USER.email, "x@example.edu")
        memory.delete_space(space_id, USER.user_id, USER.email)
        assert memory.repository.get_space(space_id) is None

    async def test_a_space_whose_index_cant_be_written_is_not_left_behind(self, svc, memory, monkeypatch):
        svc.publish(_content())

        def down(_index):
            raise RuntimeError("table unavailable")

        monkeypatch.setattr(memory.repository, "put_index", down)
        state = await svc.service.set_up(USER, _setup())
        assert state.assistant.personal_space_id is None
        assert memory.list_spaces_for_user(USER.user_id, USER.email) == []

    async def test_a_setup_that_fails_before_the_copy_takes_its_space_with_it(self, svc, memory, monkeypatch):
        from apis.app_api.personal_assistant.service import PersonalAssistantService

        svc.publish(_content())

        def broken(*_a, **_kw):
            raise ValueError("bad copy")

        monkeypatch.setattr(PersonalAssistantService, "_new_copy_item", staticmethod(broken))
        with pytest.raises(ValueError):
            await svc.service.set_up(USER, _setup())
        assert memory.list_spaces_for_user(USER.user_id, USER.email) == []
        assert copies.read_pointer(USER.user_id) is None

    async def test_a_backfill_that_loses_to_a_delete_offers_setup_again(self, svc, memory, monkeypatch):
        monkeypatch.setenv("MEMORY_SPACES_ENABLED", "false")
        svc.publish(_content())
        state = await svc.service.set_up(USER, _setup())
        monkeypatch.setenv("MEMORY_SPACES_ENABLED", "true")
        item = read_copy_item(state.assistant.assistant_id)
        await svc.service.delete(USER)  # the copy goes after this reader read it
        assert await svc.service._ensure_space(USER, item) is None
        assert memory.list_spaces_for_user(USER.user_id, USER.email) == []


# ── loop sources (PA.6b, §6.4) ──────────────────────────────────────────────

_LOOPS = [{"source": "gmail", "readTool": "gmail::get_thread"}, {"source": "github", "readTool": "github::get_issue"}]


def _loop(source: str, item_id: str, text: str) -> Dict[str, Any]:
    return {"text": text, "ref": {"source": source, "kind": "item", "id": item_id}, "waitingOn": "user", "since": "2026-12-01"}


@pytest.fixture()
def thread_notes(monkeypatch):
    """A fake thread repository holding the copy's notes, counting its reads."""
    from apis.shared.threads import repository as thread_repository
    from apis.shared.threads.models import ThreadNotes

    state = SimpleNamespace(loops=[], reads=0, fail=False)

    class FakeThreads:
        enabled = True

        async def get(self, user_id, scope):
            state.reads += 1
            if state.fail:
                raise RuntimeError("unreadable")
            notes = ThreadNotes.model_validate({"openLoops": state.loops})
            return SimpleNamespace(notes=notes)

    monkeypatch.setattr(thread_repository, "ThreadRepository", FakeThreads)
    return state


@pytest.mark.asyncio
class TestLoopSources:
    """PA.6b: loop sources' read calls are required on the copy; removing a source warns."""

    async def test_setup_requires_the_read_call_of_a_connected_source(self, svc):
        svc.publish(_content(loop_sources=_LOOPS))
        state = await svc.service.set_up(USER, _setup(sources=["drive", "gmail::search_threads"]))
        assert state.assistant.required_tools == ["calendar", "gmail::get_thread"]
        assert state.assistant.sources == ["drive", "gmail::search_threads"]
        item = read_copy_item(state.assistant.assistant_id)
        assert [b["ref"] for b in item["bindings"]] == ["calendar", "gmail::get_thread", "drive", "gmail::search_threads"]

    async def test_adoption_adds_the_read_call_once(self, svc):
        svc.publish(_content())
        created = await svc.service.set_up(USER, _setup(sources=["gmail::search_threads"]))
        assert created.assistant.required_tools == ["calendar"]
        svc.publish(_content(loop_sources=_LOOPS))
        state = await svc.service.get(USER)
        assert state.assistant.blueprint_version == 2
        assert state.assistant.required_tools == ["calendar", "gmail::get_thread"]
        item = read_copy_item(created.assistant.assistant_id)
        assert [b["ref"] for b in item["bindings"]] == ["calendar", "gmail::get_thread", "gmail::search_threads"]
        updated_at = item["updatedAt"]
        await svc.service.get(USER)
        assert read_copy_item(created.assistant.assistant_id)["updatedAt"] == updated_at

    async def test_the_sources_screen_locks_the_read_call(self, svc):
        svc.publish(_content(loop_sources=_LOOPS))
        await svc.service.set_up(USER, _setup(sources=["gmail::send"]))
        listing = await svc.service.sources(USER)
        gmail = next(o for o in listing.sources if o.tool_id == "gmail")
        tools = {t.name: (t.required, t.selected) for t in gmail.server_tools}
        assert tools == {"get_thread": (True, False), "send": (False, True)}

    async def test_resending_the_locked_read_call_writes_nothing(self, svc):
        svc.publish(_content(loop_sources=_LOOPS))
        state = await svc.service.set_up(USER, _setup(sources=["gmail::send"]))
        before = read_copy_item(state.assistant.assistant_id)["updatedAt"]
        await svc.service.update(USER, AssistantUpdateRequest(sources=["gmail::send", "gmail::get_thread"]))
        assert read_copy_item(state.assistant.assistant_id)["updatedAt"] == before

    async def test_removing_a_source_with_open_loops_is_refused_until_confirmed(self, svc, thread_notes):
        svc.publish(_content(loop_sources=_LOOPS))
        state = await svc.service.set_up(USER, _setup(sources=["drive", "gmail::send"]))
        thread_notes.loops = [_loop("gmail", "t-1", "Reply to the dean"), _loop("github", "o/r#2", "Review the PR")]
        with pytest.raises(PersonalAssistantError) as e:
            await svc.service.update(USER, AssistantUpdateRequest(sources=["drive"]))
        assert e.value.status_code == 409
        assert e.value.extra["code"] == "open_loops"
        assert [loop["text"] for loop in e.value.extra["openLoops"]] == ["Reply to the dean"]
        assert "1 open loop depends on gmail" in e.value.message
        assert read_copy_item(state.assistant.assistant_id)["sources"] == ["drive", "gmail::send"]
        done = await svc.service.update(USER, AssistantUpdateRequest(sources=["drive"], confirm_open_loops=True))
        assert done.assistant.sources == ["drive"] and done.assistant.required_tools == ["calendar"]
        item = read_copy_item(state.assistant.assistant_id)
        assert [b["ref"] for b in item["bindings"]] == ["calendar", "drive"]

    async def test_the_notes_are_read_only_when_a_server_is_unbound(self, svc, thread_notes):
        svc.granted = svc.granted | {"github"}
        svc.publish(_content(loop_sources=_LOOPS))
        await svc.service.set_up(USER, _setup(sources=["drive", "gmail::send"]))
        thread_notes.loops = [_loop("gmail", "t-1", "Reply to the dean")]
        await svc.service.update(USER, AssistantUpdateRequest(name="Mine"))
        await svc.service.update(USER, AssistantUpdateRequest(sources=["drive", "gmail::send", "github"]))
        await svc.service.update(USER, AssistantUpdateRequest(sources=["gmail::send", "github"]))  # drops drive
        assert thread_notes.reads == 1  # only the drive removal unbound a server
        await svc.service.get(USER)
        assert thread_notes.reads == 1

    async def test_an_unreadable_thread_doesnt_block_the_save(self, svc, thread_notes):
        svc.publish(_content(loop_sources=_LOOPS))
        await svc.service.set_up(USER, _setup(sources=["drive", "gmail::send"]))
        thread_notes.fail = True
        state = await svc.service.update(USER, AssistantUpdateRequest(sources=["drive"]))
        assert state.assistant.sources == ["drive"]
