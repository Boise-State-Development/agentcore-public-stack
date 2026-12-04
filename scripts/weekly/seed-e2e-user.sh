#!/bin/bash
set -euo pipefail

# Script: Seed the Cognito E2E test user
# Description: Creates (or confirms) the regular Playwright test account in the
#              target deployment's Cognito user pool, puts it in the group the
#              `e2e_user` app role maps to, and seeds that role. Idempotent.
#
# Called by scripts/weekly/e2e-test.sh against the long-lived development
# deployment. Only the regular user is seeded: dev completed first-boot long
# ago, so a second account would be a plain user rather than an admin, and the
# suite has no admin (`.auth.spec.ts`) tests.
#
# The `e2e_user` role (backend/scripts/seed_e2e_role.py) grants every model,
# which the chat spec needs to pick Haiku whatever dev's `default` role grants,
# plus the two tools the turn smoke matrix uses when it is pointed at this user.
#
# Required environment variables:
#   CDK_PROJECT_PREFIX  — CDK project prefix (resolves User Pool ID from SSM)
#   CDK_AWS_REGION      — AWS region
#   USER_USERNAME       — Regular user test account username
#   USER_PASSWORD       — Regular user test account password
#
# Optional:
#   E2E_USER_GROUP      — Cognito group name (default: e2e-users)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
E2E_USER_GROUP="${E2E_USER_GROUP:-e2e-users}"

RED='\033[0;31m'
GREEN='\033[0;32m'
NC='\033[0m'

log_info()    { echo -e "${GREEN}[INFO]${NC} $1"; }
log_error()   { echo -e "${RED}[ERROR]${NC} $1" >&2; }
log_success() { echo -e "${GREEN}[SUCCESS]${NC} $1"; }

# Ensure the user exists with a permanent password (CONFIRMED status).
ensure_user() {
    local user_pool_id="$1"
    local username="$2"
    local password="$3"

    log_info "  Ensuring E2E user exists: ${username}"

    local user_status
    user_status=$(aws cognito-idp admin-get-user \
        --user-pool-id "${user_pool_id}" \
        --username "${username}" \
        --query "UserStatus" \
        --output text \
        --region "${CDK_AWS_REGION}" 2>/dev/null || echo "NOT_FOUND")

    if [ "${user_status}" = "NOT_FOUND" ]; then
        log_info "    User does not exist — creating..."
        aws cognito-idp admin-create-user \
            --user-pool-id "${user_pool_id}" \
            --username "${username}" \
            --message-action SUPPRESS \
            --region "${CDK_AWS_REGION}" \
            --no-cli-pager > /dev/null
    else
        log_info "    User already exists (status: ${user_status})"
    fi

    # Permanent password: CONFIRMED whatever the current state, so the
    # Hosted UI login never meets a forced password change.
    aws cognito-idp admin-set-user-password \
        --user-pool-id "${user_pool_id}" \
        --username "${username}" \
        --password "${password}" \
        --permanent \
        --region "${CDK_AWS_REGION}" \
        --no-cli-pager > /dev/null

    log_success "    E2E user ready: ${username} (CONFIRMED)"
}

# The group name lands in the access token's `cognito:groups`, which the BFF
# login reads as the user's roles.
ensure_group_membership() {
    local user_pool_id="$1"
    local username="$2"
    local group="$3"

    if ! aws cognito-idp get-group \
            --user-pool-id "${user_pool_id}" \
            --group-name "${group}" \
            --region "${CDK_AWS_REGION}" \
            --no-cli-pager > /dev/null 2>&1; then
        log_info "  Creating Cognito group ${group}..."
        aws cognito-idp create-group \
            --user-pool-id "${user_pool_id}" \
            --group-name "${group}" \
            --description "Weekly E2E test account (maps to the e2e_user app role)" \
            --region "${CDK_AWS_REGION}" \
            --no-cli-pager > /dev/null
    fi

    # Idempotent: re-adding a member is a no-op.
    aws cognito-idp admin-add-user-to-group \
        --user-pool-id "${user_pool_id}" \
        --username "${username}" \
        --group-name "${group}" \
        --region "${CDK_AWS_REGION}" \
        --no-cli-pager > /dev/null
    log_success "  ${username} is in group ${group}"
}

seed_e2e_role() {
    if ! command -v uv > /dev/null 2>&1; then
        log_error "uv not found; it is needed to seed the e2e_user role"
        exit 1
    fi
    log_info "  Seeding the e2e_user app role (group ${E2E_USER_GROUP})..."
    (
        cd "${PROJECT_ROOT}/backend"
        AWS_REGION="${CDK_AWS_REGION}" uv run python scripts/seed_e2e_role.py \
            --prefix "${CDK_PROJECT_PREFIX}" \
            --region "${CDK_AWS_REGION}" \
            --group "${E2E_USER_GROUP}"
    )
}

main() {
    log_info "Seeding the E2E test user in Cognito..."

    local missing=()
    [ -z "${CDK_PROJECT_PREFIX:-}" ] && missing+=("CDK_PROJECT_PREFIX")
    [ -z "${CDK_AWS_REGION:-}" ]     && missing+=("CDK_AWS_REGION")
    [ -z "${USER_USERNAME:-}" ]      && missing+=("USER_USERNAME")
    [ -z "${USER_PASSWORD:-}" ]      && missing+=("USER_PASSWORD")
    if [ ${#missing[@]} -gt 0 ]; then
        log_error "Missing required environment variables: ${missing[*]}"
        exit 1
    fi

    local user_pool_id
    user_pool_id=$(aws ssm get-parameter \
        --name "/${CDK_PROJECT_PREFIX}/auth/cognito/user-pool-id" \
        --query "Parameter.Value" \
        --output text \
        --region "${CDK_AWS_REGION}")
    if [ -z "${user_pool_id}" ] || [ "${user_pool_id}" = "None" ]; then
        log_error "Could not resolve Cognito User Pool ID from SSM: /${CDK_PROJECT_PREFIX}/auth/cognito/user-pool-id"
        exit 1
    fi
    log_info "  User Pool ID: ${user_pool_id}"

    ensure_user "${user_pool_id}" "${USER_USERNAME}" "${USER_PASSWORD}"
    ensure_group_membership "${user_pool_id}" "${USER_USERNAME}" "${E2E_USER_GROUP}"
    seed_e2e_role

    log_success "E2E test user seeded"
}

main "$@"
