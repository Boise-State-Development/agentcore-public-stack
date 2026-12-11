"""Property tests for the weekly Docker image scan.

Feature: supply-chain-hardening, Property 6: a scheduled workflow scans every image
Validates: Requirements 7.1, 7.4

The scan moved from nightly.yml (where it was switched off and never failed)
to weekly.yml, where it fails on a fixable CRITICAL. These tests pin that shape.
"""

from pathlib import Path

import yaml

# Repository root is 3 levels up from backend/tests/supply_chain/
REPO_ROOT = Path(__file__).resolve().parents[3]
WEEKLY_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "weekly.yml"
NIGHTLY_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "nightly.yml"


def _load(path: Path) -> dict:
    assert path.exists(), f"workflow not found at {path.relative_to(REPO_ROOT)}"
    with open(path) as f:
        return yaml.safe_load(f)


def _scan_job() -> dict:
    jobs = _load(WEEKLY_WORKFLOW).get("jobs", {})
    assert "scan-images" in jobs, "scan-images job not found in weekly.yml"
    return jobs["scan-images"]


def _trivy_steps(job: dict) -> list[dict]:
    return [s for s in job.get("steps", []) if "trivy-action" in str(s.get("uses", ""))]


def test_weekly_runs_on_a_schedule():
    """Property 6a: the scan runs unattended, not only on demand."""
    workflow = _load(WEEKLY_WORKFLOW)
    on = workflow.get("on", workflow.get(True, {}))
    assert on.get("schedule"), "weekly.yml has no schedule trigger"


def test_scan_matrix_covers_every_backend_dockerfile():
    """Property 6b: every backend/Dockerfile.* is built and scanned.

    Derived from the tree, not a hand-kept list, so a new image cannot ship
    unscanned. Two did: kb-migration and scheduled-runs were missing from the
    old nightly list.

    **Validates: Requirements 7.1**
    """
    on_disk = {p.relative_to(REPO_ROOT).as_posix() for p in (REPO_ROOT / "backend").glob("Dockerfile.*")}
    assert on_disk, "no backend/Dockerfile.* found"

    include = _scan_job().get("strategy", {}).get("matrix", {}).get("include", [])
    scanned = {entry.get("dockerfile") for entry in include}

    missing = sorted(on_disk - scanned)
    assert not missing, f"weekly.yml scan-images does not scan: {missing}"
    stale = sorted(scanned - on_disk)
    assert not stale, f"weekly.yml scan-images names Dockerfiles that do not exist: {stale}"


def test_scan_fails_on_fixable_critical():
    """Property 6c: one Trivy step gates the job on CRITICAL with a fix available.

    **Validates: Requirements 7.4**
    """
    gates = [
        s for s in _trivy_steps(_scan_job())
        if str((s.get("with") or {}).get("exit-code", "")) == "1"
    ]
    assert len(gates) == 1, f"expected exactly one failing Trivy gate, found {len(gates)}"
    with_block = gates[0]["with"]
    assert str(with_block.get("severity")) == "CRITICAL", (
        f"the gate fails on {with_block.get('severity')!r}; it must fail on CRITICAL only"
    )
    assert str(with_block.get("ignore-unfixed")).lower() == "true", (
        "the gate must ignore unfixed CRITICALs, which nobody can resolve by upgrading"
    )


def test_scan_reports_critical_and_high_without_failing():
    """Property 6d: a separate advisory step writes the CRITICAL+HIGH report.

    **Validates: Requirements 7.4**
    """
    reports = [
        s for s in _trivy_steps(_scan_job())
        if str((s.get("with") or {}).get("exit-code", "")) == "0"
    ]
    assert reports, "no advisory Trivy report step (exit-code '0') in scan-images"
    severities = {str((s.get("with") or {}).get("severity")) for s in reports}
    assert "CRITICAL,HIGH" in severities, f"the report covers {severities}, expected CRITICAL,HIGH"


def test_scan_uploads_reports_even_when_the_gate_fails():
    """Property 6e: the report is uploaded on failure, when it matters most.

    **Validates: Requirements 7.1**
    """
    uploads = [s for s in _scan_job().get("steps", []) if "upload-artifact" in str(s.get("uses", ""))]
    assert uploads, "scan-images does not upload its Trivy report"
    assert all("always()" in str(s.get("if", "")) for s in uploads), (
        "the scan report upload must run with if: always()"
    )


def test_nightly_no_longer_scans():
    """Property 6f: the scan lives in one place."""
    assert "scan-images" not in _load(NIGHTLY_WORKFLOW).get("jobs", {}), (
        "nightly.yml still has a scan-images job; the scan runs weekly"
    )
