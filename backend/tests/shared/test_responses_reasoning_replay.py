"""The request shape our OpenAI Responses rows send since strands-agents 1.68.0.

#6604 keeps a reasoning model's chain of thought across *stateless* turns: the
request asks for ``include: ["reasoning.encrypted_content"]``, the reply's
reasoning items are stored on the assistant message as a ``reasoningContent``
block tagged with ``providerData`` (``openai_responses`` + the model id), and
the next request replays them ahead of the output they produced. We never set
``stateful``, so every row on this transport gets it: the GPT family and Kimi
K3/K3.1 on bedrock-runtime, and GPT-5.4 on Mantle Responses.

This is a prefix-cache surface (CLAUDE.md, the prompt-cache contract), so the
shape is pinned here rather than left to the next bump's reading of a diff:

- the request asks for the encrypted reasoning and stores nothing server-side;
- the replayed item is byte-identical from one request to the next;
- reasoning from another model or vendor is never replayed, so a model switch
  cannot send this model a block it would reject.

Whether bedrock-runtime and Mantle *accept* the ``include`` field, and what the
replay costs per turn, is the dev probe in the bump PR (Gate 1). To switch the
replay off, ``ModelInfo.merge`` skips ``None``, so clearing
``reasoning_provider`` takes a sentinel tag (``test_a_none_override_*``).
"""

import json

import pytest
from strands.models import ModelCapabilities, ModelInfo
from strands.models._model_proxy import ModelProxy

from apis.shared.models.bedrock_responses import build_bedrock_responses_model

GPT6 = "us.openai.gpt-6-sol"
GPT56 = "us.openai.gpt-5.6-sol"
TOOLS = [{"name": "search", "description": "search", "inputSchema": {"json": {"type": "object", "properties": {}}}}]
ENCRYPTED = "gAAAAB-opaque-reasoning"


def _reasoning(model_id: str, provider: str = "openai_responses") -> dict:
    return {
        "reasoningContent": {
            "reasoningText": {"text": "Need the search tool."},
            "providerData": {"provider": provider, "modelId": model_id, "data": {"id": "rs_1", "encrypted_content": ENCRYPTED}},
        }
    }


def _tool_turn(reasoning: dict) -> list:
    return [
        {"role": "user", "content": [{"text": "Find the award."}]},
        {"role": "assistant", "content": [reasoning, {"toolUse": {"toolUseId": "call_1", "name": "search", "input": {}}}]},
        {"role": "user", "content": [{"toolResult": {"toolUseId": "call_1", "status": "success", "content": [{"text": "found"}]}}]},
    ]


def _request(model, messages: list) -> dict:
    """What the provider receives: ``ModelProxy``'s preparation, then the model's own formatting."""
    prepared, _ = ModelProxy(model)._prepare(messages)
    return model._format_request(prepared, TOOLS, "You help.")


def _reasoning_items(request: dict) -> list:
    return [item for item in request["input"] if item.get("type") == "reasoning"]


@pytest.fixture(params=[GPT6, GPT56])
def model(request):
    return build_bedrock_responses_model(request.param, region="us-west-2")


def test_a_stateless_request_asks_for_encrypted_reasoning(model):
    request = _request(model, _tool_turn(_reasoning(model.config["model_id"])))
    assert request["store"] is False
    assert request["include"] == ["reasoning.encrypted_content"]
    assert "previous_response_id" not in request


def test_the_models_own_reasoning_is_replayed_before_its_call(model):
    request = _request(model, _tool_turn(_reasoning(model.config["model_id"])))
    types = [item.get("type") or item.get("role") for item in request["input"]]
    assert types == ["user", "reasoning", "function_call", "function_call_output"]
    assert _reasoning_items(request) == [
        {"type": "reasoning", "summary": [], "id": "rs_1", "encrypted_content": ENCRYPTED}
    ]


def test_the_replay_is_byte_stable(model):
    messages = _tool_turn(_reasoning(model.config["model_id"]))
    first = json.dumps(_request(model, messages)["input"], sort_keys=False)
    second = json.dumps(_request(model, messages)["input"], sort_keys=False)
    assert first == second


def test_another_gpt_models_reasoning_is_not_replayed():
    model = build_bedrock_responses_model(GPT6, region="us-west-2")
    assert _reasoning_items(_request(model, _tool_turn(_reasoning(GPT56)))) == []


def test_claude_reasoning_is_not_replayed():
    model = build_bedrock_responses_model(GPT6, region="us-west-2")
    claude = {"reasoningContent": {"reasoningText": {"text": "hmm", "signature": "sig"}, "providerData": {"provider": "anthropic", "modelId": "x", "data": {}}}}
    assert _reasoning_items(_request(model, _tool_turn(claude))) == []


def test_kimi_on_the_same_transport_gets_the_same_shape():
    model = build_bedrock_responses_model("us.moonshotai.kimi-k3.1", region="us-west-2")
    assert model.model_info.capabilities.reasoning_provider == "openai_responses"
    assert _request(model, _tool_turn(_reasoning("us.moonshotai.kimi-k3.1")))["include"] == ["reasoning.encrypted_content"]


def test_a_none_override_would_not_switch_the_replay_off():
    """The off switch, if Gate 1 calls for it, is a sentinel tag plus ``include: None``, not ``None``."""
    on = build_bedrock_responses_model(GPT6, region="us-west-2")
    on.update_config(model_info=ModelInfo(capabilities=ModelCapabilities(reasoning_provider=None)))
    assert _reasoning_items(_request(on, _tool_turn(_reasoning(GPT6)))) != []

    off = build_bedrock_responses_model(GPT6, region="us-west-2", params={"include": None})
    off.update_config(model_info=ModelInfo(capabilities=ModelCapabilities(reasoning_provider="none")))
    request = _request(off, _tool_turn(_reasoning(GPT6)))
    assert _reasoning_items(request) == []
    assert "include" not in request
