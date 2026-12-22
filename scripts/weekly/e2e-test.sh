#!/bin/bash
set -euo pipefail

# Script: Run the Playwright E2E suite against the development deployment
# Description: Resolves the deployment's frontend URL, seeds the E2E test user
#              (scripts/weekly/seed-e2e-user.sh), installs Chromium and runs
#              the suite with playwright.ci.config.ts.
#
# Called by weekly.yml's e2e job against the long-lived `development`
# deployment. That deployment has its own domain, so its CORS origins, BFF
# callback URLs and Cognito callback list are already right, and its data is
# seeded and first-boot is done. This script therefore changes nothing on the
# deployment except the test user and its role, unlike the retired nightly
# version, which patched an ephemeral stack's task definition and Cognito
# client before every run.
#
# Required environment variables:
#   CDK_PROJECT_PREFIX    — CDK project prefix of the target (e.g. dev-boisestateai-v2)
#   CDK_AWS_REGION        — AWS region for the SSM lookup
#   USER_USERNAME         — Cognito regular-user test account
#   USER_PASSWORD
#
# Optional:
#   ADMIN_USERNAME / ADMIN_PASSWORD — enable the admin Playwright projects
#                           (the account must already be an admin on the target)
#
# Exit status: Playwright's.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
FRONTEND_DIR="${PROJECT_ROOT}/frontend/ai.client"

RED='\033[0;31m'
GREEN='\033[0;32m'
NC='\033[0m'

log_info()    { echo -e "${GREEN}[INFO]${NC} $1"; }
log_error()   { echo -e "${RED}[ERROR]${NC} $1" >&2; }
log_success() { echo -e "${GREEN}[SUCCESS]${NC} $1"; }

# The frontend URL the SPA distribution construct writes to SSM: a bare custom
# domain or https://<id>.cloudfront.net.
get_base_url() {
    local frontend_url
    frontend_url=$(aws ssm get-parameter \
        --name "/${CDK_PROJECT_PREFIX}/frontend/url" \
        --query "Parameter.Value" \
        --output text \
        --region "${CDK_AWS_REGION}" 2>/dev/null || true)
    if [ -z "${frontend_url}" ] || [ "${frontend_url}" = "None" ]; then
        log_error "Could not resolve the frontend URL from SSM (/${CDK_PROJECT_PREFIX}/frontend/url)"
        return 1
    fi
    case "${frontend_url}" in
        https://*|http://*) ;;
        *) frontend_url="https://${frontend_url}" ;;
    esac
    echo "${frontend_url%/}"
}

main() {
    local missing=()
    [ -z "${CDK_PROJECT_PREFIX:-}" ] && missing+=("CDK_PROJECT_PREFIX")
    [ -z "${CDK_AWS_REGION:-}" ]     && missing+=("CDK_AWS_REGION")
    [ -z "${USER_USERNAME:-}" ]      && missing+=("USER_USERNAME")
    [ -z "${USER_PASSWORD:-}" ]      && missing+=("USER_PASSWORD")
    if [ ${#missing[@]} -gt 0 ]; then
        log_error "Missing required environment variables: ${missing[*]}"
        exit 1
    fi

    local base_url
    base_url=$(get_base_url)
    log_info "Target: ${base_url}"

    # A deployment that is down is a setup problem, not a test failure.
    local health
    health=$(curl -s -o /dev/null -w "%{http_code}" "${base_url}/api/health" --max-time 30 || echo "000")
    if [ "${health}" != "200" ]; then
        log_error "App API health check returned HTTP ${health} at ${base_url}/api/health"
        exit 1
    fi
    log_success "App API healthy"

    bash "${SCRIPT_DIR}/seed-e2e-user.sh"

    cd "${FRONTEND_DIR}"
    if [ ! -d "node_modules" ]; then
        log_error "node_modules not found. Install frontend dependencies first."
        exit 1
    fi

    log_info "Installing Playwright browsers (chromium only)..."
    npx playwright install --with-deps chromium

    log_info "Running Playwright E2E tests (playwright.ci.config.ts)..."
    export E2E_BASE_URL="${base_url}"
    export CI=true

    local exit_code=0
    npx playwright test --config=playwright.ci.config.ts || exit_code=$?

    if [ ${exit_code} -eq 0 ]; then
        log_success "All E2E tests passed"
    else
        log_error "E2E tests failed with exit code ${exit_code}"
    fi
    return ${exit_code}
}

main "$@"
