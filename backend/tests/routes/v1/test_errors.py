"""The ``/v1`` error table covers every refusal kind, in both wire formats."""

import json
import re
from pathlib import Path

import pytest

from apis.app_api.chat import api_key_guard
from apis.app_api.chat.api_key_guard import ApiKeyCallRefused
from apis.app_api.v1 import errors

V1_SRC = Path(errors.__file__).parent


def _kinds_raised_in(path: Path) -> set:
    """Every ``kind`` literal passed to ApiKeyCallRefused(...) / refusal(...)."""
    src = path.read_text(encoding="utf-8")
    calls = re.findall(r"(?:ApiKeyCallRefused|refusal)\(\s*[^,]+,\s*\"([a-z_]+)\"", src, flags=re.S)
    return set(calls)


def test_every_kind_raised_anywhere_has_a_row():
    raised = _kinds_raised_in(Path(api_key_guard.__file__))
    for module in V1_SRC.glob("*.py"):
        raised |= _kinds_raised_in(module)
    assert raised, "the scan found no refusals; the regex is broken"
    assert raised <= set(errors.ERROR_KINDS), raised - set(errors.ERROR_KINDS)


@pytest.mark.parametrize("kind", sorted(errors.ERROR_KINDS))
def test_both_renderers_shape_every_kind(kind):
    refused = ApiKeyCallRefused(429, kind, "nope", retry_after="7")
    anthropic_body = json.loads(errors.render_refusal_anthropic(refused).body)
    assert anthropic_body == {
        "type": "error",
        "error": {"type": errors.ERROR_KINDS[kind].anthropic_type, "message": "nope"},
    }
    openai = errors.render_refusal_openai(refused)
    assert json.loads(openai.body) == {
        "error": {"message": "nope", "type": errors.ERROR_KINDS[kind].openai_type, "param": None, "code": kind}
    }
    assert openai.headers["retry-after"] == "7"
    should_retry = openai.headers.get("x-should-retry")
    assert (should_retry == "false") == (
        kind in {"quota_exceeded", "no_quota_tier", "model_notice_required", "account_suspended"}
    )
