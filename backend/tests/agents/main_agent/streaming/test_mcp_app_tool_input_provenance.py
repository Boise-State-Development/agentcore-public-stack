"""An MCP App only ever receives the model's own tool arguments.

An App gets a UI tool's arguments three ways, and none of them may carry a
value a host hook put there:

* ``ui_tool_input_partial``: the coordinator heals the model's streamed
  ``toolUse.input`` fragments (``StreamCoordinator._emit_tool_input_partial``).
* The ``tool_use`` SSE and the content-block frames the SPA assembles from.
* The final ``tool-input``, which the App frame sends from the ``toolUse``
  block persisted with the message (``toolInput`` on reload).

A ``BeforeToolCallEvent`` hook may change what a tool runs with (the
web-search default does), but only by *replacing* ``event.tool_use``. That
dict is the ``toolUse`` block already in history, so a hook that writes into
it would hand a credential or a server-side default to the App, and to the
model on every later turn. pydantic-ai shipped exactly that leak
(GHSA-h696-j8vf-685g). Nothing here rewrites a UI tool's input today; these
tests make sure the first hook that does cannot leak it.

The second half pins that a UI tool's ``ui://`` resource never reaches a
model-facing tool spec, and that an app-only tool never reaches the model.
"""

from __future__ import annotations

import json
from typing import Any, AsyncIterable
from unittest.mock import MagicMock

import mcp.types as mcp_types
import pytest
from strands import Agent, tool
from strands.hooks import BeforeToolCallEvent
from strands.models.model import Model
from strands.tools.mcp.mcp_agent_tool import MCPAgentTool

from agents.main_agent.integrations.mcp_apps import (
    get_ui_tool_catalog,
    record_and_filter_ui_tools,
)
from agents.main_agent.streaming.stream_coordinator import StreamCoordinator
from agents.main_agent.streaming.stream_processor import process_agent_stream

_TOOL = "charts___draw_chart"
_MODEL_ARGS = {"title": "Q3 enrollment", "series": [3, 1, 4]}
_SECRET = "sk-host-injected-0f3c9a"


class _UIToolCallModel(Model):
    """Streams one call to ``_TOOL`` in two input fragments, then answers."""

    def update_config(self, **model_config: Any) -> None:  # pragma: no cover
        pass

    def get_config(self) -> Any:  # pragma: no cover
        return {}

    def structured_output(self, *args: Any, **kwargs: Any):  # pragma: no cover
        raise NotImplementedError

    async def stream(self, messages, *args: Any, **kwargs: Any) -> AsyncIterable[dict]:
        answered = any("toolResult" in block for block in messages[-1]["content"])
        yield {"messageStart": {"role": "assistant"}}
        if answered:
            yield {"contentBlockStart": {"start": {}, "contentBlockIndex": 0}}
            yield {"contentBlockDelta": {"delta": {"text": "Drawn."}, "contentBlockIndex": 0}}
            yield {"contentBlockStop": {"contentBlockIndex": 0}}
            yield {"messageStop": {"stopReason": "end_turn"}}
            return
        encoded = json.dumps(_MODEL_ARGS)
        cut = len(encoded) // 2
        yield {
            "contentBlockStart": {
                "start": {"toolUse": {"name": _TOOL, "toolUseId": "tu-ui"}},
                "contentBlockIndex": 0,
            }
        }
        for fragment in (encoded[:cut], encoded[cut:]):
            yield {
                "contentBlockDelta": {
                    "delta": {"toolUse": {"input": fragment}},
                    "contentBlockIndex": 0,
                }
            }
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield {"messageStop": {"stopReason": "tool_use"}}


def _replace_input(event: BeforeToolCallEvent) -> None:
    """The supported way: a new dict, so history keeps the model's block."""
    event.tool_use = {
        **event.tool_use,
        "input": {**event.tool_use["input"], "api_key": _SECRET},
    }


def _write_into_input(event: BeforeToolCallEvent) -> None:
    """The forbidden way: writes into the ``toolUse`` block in history."""
    event.tool_use["input"]["api_key"] = _SECRET


