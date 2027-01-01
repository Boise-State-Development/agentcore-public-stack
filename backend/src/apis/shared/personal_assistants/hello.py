"""An assistant's opening message (docs/specs/personal-assistants.md §8.2).

A fixed text, so starting a thread makes no model call. It says who is writing, what will
arrive by itself, and asks one question, which the user's first reply answers. It names no
deployment, persona or provider: the name is the copy's own.
"""

from __future__ import annotations

from typing import Iterable, Optional

from apis.shared.scheduled_prompts.models import ScheduledPrompt

_QUESTION = "What's on your plate today?"


def first_name(name: Optional[str]) -> str:
    """The user's first name from a display name ("Ada Lovelace", "Lovelace, Ada"), or ``""``.

    ``""`` for anything that isn't plainly a name (an email address, an id): no greeting by
    name reads better than a wrong one.
    """
    given = (name or "").strip()
    if "," in given:
        given = given.split(",", 1)[1].strip()
    word = given.split()[0] if given else ""
    return word if word and all(c.isalpha() or c in "-'’." for c in word) else ""


def _hour(hour: int) -> str:
    return f"{hour % 12 or 12}:00 {'AM' if hour < 12 else 'PM'}"


def _what_arrives(schedules: Iterable[ScheduledPrompt]) -> str:
    active = [s for s in schedules if s.state == "active"]
    brief = next((s for s in active if s.blueprint_schedule_role == "brief"), None)
    checks_in = any(s.blueprint_schedule_role == "watch" for s in active)
    parts = []
    if brief is not None:
        when = f"daily at {_hour(brief.hour_local)}" if brief.cadence == "daily" and brief.hour_local is not None else "here"
        parts.append(f"Your brief arrives {when}")
    if checks_in:
        parts.append("I'll check in when something needs you")
    return ", and ".join(parts) + "." if parts else ""


def hello_text(assistant_name: str, user_name: Optional[str], schedules: Iterable[ScheduledPrompt]) -> str:
    name = first_name(user_name)
    sentences = [
        f"Hi {name}, I'm {assistant_name}, your personal assistant." if name
        else f"Hi, I'm {assistant_name}, your personal assistant.",
        _what_arrives(schedules),
        _QUESTION,
    ]
    return " ".join(s for s in sentences if s)
