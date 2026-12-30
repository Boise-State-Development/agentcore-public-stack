#!/usr/bin/env bash
#============================================================
# deploy-image-lambda-one.sh — content-hash-aware image-Lambda code
# deploy for a single Lambda. Per-service wrapper around
# deploy-image-lambda-if-changed.sh.
#
# Usage:
#   deploy-image-lambda-one.sh <service>
#
# Where <service> is one of:
#   rag-ingestion | kb-sync-dispatcher | kb-sync-worker |
#   scheduled-runs-dispatcher | scheduled-runs-worker |
#   kb-migration-dispatcher | kb-migration-worker |
#   kb-migration-reconciler | kb-migration-ingestion-consumer |
#   conversation-index-consumer
#   conversation-index-reconciler | memory-maintenance-worker |
#   large-document-prepare | push-sender
#
# kb-sync-dispatcher/kb-sync-worker (and scheduled-runs-dispatcher/
# scheduled-runs-worker) are pairs of Lambda functions sharing a single
# image; their handlers differ only via ImageConfig.Command, which
# `update-function-code` doesn't touch.
#
# Pre-requisite: scripts/build/build-one.sh has already run for the
# same service in this workflow. It pushes the image to ECR and
# writes the content-hash tag to SSM at
# /{prefix}/{service}/image-tag — which this script reads.
#============================================================
set -euo pipefail

if [[ $# -ne 1 ]]; then
    echo "Usage: $0 <service>" >&2
    echo "  service: rag-ingestion | kb-sync-dispatcher | kb-sync-worker | scheduled-runs-dispatcher | scheduled-runs-worker | kb-migration-dispatcher | kb-migration-worker | kb-migration-reconciler | kb-migration-ingestion-consumer | conversation-index-consumer | conversation-index-reconciler | memory-maintenance-worker | large-document-prepare | push-sender" >&2
    exit 1
fi

SERVICE="$1"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DEPLOY="${SCRIPT_DIR}/deploy-image-lambda-if-changed.sh"

source "${PROJECT_ROOT}/scripts/common/load-env.sh"
source "${PROJECT_ROOT}/scripts/common/platform-resources.sh"
export AWS_REGION="${CDK_AWS_REGION}"

REGISTRY="${CDK_AWS_ACCOUNT}.dkr.ecr.${CDK_AWS_REGION}.amazonaws.com"

# Per-service spec.
case "$SERVICE" in
    rag-ingestion)
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/rag/ingestion-function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/${SERVICE}/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-${SERVICE}"
        ;;
    kb-sync-dispatcher)
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/kb-sync/dispatcher-function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/kb-sync/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-kb-sync"
        ;;
    kb-sync-worker)
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/kb-sync/worker-function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/kb-sync/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-kb-sync"
        ;;
    kb-migration-dispatcher)
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/kb-migration/dispatcher-function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/kb-migration/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-kb-migration"
        ;;
    kb-migration-worker)
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/kb-migration/worker-function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/kb-migration/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-kb-migration"
        ;;
    kb-migration-reconciler)
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/kb-migration/reconciler-function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/kb-migration/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-kb-migration"
        ;;
    kb-migration-document-reconciler)
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/kb-migration/document-reconciler-function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/kb-migration/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-kb-migration"
        ;;
    kb-migration-ingestion-consumer)
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/kb-migration/ingestion-consumer-function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/kb-migration/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-kb-migration"
        ;;
    conversation-index-consumer)
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/conversation-index/consumer-function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/conversation-index/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-conversation-index"
        ;;
    conversation-index-reconciler)
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/conversation-index/reconciler-function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/conversation-index/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-conversation-index"
        ;;
    scheduled-runs-dispatcher)
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/scheduled-runs/dispatcher-function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/scheduled-runs/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-scheduled-runs"
        ;;
    scheduled-runs-worker)
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/scheduled-runs/worker-function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/scheduled-runs/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-scheduled-runs"
        ;;
    memory-maintenance-worker)
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/memory-maintenance/worker-function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/memory-maintenance/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-memory-maintenance"
        ;;
    large-document-prepare)
        # Exists only where CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED is on; the
        # first-deploy grace below skips the swap everywhere else.
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/large-document-prepare/function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/large-document-prepare/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-large-document-prepare"
        ;;
    push-sender)
        # Exists only where CDK_PUSH_NOTIFICATIONS_ENABLED is on; the
        # first-deploy grace below skips the swap everywhere else.
        FUNCTION_NAME_SSM="/${CDK_PROJECT_PREFIX}/push-sender/function-name"
        IMAGE_URI_SSM="/${CDK_PROJECT_PREFIX}/push-sender/image-tag"
        ECR_REPO_URI="${REGISTRY}/${CDK_PROJECT_PREFIX}-push-sender"
        ;;
    *)
        echo "Unknown service: $SERVICE" >&2
        echo "Expected one of: rag-ingestion | kb-sync-dispatcher | kb-sync-worker | scheduled-runs-dispatcher | scheduled-runs-worker | kb-migration-dispatcher | kb-migration-worker | kb-migration-reconciler | kb-migration-document-reconciler | kb-migration-ingestion-consumer | conversation-index-consumer | conversation-index-reconciler | memory-maintenance-worker | large-document-prepare | push-sender" >&2
        exit 1
        ;;
esac

cd "$PROJECT_ROOT"

# First-deploy grace: the function name is published in SSM by
# PlatformStack when the Lambda's construct first deploys. A backend
# run that lands before that platform deploy (e.g. the PR introducing
# a new Lambda) has an image in ECR but no function to point at it —
# skip gracefully; the next backend run after the platform deploy
# completes the swap.
name_status=0
read_resource_name "$FUNCTION_NAME_SSM" "$AWS_REGION" >/dev/null || name_status=$?
if [[ "$name_status" -eq 4 ]]; then
    log_warn "SSM ${FUNCTION_NAME_SSM} not found — ${SERVICE} not yet provisioned by PlatformStack; skipping code deploy."
    if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
        echo "image_tag=skipped-not-provisioned" >> "$GITHUB_OUTPUT"
    fi
    exit 0
elif [[ "$name_status" -ne 0 ]]; then
    # A throttle or a permission problem is not "not provisioned": skipping
    # here would report success and leave the old code live.
    log_error "Could not look up SSM ${FUNCTION_NAME_SSM}."
    exit 1
fi

log_info "Deploying ${SERVICE} container image to Lambda..."

TAG="$(bash "$DEPLOY" \
    --service "$SERVICE" \
    --function-name-ssm "$FUNCTION_NAME_SSM" \
    --image-uri-ssm "$IMAGE_URI_SSM" \
    --ecr-repo-uri "$ECR_REPO_URI")"

log_info "${SERVICE}: ${TAG}"

if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    echo "image_tag=${TAG}" >> "$GITHUB_OUTPUT"
fi
