#!/usr/bin/env bash
#============================================================
# build-one.sh — build & push a single backend Docker image,
# skipping the build/push when ECR already has the content hash.
#
# Usage:
#   build-one.sh <service>
#
# Where <service> is one of:
#   app-api | inference-api | rag-ingestion | kb-sync | scheduled-runs
#
# This script encapsulates the per-service spec (which Dockerfile,
# which source trees, which manifests, which platform) so that:
#
#   1. The CI workflow (.github/workflows/backend.yml) can have
#      one job per image — each job runs `bash scripts/build/build-one.sh
#      <service>` and the dashboard shows three independent build
#      jobs that succeed/fail/skip individually.
#   2. The local convenience script (scripts/build/build-all-images.sh)
#      stays a thin loop over the three services.
#
# Inputs that affect each image's content hash should match the
# Dockerfile's COPY surface as tightly as possible — broader source
# inputs cause more false-positive rebuilds. See compute-content-hash.sh
# for the hash semantics.
#
# Required env (resolved by scripts/common/load-env.sh):
#   CDK_PROJECT_PREFIX
#   CDK_AWS_REGION
#   CDK_AWS_ACCOUNT
#
# Optional env:
#   GITHUB_OUTPUT   set by GitHub Actions; if set, the resulting tag
#                   is published as `image_tag=<tag>` so the workflow
#                   surfaces it in the run summary.
#============================================================
set -euo pipefail

