#!/usr/bin/env python3
"""Refuse a deploy that removes the classic knowledge base engine while it is in use.

Why this exists
---------------
2.0.0 removes the classic (S3 Vectors) engine. An agent whose knowledge base is still
on it would stop finding its documents, without an error. Moving one needs 1.x code
(``backend/scripts/migrate_classic_knowledge_bases.py``), so the deploy has to stop
before it changes anything.

It runs ahead of all three deploys (``platform.yml``, ``backend.yml`` and
``frontend-deploy.yml``), because they start together on one push and the platform
deploy usually finishes last.

When it can stop a deploy
-------------------------
* ``VERSION`` is 2.0.0 or later (pre-releases included), or
* ``backend/Dockerfile.rag-ingestion`` is gone from the tree. That covers an
  environment deployed from a branch that removed the engine before the version bump.

Otherwise it is a 1.x deploy: it says how many are left and always exits 0.

What counts as "still in use"
-----------------------------
A live agent on the classic engine with at least one document that finished processing,
whatever state its move is in. Not counted, because nothing would be lost: an agent
whose documents never finished processing, and documents whose agent is gone.

It prints counts only, because Actions logs can be public.

It uses the standard library and the AWS CLI, and imports nothing from ``backend/``:
it has to run from a tree where the classic code no longer exists. A test holds it to
the migration script's answer while both are here
(``backend/tests/supply_chain/test_classic_kb_deploy_check.py``).

Passes when the table doesn't exist (a first deploy), and with
``SKIP_CLASSIC_KB_CHECK=true``, for a deployment that accepts losing what is left.

Env: CDK_PROJECT_PREFIX, and CDK_AWS_REGION or AWS_REGION.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REMOVED_IN_MAJOR = 2
CLASSIC_IMAGE = "backend/Dockerfile.rag-ingestion"
DOCS = "the docs' Knowledge Bases page, under 'Before 2.0.0'"
#: Platform-owned knowledge bases, never agents (apis/shared/kb_backend/reserved.py).
RESERVED = {"conversations", "attachments"}


class CannotRead(Exception):
    """The table exists, or may exist, and could not be read."""


def say(message: str) -> None:
    print(f"[classic-kb-check] {message}", flush=True)


def removes_classic(root: Path) -> bool:
    """Whether this tree is one that no longer has the classic engine."""
    major = int((root / "VERSION").read_text().strip().split(".", 1)[0])
    return major >= REMOVED_IN_MAJOR or not (root / CLASSIC_IMAGE).exists()


def scan(table: str, region: str) -> list[dict] | None:
    """Every agent, knowledge base and document row, or None when there is no table."""
    command = [
        "aws", "dynamodb", "scan",
        "--region", region,
        "--table-name", table,
        "--filter-expression", "begins_with(SK, :kb) OR begins_with(SK, :doc) OR SK = :meta",
        "--projection-expression", "PK, SK, #s, ownerId, retrievalEngine",
        "--expression-attribute-names", json.dumps({"#s": "status"}),
        "--expression-attribute-values",
        json.dumps({":kb": {"S": "KB#"}, ":doc": {"S": "DOC#"}, ":meta": {"S": "METADATA"}}),
        "--output", "json",
    ]  # fmt: skip
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CannotRead(type(exc).__name__) from exc
    if done.returncode != 0:
        if "ResourceNotFoundException" in done.stderr:
            return None
        # The error's code only: the full text can carry the account id and the role.
        code = done.stderr.partition("(")[2].partition(")")[0] if "(" in done.stderr else ""
        raise CannotRead(code or f"aws exited {done.returncode}")
    try:
        items = json.loads(done.stdout)["Items"]
    except (ValueError, KeyError) as exc:
        raise CannotRead("unexpected output from aws") from exc
    return [{name: next(iter(value.values())) for name, value in item.items()} for item in items]


def count(rows: list[dict]) -> tuple[int, int]:
    """``(agents that block, agents with only unfinished documents)``, both classic."""
    owners: dict[str, str] = {}
    managed: set[str] = set()
    finished: set[str] = set()
    with_documents: set[str] = set()
    for row in rows:
        kind, _, agent_id = row["PK"].partition("#")
        if kind != "AST" or agent_id in RESERVED:
            continue
        if row["SK"] == "METADATA":
            owners[agent_id] = row.get("ownerId") or ""
        elif row["SK"] == f"KB#{agent_id}":
            if row.get("retrievalEngine") == "managed":
                managed.add(agent_id)
        elif row["SK"].startswith("DOC#"):
            with_documents.add(agent_id)
            if row.get("status") == "complete":
                finished.add(agent_id)
    classic = {agent_id for agent_id in with_documents - managed if owners.get(agent_id)}
    return len(classic & finished), len(classic - finished)


def refuse(message: str) -> int:
    print(f"::error title=Classic knowledge bases are still in use::{message}", flush=True)
    return 1


def main() -> int:
    if os.environ.get("SKIP_CLASSIC_KB_CHECK") == "true":
        say("SKIP_CLASSIC_KB_CHECK=true; not checking. Any agent still on classic loses its documents.")
        return 0
    enforce = removes_classic(ROOT)
    prefix = os.environ.get("CDK_PROJECT_PREFIX", "")
    region = os.environ.get("CDK_AWS_REGION") or os.environ.get("AWS_REGION") or ""
    try:
        if not (prefix and region):
            raise CannotRead("CDK_PROJECT_PREFIX and CDK_AWS_REGION are required")
        rows = scan(f"{prefix}-rag-assistants", region)
    except CannotRead as exc:
        if not enforce:
            say(f"could not count classic knowledge bases ({exc}); 2.0.0 will need to.")
            return 0
        return refuse(
            f"This version removes the classic knowledge base engine, and the check for knowledge bases "
            f"still on it could not read the assistants table ({exc}). The deploy credentials need "
            f"dynamodb:Scan on it. Nothing has been changed."
        )
    if rows is None:
        say("no assistants table yet (a first deploy); nothing to check.")
        return 0

    blocking, unfinished = count(rows)
    if unfinished:
        say(f"{unfinished} classic agent(s) have only documents that never finished processing; not counted.")
    if not blocking:
        say("no knowledge base is on the classic engine.")
        return 0
    if not enforce:
        print(
            f"::warning title=Classic knowledge bases::{blocking} agent(s) still use the classic knowledge "
            f"base engine, which 2.0.0 removes. A 2.0.0 deploy will stop until they are moved: see {DOCS}.",
            flush=True,
        )
        return 0
    return refuse(
        f"{blocking} agent(s) still use the classic knowledge base engine, which this version removes. "
        f"Deploying would leave them unable to find their documents. Nothing has been changed. Go back to "
        f"the last 1.x release, move them with backend/scripts/migrate_classic_knowledge_bases.py, then "
        f"deploy this again: see {DOCS}. To deploy anyway and lose those documents, set the GitHub variable "
        f"SKIP_CLASSIC_KB_CHECK=true."
    )


if __name__ == "__main__":
    sys.exit(main())
