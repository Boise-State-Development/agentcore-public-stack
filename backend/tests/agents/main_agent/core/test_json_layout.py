"""One-line JSON opened up so the offloader's line search can find a record."""

import json

import pytest

from agents.main_agent.core.json_layout import LINE_CHARS, searchable_text


def _compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _records(count, **extra):
    return [{"number": n, "title": f"Issue {n:04d}", "state": "open", **extra} for n in range(count)]


def test_short_records_are_one_line_each():
    doc = {"items": _records(50)}
    lines = searchable_text(_compact(doc)).split("\n")
    assert json.loads("\n".join(lines)) == doc
    assert sum('"number":' in line for line in lines) == 50
    assert sum("Issue 0007" in line and '"number":7,' in line for line in lines) == 1


def test_a_long_record_is_opened_up_one_member_per_line():
    doc = {"items": _records(5, body="word " * 200, labels=["bug", "ui"])}
    lines = searchable_text(_compact(doc)).split("\n")
    assert json.loads("\n".join(lines)) == doc
    title = next(line for line in lines if "Issue 0003" in line)
    assert "word" not in title
    assert '   "labels":["bug","ui"]' in lines


def test_only_a_long_string_makes_a_long_line():
    doc = {"a": [{"b": {"c": list(range(500))}, "d": "x" * 900}], "e": {}, "f": []}
    lines = searchable_text(_compact(doc)).split("\n")
    assert json.loads("\n".join(lines)) == doc
    assert [line for line in lines if len(line) > LINE_CHARS + 20] == ['   "d":"' + "x" * 900 + '"']


def test_the_layout_adds_little():
    """The offload gate counts this text, so it must stay close to the original."""
    text = _compact({"items": _records(2000)})
    assert len(searchable_text(text)) < len(text) * 1.06


def test_json_after_a_line_of_prose_is_opened_up():
    text = "Found 50 issues:\n" + _compact(_records(50)) + "\nPage 1 of 3"
    lines = searchable_text(text).split("\n")
    assert lines[0] == "Found 50 issues:" and lines[-1] == "Page 1 of 3"
    assert json.loads("\n".join(lines[1:-1])) == _records(50)


def test_names_numbers_and_text_survive():
    doc = {"é \"q\"": "line\nbreak — ✓", "big": 2**70, "f": 1.5, "n": None, "t": True, "pad": ["y" * 60] * 20}
    out = searchable_text(_compact(doc))
    assert "\n" in out and "✓" in out and json.loads(out) == doc


@pytest.mark.parametrize(
    "text",
    [
        "plain prose " * 200,
        "[not json " + "x" * 1000,
        json.dumps({"items": _records(50)}, indent=2),
        _compact(_records(2)),
        # Each would lose something if it were parsed and written again.
        '{"a":1,"a":2,"pad":"' + "x" * 1000 + '"}',
        '{"a":0.12345678901234567890123,"pad":"' + "x" * 1000 + '"}',
        '{"a":1e999,"pad":"' + "x" * 1000 + '"}',
        '{"a":"\\ud800","pad":"' + "x" * 1000 + '"}',
        "[" * 100_000,
    ],
    ids=["prose", "broken", "indented", "short", "duplicate", "precision", "overflow", "surrogate", "nesting"],
)
def test_anything_else_is_returned_as_it_is(text):
    assert searchable_text(text) is text