if [[ $# -ne 1 ]]; then
    echo "Usage: $0 <service>" >&2
    echo "  service: app-api | inference-api | rag-ingestion" >&2
    exit 1
fi

SERVICE="$1"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
BUILD_AND_PUSH="${SCRIPT_DIR}/build-and-push-if-changed.sh"

source "${PROJECT_ROOT}/scripts/common/load-env.sh"

# build-and-push-if-changed.sh expects AWS_REGION (not CDK_AWS_REGION).
export AWS_REGION="${CDK_AWS_REGION}"
REGISTRY="${CDK_AWS_ACCOUNT}.dkr.ecr.${CDK_AWS_REGION}.amazonaws.com"

# ---------------------------------------------------------------
# Per-service spec.
#
# The hash inputs (DOCKERFILE + SOURCE_DIRS + MANIFESTS) should mirror
# the Dockerfile's COPY surface as tightly as possible:
#
# app-api / inference-api: the Dockerfile COPYs all of backend/src/
# plus pyproject.toml + uv.lock. Hashing the same is correct.
#
# rag-ingestion: the Dockerfile only COPYs three specific subtrees
# (documents/ingestion/, shared/__init__.py, shared/embeddings/),
# so the hash inputs are scoped to those. Earlier versions hashed
# the whole backend/src tree, which produced false-positive rebuilds
# whenever an unrelated file (e.g. agents/) changed. Tightening the
# inputs here saves a slow rag-ingestion rebuild (docling models +
# Rust toolchain) every time something else moves.
# ---------------------------------------------------------------
case "$SERVICE" in
    app-api)
        DOCKERFILE="backend/Dockerfile.app-api"
        SOURCE_DIRS=("backend/src")
        # tool_spec_tokens.json is a single-file COPY (the release ledger's
        # tools table), so it is hashed here or a re-measurement ships stale.
        MANIFESTS=("backend/pyproject.toml" "backend/uv.lock" "backend/evals/tool_spec_tokens.json")
        PLATFORM=""
        SSM_KEY="/${CDK_PROJECT_PREFIX}/app-api/image-tag"
        ;;
    inference-api)
        DOCKERFILE="backend/Dockerfile.inference-api"
        # Exactly the Dockerfile's COPY list, so an app-api-only change keeps
        # the tag and deploy-runtime-image-if-changed.sh makes no new Runtime
        # version. test_import_boundaries.py holds the two lists together.
        SOURCE_DIRS=(
            "backend/src/agents"
            "backend/src/apis/shared"
            "backend/src/apis/inference_api"
        )
        MANIFESTS=("backend/pyproject.toml" "backend/uv.lock")
        # Inference API runs on AgentCore Runtime (arm64).
        PLATFORM="linux/arm64"
        SSM_KEY="/${CDK_PROJECT_PREFIX}/inference-api/image-tag"
        ;;
    rag-ingestion)
        DOCKERFILE="backend/Dockerfile.rag-ingestion"
        SOURCE_DIRS=(
            "backend/src/apis/app_api/documents/ingestion"
            "backend/src/apis/shared/embeddings"
            # handler.py reads records.resolve_engine to skip documents whose
            # knowledge base is promoted to the managed engine. Without this
            # entry a change to that gate would not move the content hash, and
            # the Lambda would keep running the previous image.
            "backend/src/apis/shared/kb_backend"
        )
        # shared/__init__.py and shared/timestamps.py are single files,
        # hashed as manifests. The requirements.lock lives inside the
        # first source-dir already, so it doesn't need its own entry.
        MANIFESTS=(
            "backend/src/apis/shared/__init__.py"
            "backend/src/apis/shared/timestamps.py"
            "backend/src/apis/shared/aws_clients.py"
        )
        # The RAG ingestion Lambda is arm64 (see the rag-ingestion CDK
        # construct), and the Dockerfile installs arm64 torch wheels.
        # Build for arm64 — an amd64 image fails the arm64 Lambda at
        # init with Runtime.InvalidEntrypoint. The backend.yml
        # build-rag-ingestion job runs on a native ubuntu-24.04-arm
        # runner, so this is a native (non-emulated) build.
        PLATFORM="linux/arm64"
        SSM_KEY="/${CDK_PROJECT_PREFIX}/rag-ingestion/image-tag"
        ;;
    kb-sync)
        DOCKERFILE="backend/Dockerfile.kb-sync"
        # One image, two Lambdas (dispatcher + worker via ImageConfig
        # command overrides). Keep SOURCE_DIRS in lockstep with the
        # Dockerfile's COPY list — a path copied but not hashed here
        # would ship stale code under an unchanged content-hash tag.
        SOURCE_DIRS=(
            "backend/src/apis/app_api/kb_sync"
            # cleanup_service.py reads records.resolve_engine and calls
            # ManagedKbBackend to delete from a promoted knowledge base.
            "backend/src/apis/shared/kb_backend"
            # observability/ — reached via kb_backend/metrics.py when
            # document_service releases a managed-KB byte reservation.
            "backend/src/apis/shared/observability"
            "backend/src/apis/app_api/file_sources"
            # files/ — the drive_folder path's walk caps and type allowlist.
            "backend/src/apis/shared/files"
            "backend/src/apis/app_api/documents"
            "backend/src/apis/app_api/web_sources"
            "backend/src/apis/shared/sync_policies"
            "backend/src/apis/shared/oauth"
            "backend/src/apis/shared/embeddings"
            "backend/src/apis/shared/assistants"
            # projects/ — assistants/service.py imports projects/access.py
            # (lazily) for a project harness's access check.
            "backend/src/apis/shared/projects"
            # caching/ — oauth/provider_repository.py memoizes its provider
            # list in the process-wide config cache.
            "backend/src/apis/shared/caching"
        )
        # Single-file COPYs hashed as manifests (same as rag-ingestion);
        # kb_sync/requirements.txt lives inside the first source dir.
        MANIFESTS=(
            "backend/src/apis/shared/__init__.py"
            "backend/src/apis/shared/build_info.py"
            "backend/src/apis/shared/timestamps.py"
            "backend/src/apis/shared/dynamo_errors.py"
            "backend/src/apis/shared/blocking_io.py"
            "backend/src/apis/shared/feature_flags.py"
            "backend/src/apis/shared/aws_clients.py"
        )
        # Both kb-sync Lambdas are arm64 (see the kb-sync CDK construct).
        PLATFORM="linux/arm64"
        SSM_KEY="/${CDK_PROJECT_PREFIX}/kb-sync/image-tag"
        ;;
    kb-migration)
        DOCKERFILE="backend/Dockerfile.kb-migration"
        # ONE image, FOUR Lambdas (dispatcher + worker + reconciler +
        # ingestion consumer, selected per function by ImageConfig
        # command overrides). Keep SOURCE_DIRS in lockstep with the
        # Dockerfile's COPY list — a path copied but not hashed here
        # would ship stale code under an unchanged content-hash tag,
        # making the deploy a silent no-op.
        #
        # Deliberately short: the handlers' whole import closure is 16
        # first-party modules, because kb_backend is its own package with
        # stdlib-only module scope. If this list ever needs
        # apis/shared/assistants, something has broken the boundary that
        # test_kb_backend_boundary.py guards.
        SOURCE_DIRS=(
            "backend/src/apis/app_api/kb_migration"
            "backend/src/apis/shared/kb_backend"
            "backend/src/apis/shared/observability"
        )
        # Single-file COPYs hashed as manifests (same as kb-sync);
        # kb_migration/requirements.txt lives inside the first source dir.
        MANIFESTS=(
            "backend/src/apis/shared/__init__.py"
            "backend/src/apis/shared/build_info.py"
            "backend/src/apis/shared/timestamps.py"
            "backend/src/apis/shared/aws_clients.py"
        )
        # All four kb-migration Lambdas are arm64 (see the managed-kb
        # CDK construct).
        PLATFORM="linux/arm64"
        SSM_KEY="/${CDK_PROJECT_PREFIX}/kb-migration/image-tag"
        ;;
    conversation-index)
        DOCKERFILE="backend/Dockerfile.conversation-index"
        # One image, two Lambdas (the conversation-search index consumer and
        # its daily reconciler, via ImageConfig command overrides).
        # Keep SOURCE_DIRS/MANIFESTS in lockstep with the Dockerfile's COPY
        # list — a path copied but not hashed here would ship stale code
        # under an unchanged content-hash tag.
        SOURCE_DIRS=(
            "backend/src/apis/app_api/conversation_index"
            "backend/src/apis/shared/kb_backend"
            "backend/src/apis/shared/observability"
        )
        # Single files. conversation_archive/ is copied file by file (its
        # live.py is not in the image), so its files are hashed one by one.
        MANIFESTS=(
            "backend/src/apis/shared/__init__.py"
            "backend/src/apis/shared/build_info.py"
            "backend/src/apis/shared/timestamps.py"
            "backend/src/apis/shared/aws_clients.py"
            "backend/src/apis/shared/feature_flags.py"
            "backend/src/apis/shared/conversation_archive/__init__.py"
            "backend/src/apis/shared/conversation_archive/documents.py"
            "backend/src/apis/shared/conversation_archive/store.py"
            "backend/src/apis/shared/conversation_archive/index_documents.py"
            "backend/src/apis/shared/conversation_archive/retention.py"
            "backend/src/apis/app_api/kb_migration/__init__.py"
            "backend/src/apis/app_api/kb_migration/ingestion_consumer.py"
        )
        # Both Lambdas are arm64 (see the conversation-index construct).
        PLATFORM="linux/arm64"
        SSM_KEY="/${CDK_PROJECT_PREFIX}/conversation-index/image-tag"
        ;;
    scheduled-runs)
        DOCKERFILE="backend/Dockerfile.scheduled-runs"        # One image, two Lambdas (dispatcher + worker via ImageConfig
        # command overrides). Keep SOURCE_DIRS in lockstep with the
        # Dockerfile's COPY list — a path copied but not hashed here
        # would ship stale code under an unchanged content-hash tag.
        SOURCE_DIRS=(
            "backend/src/lambdas/scheduled_runs_dispatcher"
            "backend/src/lambdas/scheduled_runs_worker"
            "backend/src/apis/shared/harness"
            "backend/src/apis/shared/scheduled_prompts"
            "backend/src/apis/shared/sessions_bff"
            "backend/src/apis/shared/sessions"
            "backend/src/apis/shared/browser_takeover"
            "backend/src/apis/shared/storage"
            "backend/src/apis/shared/observability"
            # projects/ — project schedules (3.2) and sessions/metadata.py's
            # project cost rollup; notifications/ — a project schedule's pause notice.
            "backend/src/apis/shared/projects"
            "backend/src/apis/shared/notifications"
            # 3.2b delivery: the share writer, audit, and what get_messages reaches.
            "backend/src/apis/shared/shares"
            "backend/src/apis/shared/audit"
            "backend/src/apis/shared/tool_summaries"
            "backend/src/apis/shared/conversation_archive"
            # Standing threads: posting, rotation and the posts' replay.
            "backend/src/apis/shared/threads"
        )
        # Single-file COPYs hashed as manifests (same as kb-sync/rag-ingestion);
        # the dispatcher's requirements.txt lives inside its own source dir.
        MANIFESTS=(
            "backend/src/apis/shared/__init__.py"
            "backend/src/apis/shared/build_info.py"
            "backend/src/apis/shared/errors.py"
            "backend/src/apis/shared/feature_flags.py"
            "backend/src/apis/shared/dynamo_errors.py"
            "backend/src/apis/shared/auth/models.py"
            "backend/src/apis/shared/timestamps.py"
            "backend/src/apis/shared/mcp_apps/ui_resource_store.py"
            "backend/src/apis/shared/files/provenance_store.py"
            "backend/src/apis/shared/files/attachment_handle.py"
            "backend/src/apis/shared/extraction/__init__.py"
            "backend/src/apis/shared/extraction/extraction_store.py"
            "backend/src/apis/shared/extraction/field_sets.py"
            "backend/src/apis/shared/extraction/schema.py"
            "backend/src/apis/shared/models/assistant_prefill.py"
            # sessions/metadata.py's long-context pricing (CostCalculator.rates_for_call).
            "backend/src/apis/shared/costs/__init__.py"
            "backend/src/apis/shared/costs/models.py"
            "backend/src/apis/shared/costs/calculator.py"
            # Personal assistants: adoption before a run (personal-assistants.md §4.3).
            "backend/src/apis/shared/personal_assistants/__init__.py"
            "backend/src/apis/shared/personal_assistants/adoption.py"
            "backend/src/apis/shared/personal_assistants/materialize.py"
            "backend/src/apis/shared/personal_assistants/schedules.py"
        )
        # Both scheduled-runs Lambdas are arm64 (see the scheduled-runs
        # CDK construct).
        PLATFORM="linux/arm64"
        SSM_KEY="/${CDK_PROJECT_PREFIX}/scheduled-runs/image-tag"
        ;;
    memory-maintenance)
        # Shared Projects 2.6 maintenance worker. Keep SOURCE_DIRS and
        # MANIFESTS in lockstep with Dockerfile.memory-maintenance's COPY list.
        DOCKERFILE="backend/Dockerfile.memory-maintenance"
        SOURCE_DIRS=(
            "backend/src/lambdas/memory_maintenance_worker"
            "backend/src/apis/shared/memory"
            "backend/src/apis/shared/notifications"
        )
        MANIFESTS=(
            "backend/src/apis/shared/__init__.py"
            "backend/src/apis/shared/projects/__init__.py"
            "backend/src/apis/shared/projects/access.py"
            "backend/src/apis/shared/projects/models.py"
            "backend/src/apis/shared/projects/repository.py"
            "backend/src/apis/shared/dynamo_errors.py"
            "backend/src/apis/shared/timestamps.py"
            "backend/src/apis/shared/auth/models.py"
        )
        PLATFORM="linux/arm64"
        SSM_KEY="/${CDK_PROJECT_PREFIX}/memory-maintenance/image-tag"
        ;;
    large-document-prepare)
        # Large-document attachments PR-1: the `_derived/` sidecar builder.
        # Keep SOURCE_DIRS and MANIFESTS in lockstep with
        # Dockerfile.large-document-prepare's COPY list.
        DOCKERFILE="backend/Dockerfile.large-document-prepare"
        SOURCE_DIRS=(
            "backend/src/lambdas/large_document_prepare"
            "backend/src/apis/shared/files"
            "backend/src/apis/shared/observability"
            "backend/src/apis/shared/kb_backend"
        )
        MANIFESTS=(
            "backend/src/apis/shared/__init__.py"
            "backend/src/apis/shared/build_info.py"
            "backend/src/apis/shared/timestamps.py"
            "backend/src/apis/shared/aws_clients.py"
            "backend/src/apis/shared/feature_flags.py"
        )
        PLATFORM="linux/arm64"
        SSM_KEY="/${CDK_PROJECT_PREFIX}/large-document-prepare/image-tag"
        ;;
    push-sender)
        # Push notifications P.1: sends inbox rows through APNs. Keep
        # SOURCE_DIRS and MANIFESTS in lockstep with Dockerfile.push-sender's
        # COPY list.
        DOCKERFILE="backend/Dockerfile.push-sender"
        SOURCE_DIRS=(
            "backend/src/lambdas/push_sender"
            "backend/src/apis/shared/push"
            "backend/src/apis/shared/notification_prefs"
            "backend/src/apis/shared/notifications"
        )
        MANIFESTS=(
            "backend/src/apis/shared/__init__.py"
            "backend/src/apis/shared/feature_flags.py"
            "backend/src/apis/shared/timestamps.py"
            "backend/src/apis/shared/auth/models.py"
            "backend/src/apis/shared/sessions_bff/models.py"
            "backend/src/apis/shared/sessions_bff/repository.py"
            "backend/src/apis/shared/users/models.py"
            "backend/src/apis/shared/users/repository.py"
        )
        PLATFORM="linux/arm64"
        SSM_KEY="/${CDK_PROJECT_PREFIX}/push-sender/image-tag"
        ;;
    *)
        echo "Unknown service: $SERVICE" >&2
        echo "Expected one of: app-api | inference-api | rag-ingestion | kb-sync | kb-migration | conversation-index | scheduled-runs | memory-maintenance | large-document-prepare | push-sender" >&2
        exit 1
        ;;
