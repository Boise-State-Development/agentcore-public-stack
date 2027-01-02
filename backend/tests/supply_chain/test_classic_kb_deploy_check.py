"""The check that stops a 2.0.0 deploy while a classic knowledge base remains.

``scripts/common/check-classic-knowledge-bases.py`` is run here as the workflows run
it, against a copy of the few files it reads and a stand-in ``aws``.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "common" / "check-classic-knowledge-bases.py"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
CALL = "scripts/common/check-classic-knowledge-bases.py"

sys.path.insert(0, str(REPO_ROOT / "backend" / "scripts"))


def agent(agent_id, *statuses, record=None, owner="user-1"):
    """An agent's rows, as plain values."""
    pk = f"AST#{agent_id}"
    rows = [{"PK": pk, "SK": f"DOC#DOC-{i}", "status": status} for i, status in enumerate(statuses)]
    if owner is not None:
        rows.append({"PK": pk, "SK": "METADATA", "ownerId": owner})
    if record is not None:
        rows.append({"PK": pk, "SK": f"KB#{agent_id}", **record})
    return rows


CLASSIC = agent("ast-classic", "complete", "failed")
MANAGED = agent("ast-managed", "complete", record={"retrievalEngine": "managed", "migrationState": "retain"})


@pytest.fixture()
def run(tmp_path):
    """Run the check in a small tree: ``run(rows, version="2.0.0")``."""

    def _run(rows=(), *, version="1.47.0", classic_image=True, stderr="", stdout=None, env=None):
        root = tmp_path / "repo"
        shutil.rmtree(root, ignore_errors=True)
        (root / "scripts" / "common").mkdir(parents=True)
        (root / "backend").mkdir()
        shutil.copy(SCRIPT, root / CALL)
        (root / "VERSION").write_text(f"{version}\n")
        if classic_image:
            (root / "backend" / "Dockerfile.rag-ingestion").write_text("")

        items = [{name: {"S": value} for name, value in row.items()} for row in rows]
        (root / "out.json").write_text(json.dumps({"Items": items}) if stdout is None else stdout)
        (root / "err.txt").write_text(stderr)
        fake = root / "bin" / "aws"
        fake.parent.mkdir()
        fake.write_text(
            f'#!/bin/sh\necho "$@" > "{root}/called"\n'
            f'if [ -s "{root}/err.txt" ]; then cat "{root}/err.txt" >&2; exit 254; fi\ncat "{root}/out.json"\n'
        )
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        done = subprocess.run(
            [sys.executable, str(root / CALL)],
            capture_output=True,
            text=True,
            env={
                "PATH": f"{fake.parent}{os.pathsep}/usr/bin{os.pathsep}/bin",
                "CDK_PROJECT_PREFIX": "my-prefix",
                "CDK_AWS_REGION": "us-west-2",
                **(env or {}),
            },
        )
        done.called = (root / "called").read_text() if (root / "called").exists() else ""
        return done

    return _run


@pytest.mark.parametrize("version", ["2.0.0", "2.0.0-beta.1", "2.3.1", "10.0.0"])
def test_stops_a_version_without_classic(run, version):
    done = run([*CLASSIC, *MANAGED], version=version)
    assert done.returncode == 1
    assert "::error" in done.stdout and "1 agent(s) still use" in done.stdout
    assert "--table-name my-prefix-rag-assistants" in done.called


def test_stops_a_tree_that_dropped_classic_before_the_version_bump(run):
    assert run(CLASSIC, version="1.52.0", classic_image=False).returncode == 1


def test_1x_only_warns(run):
    done = run(CLASSIC)
    assert done.returncode == 0
    assert "::warning" in done.stdout and "1 agent(s)" in done.stdout


def test_passes_once_everything_is_managed(run):
    done = run(MANAGED, version="2.0.0")
    assert done.returncode == 0
    assert "::" not in done.stdout


def test_first_deploy_passes(run):
    error = "An error occurred (ResourceNotFoundException) when calling the Scan operation: not found"
    assert run(version="2.0.0", stderr=error).returncode == 0


DENIED = (
    "An error occurred (AccessDeniedException) when calling the Scan operation: "
    "User: arn:aws:sts::111122223333:assumed-role/deployer is not authorized"
)


@pytest.mark.parametrize("failure", [{"stderr": DENIED}, {"stdout": "not json"}, {"env": {"CDK_PROJECT_PREFIX": ""}}])
def test_an_unreadable_table_stops_2x_and_never_1x(run, failure):
    assert run(version="2.0.0", **failure).returncode == 1
    assert run(version="1.47.0", **failure).returncode == 0


