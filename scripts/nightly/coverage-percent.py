#!/usr/bin/env python3
"""Print a suite's total line coverage, as a percentage with one decimal.

Used by nightly.yml's test jobs to put the number in the run summary, beside
the full reports they upload as artifacts.

    coverage-percent.py backend   # backend/coverage.json (coverage.py)
    coverage-percent.py frontend  # frontend/ai.client/coverage/ai.client/coverage-summary.json
                                  # (istanbul json-summary, from scripts/frontend/test.sh)

Prints nothing and exits 0 when the report is missing or unreadable, so a
failed test run, which writes no report, shows no number rather than an error.
Stdlib only: the job has no project venv at this point.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

REPORTS = {
    "backend": ROOT / "backend" / "coverage.json",
    "frontend": ROOT / "frontend" / "ai.client" / "coverage" / "ai.client" / "coverage-summary.json",
}


def percent(suite: str, path: Path) -> float | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    try:
        if suite == "backend":
            return float(data["totals"]["percent_covered"])
        return float(data["total"]["lines"]["pct"])
    except (KeyError, TypeError, ValueError):
        return None


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in REPORTS:
        print(f"usage: coverage-percent.py {{{'|'.join(REPORTS)}}}", file=sys.stderr)
        return 2
    value = percent(argv[0], REPORTS[argv[0]])
    if value is not None:
        print(f"{value:.1f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
