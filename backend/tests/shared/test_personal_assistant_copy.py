"""Personal-assistant copies, PA.2 (docs/specs/personal-assistants.md §4).

Pinned here:
  - materialization (§4.2): the blueprint's instructions, a fixed separator, then the
    user's part; bindings are required tools then sources, deduped, never forbidden;
  - the hidden-Agent rules in the shared Agent service: a copy reaches its owner as a
    ``viewer`` and nobody else, and the generic share and delete paths refuse it;
  - adoption (§4.3): one transaction moves the copy and the blueprint's per-version
    counts, drops sources a new version forbids into a notice, and a second adopter
    writes nothing; ``adopt_before_run`` never raises and ignores other Agents.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import boto3
import pytest

from apis.shared.assistants import service as assistants_service
from apis.shared.assistants.models import Assistant
from apis.shared.assistants.service import (
    PersonalAssistantError,
    _refuse_hidden_delete,
    assistant_item,
    get_assistant_with_access_check,
    is_hidden_agent,
    is_personal_assistant,
    resolve_assistant_permission,
)
from apis.shared.personal_assistants import adoption as adoption_module
from apis.shared.personal_assistants import copies
from apis.shared.personal_assistants.adoption import (
    adopt_before_run,
    adopt_latest_sync,
    copy_fields_for_version,
    read_copy_item,
)
from apis.shared.personal_assistants.materialize import (
    ABOUT_USER_SEPARATOR,
    SOURCES_RULE,
    canonical_ref,
    copy_bindings,
    copy_tool_refs,
    forbidden_server_tools,
    is_covered,
    is_forbidden,
    materialize_instructions,
    model_config,
    own_sources,
    split_sources,
)
from apis.shared.personal_assistants.models import Blueprint, BlueprintContent
from apis.shared.personal_assistants.repository import BlueprintRepository

AWS_REGION = "us-east-1"
TEMPLATES = "test-agent-templates"
ROLES = "test-app-roles"
BP = "bp-aaaaaaaaaaaa"
OWNER = "user-1"
OTHER = "user-2"


# ── materialize (§4.2) ──────────────────────────────────────────────────────


class TestMaterialize:
    def test_instructions_without_about_user_are_the_blueprints(self):
        assert materialize_instructions("Brief me.\n\n", None) == "Brief me."
        assert materialize_instructions("Brief me.", "   ") == "Brief me."

    def test_about_user_follows_the_fixed_separator(self):
        text = materialize_instructions("Brief me.", "  I teach BIO 101. ")
        assert text == f"Brief me.{ABOUT_USER_SEPARATOR}I teach BIO 101."

    def test_the_same_inputs_give_the_same_bytes(self):
        assert materialize_instructions("A", "B") == materialize_instructions("A", "B")

    def test_a_server_wide_forbid_covers_its_scoped_tools(self):
        assert is_forbidden("gmail::send", ["gmail"])
        assert is_forbidden("gmail::send", ["gmail::send"])
        assert not is_forbidden("gmail::get_thread", ["gmail::send"])

    def test_forbidding_one_tool_of_a_server_forbids_the_whole_server(self):
        # PA.4: a whole-server binding would carry the forbidden tool with it.
        assert is_forbidden("gmail", ["gmail::send"])
        assert not is_forbidden("gmail::get_thread", ["gmail::send"])
        assert not is_forbidden("calendar", ["gmail::send"])
        assert forbidden_server_tools("gmail", ["calendar", "gmail::send", "gmail::delete"]) == [
            "gmail::send",
            "gmail::delete",
        ]

    @pytest.mark.parametrize(
        "raw", ["gmail", " gmail ", "gmail::send", "gmail:: send", "gmail ::send ", "gmail::", "gmail:: ", "a::b::c"]
    )
    def test_canonical_ref_reads_a_ref_as_the_resolver_does(self, raw):
        from apis.shared.tools.scoped_ids import parse_scoped_tool_id

        base, name = parse_scoped_tool_id(raw.strip())
        expected = base.strip() if name is None else f"{base.strip()}::{name}"
        assert canonical_ref(raw) == expected

    def test_whitespace_or_an_empty_name_never_slips_past_the_forbidden_rule(self):
        assert is_forbidden("gmail:: send", ["gmail::send"])
        assert is_forbidden("gmail ::send", ["gmail::send"])
        assert is_forbidden("gmail::", ["gmail::send"])  # binds the whole server
        assert split_sources(["gmail:: send", "drive"], ["gmail::send"]) == (["drive"], ["gmail::send"])
        assert copy_tool_refs([], ["gmail:: get_thread"], ["gmail::send"]) == ["gmail::get_thread"]

    def test_a_required_ref_covers_itself_and_a_whole_required_server_covers_its_tools(self):
        assert is_covered("canvas", ["canvas"]) and is_covered("canvas::list_courses", ["canvas"])
        assert not is_covered("gmail", ["gmail::get_thread"])
        assert own_sources(["drive", "canvas::list_courses", "calendar", "gmail"], ["canvas", "calendar"]) == [
            "drive",
            "gmail",
        ]

    def test_a_source_a_required_server_covers_is_bound_once(self):
        assert copy_tool_refs(["canvas"], ["canvas::list_courses", "drive"], []) == ["canvas", "drive"]
        # A scoped required ref doesn't cover the whole server the user picked.
        assert copy_tool_refs(["gmail::get_thread"], ["gmail"], []) == ["gmail::get_thread", "gmail"]

    def test_split_sources_keeps_order_and_names_what_it_drops(self):
        kept, removed = split_sources(["calendar", "gmail::send", "calendar", "drive"], ["gmail"])
        assert kept == ["calendar", "drive"] and removed == ["gmail::send"]

    def test_required_first_then_sources_each_once(self):
        refs = copy_tool_refs(["gmail", "calendar"], ["drive", "gmail", "send_mail"], ["send_mail"])
        assert refs == ["gmail", "calendar", "drive"]

    def test_bindings_are_whole_tool_bindings(self):
        assert copy_bindings(["gmail"], [], []) == [{"kind": "tool", "ref": "gmail", "config": {}}]

    def test_model_config_carries_the_provider_when_known(self):
        assert model_config(None, "bedrock") is None
        assert model_config("m", None) == {"modelId": "m"}
        assert model_config("m", "bedrock") == {"modelId": "m", "provider": "bedrock"}


# ── the hidden-Agent rules in the shared service ────────────────────────────


def _copy(**overrides) -> Assistant:
    base = dict(
        assistant_id="AST-copy",
        owner_id=OWNER,
        owner_name="Owner",
        name="Chief of staff",
        description="",
        instructions="Brief me.",
        vector_index_id="idx",
        visibility="PRIVATE",
        created_at="2026-12-07T00:00:00Z",
        updated_at="2026-12-07T00:00:00Z",
        status="COMPLETE",
        kind="personal",
        blueprint_id=BP,
        blueprint_version=1,
    )
    base.update(overrides)
    return Assistant(**base)


class TestHiddenAgent:
    def test_a_copy_is_personal_and_hidden(self):
        assert is_personal_assistant(_copy()) and is_hidden_agent(_copy())

    def test_an_ordinary_agent_is_neither(self):
        agent = _copy(kind=None, blueprint_id=None, blueprint_version=None)
        assert not is_personal_assistant(agent) and not is_hidden_agent(agent)

    def test_a_harness_is_hidden_but_not_personal(self):
        harness = _copy(kind="project", blueprint_id=None, blueprint_version=None)
        assert is_hidden_agent(harness) and not is_personal_assistant(harness)

    def test_the_generic_delete_refuses_a_copy(self):
        with pytest.raises(PersonalAssistantError):
            _refuse_hidden_delete(_copy())


@pytest.mark.asyncio
class TestCopyAccess:
    async def test_its_owner_reaches_it_as_a_viewer_only(self, assistants_table):
        boto3.resource("dynamodb", region_name=AWS_REGION).Table("test-assistants").put_item(Item=assistant_item(_copy()))
        assistant, permission = await get_assistant_with_access_check("AST-copy", OWNER, "owner@example.edu")
        assert assistant is not None and permission == "viewer"
        _, permission = await resolve_assistant_permission("AST-copy", OWNER, "owner@example.edu")
        assert permission == "viewer"

    async def test_nobody_else_reaches_it(self, assistants_table):
        boto3.resource("dynamodb", region_name=AWS_REGION).Table("test-assistants").put_item(
            Item=assistant_item(_copy(visibility="PUBLIC"))
        )
        assert await get_assistant_with_access_check("AST-copy", OTHER, "other@example.edu") == (None, None)
        _, permission = await resolve_assistant_permission("AST-copy", OTHER, "other@example.edu")
        assert permission is None

    async def test_it_is_never_shared(self, assistants_table):
        boto3.resource("dynamodb", region_name=AWS_REGION).Table("test-assistants").put_item(Item=assistant_item(_copy()))
        assert await assistants_service.share_assistant("AST-copy", OWNER, ["other@example.edu"]) is False


# ── adoption (moto) ─────────────────────────────────────────────────────────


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


class Tables:
    def __init__(self, repo: BlueprintRepository):
        self.repo = repo
        self.version = 0

    def publish(self, content: BlueprintContent, provider: Optional[str] = "bedrock") -> int:
        if self.version == 0:
            self.repo.create(BP, content, "admin-1")
        self.version += 1
        self.repo.publish(BP, content, self.version, "admin-1", "admin@example.edu", model_provider=provider)
        return self.version

    def blueprint(self) -> Blueprint:
        blueprint = self.repo.get(BP)
        assert blueprint is not None
        return blueprint

    def set_up(self, *, about: str = "", sources: Optional[List[str]] = None, user_id: str = OWNER) -> Dict[str, Any]:
        version = self.blueprint().latest_version
        version_item = adoption_module.read_version_item(BP, version)
        fields = copy_fields_for_version(version_item, about_user=about, sources=sources or [])
        assistant = _copy(
            assistant_id=f"AST-{user_id}",
            owner_id=user_id,
            instructions=fields["instructions"],
            model_settings=fields["modelConfig"],
            bindings=fields["bindings"],
            blueprint_version=version,
            about_user=about,
            sources=fields["sources"],
        )
        item = assistant_item(assistant)
        copies.create_copy(item, user_id=user_id, blueprint_id=BP, version=version)
        return read_copy_item(assistant.assistant_id)


def _legacy(item: Dict[str, Any], *, sources: Optional[List[str]] = None, bindings: Optional[List[str]] = None) -> None:
    """Make ``item`` look written before PA.4: no ``sourcesRule``, and optionally the given picks."""
    table = boto3.resource("dynamodb", region_name=AWS_REGION).Table("test-assistants")
    names = {"#r": "sourcesRule"}
    values: Dict[str, Any] = {}
    sets = []
    if sources is not None:
        names["#s"] = "sources"
        values[":s"] = sources
        sets.append("#s = :s")
    if bindings is not None:
        names["#b"] = "bindings"
        values[":b"] = [{"kind": "tool", "ref": r, "config": {}} for r in bindings]
        sets.append("#b = :b")
    expression = ("SET " + ", ".join(sets) + " " if sets else "") + "REMOVE #r"
    kwargs: Dict[str, Any] = dict(
        Key={"PK": f"AST#{item['assistantId']}", "SK": "METADATA"},
        UpdateExpression=expression,
        ExpressionAttributeNames=names,
    )
    if values:
        kwargs["ExpressionAttributeValues"] = values
    table.update_item(**kwargs)


@pytest.fixture()
def tables(assistants_table, monkeypatch):
    _create_table(TEMPLATES)
    _create_table(ROLES)
    monkeypatch.setenv("DYNAMODB_AGENT_TEMPLATES_TABLE_NAME", TEMPLATES)
    monkeypatch.setenv("DYNAMODB_APP_ROLES_TABLE_NAME", ROLES)
    monkeypatch.setenv("AWS_REGION", AWS_REGION)
    return Tables(BlueprintRepository(TEMPLATES, ROLES, AWS_REGION))


class TestCopyStore:
    def test_setup_writes_the_copy_pointer_and_count(self, tables):
        tables.publish(_content())
        item = tables.set_up(about="I teach.", sources=["drive"])
        assert item["kind"] == "personal" and item["blueprintVersion"] == 1
        assert item["instructions"].endswith(f"{ABOUT_USER_SEPARATOR}I teach.")
        assert [b["ref"] for b in item["bindings"]] == ["calendar", "drive"]
        assert item["modelConfig"] == {"modelId": "us.example.model-a", "provider": "bedrock"}
        assert copies.read_pointer(OWNER)["assistantId"] == item["assistantId"]
        assert tables.blueprint().copies == {"1": 1}

    def test_a_second_setup_loses(self, tables):
        tables.publish(_content())
        tables.set_up()
        with pytest.raises(copies.CopyConflict):
            tables.set_up()
        assert tables.blueprint().copy_count == 1

    def test_delete_removes_both_and_counts_it_off(self, tables):
        tables.publish(_content())
        item = tables.set_up()
        copies.delete_copy(user_id=OWNER, assistant_id=item["assistantId"], blueprint_id=BP, version=1)
        assert copies.read_pointer(OWNER) is None and read_copy_item(item["assistantId"]) is None
        assert tables.blueprint().copy_count == 0
        with pytest.raises(copies.CopyConflict):
            copies.delete_copy(user_id=OWNER, assistant_id=item["assistantId"], blueprint_id=BP, version=1)

    def test_an_edit_on_a_replaced_version_loses(self, tables):
        tables.publish(_content())
        item = tables.set_up()
        tables.publish(_content(instructions="Brief at noon."))
        adopt_latest_sync(item)
        with pytest.raises(copies.CopyConflict):
            copies.update_copy(item["assistantId"], expected_version=1, sets={"name": "Mine"})


class TestAdoption:
    def test_a_current_copy_writes_nothing(self, tables):
        tables.publish(_content())
        item = tables.set_up()
        result = adopt_latest_sync(item)
        assert not result.adopted and read_copy_item(item["assistantId"])["updatedAt"] == item["updatedAt"]

    def test_adopts_the_latest_and_moves_the_counts(self, tables):
        tables.publish(_content())
        item = tables.set_up(about="I teach.", sources=["drive", "gmail::get_thread"])
        tables.publish(_content(instructions="Brief at noon.", tools={"required": ["calendar"], "forbidden": ["gmail"]}))
        result = adopt_latest_sync(item)
        assert result.adopted and (result.from_version, result.to_version) == (1, 2)
        assert result.removed_sources == ["gmail::get_thread"]

        stored = read_copy_item(item["assistantId"])
        assert stored["blueprintVersion"] == 2
        assert stored["instructions"] == f"Brief at noon.{ABOUT_USER_SEPARATOR}I teach."
        assert stored["sources"] == ["drive"]
        assert [b["ref"] for b in stored["bindings"]] == ["calendar", "drive"]
        assert stored["adoptionNotice"]["fromVersion"] == 1 and stored["adoptionNotice"]["toVersion"] == 2
        assert stored["adoptionNotice"]["removedSources"] == ["gmail::get_thread"]
        assert tables.blueprint().copies == {"2": 1}

    def test_adoption_drops_a_whole_server_one_of_whose_tools_is_now_forbidden(self, tables):
        tables.publish(_content())
        item = tables.set_up(sources=["drive", "gmail", "github::get_issue"])
        tables.publish(
            _content(tools={"required": ["calendar"], "forbidden": ["gmail::send", "github::merge"]})
        )
        result = adopt_latest_sync(item)
        assert result.removed_sources == ["gmail"]
        stored = read_copy_item(item["assistantId"])
        assert stored["sources"] == ["drive", "github::get_issue"]
        assert [b["ref"] for b in stored["bindings"]] == ["calendar", "drive", "github::get_issue"]

    def test_adoption_drops_a_spaced_forbidden_ref(self, tables):
        tables.publish(_content())
        item = tables.set_up(sources=["drive"])
        _legacy(item, sources=["drive", "gmail:: send"])
        tables.publish(_content(tools={"required": ["calendar"], "forbidden": ["gmail::send"]}))
        result = adopt_latest_sync(read_copy_item(item["assistantId"]))
        assert result.adopted and result.removed_sources == ["gmail::send"]
        assert read_copy_item(item["assistantId"])["sources"] == ["drive"]

    def test_a_legacy_copy_on_the_latest_version_is_re_checked_once(self, tables):
        # Made before PA.4: it binds gmail whole although its version forbids gmail::send.
        tables.publish(_content(tools={"required": ["calendar"], "forbidden": ["gmail::send"]}))
        item = tables.set_up(sources=["drive"])
        _legacy(item, sources=["drive", "gmail"], bindings=["calendar", "drive", "gmail"])
        result = adopt_latest_sync(read_copy_item(item["assistantId"]))
        assert result.adopted and (result.from_version, result.to_version) == (1, 1)
        assert result.removed_sources == ["gmail"]
        stored = read_copy_item(item["assistantId"])
        assert stored["sources"] == ["drive"] and [b["ref"] for b in stored["bindings"]] == ["calendar", "drive"]
        assert stored["sourcesRule"] == SOURCES_RULE
        assert stored["adoptionNotice"]["removedSources"] == ["gmail"]
        assert tables.blueprint().copies == {"1": 1}  # no count moves on the same version
        again = adopt_latest_sync(stored)
        assert not again.adopted and read_copy_item(item["assistantId"])["updatedAt"] == stored["updatedAt"]

    def test_a_legacy_copy_with_nothing_to_drop_only_gets_the_marker(self, tables):
        tables.publish(_content())
        item = tables.set_up(sources=["drive"])
        _legacy(item)
        result = adopt_latest_sync(read_copy_item(item["assistantId"]))
        stored = read_copy_item(item["assistantId"])
        assert not result.adopted and stored["sourcesRule"] == SOURCES_RULE
        assert stored["updatedAt"] == item["updatedAt"] and "adoptionNotice" not in stored

    def test_adoption_drops_a_source_a_newly_required_tool_covers(self, tables):
        # Setup, PATCH and adoption agree (own_sources); the user loses nothing, so no notice names it.
        tables.publish(_content())
        item = tables.set_up(sources=["drive", "github::get_issue", "gmail"])
        tables.publish(_content(tools={"required": ["calendar", "drive", "github"]}))
        result = adopt_latest_sync(item)
        assert result.adopted and result.removed_sources == []
        stored = read_copy_item(item["assistantId"])
        assert stored["sources"] == ["gmail"]
        assert [b["ref"] for b in stored["bindings"]] == ["calendar", "drive", "github", "gmail"]
        assert stored["adoptionNotice"]["removedSources"] == []

    def test_the_re_check_drops_a_covered_source_without_a_notice(self, tables):
        tables.publish(_content())
        item = tables.set_up(sources=["drive"])
        _legacy(item, sources=["calendar", "drive"])
        adopt_latest_sync(read_copy_item(item["assistantId"]))
        stored = read_copy_item(item["assistantId"])
        assert stored["sources"] == ["drive"] and "adoptionNotice" not in stored
        assert [b["ref"] for b in stored["bindings"]] == ["calendar", "drive"]

    def test_a_second_adopter_writes_nothing(self, tables):
        tables.publish(_content())
        item = tables.set_up()
        tables.publish(_content(instructions="Brief at noon."))
        assert adopt_latest_sync(item).adopted
        stale = adopt_latest_sync(item)
        assert not stale.adopted and stale.to_version == 2
        assert tables.blueprint().copy_count == 1

    def test_an_unseen_notice_is_folded_into_the_next(self, tables):
        tables.publish(_content())
        item = tables.set_up(sources=["drive", "gmail::get_thread"])
        tables.publish(_content(tools={"required": ["calendar"], "forbidden": ["gmail"]}))
        item = adopt_latest_sync(item).item
        tables.publish(_content(tools={"required": ["calendar"], "forbidden": ["gmail", "drive"]}))
        adopt_latest_sync(item)
        notice = read_copy_item(item["assistantId"])["adoptionNotice"]
        assert notice["fromVersion"] == 1 and notice["toVersion"] == 3
        assert notice["removedSources"] == ["gmail::get_thread", "drive"]

    def test_a_version_without_a_model_removes_the_model(self, tables):
        tables.publish(_content())
        item = tables.set_up()
        tables.publish(_content(model_id=None), provider=None)
        adopt_latest_sync(item)
        assert "modelConfig" not in read_copy_item(item["assistantId"])

    def test_clear_notice_keeps_a_newer_one(self, tables):
        tables.publish(_content())
        item = tables.set_up()
        tables.publish(_content(instructions="v2"))
        item = adopt_latest_sync(item).item
        copies.clear_notice(item["assistantId"], "an-older-time")
        assert "adoptionNotice" in read_copy_item(item["assistantId"])
        copies.clear_notice(item["assistantId"], item["adoptionNotice"]["at"])
        assert "adoptionNotice" not in read_copy_item(item["assistantId"])


@pytest.mark.asyncio
class TestAdoptBeforeRun:
    async def test_adopts_a_copy(self, tables):
        tables.publish(_content())
        item = tables.set_up()
        tables.publish(_content(instructions="v2"))
        result = await adopt_before_run(item["assistantId"])
        assert result is not None and result.adopted

    async def test_ignores_other_agents_and_no_agent(self, tables):
        boto3.resource("dynamodb", region_name=AWS_REGION).Table("test-assistants").put_item(
            Item=assistant_item(_copy(assistant_id="AST-plain", kind=None, blueprint_id=None, blueprint_version=None))
        )
        assert await adopt_before_run("AST-plain") is None
        assert await adopt_before_run(None) is None
        assert await adopt_before_run("AST-missing") is None

    async def test_never_raises(self, tables, monkeypatch):
        def boom(_assistant_id):
            raise RuntimeError("storage down")

        monkeypatch.setattr(adoption_module, "read_copy_item", boom)
        assert await adopt_before_run("AST-anything") is None