def test_output_has_no_ids(run):
    """Actions logs can be public."""
    for version in ("1.47.0", "2.0.0"):
        text = run(CLASSIC, version=version).stdout + run(version=version, stderr=DENIED).stdout
        assert "ast-classic" not in text and "111122223333" not in text and "user-1" not in text
    assert "AccessDeniedException" in text


def test_skip_variable(run):
    done = run(CLASSIC, version="2.0.0", env={"SKIP_CLASSIC_KB_CHECK": "true"})
    assert done.returncode == 0 and not done.called
    assert run(CLASSIC, version="2.0.0", env={"SKIP_CLASSIC_KB_CHECK": ""}).returncode == 1


# ── Same answer as the migration script ──────────────────────────────────────
RECORDS = [
    None,
    {},
    {"migrationState": "shadow"},
    {"migrationState": "verify"},
    {"migrationState": "promote"},
    {"migrationState": "failed", "migrationError": "DocumentsNotIndexed: x"},
    {"rolledBackAt": "2026-01-01T00:00:00Z"},
    {"retrievalEngine": "s3vectors"},
    {"retrievalEngine": "managed"},
    {"retrievalEngine": "managed", "migrationState": "born_managed"},
    {"retrievalEngine": "managed", "migrationState": "retain", "awsKbId": "KB", "awsDataSourceId": "DS"},
]


@pytest.mark.parametrize("record", RECORDS)
@pytest.mark.parametrize("statuses", [("complete",), ("complete", "failed"), ("failed",), ("processing",)])
@pytest.mark.parametrize("owner", ["user-1", None])
def test_agrees_with_the_migration_report(record, statuses, owner):
    import migrate_classic_knowledge_bases as migrate

    spec = importlib.util.spec_from_file_location("classic_kb_check", SCRIPT)
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)

    rows = agent("ast-1", *statuses, record=record, owner=owner)
    documents = [row for row in rows if row["SK"].startswith("DOC#")]
    metadata = next((row for row in rows if row["SK"] == "METADATA"), None)
    plan = migrate.plan_kb("ast-1", metadata, record, documents)

    blocking, _unfinished = check.count(rows)
    still_classic = plan.outcome in migrate.CLASSIC_OUTCOMES and plan.outcome != migrate.NO_AGENT
    assert blocking == int(still_classic and plan.documents > 0)


def test_reserved_ids_match_the_backend():
    from apis.shared.kb_backend.reserved import RESERVED_KB_IDS

    for reserved in RESERVED_KB_IDS:
        assert f'"{reserved}"' in SCRIPT.read_text()


# ── Nothing deploys ahead of it ──────────────────────────────────────────────
def _needs(job):
    needs = job.get("needs", [])
    return {needs} if isinstance(needs, str) else set(needs)


def test_every_backend_job_that_can_change_aws_waits_for_the_check():
    jobs = yaml.safe_load((WORKFLOWS / "backend.yml").read_text())["jobs"]
    assert any(CALL in str(step.get("run")) for step in jobs["check-classic-kb"]["steps"])

    def waits(name, seen=()):
        return name not in seen and any(
            need == "check-classic-kb" or waits(need, (*seen, name)) for need in _needs(jobs[name])
        )

    deploying = [name for name, job in jobs.items() if job.get("environment") and name != "check-classic-kb"]
    assert len(deploying) > 15
    assert [name for name in deploying if not waits(name)] == []
    # `if: always()` would run a job whose needs failed.
    assert [name for name in deploying if "if" in jobs[name]] == []


@pytest.mark.parametrize(
    "script, first_change",
    [("scripts/platform/deploy.sh", "cdk-assets publish"), ("scripts/frontend/deploy.sh", "aws s3 sync")],
)
def test_platform_and_frontend_check_before_changing_anything(script, first_change):
    lines = [line for line in (REPO_ROOT / script).read_text().splitlines() if not line.lstrip().startswith("#")]
    check = next(i for i, line in enumerate(lines) if "check-classic-knowledge-bases.py" in line)
    assert "||" not in lines[check]
    assert check < next(i for i, line in enumerate(lines) if first_change in line)


@pytest.mark.parametrize("workflow", ["platform.yml", "backend.yml", "frontend-deploy.yml"])
def test_the_skip_variable_reaches_every_workflow(workflow):
    jobs = yaml.safe_load((WORKFLOWS / workflow).read_text())["jobs"]
    job = jobs["check-classic-kb" if workflow == "backend.yml" else "deploy"]
    assert job["env"]["SKIP_CLASSIC_KB_CHECK"] == "${{ vars.SKIP_CLASSIC_KB_CHECK }}"
