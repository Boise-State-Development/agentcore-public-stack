"""``generate_diagram_and_validate``'s success result.

MUTATION GUARD: ``test_success_text_forbids_a_link`` fails if the success text
stops telling the model the image is already on screen. Seen testing #1306:
without it GPT Luna 6 wrote ``[Download the PNG](sandbox:/mnt/data/…)``, a
link that opened a blank page.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from agents.builtin_tools.code_interpreter_diagram_tool import generate_diagram_and_validate

CODE = "import matplotlib.pyplot as plt\nplt.plot([1, 2])\nplt.savefig('d.png', dpi=300, bbox_inches='tight')"


def _interpreter() -> MagicMock:
    ci = MagicMock()
    ci.invoke.side_effect = lambda op, _args: {
        "executeCode": {"stream": [{"result": {"isError": False}}]},
        "readFiles": {"stream": [{"result": {"content": [{"data": b"\x89PNG"}]}}]},
    }[op]
    return ci


def test_success_text_forbids_a_link(monkeypatch):
    monkeypatch.setenv("AGENTCORE_CODE_INTERPRETER_ID", "ci-test")
    with patch("bedrock_agentcore.tools.code_interpreter_client.CodeInterpreter", return_value=_interpreter()):
        result = generate_diagram_and_validate._tool_func(python_code=CODE, diagram_filename="d.png")

    assert result["status"] == "success"
    text = result["content"][0]["text"]
    assert "already sees it" in text
    assert "do not write a link or file path" in text
    assert result["content"][1]["image"]["source"]["bytes"] == b"\x89PNG"