esac

REPO="${REGISTRY}/${CDK_PROJECT_PREFIX}-${SERVICE}"

# ---------------------------------------------------------------
# Build args
# ---------------------------------------------------------------
build_args=(
    --service "$SERVICE"
    --dockerfile "$DOCKERFILE"
    --ecr-repository "$REPO"
)
for d in "${SOURCE_DIRS[@]}"; do
    build_args+=( --source-dir "$d" )
done
for m in "${MANIFESTS[@]}"; do
    build_args+=( --manifest "$m" )
done
# The release version is part of every image's identity: it is baked in as
# APP_VERSION (docs/specs/release-ledger.md D2) and so must also be a hash
# input, or a release that bumps only VERSION would reuse the previous
# image and report the old number.
build_args+=( --manifest "VERSION" )
if [[ -n "$PLATFORM" ]]; then
    build_args+=( --platform "$PLATFORM" )
fi
# Baked into the image rather than sent as a Runtime variable: every cost
# row and latency record carries both, and the AgentCore Runtime's
# environment is a 2,560-byte budget. APP_BUILD is the content hash the
# image is tagged with, computed from the same inputs by
# build-and-push-if-changed.sh, so passing it cannot change the hash.
APP_VERSION_VALUE="$(tr -d '[:space:]' < "${PROJECT_ROOT}/VERSION" 2>/dev/null || echo unknown)"
build_args+=( --build-arg "APP_VERSION=${APP_VERSION_VALUE:-unknown}" )
build_args+=( --build-arg "APP_BUILD=__CONTENT_HASH__" )

