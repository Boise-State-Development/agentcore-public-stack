"""A text-only model's history reaches it through our projections, not Strands' media filter.

strands-agents 1.68.0 (#6585) gave ``ModelProxy`` a media filter: a block whose
MIME type ``model_info.capabilities.accepted_mime_types`` leaves out is replaced
with "[document "x" omitted: this model can't read …]" before ``model.stream``
runs. Our projections (documents-as-text, text-only) wrap ``model.stream``, so
they run after it. Ergo 1.0's shared model info lists ``[]``, so a .docx a warm
session carried from a Claude turn reached Ergo as "omitted" instead of the
text we render for it. These tests drive the real path, ``ModelProxy.stream``
over the model ``AgentFactory`` builds, and read what reaches the provider.
"""

import asyncio
import io
import zipfile
from typing import Any, List

import pytest
from strands.models import ModelInfo
from strands.models._model_proxy import ModelProxy

from agents.main_agent.core import agent_factory
from agents.main_agent.core.agent_factory import AgentFactory
from agents.main_agent.core.bedrock_count_tokens import CountTokensBedrockModel
from agents.main_agent.core.model_config import ModelConfig, ModelProvider
from apis.shared.models.text_only_input import ACCEPTS_EVERY_MEDIA_TYPE

ERGO = "us.amazon.ergo-1.0"


def _docx(text: str) -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("word/document.xml", xml)
    return buf.getvalue()


def _history() -> List[dict]:
    """A warm session that sent a .docx and an image to Claude, then switched to Ergo."""
    return [
        {
            "role": "user",
            "content": [
                {"text": "What is the budget cap?"},
                {"document": {"format": "docx", "name": "award", "source": {"bytes": _docx("Budget cap is $40,000.")}}},
                {"image": {"format": "png", "source": {"bytes": b"\x89PNG\r\n\x1a\n"}}},
            ],
        },
        {"role": "assistant", "content": [{"text": "The cap is $40,000."}]},
        {"role": "user", "content": [{"text": "And who signs it?"}]},
    ]


@pytest.fixture
def sent(monkeypatch) -> List[Any]:
    """Build Ergo the way the factory does and record the messages its provider receives."""
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    monkeypatch.setattr(agent_factory, "documents_as_text", lambda: True)
    monkeypatch.setattr(agent_factory, "converse_document_cap_enabled", lambda: False)
    received: List[Any] = []

    async def provider_stream(self, messages, *args, **kwargs):
        received.append(messages)
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockDelta": {"delta": {"text": "ok"}}}
        yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "end_turn"}}

    monkeypatch.setattr(CountTokensBedrockModel, "stream", provider_stream)
    config = ModelConfig(model_id=ERGO, text_only=True)
    model = AgentFactory._project_model_history(
        AgentFactory._create_bedrock_model(config), config, ModelProvider.BEDROCK
    )

    async def run() -> None:
        async for _ in ModelProxy(model).stream(_history(), None, "You help."):
            pass

    asyncio.run(run())
    return received


def _texts(messages: List[dict]) -> List[str]:
    return [block["text"] for message in messages for block in message["content"] if "text" in block]


def test_strands_alone_would_omit_ergos_documents():
    """The premise: without our override, Strands' list for Ergo accepts no media at all."""
    assert ModelInfo.merge(CountTokensBedrockModel(model_id=ERGO).model_info).capabilities.accepted_mime_types == ()


def test_an_ergo_turn_reads_a_docx_as_text_not_omitted(sent):
    (messages,) = sent
    texts = "\n".join(_texts(messages))
    assert "Budget cap is $40,000." in texts
    assert "omitted: this model can't read" not in texts
    assert not any("document" in block for message in messages for block in message["content"])


def test_an_image_gets_our_text_only_note(sent):
    (messages,) = sent
    assert "[Image omitted: the current model reads text only]" in _texts(messages)
    assert not any("image" in block for message in messages for block in message["content"])


def test_the_override_sets_only_the_media_list(monkeypatch):
    """Every other fact (caching, limits, forced tool choice) still comes from Strands."""
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    plain = CountTokensBedrockModel(model_id=ERGO).model_info
    config = ModelConfig(model_id=ERGO, text_only=True)
    model = AgentFactory._project_model_history(
        AgentFactory._create_bedrock_model(config), config, ModelProvider.BEDROCK
    )
    info = model.model_info
    assert info.capabilities.accepted_mime_types == ACCEPTS_EVERY_MEDIA_TYPE
    assert info.limits == plain.limits
    assert info.capabilities.prompt_caching == plain.capabilities.prompt_caching
    assert info.capabilities.forced_tool_choice == plain.capabilities.forced_tool_choice


def test_a_none_override_would_not_have_cleared_the_list():
    """Why the override is a list of wildcards: ``ModelInfo.merge`` skips ``None``."""
    from strands.models import ModelCapabilities

    merged = ModelInfo.merge(
        ModelInfo(capabilities=ModelCapabilities(accepted_mime_types=())),
        ModelInfo(capabilities=ModelCapabilities(accepted_mime_types=None)),
    )
    assert merged.capabilities.accepted_mime_types == ()