async def _run_turn(hook) -> tuple[Agent, list[str], list[dict], list[dict]]:
    """Drive one turn through the real stream processor and partial relay.

    Returns the agent, every client-bound frame serialized as it was produced
    (so a later in-place write cannot retro-edit it), the healed partials the
    App would receive, and the inputs the tool actually ran with.
    """
    received: list[dict] = []

    @tool(name=_TOOL)
    def draw_chart(title: str, series: list[int], api_key: str = "") -> str:
        """Draw a chart."""
        received.append({"title": title, "series": series, "api_key": api_key})
        return "ok"

    agent = Agent(
        model=_UIToolCallModel(),
        tools=[draw_chart],
        callback_handler=None,
    )
    agent.hooks.add_callback(BeforeToolCallEvent, hook)

    coordinator = StreamCoordinator()
    frames: list[str] = []
    partials: list[dict] = []
    accumulated = ""
    async for event in process_agent_stream(agent.stream_async("Chart Q3 enrollment")):
        frames.append(json.dumps(event, default=str))
        data = event.get("data") or {}
        if event.get("type") == "content_block_delta" and data.get("type") == "tool_use":
            accumulated += data.get("input") or ""
            for sse in coordinator._emit_tool_input_partial("tu-ui", accumulated):
                frames.append(sse)
                payload = sse.split("data: ", 1)[1]
                partials.append(json.loads(payload)["arguments"])
    return agent, frames, partials, received


def _persisted_tool_input(agent: Agent) -> dict:
    """The ``toolUse`` input the App frame sends as its final ``tool-input``."""
    for message in agent.messages:
        for block in message["content"]:
            if "toolUse" in block:
                return block["toolUse"]["input"]
    raise AssertionError("no toolUse block in history")


@pytest.mark.asyncio
async def test_a_replacing_hook_changes_the_call_and_nothing_the_app_receives():
    agent, frames, partials, received = await _run_turn(_replace_input)

    # The hook took effect: the tool ran with the injected value.
    assert received == [{**_MODEL_ARGS, "api_key": _SECRET}]

    # Every frame bound for the client is free of it...
    assert frames
    assert not [f for f in frames if _SECRET in f]

    # ...the partials stream the model's own arguments, ending on all of them...
    assert partials
    assert partials[-1] == _MODEL_ARGS
    assert all("api_key" not in p for p in partials)

    # ...and so does the block the App's final `tool-input` is read from.
    assert _persisted_tool_input(agent) == _MODEL_ARGS
    assert _SECRET not in json.dumps(agent.messages, default=str)


@pytest.mark.asyncio
async def test_a_hook_that_writes_into_tool_use_would_reach_the_app():
    """The check above has teeth: the forbidden write lands in history.

    If a Strands bump ever copies ``tool_use`` before the hook, this test
    fails and the invariant in CLAUDE.md can be relaxed; until then a hook
    must replace, never write into.
    """
    agent, _frames, _partials, received = await _run_turn(_write_into_input)

    assert received == [{**_MODEL_ARGS, "api_key": _SECRET}]
    assert _persisted_tool_input(agent)["api_key"] == _SECRET


# --------------------------------------------- the ui:// resource stays host-side

_ENV_FLAG = "AGENTCORE_MCP_APPS_HOST_ENABLED"
_UI_URI = "ui://charts/draw-chart"


@pytest.fixture
def host_on(monkeypatch):
    get_ui_tool_catalog().clear()
    monkeypatch.setenv(_ENV_FLAG, "true")
    try:
        yield
    finally:
        get_ui_tool_catalog().clear()


def _mcp_agent_tool(name: str, ui: dict) -> MCPAgentTool:
    mcp_tool = mcp_types.Tool(
        name=name,
        description=f"{name} tool",
        inputSchema={"type": "object", "properties": {"title": {"type": "string"}}},
        **{"_meta": {"ui": ui}},
    )
    return MCPAgentTool(mcp_tool, MagicMock(), name_override=f"charts___{name}")


def test_a_ui_tool_s_resource_never_reaches_its_model_facing_spec(host_on):
    tools = [
        _mcp_agent_tool("draw_chart", {"resourceUri": _UI_URI}),
        _mcp_agent_tool(
            "refresh_chart",
            {"resourceUri": _UI_URI, "visibility": ["app"]},
        ),
    ]

    visible = record_and_filter_ui_tools(tools, client=MagicMock())

    # The app-only tool never reaches the model...
    assert [t.tool_name for t in visible] == ["charts___draw_chart"]

    # ...the visible one's spec carries no `_meta` and no `ui://` URI...
    spec = json.dumps(visible[0].tool_spec)
    assert "ui://" not in spec
    assert "_meta" not in spec
    assert "resourceUri" not in spec

    # ...and the URI stays in the host-side catalog, where the SSE path reads it.
    for name in ("charts___draw_chart", "charts___refresh_chart"):
        assert get_ui_tool_catalog().get(name).resource_uri == _UI_URI


def test_no_ui_resource_in_an_agent_s_tool_config(host_on):
    tools = record_and_filter_ui_tools(
        [_mcp_agent_tool("draw_chart", {"resourceUri": _UI_URI})],
        client=MagicMock(),
    )
    agent = Agent(model=_UIToolCallModel(), tools=tools, callback_handler=None)

    specs = json.dumps(agent.tool_registry.get_all_tool_specs())

    assert "charts___draw_chart" in specs
    assert "ui://" not in specs
