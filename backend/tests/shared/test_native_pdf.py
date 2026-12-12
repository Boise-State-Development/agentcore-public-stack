"""A model that reads images but refuses PDFs never sees a native PDF block.

The GPT-6.2 family 400s on any PDF ("does not support PDF input", measured
2026-12-01). The attachment planner keeps this turn's PDFs off it; these pin
the other way in, a warm session's history, and the family match.
"""

import copy
from types import SimpleNamespace

import pytest

from apis.shared.models.native_pdf import (
    no_native_pdf_input,
    project_pdf_free_messages,
    reads_native_pdf,
)

PDF = {"document": {"format": "pdf", "name": "syllabus", "source": {"bytes": b"%PDF-1.4"}}}
DOCX = {"document": {"format": "docx", "name": "memo", "source": {"bytes": b"PK"}}}
IMAGE = {"image": {"format": "png", "source": {"bytes": b"\x89PNG"}}}


@pytest.mark.parametrize(
    "model_id",
    [
        "us.openai.gpt-6.2-sol",
        "global.openai.gpt-6.2-sol",
        "us.openai.gpt-6.2-astra",
        "openai.gpt-6.2-sol",
        "openai.gpt-6.2",
        "US.OPENAI.GPT-6.2-SOL",
    ],
)
def test_the_gpt_6_2_family_refuses_native_pdfs(model_id):
    assert reads_native_pdf(model_id) is False


@pytest.mark.parametrize(
    "model_id",
    [
        "us.openai.gpt-6.1-sol",
        "us.openai.gpt-6-sol",
        "us.openai.gpt-6.21-sol",
        "us.anthropic.claude-opus-5-5",
        "zai.glm-5",
        "",
        None,
    ],
)
def test_every_other_model_reads_them(model_id):
    assert reads_native_pdf(model_id) is True


def test_a_pdf_block_becomes_a_one_line_note_naming_it():
    messages = [{"role": "user", "content": [{"text": "read this"}, PDF]}]

    projected = project_pdf_free_messages(messages)

    assert projected[0]["content"][0] == {"text": "read this"}
    note = projected[0]["content"][1]["text"]
    assert note.startswith('[PDF "syllabus" is not shown')
    assert "document_read" in note


def test_images_and_other_documents_are_kept():
    messages = [{"role": "user", "content": [IMAGE, DOCX]}]

    assert project_pdf_free_messages(messages) is messages


def test_a_pdf_inside_a_tool_result_is_replaced_too():
    messages = [
        {
            "role": "user",
            "content": [{"toolResult": {"toolUseId": "t1", "status": "success", "content": [{"text": "ok"}, PDF]}}],
        }
    ]

    projected = project_pdf_free_messages(messages)

    items = projected[0]["content"][0]["toolResult"]["content"]
    assert items[0] == {"text": "ok"}
    assert "document" not in items[1]
    assert projected[0]["content"][0]["toolResult"]["toolUseId"] == "t1"


def test_the_shared_message_list_is_never_mutated():
    messages = [
        {"role": "user", "content": [{"text": "a"}, PDF]},
        {"role": "assistant", "content": [{"text": "b"}]},
    ]
    before = copy.deepcopy(messages)

    projected = project_pdf_free_messages(messages)

    assert messages == before
    assert projected is not messages
    assert projected[1] is messages[1], "an untouched message is shared, not copied"


def test_the_projection_is_byte_stable_turn_to_turn():
    messages = [{"role": "user", "content": [PDF]}]

    assert project_pdf_free_messages(messages) == project_pdf_free_messages(copy.deepcopy(messages))


def test_an_unnamed_pdf_still_gets_a_note():
    messages = [{"role": "user", "content": [{"document": {"format": "PDF", "source": {"bytes": b""}}}]}]

    assert project_pdf_free_messages(messages)[0]["content"][0]["text"].startswith("[A PDF is not shown")


@pytest.mark.asyncio
async def test_the_model_wrapper_sends_and_counts_the_projected_history():
    seen = {}

    async def stream(messages, *args, **kwargs):
        seen["stream"] = messages
        yield {"done": True}

    async def count_tokens(messages, *args, **kwargs):
        seen["count"] = messages
        return 1

    model = no_native_pdf_input(SimpleNamespace(stream=stream, count_tokens=count_tokens))
    messages = [{"role": "user", "content": [PDF]}]

    async for _ in model.stream(messages):
        pass
    await model.count_tokens(messages)

    assert "document" not in seen["stream"][0]["content"][0]
    assert "document" not in seen["count"][0]["content"][0]
    assert "document" in messages[0]["content"][0]


def test_agent_factory_installs_it_only_for_a_model_that_refuses_pdfs():
    """The factory branch, read from its source: text-only first, then this."""
    import inspect

    from agents.main_agent.core.agent_factory import AgentFactory

    source = inspect.getsource(AgentFactory._project_model_history)
    text_only = source.index("text_only_input(model)")
    pdf = source.index("no_native_pdf_input(model)")
    assert text_only < pdf
    assert "elif not reads_native_pdf(model_config.model_id)" in source


def test_the_refusal_reads_as_an_attachment_problem_not_a_force_stop():
    from apis.shared.errors import unsupported_attachment_message

    raw = "Error code: 400 - The model 'openai.gpt-6.2-sol' does not support PDF input."

    message = unsupported_attachment_message(raw.lower(), raw)

    assert message is not None and message.startswith("⚠️ The selected model can't read attached files.")
