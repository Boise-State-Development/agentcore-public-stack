"""
Agent Core Service

Handles:
1. Strands Agent execution
2. Session management (agent pool)
3. Tool execution (MCP clients)
4. SSE streaming
"""

from pathlib import Path
from dotenv import load_dotenv
import os

# Load .env file from backend/src directory (parent of apis/)
env_path = Path(__file__).parent.parent.parent / '.env'
load_dotenv(dotenv_path=env_path, override=True)

# After the .env load so a local run can name its version there.
from apis.shared.build_info import APP_VERSION  # noqa: E402

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
import asyncio
import logging

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Refuse to boot unless SKIP_AUTH is paired with a positive local-dev
# signal. Allowlist over blocklist: every CORS_ORIGINS entry must be a
# localhost URL. Any deployed origin (or empty config) trips this — far
# safer than enumerating every env var a deployed runtime might set, and
# fails closed for new deploy targets we haven't met yet.
#
# Runs from `lifespan()` rather than at import time so tests that import
# this module (e.g. tests/routes/test_pbt_auth_sweep.py) don't trip the
# check on environments where SKIP_AUTH=true is set globally.
_SKIP_AUTH_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def _validate_skip_auth_or_raise() -> None:
    """Raise RuntimeError if SKIP_AUTH=true is paired with non-local CORS_ORIGINS.

    No-op when SKIP_AUTH is unset/false. When set, every CORS_ORIGINS entry
    must resolve to a localhost host or boot is refused.
    """
    if os.environ.get("SKIP_AUTH", "").lower() != "true":
        return

    from urllib.parse import urlparse

    origins = [
        o.strip()
        for o in os.environ.get("CORS_ORIGINS", "").split(",")
        if o.strip()
    ]

    def _is_local(origin: str) -> bool:
        try:
            return (urlparse(origin).hostname or "") in _SKIP_AUTH_LOCAL_HOSTS
        except Exception:
            return False

    if not origins or not all(_is_local(o) for o in origins):
        raise RuntimeError(
            "SKIP_AUTH=true requires CORS_ORIGINS to contain only localhost "
            "origins (localhost, 127.0.0.1, ::1, 0.0.0.0). Refusing to start "
            "— this bypass is local-dev only."
        )
    logger.warning(
        "SKIP_AUTH=true — auth dependencies will return a fake admin user. "
        "DO NOT enable this in any deployed environment."
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    _validate_skip_auth_or_raise()
    logger.info("=== AgentCore Public Stack API Starting ===")
    # app-api keeps its explicit resource-name variables (ECS has no payload
    # limit). This only compares them with what PROJECT_PREFIX derives and
    # warns on a difference, so the Runtime's derivation (spec §7) is checked
    # against every real deployment before the Runtime stops receiving them.
    from apis.shared.config import audit_derived_environment, log_environment_report

    log_environment_report(audit_derived_environment(), logger, service="app-api")
    logger.info("Agent execution engine initialized")

    # A PlatformStack deploy can drop admin-added identity providers from the
    # Cognito App Client; this puts them back (see the module docstring).
    from apis.shared.auth_providers.app_client_reconciler import run_reconcile_loop

    reconcile_task = asyncio.create_task(run_reconcile_loop())

    # One conditional put per build, so the release ledger knows when this
    # build went live here (docs/specs/release-ledger.md §5.2). Off the
    # startup path: a thread, after the app is serving.
    from apis.shared.costs.deploy_marker import record_deploy_marker

    asyncio.get_running_loop().run_in_executor(None, record_deploy_marker, "app-api")

    # Event-loop lag watchdog: one uvicorn worker means synchronous work on the
    # loop stalls every request on this task, /health included. This measures
    # the stall (EventLoopLagMs, alarmed in CDK) so a hang is a number and a
    # WARNING line, not a gap in the access log. Nothing it does is per request.
    from apis.app_api.telemetry.event_loop_lag import run_event_loop_lag_monitor

    lag_task = asyncio.create_task(run_event_loop_lag_monitor())

    # Ended sessions leave every task's session cache within one poll, not one
    # cache TTL (apis/shared/sessions_bff/revocations.py). Background only:
    # one Query per poll, nothing per request.
    from apis.shared.sessions_bff.revocations import run_revocation_watcher

    revocation_task = asyncio.create_task(run_revocation_watcher())

    # A role or grant change leaves every task's RBAC caches within one poll,
    # not one role-cache TTL (apis/shared/rbac/role_changes.py). Background
    # only: one GetItem per poll, nothing per request.
    from apis.shared.rbac.role_changes import run_role_change_watcher

    role_change_task = asyncio.create_task(run_role_change_watcher())

    # Once a day, one task asks Bedrock which of our models are on their way out
    # (apis/shared/models/lifecycle_watch.py). Background only: one GetItem an
    # hour per task, nothing per request.
    from apis.shared.models.lifecycle_watch import run_lifecycle_watch

    lifecycle_task = asyncio.create_task(run_lifecycle_watch())

    yield  # Application is running

    # Shutdown
    logger.info("=== Agent Core Service Shutting Down ===")
    reconcile_task.cancel()
    lag_task.cancel()
    revocation_task.cancel()
    role_change_task.cancel()
    lifecycle_task.cancel()
    # return_exceptions swallows the tasks' CancelledError, so shutdown waits
    # for the loops to finish without re-raising it.
    await asyncio.gather(
        reconcile_task,
        lag_task,
        revocation_task,
        role_change_task,
        lifecycle_task,
        return_exceptions=True,
    )
    # TODO: Cleanup agent pool, MCP clients, etc.

# Create FastAPI app with lifespan
app = FastAPI(
    title="Agent Core Public Stack - API",
    version=APP_VERSION,
    description="Agent execution and tool orchestration service",
    lifespan=lifespan
)

# Centralized exception handlers: AWS ClientError responses are mapped to
# generic 400/502 bodies (logged server-side) so AWS error messages, internal
# parameter names, and reflected user input never leak into HTTP responses.
from apis.shared.security import (
    register_aws_client_error_handler,
    register_role_mutation_forbidden_handler,
    register_validation_error_handler,
)
from apis.shared.feature_flags import skills_enabled
register_aws_client_error_handler(app)
register_validation_error_handler(app)
register_role_mutation_forbidden_handler(app)
logger.info("Registered AWS ClientError handler")

# Add CORS middleware - origins from CDK-provided CORS_ORIGINS env var
# NOTE: `allow_credentials=True` is required for the BFF cookie flow when the
# SPA and BFF are cross-origin (e.g. local dev: SPA on :4200, BFF on :8000).
# Without it the browser sends the cookie but blocks JS from reading the
# response, leaving the SPA unable to confirm the session and bouncing the
# user back to /auth/login. In production the SPA is served same-origin via
# CloudFront `/api/*`, so CORS doesn't fire and the flag is moot. With
# credentials enabled the spec forbids `allow_origins=["*"]`, which the CSV
# already satisfies — every origin is listed explicitly.
_cors_origins = os.environ.get("CORS_ORIGINS", "").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in _cors_origins if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Bridge OAuth2CallbackUrl (sent by the frontend on connector calls) onto
# BedrockAgentCoreContext so IdentityClient can read it during consent flows.
# WorkloadAccessToken is absent here (no runtime gateway in front of app-api);
# IdentityClient mints one via AGENTCORE_RUNTIME_WORKLOAD_NAME.
from apis.shared.middleware.agentcore_context import AgentCoreContextMiddleware
app.add_middleware(AgentCoreContextMiddleware)
logger.info("Added AgentCore context middleware")

# BFF Token Handler middlewares (Phase 2 — dormant).
#
# These two are added unconditionally so a deploy of the Phase 1 CDK env vars
# can flip the system on without a code redeploy. When the env vars are
# absent (local dev, environments before Phase 1 lands), `BFFConfig.is_enabled()`
# returns False and `SessionRefreshMiddleware` short-circuits before doing any
# AWS calls; `CSRFMiddleware` only acts when a session has been resolved
# upstream, so it's effectively a no-op in the dormant state too.
#
# Starlette `add_middleware` prepends, so the LAST-added middleware is
# outermost. Request-side order is therefore the reverse of the call order
# below:
#   request:  ProxiedRedirect → GZip → SessionRefresh → CSRF →
#             AgentCoreContext → CORS → router
#   response: router → CORS → AgentCoreContext → CSRF → SessionRefresh →
#             GZip → ProxiedRedirect
# This is the order we need: SessionRefresh has to populate
# `state.bff_session` before CSRF reads it.
from apis.shared.middleware.csrf import CSRFMiddleware
from apis.shared.middleware.session_refresh import SessionRefreshMiddleware

app.add_middleware(CSRFMiddleware)
app.add_middleware(SessionRefreshMiddleware)
logger.info("Added BFF session-refresh + CSRF middlewares (dormant until cookie present)")

# gzip the JSON surface. Nothing compressed app-api responses before this:
# CloudFront's `/api/*` behaviour is deliberately `compress: false` so the
# edge never buffers a `text/event-stream`, which leaves compression to the
# origin — the only layer that knows a response's content type rather than
# guessing from its path. Measured on this repo's own payload shapes at
# `compresslevel=6`: ~3.0x on a conversation-history response, ~3.9x on a
# 5,000-row spreadsheet-shaped one. Level 9 (Starlette's default) buys 3%
# more for 4x the CPU on the large case, so 6 — zlib's own default — it is.
#
# `StreamSafeGZipMiddleware` passes `text/event-stream` and already-encoded
# bodies through untouched *and un-buffered*; see its module docstring for
# why the second half of that matters on the chat path.
#
# Sits one layer inside ProxiedRedirect so it compresses everything the app
# emits — including the error bodies CSRF and SessionRefresh return — while
# leaving ProxiedRedirect genuinely outermost. The two never collide:
# ProxiedRedirect reads and rewrites only `Location`, on responses (3xx)
# whose bodies are empty or below the compression threshold anyway.
from apis.shared.middleware.compression import StreamSafeGZipMiddleware

app.add_middleware(StreamSafeGZipMiddleware, minimum_size=500, compresslevel=6)
logger.info("Added gzip compression middleware (SSE and pre-encoded bodies excluded)")

# Outermost middleware: repair `Location` headers on redirects this app
# generates for itself (Starlette's `redirect_slashes`, chiefly). Behind
# CloudFront those come out as `http://api.<domain>/<path>` — the internal
# ALB host, over plain HTTP, without the stripped `/api` prefix — which a
# browser blocks as mixed content. Added last so it wraps every other
# middleware and sees the final response headers.
from apis.shared.middleware.proxied_redirect import ProxiedRedirectMiddleware

app.add_middleware(ProxiedRedirectMiddleware)
logger.info("Added proxied-redirect middleware")


# Import routers
from apis.app_api.health import router as health_router
from apis.app_api.auth.routes import router as auth_router
from apis.app_api.auth.bff import cli_router as bff_cli_auth_router
from apis.app_api.auth.bff import devices_router as bff_devices_router
from apis.app_api.auth.bff import native_router as bff_native_auth_router
from apis.app_api.auth.bff import router as bff_auth_router
from apis.app_api.auth.api_keys.routes import router as api_keys_router
from apis.app_api.sessions.routes import router as sessions_router
from apis.app_api.sessions.search_routes import router as session_search_router
from apis.app_api.admin.routes import router as admin_router
from apis.app_api.models.routes import router as models_router
from apis.app_api.costs.routes import router as costs_router
from apis.app_api.quota.routes import router as quota_requests_router
from apis.app_api.chat.routes import router as chat_router
from apis.app_api.chat.converse_routes import router as converse_router
from apis.app_api.v1 import router as v1_gateway_router
from apis.app_api.chat.proxy_routes import router as bff_chat_proxy_router
from apis.app_api.telemetry.routes import router as telemetry_router
from apis.app_api.mcp_apps.routes import router as mcp_apps_router
from apis.app_api.memory.routes import router as memory_router
from apis.app_api.memory_spaces.routes import router as memory_spaces_router
from apis.app_api.notifications.routes import router as notifications_router
from apis.app_api.projects.knowledge_routes import router as project_knowledge_router
from apis.app_api.projects.maintenance_routes import router as project_memory_maintenance_router
from apis.app_api.projects.memory_routes import files_router as project_memory_files_router
from apis.app_api.projects.memory_routes import router as project_memory_router
from apis.app_api.projects.output_routes import router as project_outputs_router
from apis.app_api.projects.schedule_routes import router as project_schedules_router
from apis.app_api.projects.routes import router as projects_router
from apis.app_api.tools.routes import router as tools_router
from apis.app_api.files.routes import router as files_router
from apis.app_api.files.folders.routes import recent_router as recent_folders_router
from apis.app_api.files.folders.routes import router as folder_attachments_router
from apis.app_api.handoffs.routes import router as handoffs_router
from apis.app_api.handoffs.workflow_runs import router as workflow_runs_router
from apis.app_api.workflows.routes import router as workflows_router
from apis.app_api.assistants.routes import router as assistants_router
from apis.app_api.agent_designer.routes import router as agents_router
from apis.app_api.documents.routes import router as documents_router
from apis.app_api.kb_upgrade.routes import router as kb_upgrade_router
from apis.app_api.assistants.knowledge_mode import router as knowledge_mode_router
from apis.app_api.assistants.knowledge_mode import voice_router as voice_knowledge_mode_router
from apis.app_api.users.routes import router as users_router
from apis.app_api.user_settings.routes import router as user_settings_router
from apis.app_api.arrangements.routes import router as arrangements_router
from apis.app_api.notification_preferences.routes import router as notification_preferences_router
from apis.app_api.compaction_preferences.routes import router as compaction_preferences_router
from apis.app_api.threads.routes import router as threads_router
from apis.app_api.tasks.routes import router as tasks_router
from apis.app_api.personal_assistant.routes import router as personal_assistant_router
from apis.app_api.connectors.routes import router as connectors_router
from apis.app_api.file_sources.routes import router as file_sources_router
from apis.app_api.export_targets.routes import router as export_targets_router
from apis.app_api.web_sources.routes import router as web_sources_router
from apis.app_api.sync_policies.routes import router as sync_policies_router
from apis.app_api.system.routes import router as system_router
from apis.app_api.shares.routes import conversations_share_router, shares_router, shared_view_router
from apis.app_api.voice import router as voice_router
from apis.app_api.dictation import router as dictation_router
from apis.app_api.user_menu_links.routes import router as user_menu_links_router
from apis.app_api.announcements.routes import router as announcements_router
from apis.app_api.system_prompts.routes import router as system_prompts_router
from apis.app_api.agent_templates.routes import router as agent_templates_router
from apis.app_api.runs.routes import router as runs_router
from apis.app_api.schedules.routes import router as schedules_router

# Include routers
app.include_router(health_router)
app.include_router(auth_router)
app.include_router(bff_auth_router)  # BFF Token Handler auth routes (Phase 3, dormant until SPA cutover)
app.include_router(bff_cli_auth_router)  # CLI device-authorization flow (/auth/cli/*)
app.include_router(bff_devices_router)  # Signed-in apps and terminals (/auth/devices)
app.include_router(bff_native_auth_router)  # Native-app handoff exchange (/auth/native/*); 404 until NATIVE_AUTH_REDIRECT_URIS is set
app.include_router(api_keys_router)
app.include_router(session_search_router)  # GET /sessions/search; 404s while CONVERSATION_SEARCH_ENABLED is off
app.include_router(sessions_router)
app.include_router(folder_attachments_router)  # /sessions/{id}/folders (drive-folder PR-A); 404s while FOLDER_ATTACHMENTS_ENABLED is off
app.include_router(recent_folders_router)  # /folders/recent (composer picker PR-2); 404s while FOLDER_ATTACHMENTS_ENABLED is off
app.include_router(handoffs_router)  # /sessions/{id}/handoffs (handoffs PR-0.1); 404s while HANDOFFS_ENABLED is off
app.include_router(workflow_runs_router)  # /sessions/{id}/workflow-runs (workflow-runs PR-W.1); 404s while WORKFLOW_RUNS_ENABLED is off
app.include_router(workflows_router)  # /workflows (workflow-designer PR-D.1); 404s while WORKFLOWS_ENABLED is off
app.include_router(admin_router)
app.include_router(assistants_router)
app.include_router(agents_router)  # Agent Designer /agents surface; 404s while AGENTS_API_ENABLED off
app.include_router(documents_router)
app.include_router(knowledge_mode_router)  # Agent Designer: whole vs searched knowledge base
app.include_router(voice_knowledge_mode_router)  # Agent Designer: how voice mode uses the knowledge base (#625)
app.include_router(kb_upgrade_router)  # Owner-facing KB upgrade card; phase "none" (renders nothing) while MANAGED_KB_MIGRATION_ENABLED is off
app.include_router(users_router)
app.include_router(user_settings_router)
app.include_router(arrangements_router)  # /users/me/arrangements/*; 404s while ORGANIZE_LISTS_ENABLED is off
app.include_router(notification_preferences_router)  # 404s unless PROACTIVE_RUNS_ENABLED or PUSH_NOTIFICATIONS_ENABLED
app.include_router(compaction_preferences_router)  # 404s while COMPACTION_SETTINGS_ENABLED is off
app.include_router(tasks_router)  # The user's task list; 404s unless task cards are on (standing threads and handoffs)
app.include_router(threads_router)  # Standing threads; 404s unless STANDING_THREADS_ENABLED (and PROACTIVE_RUNS_ENABLED)
app.include_router(personal_assistant_router)  # /assistant; 404s unless PERSONAL_ASSISTANTS_ENABLED
app.include_router(models_router)
app.include_router(costs_router)
app.include_router(quota_requests_router)  # /quota/* quota requests; 404s while QUOTA_REQUESTS_ENABLED is off
app.include_router(chat_router)  # Application-specific chat endpoints
app.include_router(converse_router)  # API-key authenticated /chat/api-converse (Bedrock Converse)
app.include_router(v1_gateway_router)  # API-key coding-tool gateway (/v1/messages, /v1/models); 404s while API_KEY_GATEWAY_ENABLED is off
app.include_router(bff_chat_proxy_router)  # Cookie-authenticated SSE proxy (Phase 4, dormant until SPA cutover)
app.include_router(telemetry_router)  # POST /telemetry/turn-timing; 404s while CLIENT_TURN_TIMING_ENABLED is off
app.include_router(mcp_apps_router)  # MCP Apps app-initiated tools/call proxy (PR #5; inert until host flag on)
app.include_router(memory_spaces_router)  # Memory Spaces user surface (A2); 404s while flag off
app.include_router(projects_router)  # Shared Projects (PR-1.2); 404s while PROJECTS_ENABLED=false
app.include_router(project_knowledge_router)  # A project's files (PR-1.5b), over its harness's documents
app.include_router(project_memory_router)  # Proposals to a project's shared memory (2.5a)
app.include_router(project_memory_files_router)  # Memory items: pins, provenance, archive (2.5a-2)
app.include_router(project_memory_maintenance_router)  # Maintenance runs that propose compaction (2.6)
app.include_router(project_outputs_router)  # Artifacts shared with a project (3.3)
app.include_router(project_schedules_router)  # /projects/{id}/schedules (3.2); 404 unless PROJECTS_ENABLED and SCHEDULED_RUNS_ENABLED
app.include_router(notifications_router)  # In-app inbox (PR-1.7); first producer is Shared Projects
app.include_router(memory_router)  # AgentCore Memory access endpoints
app.include_router(tools_router)  # Tool discovery and permissions
app.include_router(files_router)  # File upload via pre-signed URLs
app.include_router(connectors_router)  # User-facing connector catalog + consent flows
app.include_router(file_sources_router)  # File-source catalog + browse/search over connectors
app.include_router(export_targets_router)  # Export-target catalog + save-a-conversation to a connector
app.include_router(web_sources_router)  # Web-crawl ingestion: URL -> documents via BFS + S3 staging
app.include_router(sync_policies_router)  # KB sync schedules: scheduled re-index of assistant sources
app.include_router(system_router)  # System status and first-boot endpoints
app.include_router(conversations_share_router)  # Share conversations endpoints
app.include_router(shares_router)  # Share management (update, revoke, export)
app.include_router(shared_view_router)  # Shared conversation read-only view
app.include_router(voice_router)  # Cookie-authenticated WS proxy for Nova Sonic voice mode (#211)
app.include_router(dictation_router)  # Composer dictation: ticketed WS proxy to Transcribe Streaming; 404s while DICTATION_ENABLED off
app.include_router(user_menu_links_router)  # Public read of admin-managed user-menu links
app.include_router(announcements_router)  # Feature announcements feed + ack; 404s while ANNOUNCEMENTS_ENABLED off
app.include_router(system_prompts_router)   # Public read of admin-managed system prompts
app.include_router(agent_templates_router)  # Public read of admin-managed agent templates (create-agent picker)
app.include_router(runs_router)  # Headless "Run now" + grant lifecycle (scheduled-runs PR-1; SCHEDULED_RUNS_ENABLED + RBAC gated at runtime)
app.include_router(schedules_router)  # Schedule CRUD (scheduled-runs B1; inert — SCHEDULED_RUNS_ENABLED + RBAC gated, nothing fires yet)

# Conditionally register fine-tuning routes
if os.environ.get("FINE_TUNING_ENABLED", "false").lower() == "true":
    from apis.app_api.fine_tuning.routes import router as fine_tuning_router
    app.include_router(fine_tuning_router)
    logger.info("Fine-tuning routes enabled")

# Conditionally register the user-facing skills surface (skill list +
# per-skill preferences). Deferred to a later release; off by default.
if skills_enabled():
    from apis.app_api.skills.bundle_import_routes import router as skill_import_router
    from apis.app_api.skills.routes import router as user_skills_router
    from apis.app_api.skills.uses_routes import router as skill_uses_router
    from apis.app_api.skills.version_routes import router as skill_versions_router
    from apis.app_api.skills.script_trust_routes import router as skill_script_trust_router
    # Bundle import (skill-bundle-import.md); its routes 404 while
    # SKILL_BUNDLE_IMPORT_ENABLED is off.
    app.include_router(skill_import_router)
    # Version history (skill-version-history.md); 404 while
    # SKILL_VERSION_HISTORY_ENABLED is off.
    app.include_router(skill_versions_router)
    # Where a skill is used, and moving pins behind it (D9); same flag.
    app.include_router(skill_uses_router)
    # Who allowed a skill's scripts, and the author's switch (skill-code-sandbox §8).
    app.include_router(skill_script_trust_router)
    app.include_router(user_skills_router)
    logger.info("Skills routes enabled")

# Conditionally register artifact render-token routes. Infra only sets
# the secret ARN when the artifacts feature is enabled for the
# environment, so its presence is the enablement signal.
if os.environ.get("ARTIFACTS_RENDER_TOKEN_SECRET_ARN"):
    from apis.app_api.artifacts.routes import router as artifacts_router
    from apis.app_api.artifacts.shares import (
        artifact_shares_router,
        shared_artifacts_router,
    )
    app.include_router(artifacts_router)
    # Artifact sharing rides the same enablement signal: a share is only
    # ever consumed by minting a render token, so it cannot be useful
    # without the artifacts feature being on.
    app.include_router(artifact_shares_router)
    app.include_router(shared_artifacts_router)
    logger.info("Artifact render-token and sharing routes enabled")

if __name__ == "__main__":
    import uvicorn
    # Watch the full backend/src tree so edits to shared modules outside
    # app_api/ (apis/shared/, agents/) trigger reload instead of defaulting
    # to cwd, which only sees this API's own files.
    src_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    # Run with full module path when executing directly
    uvicorn.run(
        "apis.app_api.main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        reload_dirs=[src_root],
        log_level="info"
    )
