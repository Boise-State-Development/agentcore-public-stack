"""The order of a representative turn's ``toolConfig``: tool-name order, from the factory.

Bedrock prompt caching is exact-prefix-match and ``toolConfig`` is the first thing in
the prefix, so a re-ordered tool list re-writes every live conversation's cached
30k–150k-token prefix once, at the cache-write premium. The determinism guard
(``tests/agents/main_agent/test_prompt_cache_determinism.py``) proves the order is
stable across builds; this test records *what* the order is.

**Since the strands-agents 1.69.0 follow-through, the order is name order.**
``AgentFactory.create_agent`` passes ``Agent(sort_tools=True)`` (harness-sdk #5933), so
``ToolRegistry.get_all_tool_specs`` sorts by name for the request and for every reader of
the registry. Before it, the order was registration order: the registry's local tools in
enabled-id order, then the context-bound families in ``_build_turn_tools`` order, and an
MCP server's tools in its ``tools/list`` order. A name sort takes all three out of the
prefix: only adding or removing a tool changes ``toolConfig`` now.

**What fails this test.** A builder that stops going through the factory, a Strands
release that changes what ``sort_tools`` does, or a middleware that re-orders specs after
the sort (Strands sorts before middleware). Each is a fleet-wide prefix re-write: find
it before regenerating anything. Adding or renaming a tool in one of these families
moves its name in the list below; update ``EXPECTED_ORDER`` and say in the PR that the
change rewrites the prefix once.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agents.main_agent.core.agent_factory import AgentFactory
from agents.main_agent.core.bedrock_count_tokens import CountTokensBedrockModel
from agents.main_agent.core.model_config import ModelConfig
from agents.main_agent.tools.tool_filter import ToolFilter
from agents.main_agent.tools.tool_registry import create_default_registry
from apis.inference_api.chat import routes
from apis.shared.auth.models import User

# A turn with the registry's local tools and every enabled_tools-gated family a
# granted user commonly carries, plus an attachment (so ``document_read``).
ENABLED_TOOLS = sorted(
    [
        "ask_user_question",
        "browse_web",
        "calculator",
        "create_visualization",
        "fetch_url_content",
        "generate_diagram_and_validate",
        "list_spreadsheets",
        "analyze_spreadsheet",
        "create_artifact",
        "create_word_document",
        "workspace_files",
        "create_excel_spreadsheet",
        "create_powerpoint_presentation",
    ]
)

EXPECTED_ORDER = sorted(
    [
        # Registry tools.
        "ask_user_question",
        "browse_web",
        "calculator",
        "create_visualization",
        "fetch_url_content",
        "generate_diagram_and_validate",
        # Context-bound families from _build_turn_tools.
        "list_spreadsheets",
        "analyze_spreadsheet",
        "create_artifact",
        "update_artifact",
        "create_word_document",
        "modify_word_document",
        "list_word_documents",
        "read_word_document",
        "redline_word_document",
        "compare_word_documents",
        "workspace_list",
        "workspace_read",
        "workspace_write",
        "create_excel_spreadsheet",
        "modify_excel_spreadsheet",
        "list_excel_spreadsheets",
        "read_excel_spreadsheet",
        "create_powerpoint_presentation",
        "modify_powerpoint_presentation",
        "list_powerpoint_presentations",
        "read_powerpoint_presentation",
        "list_powerpoint_layouts",
        "document_read",
    ]
)


@pytest.fixture(autouse=True)
def _deployment_defaults(monkeypatch):
    """Pin the flags that add or remove a name here to their shipped defaults."""
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    for name in (
        "ASK_USER_QUESTION_ENABLED",
        "BROWSER_TAKEOVER_ENABLED",
        "WORD_TRACKED_CHANGES_ENABLED",
        "DOCUMENT_READ_ENABLED",
        "SOURCE_PROVENANCE_ENABLED",
        "DOCUMENT_EXTRACT_ENABLED",
        "AGENT_KNOWLEDGE_FILES_ENABLED",
    ):
        monkeypatch.delenv(name, raising=False)


async def _turn_tool_names() -> tuple[list[str], list[str]]:
    """(registry order, the order in the formatted Converse request)."""
    user = User(email="user@example.com", user_id="user-1", name="User One", roles=[])
    input_data = SimpleNamespace(rag_assistant_id=None, session_id="sess-order")

    async def _has_document(*_args, **_kwargs) -> bool:
        return True

    # The one gate with IO (the session's attachments); every builder is the real one.
    with patch.object(routes, "_document_tools_gate", side_effect=_has_document):
        turn_tools = await routes._build_turn_tools(
            input_data,
            user,
            user.user_id,
            ENABLED_TOOLS,
            project_memory=None,
            turn_has_document=True,
        )
    local_tools = ToolFilter(create_default_registry()).filter_tools_extended(ENABLED_TOOLS).local_tools

    config = ModelConfig(
        model_id="us.anthropic.claude-sonnet-4-6",
        caching_enabled=True,
        inference_params={"max_tokens": 8192},
    )
    # BaseAgent hands the factory local tools first, then extra_tools: registration
    # order, which the sort must not let through.
    agent = AgentFactory.create_agent(
        config,
        "You are helpful.",
        local_tools + turn_tools.extra_tools,
        session_manager=None,
    )
    specs = agent.tool_registry.get_all_tool_specs()

    bedrock = CountTokensBedrockModel(native_projection=False, **config.to_bedrock_config())
    request = bedrock.format_request(
        [{"role": "user", "content": [{"text": "hi"}]}],
        specs,
        system_prompt_content=[{"text": "You are helpful."}],
    )
    sent = [entry["toolSpec"]["name"] for entry in request["toolConfig"]["tools"] if "toolSpec" in entry]
    return [spec["name"] for spec in specs], sent


@pytest.mark.asyncio
async def test_tool_config_order_is_name_order_from_the_factory():
    registry_order, sent_order = await _turn_tool_names()

    assert sent_order == registry_order, (
        "the Converse request re-orders the registry's tools. Every live conversation "
        "re-writes its cached prefix once when this ships (see module docstring)"
    )
    assert sent_order == EXPECTED_ORDER, (
        "toolConfig is no longer in name order. AgentFactory passes sort_tools=True; "
        "see this module's docstring before regenerating"
    )
