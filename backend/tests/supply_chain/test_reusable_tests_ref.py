"""Guard the reusable test workflow against a caller-chosen checkout ref.

``tests.yml`` is called from ``ci.yml`` (pull requests) and from the deploy
workflows (pushes to ``develop`` and ``main``). Every job checks out the ref of
the event that triggered its caller. A ``ref`` input would let a scheduled or
dispatched workflow, which runs in the default branch's context, point those
jobs at another ref and run its code while holding a token that can write
main's Actions cache (CWE-349; CodeQL ``actions/cache-poisoning/poisonable-step``
and ``actions/untrusted-checkout``).

The input existed until no caller used it. These tests fail if it, or any
other route to a checkout ref, comes back.
"""

from pathlib import Path

import pytest
import yaml

# Repository root is 3 levels up from backend/tests/supply_chain/
REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
TESTS_YML = WORKFLOWS / "tests.yml"


@pytest.fixture(scope="module")
def tests_yaml() -> dict:
    assert TESTS_YML.is_file(), f"missing workflow: {TESTS_YML}"
    return yaml.safe_load(TESTS_YML.read_text())


def _triggers(workflow: dict) -> dict:
    # PyYAML reads the bare key `on` as the boolean True.
    return workflow.get("on") or workflow.get(True) or {}


def test_tests_yml_declares_no_ref_input(tests_yaml: dict) -> None:
    inputs = (_triggers(tests_yaml).get("workflow_call") or {}).get("inputs") or {}
    assert inputs, "tests.yml declares no workflow_call inputs; has it moved?"
    assert "ref" not in inputs, (
        "tests.yml accepts a `ref` input again. A caller-chosen ref lets a "
        "default-branch-context workflow run another ref's code with main's "
        "cache token; see the note at the top of tests.yml."
    )


def test_tests_yml_checkouts_take_no_ref(tests_yaml: dict) -> None:
    checkouts: list[tuple[str, object]] = []
    for job_name, job in (tests_yaml.get("jobs") or {}).items():
        for step in job.get("steps") or []:
            if "actions/checkout" in str(step.get("uses", "")):
                checkouts.append((job_name, (step.get("with") or {}).get("ref")))

    assert checkouts, "tests.yml has no checkout steps; has it moved?"
    offenders = [f"{job}: ref={ref!r}" for job, ref in checkouts if ref is not None]
    assert not offenders, (
        "a tests.yml checkout sets `ref`, so it no longer checks out the "
        f"triggering event's ref: {offenders}"
    )


def test_no_caller_passes_a_ref_to_tests_yml() -> None:
    callers: list[str] = []
    offenders: list[str] = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        workflow = yaml.safe_load(path.read_text()) or {}
        for job_name, job in (workflow.get("jobs") or {}).items():
            if "workflows/tests.yml" not in str(job.get("uses", "")):
                continue
            callers.append(f"{path.name}:{job_name}")
            if "ref" in (job.get("with") or {}):
                offenders.append(f"{path.name}:{job_name}")

    assert callers, "no workflow calls tests.yml; has it moved?"
    assert not offenders, f"these callers pass `ref` to tests.yml: {offenders}"
