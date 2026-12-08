#!/bin/bash
set -euo pipefail

# Script: Write one image's Trivy result to the job summary
# Description: Called by weekly.yml's scan-images job after both Trivy steps.
#              Shows whether the fixable-CRITICAL gate passed, then the
#              CRITICAL/HIGH report table.
#
# Required environment variables:
#   IMAGE                 — image name; the report is trivy-${IMAGE}.txt
#   GITHUB_STEP_SUMMARY   — set by GitHub Actions
#
# Optional:
#   GATE                  — the gate step's outcome (success, failure, skipped)

REPORT="trivy-${IMAGE}.txt"

case "${GATE:-}" in
    success) verdict="✅ No fixable CRITICAL vulnerabilities" ;;
    failure) verdict="❌ Fixable CRITICAL vulnerabilities found" ;;
    *)       verdict="⚠️ Gate did not run (${GATE:-unknown}); see the build log" ;;
esac

{
    echo "## ${IMAGE}"
    echo
    echo "${verdict}"
    echo
    if [ -s "${REPORT}" ]; then
        echo "<details><summary>CRITICAL and HIGH findings</summary>"
        echo
        echo '```'
        cat "${REPORT}"
        echo '```'
        echo "</details>"
    else
        echo "No CRITICAL or HIGH findings in the report."
    fi
} >> "${GITHUB_STEP_SUMMARY}"
