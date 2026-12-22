#!/usr/bin/env python3
"""Deterministic loop gate for the agent pipeline.

The review agents write findings as JSON. This script, not an LLM, decides what
happens next, so the loop cannot be talked into running forever.

Decisions:
  PASS      no blocking findings; open the PR for human approval
  FIX       blocking findings remain and budget is left; send them to the coder
  ESCALATE  the loop is not converging; stop and page a human

Usage:
  gate.py --round N --max-rounds M --history history.json findings1.json [findings2.json ...]
Writes the decision JSON to stdout and appends this round to the history file.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BLOCKING = {"P0", "P1"}
SEVERITY_ORDER = ["P0", "P1", "P2", "P3"]


def fingerprint(f: dict) -> str:
    return f"{f['category']}|{f['file']}|{f['rule']}"


def normalize(finding: dict, round_no: int) -> tuple[dict, list[str]]:
    """Apply the ranking rules. Returns the adjusted finding and notes on what changed."""
    f = dict(finding)
    notes: list[str] = []

    # Rule 1: a blocker must carry checkable evidence.
    if f["severity"] in BLOCKING and not f.get("evidence", "").strip():
        f["severity"] = "P2"
        notes.append("downgraded to P2: blocking finding had no evidence")

    # Rule 2: scope lock. After round 1, reviewers may not raise new non-blocking
    # findings on code this round did not touch. Real P0/P1 bugs still count.
    if round_no > 1 and not f["on_changed_lines"] and f["severity"] not in BLOCKING:
        notes.append("scope-locked: non-blocking finding on unchanged lines")
        f["scope_locked"] = True

    return f, notes


def decide(round_no: int, max_rounds: int, history: list[dict], findings: list[dict]) -> dict:
    blocking, backlog, notes = [], [], []
    for raw in findings:
        f, n = normalize(raw, round_no)
        notes.extend(f"{fingerprint(f)}: {x}" for x in n)
        (blocking if f["severity"] in BLOCKING else backlog).append(f)

    reasons: list[str] = []

    # Rule 3: the same blocking finding surviving two fix attempts means the coder
    # cannot fix it or the reviewer and coder disagree. A human decides.
    prior_blocking = [set(r["blocking"]) for r in history]
    for f in blocking:
        fp = fingerprint(f)
        seen = sum(fp in r for r in prior_blocking)
        if seen >= 2:
            reasons.append(f"{fp} has been blocking for {seen + 1} rounds")

    # Rule 4: blocking count must go down. Flat or rising for two rounds = churn.
    counts = [len(r["blocking"]) for r in history] + [len(blocking)]
    if len(counts) >= 3 and counts[-1] >= counts[-2] >= counts[-3] and counts[-1] > 0:
        reasons.append(f"blocking count not decreasing: {counts[-3:]}")

    # Rule 5: hard round budget.
    if blocking and round_no >= max_rounds:
        reasons.append(f"round budget exhausted ({round_no}/{max_rounds})")

    if not blocking:
        decision = "PASS"
    elif reasons:
        decision = "ESCALATE"
    else:
        decision = "FIX"

    key = lambda f: (SEVERITY_ORDER.index(f["severity"]), f["file"], f.get("line", 0))
    return {
        "round": round_no,
        "decision": decision,
        "next_round": round_no + 1 if decision == "FIX" else None,
        "blocking": sorted(blocking, key=key),
        "backlog": sorted(backlog, key=key),
        "escalation_reasons": reasons,
        "notes": notes,
    }


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--round", type=int, required=True)
    p.add_argument("--max-rounds", type=int, default=3)
    p.add_argument("--history", type=Path, required=True)
    p.add_argument("findings", nargs="+", type=Path)
    a = p.parse_args(argv)

    history = json.loads(a.history.read_text()) if a.history.exists() else []
    findings = [f for path in a.findings for f in json.loads(path.read_text())["findings"]]
    result = decide(a.round, a.max_rounds, history, findings)

    history.append({"round": a.round, "blocking": [fingerprint(f) for f in result["blocking"]]})
    a.history.write_text(json.dumps(history, indent=2))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