cd "$PROJECT_ROOT"
log_info "Building ${SERVICE}..."

TAG="$(bash "$BUILD_AND_PUSH" "${build_args[@]}")"

log_info "${SERVICE}: ${TAG}"

# Publish to GITHUB_OUTPUT so the workflow surfaces the tag.
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    echo "image_tag=${TAG}" >> "$GITHUB_OUTPUT"
fi

# Publish to SSM so the CDK constructs that read the URI at deploy
# time pick up the freshly-built image. The constructs use this value
# directly as the ECS TaskDefinition Image / AgentCore Runtime
# ContainerUri — so it must be the FULL ECR URI (including registry,
# repo, and tag), not just the tag. CFN validates this against the
# ECR URI regex on every deploy and rejects bare tags.
# `put-parameter --overwrite` is idempotent. Per the devops gotcha,
# --overwrite cannot be combined with --tags for an existing
# parameter, so we omit --tags.
SSM_VALUE="${REPO}:${TAG}"
aws ssm put-parameter \
    --region "${CDK_AWS_REGION}" \
    --name "${SSM_KEY}" \
    --value "${SSM_VALUE}" \
    --type String \
    --overwrite \
    --no-cli-pager >/dev/null

log_info "${SERVICE}: SSM ${SSM_KEY} = ${SSM_VALUE}"
