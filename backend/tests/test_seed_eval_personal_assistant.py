"""``scripts/seed_eval_personal_assistant.py``: the eval blueprint and the eval user's copy (PA.8c)."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import eval_harness  # noqa: E402
import seed_eval_personal_assistant as mod  # noqa: E402
from seed_personal_assistant_blueprints import build_content, load_seed  # noqa: E402

MODEL = "us.anthropic.claude-haiku-5-5"


def test_the_blueprint_is_the_faculty_blueprint_with_no_schedules() -> None:
    content = mod.blueprint_content(MODEL)
    faculty = load_seed("faculty")
    assert content.name == mod.BLUEPRINT_NAME
    assert content.schedules == []
    assert content.instructions == build_content("faculty", {}, MODEL).instructions
    assert content.standing_instructions == faculty["standingInstructions"]
    assert content.model_id == MODEL
    assert content.tools.recommended == ["eval_calendar", "eval_mail", "eval_tasks"]
    assert [(s.source, s.read_tool) for s in content.loop_sources] == [
        ("eval_mail", "eval_mail::get_thread"),
        ("eval_tasks", "eval_tasks::get_task"),
    ]


def test_the_setup_request_binds_the_three_sources_in_the_eval_zone() -> None:
    body = mod.setup_request("bp-1")
    assert body["blueprintId"] == "bp-1"
    assert body["sources"] == ["eval_calendar", "eval_mail", "eval_tasks"]
    assert body["timezone"] == "America/Boise"
    assert "@" not in body["aboutUser"]


def test_the_world_is_reseeded_from_the_run_s_own_day(monkeypatch: pytest.MonkeyPatch) -> None:
    import eval_world

    written: Dict[str, Any] = {}

    def fake_seed(prefix: str, sub: str, items: List[Dict[str, Any]]) -> int:
        written.update(prefix=prefix, sub=sub, items=items)
        return len(items)

    monkeypatch.setattr(eval_world, "seed_world", fake_seed)
    # 03:00 UTC on the 10th is still the 9th in Boise.
    count = eval_harness.seed_watch_world("dev-x", "sub-1", now=datetime(2026, 12, 10, 3, 0, tzinfo=timezone.utc))
    assert count == len(written["items"]) and written["prefix"] == "dev-x" and written["sub"] == "sub-1"
    task = next(i for i in written["items"] if i["SK"] == "TASK#k-e-01")
    # Due @D2 17:00 Boise from the 9th: the 11th at 17:00 MST, midnight UTC on the 12th.
    assert task["due"].startswith("2026-12-12T00:00:00")
    assert json.loads(eval_harness.WATCH_WORLD_FILE.read_text())["profile"]["email"].endswith("@example.edu")
