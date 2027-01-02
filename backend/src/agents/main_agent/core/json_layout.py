"""Break long one-line JSON into short lines, so a line-based search can find a record.

MCP servers send JSON with no whitespace, so a 60 KB list of issues is one line.
``retrieve_offloaded_content`` searches by line and cuts its output at a
character budget counted from the start of the first matching line. On one-line
JSON every pattern therefore matches "line 1" and returns the head of the
payload, wherever the match is, and a narrower pattern returns the same head.

``searchable_text`` rewrites only the lines that are long JSON. A value that fits
in ``LINE_CHARS`` stays on one line, so a short record is one line; a longer one
is opened up, one member per line. The values and their order do not change.

Pure stdlib and no I/O.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any, List, Tuple

#: The longest line a JSON object or array is written on before it is opened up.
#: A single string longer than this still takes one line of its own.
LINE_CHARS = 400


class _NotFaithful(ValueError):
    """Parsing this JSON would lose something the server sent."""


def _faithful_float(raw: str) -> float:
    value = float(raw)
    if Decimal(repr(value)) != Decimal(raw):
        raise _NotFaithful("number does not survive a float")
    return value


def _unique_members(pairs: List[Tuple[str, Any]]) -> dict:
    members = dict(pairs)
    if len(members) != len(pairs):
        raise _NotFaithful("duplicate member name")
    return members


_scalar = json.JSONEncoder(ensure_ascii=False).encode


def _lines(value: Any, depth: int) -> List[str]:
    """``value`` as lines, each indented by one space per level of ``depth``."""
    if isinstance(value, dict):
        opening, closing = "{", "}"
        parts = [(_scalar(name) + ":", member) for name, member in value.items()]
    elif isinstance(value, list):
        opening, closing = "[", "]"
        parts = [("", member) for member in value]
    else:
        return [" " * depth + _scalar(value)]

    pad = " " * (depth + 1)
    members: List[List[str]] = []
    one_line = len(parts) + 1
    for name, member in parts:
        lines = _lines(member, depth + 1)
        lines[0] = pad + name + lines[0][len(pad) :]
        members.append(lines)
        # A member that needed several lines keeps its parent open too.
        one_line += len(lines[0]) - len(pad) if len(lines) == 1 else LINE_CHARS + 1

    if one_line <= LINE_CHARS or not members:
        return [" " * depth + opening + ",".join(lines[0][len(pad) :] for lines in members) + closing]

    out = [" " * depth + opening]
    for index, lines in enumerate(members):
        if index < len(members) - 1:
            lines[-1] += ","
        out.extend(lines)
    out.append(" " * depth + closing)
    return out


def _lay_out(line: str) -> str:
    """One long line, opened up when it is JSON; otherwise the line itself."""
    if len(line) <= LINE_CHARS or line.lstrip()[:1] not in ("{", "["):
        return line
    try:
        value = json.loads(line, parse_float=_faithful_float, object_pairs_hook=_unique_members)
        laid_out = "\n".join(_lines(value, 0))
        laid_out.encode("utf-8")  # fails on a lone surrogate, which the original had escaped
        return laid_out
    except (ValueError, RecursionError):
        return line


def searchable_text(text: str) -> str:
    """``text`` with each long line of JSON opened up; the same object when none is."""
    if len(text) <= LINE_CHARS:
        return text
    lines = text.split("\n")
    laid_out = [_lay_out(line) for line in lines]
    if all(new is old for new, old in zip(laid_out, lines)):
        return text
    return "\n".join(laid_out)
