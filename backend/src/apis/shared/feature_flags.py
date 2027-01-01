"""Process-level feature flags resolved from environment variables.

These gate optional product surfaces per environment. Each flag documents
its own default. **New and in-development features default off** until a
deployment turns them on (only ``"true"`` enables; ``SESSION_PREWARM_ENABLED``
is the current example). Finished features default on with a kill switch (the
``KB_SYNC_ENABLED`` pattern), and moving a feature there is a deliberate change.
The SPA has a matching compile-time switch per feature in
``frontend/ai.client/src/environments`` (see CLAUDE.MD "Feature Flags").
Each flag is read on every call (not cached at import) so that:

* import-time callers (conditional router mounting) and per-request callers
  observe the same value, and
* tests can flip a flag with ``monkeypatch.setenv`` (per-request paths) or a
  module reload (import-time paths) without a process restart.
"""

import os


def skills_enabled() -> bool:
    """Whether the Skills feature exists in this environment.

    Covers the admin skills catalog, the user-facing skills picker, My Skills
    authoring, and skill resolution on the runtime path. **Default ON with a
    kill switch** (house style, mirroring ``SCHEDULED_RUNS_ENABLED``): unset or
    empty resolves to enabled; only the literal ``"false"`` (case-insensitive)
    disables. The CDK side threads ``config.skills.enabled`` into this env var
    with the same empty-string-safe ternary, so an unset GitHub Actions
    variable can never silently turn the feature off.

    Flipped from default-off in Skills v2 PR-5, once the epic was complete and
    dogfooded end to end (a real agentskills.io bundle uploaded as a user skill,
    bound to an Agent, exercised L1→L2→L3 including ``read_skill_file``).

    Note this flag gates *feature existence* per environment; *who* may use it
    is a role's ``grantedSkills`` — two independent controls. (A ``skills`` RBAC
    *capability* briefly gated the user-facing surfaces on top of this; it was
    removed because a capability id cannot be granted from the admin roles UI.
    See ``AppRoleService.resolve_user_permissions``.)
    """
    return os.environ.get("SKILLS_ENABLED", "").strip().lower() != "false"


def skill_authoring_enabled() -> bool:
    """Whether the agent may author the invoking user's own skills.

    Covers the seven ``my_skill_*`` tools (``docs/specs/skill-creator.md`` D12),
    built per request by ``_build_skill_authoring_tools`` in the inference API.
    **Default ON with a kill switch**: unset or empty resolves to enabled; only
    the literal ``"false"`` (case-insensitive) disables. A **feature switch**:
    it widens what the agent can write on a user's behalf. CDK sets it on the
    AgentCore Runtime only, and only when off (the default costs the Runtime's
    environment budget nothing). There is no SPA switch: the tools reuse the
    existing approval card.

    It ANDs with :func:`skills_enabled` and with the ``my_skill_create`` tool id
    being in the turn's tools, so on by default still grants nobody anything:
    that catalog tool is seeded ``enabledByDefault: false`` and reaches a user
    only through a role. Off, the tools are never built, so their specs never
    reach ``toolConfig``.
    """
    return os.environ.get("SKILL_AUTHORING_ENABLED", "").strip().lower() != "false"


def word_tracked_changes_enabled() -> bool:
    """Whether Word tracked changes are read and written (``docs/specs/word-tracked-changes.md``).

    On, a ``.docx`` with tracked changes reaches the model with each change
    written out as ``[deleted: …]`` / ``[inserted: …]`` — as an inline
    attachment, through ``document_read`` and the upload digest, and through
    ``read_word_document`` — and the Word family gains ``redline_word_document``.
    Off, each of those reads the file merged, as before, and the tool is never
    built. **Default ON with a kill switch**: unset or empty resolves to
    enabled; only the literal ``"false"`` (case-insensitive) disables. A
    **feature switch** (it adds ``redline_word_document`` to ``toolConfig``).

    CDK sets it on app-api always and on the AgentCore Runtime only while off.
    Both must agree: app-api builds the upload digest, whose paragraph numbers
    have to match what ``document_read`` returns on the Runtime. No SPA switch:
    the redline comes back on the existing download card.
    """
    return os.environ.get("WORD_TRACKED_CHANGES_ENABLED", "").strip().lower() != "false"


def word_skill_scripts_enabled() -> bool:
    """Whether the Word tools can run a script that ships inside a bound skill.

    On, ``create_word_document`` and ``modify_word_document`` also take
    ``skill_name`` / ``path`` / ``params``: the tool resolves the file through
    the turn's own skill records (only a ``scripts/*.py`` resource of a skill
    bound to the turn), writes it into the Code Interpreter sandbox next to the
    document and calls its ``run(doc, params)`` there, so the model never
    retypes a long program into ``python_code``. The script runs only in the
    sandbox, never on the Runtime host (``agents/main_agent/skills/skill_scripts.py``).
    Off, neither tool's spec changes and skill scripts stay inert everywhere.

    The spec change is one ``toolConfig`` rewrite per deployment when it turns
    on, never per session: the extra arguments are optional and constant.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it; unset arrives as ``""`` and
    is off. CDK sets it on the AgentCore Runtime only, and only while on, from
    ``config.wordSkillScripts.enabled``. No SPA switch: the result comes back on
    the existing download card. A **feature switch** once finished: running an
    author's code on a user's document is a capability a deployment may not want.
    """
    return os.environ.get("WORD_SKILL_SCRIPTS_ENABLED", "").strip().lower() == "true"


def code_sandbox_enabled() -> bool:
    """Whether ``run_code`` exists: a skill's scripts, or Python the model writes,
    run in the stack's isolated Code Interpreter (``docs/specs/skill-code-sandbox.md``).

    On, a turn whose tools include the ``run_code`` catalog row (seeded
    ``enabledByDefault: false``) gets the tool, and ``read_skill_file`` tells the
    model to run a script with it instead of copying it. The tool itself refuses
    to run unless the interpreter is in ``VPC`` network mode, so a deployment
    that has not taken the isolation update gets a refusal, never a run.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it; unset arrives as ``""`` and
    is off. CDK sets it on the AgentCore Runtime only, and only while on, from
    ``config.codeSandbox.enabled``. No SPA switch: results arrive as download
    cards and images in the tool result. A **feature switch** once finished: it
    runs code users can steer, which a deployment may not want.
    """
    return os.environ.get("CODE_SANDBOX_ENABLED", "").strip().lower() == "true"


def code_sandbox_office_enabled() -> bool:
    """Whether ``run_code``'s sessions mount LibreOffice read-only at ``/mnt/office``
    (``docs/specs/skill-code-sandbox.md`` D9).

    On, a ``run_code`` session is started with the read-only EFS access point
    named in ``/<PROJECT_PREFIX>/agentcore/code-sandbox-office-mount`` and runs
    with LibreOffice's ``program/`` folder first on ``PATH``, so a skill's own
    ``soffice`` steps (the xlsx skill's ``recalc.py``, conversion to PDF) work as
    written. A mount that fails falls back to a session without it. Nothing
    reaches the prompt or ``toolConfig``.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it. CDK writes it to the AgentCore
    Runtime only while ``config.codeSandboxOffice.enabled``, which also builds
    the file system and turns the sandbox VPC's DNS on behind its DNS Firewall.
    A **feature switch** once finished: it adds resources and turns DNS on in
    the sandbox, which a deployment may not want.
    """
    return os.environ.get("CODE_SANDBOX_OFFICE_ENABLED", "").strip().lower() == "true"


def assistant_kb_full_context_enabled() -> bool:
    """Whether a small assistant knowledge base reaches the model whole
    (``apis/shared/assistants/kb_full_context.py``).

    On, an assistant turn whose knowledge base fits the token budget
    (``ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS``, default 50,000) sends the full
    text of every ``complete`` document at the end of the system prompt, and the
    user message is not augmented with retrieved chunks (retrieval still runs,
    for the citation cards). Off, every assistant turn retrieves exactly as
    before. **Opt-in while the feature is in development**: only ``"true"``
    (case-insensitive) enables it; unset, empty or anything else is off.

    AgentCore Runtime only: CDK sets it there, and only while on. The text comes
    from the documents bucket, which the Runtime role can always read
    (``AssistantDocumentsRead``, shared with spreadsheet analysis). No SPA switch.
    """
    return os.environ.get("ASSISTANT_KB_FULL_CONTEXT_ENABLED", "").strip().lower() == "true"


def agent_knowledge_files_enabled() -> bool:
    """Whether an ordinary Agent's turn gets ``knowledge_files``, which lists its
    Knowledge documents and reads one by name
    (``agents/builtin_tools/project_files_tool.py``, the ``project_files`` tool
    in its Knowledge voice).

    On, a turn with ``rag_assistant_id`` set that is not a project harness's
    builds the tool (constant spec, so one ``toolConfig`` change per deployment
    when it is turned on), and the retrieved-excerpts preamble gains one constant
    sentence naming it (``KNOWLEDGE_FILES_EXCERPTS_NOTE``). Off, neither the
    ``toolConfig`` nor the persisted user message changes by a byte. A project
    harness keeps ``project_files`` either way.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it; unset arrives as ``""`` and
    is off. AgentCore Runtime only: CDK writes it there, and only while on, from
    ``config.agentKnowledgeFiles.enabled``. No SPA switch: the tool has no UI.

    A **feature switch** once finished: it widens what an Agent can read of its
    own Knowledge (by name, whole), which a deployment may reasonably not want.
    """
    return os.environ.get("AGENT_KNOWLEDGE_FILES_ENABLED", "").strip().lower() == "true"


def large_document_attachments_enabled() -> bool:
    """Whether documents over the inline limit are attached by reference
    (``docs/specs/large-document-attachments.md``).

    On, a reference-class upload (``is_reference_document``: a pdf, docx, txt,
    md or html file over 4 MB and up to 50 MB) completes by enqueueing it for
    the ``large-document-prepare`` Lambda, which writes the ``_derived/``
    sidecars ``document_read`` reads. Off, nothing is enqueued. **Default ON
    with a kill switch**: unset or empty resolves to enabled; only the literal
    ``"false"`` (case-insensitive) disables. A **feature switch**: it deploys a
    queue and a Lambda, and widens what an upload may be.

    app-api only. CDK sets it from ``CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED``,
    together with the prepare queue's URL, which exists only while it is on.
    Without that URL (a local app-api) an upload is never queued; the miss is
    logged in ``_enqueue_preparation``.
    The Runtime needs no copy: ``document_read`` branches on the file row's
    ``preparation``, not on a switch, so files already prepared stay readable
    after the flag is turned off.
    """
    return os.environ.get("LARGE_DOCUMENT_ATTACHMENTS_ENABLED", "").strip().lower() != "false"


def attachment_kb_enabled() -> bool:
    """Whether prepared large documents are indexed into the shared
    ``attachments`` managed knowledge base (large-document spec §4E, Tier 2).

    On, the large-document pipeline ingests each prepared reference-class
    original by its S3 location, removes it when the file is deleted, evicts it
    after ``ATTACHMENT_KB_RETENTION_DAYS`` of inactivity, and app-api re-queues a
    conversation's evicted documents when the conversation is opened. Off,
    nothing is indexed and every index message is acknowledged untouched.
    **Opt-in while the feature is in development**: only ``"true"``
    (case-insensitive) enables it.

    Set by CDK from ``CDK_ATTACHMENT_KB_ENABLED`` on the large-document Lambda,
    app-api and the Runtime, and only together with
    ``LARGE_DOCUMENT_ATTACHMENTS_ENABLED`` (the config refuses one without the
    other). On the Runtime it adds ``document_read``'s ``query`` argument (§4F):
    one tool-spec change per deployment, never per session. App-api serves the
    SPA's *Indexing…* / *Searchable* chip from it
    (``GET /files/{id}/search-status``).
    """
    return os.environ.get("ATTACHMENT_KB_ENABLED", "").strip().lower() == "true"


def folder_attachments_enabled() -> bool:
    """Whether a conversation can attach a Google Drive folder
    (``docs/specs/drive-folder-attachments.md``).

    On, app-api mounts ``POST/GET/DELETE /sessions/{id}/folders`` and runs the
    expansion task that lists the folder and imports each readable file as a
    session file delivered by reference, whatever its size. Off, the routes
    404 and nothing is expanded. **Default ON with a kill switch**: unset or
    empty resolves to enabled; only the literal ``"false"`` (case-insensitive)
    disables. A **feature switch**: it widens what a user can bring into a
    conversation.

    Read on app-api (the routes) and on the AgentCore Runtime (a turn's
    ``folder_attachment_ids``: off, the field is ignored and no manifest is
    rendered). CDK sets it from ``CDK_FOLDER_ATTACHMENTS_ENABLED`` on app-api
    always and on the Runtime only while off. Its CDK default follows
    ``CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED``, and synth refuses it on without
    that: a folder file is read through the prepare Lambda's sidecars, so
    without that pipeline there is nothing to read small files through.
    """
    return os.environ.get("FOLDER_ATTACHMENTS_ENABLED", "").strip().lower() != "false"


def folder_sync_enabled() -> bool:
    """Whether KB sync can keep a knowledge base in step with a Drive folder
    (``drive_folder`` policies, ``docs/specs/assistant-kb-sync.md`` §11).

    On, app-api accepts a ``drive_folder`` sync policy, and the kb-sync
    dispatcher and worker run them: each run re-lists the folder, re-ingests
    changed files, imports new ones and marks files gone from the folder. Off,
    creating one is refused (400) and the dispatcher re-arms a due folder
    policy one interval out without running it, so existing policies wait
    rather than starve the sweep. **Default ON with a kill switch**: unset or
    empty resolves to enabled; only the literal ``"false"`` (case-insensitive)
    disables.

    Read on app-api and on both kb-sync Lambdas; CDK sets it on all three from
    ``CDK_FOLDER_SYNC_ENABLED``. The SPA's matching switch is
    ``features.folderSync`` (the "Keep in sync with the folder" option on Save
    as project). A **feature switch**: it widens what a schedule can fetch and
    ingest on a user's behalf.
    """
    return os.environ.get("FOLDER_SYNC_ENABLED", "").strip().lower() != "false"


def scheduled_runs_enabled() -> bool:
    """Whether the scheduled-runs surface is enabled for this environment.

    Covers the headless "Run now" route and headless-grant lifecycle today,
    and the schedule CRUD + dispatcher when Phase B lands. **Default ON
    with a kill switch** (house style, mirroring ``CDK_KB_SYNC_ENABLED``):
    unset or empty resolves to enabled; only the literal ``"false"``
    (case-insensitive) disables. The CDK side threads
    ``config.scheduledRuns.enabled`` into this env var with the same
    empty-string-safe ternary, so an unset GitHub Actions variable can
    never silently turn the feature off.

    Note this flag is the *only* control on this surface. A ``scheduled-runs``
    RBAC capability once gated *who* could use it, but that gate 403'd in prod
    and was dropped; the routes are deliberately ungated now.
    """
    return os.environ.get("SCHEDULED_RUNS_ENABLED", "").strip().lower() != "false"


def proactive_runs_enabled() -> bool:
    """Whether schedules can be watchers, and personal runs keep a history.

    The quiet watcher (``docs/specs/quiet-watcher.md``): a schedule's ``mode``
    and ``modelId`` are accepted only while this is on; the scheduled-runs
    worker writes one ``SCHEDRUN#`` row per personal run; and
    ``/schedules/{id}/runs`` and ``/schedules/{id}/state`` are served.
    **Opt-in while the feature is in development** (CLAUDE.md "Feature
    flags"): only ``"true"`` (case-insensitive) enables it; unset or anything
    else, including the ``""`` an unset GitHub variable arrives as, is off.
    CDK sets it on app-api and both scheduled-runs Lambdas from
    ``config.proactiveRuns.enabled``.

    A feature switch once finished, not a rollout switch: a watcher runs on
    a timer and spends model tokens on every run, which a deployment may
    reasonably not want.
    """
    return os.environ.get("PROACTIVE_RUNS_ENABLED", "").strip().lower() == "true"


def watch_triage_enabled() -> bool:
    """Whether a quiet watcher's full runs leave a probe for the triage stage.

    ``docs/specs/quiet-watcher-triage.md`` §8. While on, a headless watch run
    on the AgentCore Runtime registers ``WatchProbeRecorder`` and streams one
    ``watch_probe`` frame, and the scheduled-runs worker stores the probe,
    ``fingerprintVersion``, ``probeRunId``, ``lastFullRunAt`` and ``wakeAt`` on
    the watcher's ``SCHEDSTATE#`` row. PR T.1 only records: a run's outcome is
    the same either way. **Opt-in while in development**: only ``"true"``
    enables it; an unset GitHub variable arrives as ``""`` and is off. It needs
    ``PROACTIVE_RUNS_ENABLED`` too, here as in CDK, which writes the variable
    on the worker always and on the Runtime only while both are on.

    A **feature switch** once finished: it trades an audited, bounded recall
    risk for cost, which a deployment may reasonably not want.
    """
    if os.environ.get("WATCH_TRIAGE_ENABLED", "").strip().lower() != "true":
        return False
    return proactive_runs_enabled()


def standing_threads_enabled() -> bool:
    """Whether a user's watch schedules can post into one ongoing thread.

    ``docs/specs/chief-of-staff-thread.md``. While on, app-api serves ``/threads`` and
    accepts a watch schedule's ``postToThread``, the sidebar leaves out a run conversation
    that posted to a thread, and the scheduled-runs worker posts a notifying run into the
    owner's thread. **Opt-in while in development**: only ``"true"`` enables it; an unset
    GitHub variable arrives as ``""`` and is off. It needs ``PROACTIVE_RUNS_ENABLED`` too,
    here as in CDK (``standingThreadsOn``), which writes the variable on app-api and the
    worker. The Runtime has no copy: it acts only on rows the flagged writers create.

    A **feature switch** once finished: it is a product choice that changes what a user sees.
    """
    if os.environ.get("STANDING_THREADS_ENABLED", "").strip().lower() != "true":
        return False
    return proactive_runs_enabled()



def personal_assistants_enabled() -> bool:
    """Whether personal assistants are on: admin blueprints and, from PA.2, each user's copy.

    ``docs/specs/personal-assistants.md`` §11. PA.1 gates app-api's
    ``/admin/personal-assistants`` routes, which 404 after authentication while off.
    **Opt-in while in development**: only ``"true"`` enables it; an unset GitHub
    variable arrives as ``""`` and is off. True only while standing threads are on
    (``standing_threads_enabled``), here as in CDK (``personalAssistantsOn``), since
    the assistant's whole surface is the thread.

    **No Runtime copy**: the Runtime will branch on the Agent record (``kind:
    "personal"``), which only the flagged writer creates, so the flag spends none of
    the V2 environment budget. The scheduled-runs worker gets a copy with PA.2, the
    first PR in which it reads one (version adoption, §4.3).

    A **feature switch** once finished: it costs money per user and is a product choice.
    """
    if os.environ.get("PERSONAL_ASSISTANTS_ENABLED", "").strip().lower() != "true":
        return False
    return standing_threads_enabled()


def standing_thread_tasks_enabled() -> bool:
    """Task cards in a standing thread (chief-of-staff-thread.md §9): standing threads **and** handoffs.

    No flag of its own: task cards are part of the in-development standing threads and are built
    from handoffs, so both must be on. Read by app-api (the Run route) and the scheduled-runs
    worker (writing cards, running tasks). The Runtime's half acts only on a ``run_mode: "task"``
    request, which only this gate lets the worker send.
    """
    return standing_threads_enabled() and handoffs_enabled()

def memory_spaces_enabled() -> bool:
    """Whether the Memory Spaces feature is enabled for this environment.

    Covers the user-owned/shareable markdown "second brain" surface (F5):
    the app-api ``/memory/spaces`` CRUD, the runtime read/write tools, and
    the SPA Memory panel. **Defaults off** (the ``SKILLS_ENABLED`` pattern):
    set ``MEMORY_SPACES_ENABLED=true`` to turn it on. While off, the surfaces
    are unmounted / hidden but all data and code remain intact. The feature
    ships incrementally across several PRs, so it stays dark until complete.

    Note this flag gates *feature existence* per environment; *who* can use it
    will be an RBAC capability — two independent controls (mirroring
    ``scheduled_runs_enabled``).
    """
    return os.environ.get("MEMORY_SPACES_ENABLED", "false").lower() == "true"


def workspace_tools_enabled() -> bool:
    """Whether the workspace file tools are enabled for this environment.

    Covers the ``workspace_list`` / ``workspace_read`` / ``workspace_write``
    agent tools (the generic file surface over the user-files store — see
    ``docs/specs/session-workspace-tools.md``). **Default ON with a kill
    switch** (house style, mirroring ``scheduled_runs_enabled``): unset or
    empty resolves to enabled; only the literal ``"false"``
    (case-insensitive) disables.

    Note this flag gates *feature existence* per environment; *who* may use
    the tools is the ``workspace_files`` catalog entry granted via roles —
    two independent controls.
    """
    return os.environ.get("WORKSPACE_TOOLS_ENABLED", "").strip().lower() != "false"


def document_read_enabled() -> bool:
    """Whether the ``document_read`` agent tool is injected for sessions that
    carry a readable attachment (``docs/specs/document-context-offload.md``
    §4B). **Default ON with a kill switch** (house style): unset or empty
    resolves to enabled; only the literal ``"false"`` disables.

    This is the *only* control on the tool. It is deliberately not gated on
    RBAC or the tool picker: the governing capability is the user's own
    attachment, and the ``workspace_files`` catalog key is granted to no prod
    role, so an RBAC gate would ship the recovery path dark.
    """
    return os.environ.get("DOCUMENT_READ_ENABLED", "").strip().lower() != "false"


def attachment_tool_autoenable_enabled() -> bool:
    """Whether a turn that carries (or a session that holds) a spreadsheet
    attachment gets the Spreadsheet Analysis tools injected for that session
    even when the picker has them off, and one holding a PowerPoint deck gets
    ``create_powerpoint_presentation`` (which provisions the deck read tools)
    — gated on the caller's RBAC grant, so it enables, never grants. **Default ON with a kill switch** (house style):
    unset or empty resolves to enabled; only the literal ``"false"`` disables.

    Why: CSV/XLSX never go inline (the attachment planner sends them to their tools), and the
    analysis tools are opt-in in the picker, so on the default tool set an
    attached spreadsheet was a dead end — the model told the user to go find a
    sidebar toggle (docs/specs/load-test-assessment-2026-09.md §1 fix 5). The
    user's own attachment is the governing intent. Decks had the same dead end
    (no pptx document format, ``document_read`` refuses them, the PowerPoint
    toggle ships off) until the eval harness's attachment cases found it.
    """
    return os.environ.get("ATTACHMENT_TOOL_AUTOENABLE_ENABLED", "").strip().lower() != "false"


def admin_always_on_tools_enabled() -> bool:
    """Whether tools an admin flagged ``alwaysOn`` are unioned into every
    turn's effective toolset for the users whose roles grant them — gated on
    the caller's RBAC grant, so it enables, never grants. **Default ON with a
    kill switch** (house style): unset or empty resolves to enabled; only the
    literal ``"false"`` disables.

    Default-on is safe because the feature is **inert without catalog data**:
    with no tool flagged, the resolved set is empty and
    ``_with_auto_enabled_tools`` returns the caller's own list object
    unchanged (docs/specs/admin-always-on-tools.md §10). The switch exists for
    the case where tools have already been flagged and something is wrong — it
    reverts to the previous behaviour without an admin editing DynamoDB rows
    under pressure.

    Why: ``enabledByDefault`` is an initial condition, not a policy. The first
    time a user toggles a tool off, their stored preference overrides it
    forever — so a tool the organization depends on had no way to *stay* on.
    """
    return os.environ.get("ADMIN_ALWAYS_ON_TOOLS_ENABLED", "").strip().lower() != "false"


def agents_enabled() -> bool:
    """Whether the Agent Designer surface is enabled for this environment.

    Gates the ``/agents/*`` alias router (the governed Agent read/write surface over
    the evolved assistant store). **Default ON with a kill switch** (house style,
    mirroring ``scheduled_runs_enabled``): unset or empty resolves to enabled; only
    the literal ``"false"`` (case-insensitive) disables. The CDK side threads
    ``config.agents.enabled`` into this env var with the same empty-string-safe
    ternary, so an unset GitHub Actions variable can never silently turn it off. The
    Agent Designer shipped across several PRs (contract → surface → resolution →
    Designer UI → binding reflection); now complete, it defaults on.

    Gates *feature existence* per environment; *who* may use a specific agent is the
    identity-based access check already enforced by the assistant service. This flag is
    now the **only** control on the surface: the SPA nav was preview-gated to system
    admins until the marketplace went GA, and that condition came off with D14 (the nav
    entry is gated on this flag alone). See ``agent_marketplace_enabled`` for why there
    is no RBAC capability on this axis.

    ⚠️ **The kill switch's meaning changed in Designer Phase 5.** While the SPA shipped
    both nouns, turning this off degraded gracefully: the Agents nav disappeared and the
    Assistants editor was still there. Phase 5 retired that editor and redirected
    ``/assistants*`` onto the Agent surface, so there is nothing left to fall back to —
    off now means *no authoring surface at all*, not *the previous one*. Treat it as an
    outage switch, not a feature toggle. (The records are untouched either way; the
    routes and the SPA pages are what disappear.)
    """
    return os.environ.get("AGENTS_API_ENABLED", "").strip().lower() != "false"


def agent_marketplace_enabled() -> bool:
    """Whether the Agent Marketplace surface is enabled for this environment.

    Covers the listing lifecycle (submit / review / takedown), publisher profiles, and
    the admin Review queue + Listings pages. **Default ON with a kill switch** (house
    style, mirroring ``agents_enabled``): unset or empty resolves to enabled; only the
    literal ``"false"`` (case-insensitive) disables. The CDK side threads
    ``config.agentMarketplace.enabled`` into this env var with the same empty-string-safe
    ternary, so an unset GitHub Actions variable can never silently turn it off.

    App-api only. The marketplace adds no inference-api routes — publication is a
    catalog concern, and the inference API stays inference-only.

    **This flag is the only lever, and the store is GA.** D14 originally paired it with an
    ``agent-marketplace`` RBAC *capability* that would 404 the routes for ungranted roles,
    "mirroring the ``skills`` gate from Skills v2 PR-5". That gate no longer exists — it was
    removed because a capability id cannot be granted from the admin roles UI (see
    ``skills_enabled`` above and ``AppRoleService.resolve_user_permissions``), so copying it
    would ship a gate nobody can open. D14 has since been revised to drop the capability
    outright rather than defer it: per-role rollout of a feature *surface* needs a grantable
    axis this codebase does not have, and inventing one is not in this epic's scope.

    The interim state it left behind was worse than either end state. One template condition
    (``@if (showAgents() && isAdmin())``) hid the nav entry while ``/agents/discover``,
    ``/agents/{id}``, the composer ``@``-mention menu and role-seeded pins were all reachable
    by any authenticated user — the only closed door was the one we controlled. The nav gate
    is now this flag alone.
    """
    return os.environ.get("AGENT_MARKETPLACE_ENABLED", "").strip().lower() != "false"


def mid_turn_steering_enabled() -> bool:
    """Whether a follow-up may be injected into a turn that is still running.

    Covers the lease-row steering inbox, the runtime ``SteeringHook`` that
    injects at each tool boundary, the app-api ``/sessions/{id}/steer``
    endpoint, and the ``steering_applied`` SSE event (see
    ``docs/specs/mid-turn-steering.md``). **Default ON with a kill switch**
    (house style, mirroring ``scheduled_runs_enabled``): unset or empty
    resolves to enabled; only the literal ``"false"`` (case-insensitive)
    disables.

    While off, the hook is still registered but returns immediately, the steer
    endpoint 404s, and the SPA never POSTs — leaving exactly PR #916's
    behaviour, where a follow-up typed mid-stream is queued in the composer
    and flushed on the turn's falling edge. That fallback is permanent, not
    transitional: a turn that calls no tools has no boundary to inject at.
    """
    return os.environ.get("MID_TURN_STEERING_ENABLED", "").strip().lower() != "false"


def announcements_enabled() -> bool:
    """Whether the feature-announcement system is enabled for this environment.

    Covers the admin authoring surface (``/admin/announcements``) today, and
    the user-facing ``GET /announcements`` + ack endpoint and the panel /
    banner / modal surfaces as those land. **Default ON with a kill switch**
    (house style, mirroring ``scheduled_runs_enabled``): unset or empty
    resolves to enabled; only the literal ``"false"`` (case-insensitive)
    disables.

    While off, the admin router is unmounted so the surface 404s; the data and
    code remain intact. There is no separate RBAC capability on this axis —
    *who* may author is the delegable ``admin.announcements`` scope, and *who
    sees* a published announcement is the announcement's own ``targetRoles``
    display filter (which is deliberately **not** an RBAC grant; see
    ``docs/specs/feature-announcements.md`` §D9).
    """
    return os.environ.get("ANNOUNCEMENTS_ENABLED", "").strip().lower() != "false"


def artifact_share_inbox_enabled() -> bool:
    """Whether a recipient can *discover* artifacts shared with them.

    Covers the ``GET /shared-artifacts`` inbox endpoint and, through it,
    the library page's "Shared with you" tab. **Default ON with a kill
    switch** (house style, mirroring ``announcements_enabled`` and
    ``scheduled_runs_enabled``): unset or empty resolves to enabled; only
    the literal ``"false"`` (case-insensitive) disables.

    It shipped the other way round — default off, opt-in — because the
    surface landed before the product decision about it did. That
    decision was made in 1.18.0 and the inbox went live; carrying an
    opt-in default past it would mean every institution forking this
    repo silently loses a finished feature, and has to discover a
    variable to get it back. Default-on is the right answer for a fork,
    and ``"false"`` still turns it off for anyone who wants it dark.

    Note the empty-string case is load-bearing in the *opposite*
    direction now: an unset GitHub Actions variable forwards ``""``,
    which under this flag means **on**. That is deliberate — a fork that
    never sets the variable is exactly who this default is for.

    ############################################################
    # This flag gates the READ ONLY. The recipient fan-out rows the
    # inbox reads are written UNCONDITIONALLY, by every share write,
    # whether or not this is on.
    #
    # That asymmetry is the whole point. If the writes were gated too,
    # turning this on would expose an inbox missing every share created
    # while it was off — a wrong answer rather than an empty one, and
    # one nobody can see is wrong. Writing the pointer rows regardless
    # costs one small row per recipient and makes the flip complete and
    # instant, with no backfill to sequence.
    #
    # So: do not "optimise" the write path by wrapping it in this flag.
    ############################################################
    """
    return (
        os.environ.get("ARTIFACT_SHARE_INBOX_ENABLED", "").strip().lower()
        != "false"
    )


def agent_status_enabled() -> bool:
    """Whether the agent narrates what it is doing while a turn streams.

    Covers the runtime ``AgentStatusHook`` (model-call and tool-call
    boundaries), the ``agent_status`` SSE event the stream coordinator drains
    from it, and the SPA's live status line + per-tool durations. **Default ON
    with a kill switch** (house style, mirroring ``mid_turn_steering_enabled``):
    unset or empty resolves to enabled; only the literal ``"false"``
    (case-insensitive) disables.

    While off the hook is still registered but every callback returns
    immediately and the drain yields nothing, leaving the loading indicator on
    its cycling phrases and tool rows with no duration — exactly the
    pre-feature behaviour.

    Costs nothing against the model: the hook observes boundaries the event
    loop already crosses and writes to an in-process list. Nothing it produces
    reaches the prompt, so the cacheable prefix is untouched.
    """
    return os.environ.get("AGENT_STATUS_ENABLED", "").strip().lower() != "false"


def tool_summaries_enabled() -> bool:
    """Whether tool batches get a model-generated one-line summary.

    Covers the Nova Micro summarizer that runs as a side-channel task at each
    tool boundary, the ``tool_group_summary`` SSE event, the ``TSUM#``
    persistence rows, and their replay on ``GET /messages``. **Default ON with
    a kill switch** (house style): unset or empty resolves to enabled; only the
    literal ``"false"`` (case-insensitive) disables.

    This flag gates the *model-generated* summary only. The SPA's deterministic
    per-tool formatters are client-side, cost nothing, and keep working with
    this off — turning the flag off degrades the rail from prose ("Found the
    Syllabus Acknowledgment assignment in BIO 101") to the formatter line
    ("Listed 4 assignments"), never to a bare tool name.

    Cost note (CLAUDE.md token-effectiveness tenet): the summarizer is a
    **side-channel**, structured exactly like ``session_title`` — its own
    Bedrock call on its own messages, concurrent with the agent stream. It
    never appends to the agent's conversation, so it adds nothing to the
    cacheable prefix and cannot cause a cache re-write. Its own spend is one
    bounded Nova Micro call per tool batch (inputs and results are truncated
    before they are sent), which is why it is affordable to leave on.
    """
    return os.environ.get("TOOL_SUMMARIES_ENABLED", "").strip().lower() != "false"


def cost_diagnostics_enabled() -> bool:
    """Whether the content-free behavioral counters are written at turn end.

    Covers the ``ToolCensusHook`` tally (tool name → calls/errors per model
    call, persisted as ``toolCalls`` on the call's ``C#`` cost row), the
    ``toolCallCount`` / ``toolErrorCount`` session rollups, and the
    ``compactionCount`` session counter. These are what the admin session
    profile reads to say *what the user was doing* without reading the
    conversation. **Default ON with a kill switch** (house style): unset or
    empty resolves to enabled; only the literal ``"false"`` disables.

    Read-side surfaces (``GET /admin/costs/.../profile``) are not gated —
    they tolerate the attributes' absence and report "not tracked", which is
    exactly what an environment with this switched off should see.

    Cost note (CLAUDE.md token-effectiveness tenet): every write here is
    additive to rows the turn already writes (one extra attribute on the
    ``C#`` put, two ``ADD`` terms on the existing session-aggregate
    ``UpdateItem``, one ``ADD`` on the existing compaction-state update).
    Nothing reaches the prompt; the cacheable prefix is untouched.
    """
    return os.environ.get("COST_DIAGNOSTICS_ENABLED", "").strip().lower() != "false"


def ask_user_question_enabled() -> bool:
    """Whether the agent can pause a turn to ask the user structured questions.

    Covers the ``ask_user_question`` built-in tool, its Strands interrupt, the
    ``user_question_required`` SSE event and the ``user_question``
    ``PendingInterrupt`` breadcrumb. **Default ON with a kill switch** (house
    style): unset or empty resolves to enabled; only the literal ``"false"``
    (case-insensitive) disables.

    While off the tool is never registered, so it never reaches ``toolConfig``
    and the model cannot call it; the agent falls back to asking in prose,
    which is what it did before this shipped. The tool also re-checks the flag
    at call time so a registry built before a flip cannot pause a turn behind
    a prompt no client is listening for.

    Cost note (CLAUDE.md token-effectiveness tenet): flipping this flag changes
    ``toolConfig`` and therefore re-writes the cacheable prefix once per
    session in flight at the time — the ordinary cost of a deploy-time tool
    change, not a per-turn one. Do **not** derive this flag from conversation
    state to "only offer questions sometimes": that would re-write the prefix
    every time it flipped.
    """
    return os.environ.get("ASK_USER_QUESTION_ENABLED", "").strip().lower() != "false"


def browser_takeover_enabled() -> bool:
    """Whether a turn can hand the browser to the user so they can sign in.

    Covers the ``request_user_login`` built-in tool, its Strands interrupt, the
    ``browser_login_required`` SSE event and the ``browser_login``
    ``PendingInterrupt`` breadcrumb. **Default ON with a kill switch** (house
    style, mirroring ``ask_user_question_enabled``): unset or empty resolves to
    enabled; only the literal ``"false"`` (case-insensitive) disables.

    While off the tool is never registered, so it never reaches ``toolConfig``
    and the model cannot pause a turn behind a prompt no client is listening
    for. The tool re-checks the flag at call time as well, so a registry built
    before a flip cannot strand a turn. Note this flag is a second gate, not
    the first: ``request_user_login`` is its own catalog entry, so a role that
    was never granted it never sees the tool regardless of the flag
    (``docs/specs/authenticated-web-assessment.md`` D1).

    Cost note (CLAUDE.md token-effectiveness tenet): flipping this changes
    ``toolConfig`` for granted users and therefore re-writes the cacheable
    prefix once per in-flight session — the ordinary cost of a deploy-time tool
    change. Do not derive it from conversation state.
    """
    return os.environ.get("BROWSER_TAKEOVER_ENABLED", "").strip().lower() != "false"


def browser_takeover_fit_enabled() -> bool:
    """Whether a sign-in takeover resizes the browser window to fit the panel.

    ``request_user_login`` sets the remote Chrome window to a sign-in size
    (768 wide) before handing it over, so the docked panel shows the page at
    1:1 instead of a 1280x800 window scaled to about half, and restores the
    agent's 1280x800 once the user hands it back
    (``docs/specs/authenticated-web-assessment.md``, "Sizing the handover").
    **Default ON with a kill switch**: unset or empty resolves to enabled;
    only the literal ``"false"`` (case-insensitive) disables.

    This is a **rollout switch**, not a feature switch: the change is meant to
    be invisible apart from the page being readable. While off the window is
    left at the agent's size and the event's ``viewport`` is 1280x800, exactly
    as before. Its known risk is the restore: if it failed the agent would go
    on browsing at 768 wide (a tablet layout, narrower screenshots), which is
    why the restore is logged.

    Retires on the default condition: shipped in a production release, then at
    least two weeks there with the switch never flipped, and a readout that no
    ``browser: could not restore the agent window`` warning appeared.

    Costs nothing against the model: the window size never reaches the prompt.
    """
    return os.environ.get("BROWSER_TAKEOVER_FIT_ENABLED", "").strip().lower() != "false"


def response_feedback_enabled() -> bool:
    """Whether users can thumb an assistant message up or down.

    Covers the ``PUT`` / ``DELETE /sessions/{id}/messages/{messageId}/feedback``
    routes, the ``feedback`` field merged into ``GET /sessions/{id}/messages``,
    and the ``thumbsUp`` / ``thumbsDown`` session rollups. **Default ON with a
    kill switch** (house style, mirroring ``cost_diagnostics_enabled``): unset
    or empty resolves to enabled; only the literal ``"false"`` (case-
    insensitive) disables. While off the write routes 404 and the read merge
    is skipped; rows already written stay in the table. Name and default per
    ``docs/specs/response-feedback.md`` §5.

    The signal is content-free by construction (a ±1, a timestamp and an
    optional reason *code* from a fixed enum — never free text), which is
    what lets it join the ``C#`` cost row's turn class on the admin session
    profile without the profile ever reading the conversation. See
    ``docs/specs/document-context-offload.md`` §5 row 7 / §6.1.
    """
    return os.environ.get("RESPONSE_FEEDBACK_ENABLED", "").strip().lower() != "false"


def inline_budget_by_reference_enabled() -> bool:
    """Whether an uploaded document that does not fit in a turn's combined
    inline budget goes by reference instead of being dropped.

    The attachment planner's ``legacy`` profile holds a turn's inline
    attachments to ``INLINE_ATTACHMENTS_MAX_TOTAL_BYTES`` first-fit and reads
    this as an input; with this on, a
    document-class *upload* it moves out becomes a ``ReferenceAttachment``
    (``over_budget=True``): its stored digest (or a ``status="ready"`` stub) in
    the user message and ``document_read`` to read it from the original, from the
    row the resolver already read. No preparation, no extra read before the
    first token. Images and direct ``files`` bytes have no reference path and
    are still dropped with the note.

    **Rollout switch, default ON** (house style): unset or empty resolves to
    enabled; only the literal ``"false"`` (case-insensitive) disables. Off, an
    over-budget document is dropped with the "combined size limit" note, as
    before. **Retires** after one production release plus two weeks there with
    the switch never flipped and the ``AttachmentReference`` count with
    ``reason = over_budget`` recorded (CLAUDE.md, "Feature switches stay;
    rollout switches retire").
    """
    return os.environ.get("INLINE_BUDGET_BY_REFERENCE_ENABLED", "").strip().lower() != "false"


def feedback_eval_sampling_enabled() -> bool:
    """Whether down-thumbed turns may be sent to AgentCore Evaluations.

    Covers ``POST /admin/feedback/evaluations/run`` (the offline batch that
    judges recent down-thumbs, response-feedback spec §11 PR-4). **Defaults
    OFF** (the ``FINE_TUNING_ENABLED``-style opt-in): set
    ``FEEDBACK_EVAL_SAMPLING_ENABLED=true`` to turn it on.

    Off by default on purpose, not by caution: the judge is an AWS-managed
    evaluator that reads the conversation's spans — the full system prompt
    and every user message of the sampled session. The evaluations spike
    (``docs/specs/agentcore-evaluations-spike-findings.md`` §2) says to make
    that decision explicitly per environment rather than let it happen as a
    side effect, and the feedback spec's §8 puts conversation content behind
    a scope. Flipping this flag is that decision. The read surfaces (the
    queue list, the profile's judged aggregates) are not gated — they show
    numbers only and tolerate the absence of any judged row.

    ⚠️ Turning this on is not enough by itself. The inference-api image
    redacts Strands' message content in telemetry
    (``OTEL_SEMCONV_STABILITY_OPT_IN`` in ``Dockerfile.inference-api``), so
    the judge would read ``[REDACTED]`` in place of every message. An
    environment that opts in must also override that variable on the
    AgentCore Runtime, e.g. ``gen_ai_unredacted_attributes=gen_ai.*``. That
    records every conversation in the runtime log group, not just the
    sampled ones.
    """
    return os.environ.get("FEEDBACK_EVAL_SAMPLING_ENABLED", "false").strip().lower() == "true"


def dictation_enabled() -> bool:
    """Whether the composer's Dictate button may transcribe speech.

    Covers app-api's ``POST /dictation/ticket`` and ``WS /dictation/stream``,
    the Amazon Transcribe Streaming proxy behind the composer's Dictate button.
    **Default ON with a kill switch** (house style, mirroring
    ``mid_turn_steering_enabled``): unset or empty resolves to enabled; only
    the literal ``"false"`` (case-insensitive) disables.

    While off both routes 404 (the socket closes before accept), and the SPA
    hides the Dictate button on the first 404 for the rest of the tab session.
    Nothing dictation produces reaches the model except the text the user
    chooses to send, so the flag has no prompt-cache or token surface.
    """
    return os.environ.get("DICTATION_ENABLED", "").strip().lower() != "false"


def platform_self_service_enabled() -> bool:
    """Whether the platform self-service account tools are injected on a turn.

    Covers the ``system`` account tools built per request and handed to the
    agent as ``extra_tools`` — the read-only pilot ``whoami`` / ``get_my_quota``
    / ``get_my_settings`` (``.kiro/specs/platform-self-service/``), and the
    confirmed-write tools as they land. **Defaults OFF** (the
    ``FINE_TUNING_ENABLED``-style opt-in): set
    ``PLATFORM_SELF_SERVICE_ENABLED=true`` to turn it on.

    Off by default on purpose, not by caution. These tools are injected on
    **every** turn for every authenticated user (they are platform plumbing,
    not a picker toggle), so while off a turn carries no self-service
    ``extra_tools`` and its agent-cache eligibility is exactly what it was
    before this feature — no per-turn cost, no prefix change. The tools close
    over only the invoking ``User`` (keyed by ``user_id`` in the agent cache
    key), so when on they are key-described and cacheable; identity is
    captured by closure, never taken as a model argument (the same pattern the
    six existing per-request tool families use, since the runtime does not
    populate Strands' ToolContext). See the spec's design doc.
    """
    return os.environ.get("PLATFORM_SELF_SERVICE_ENABLED", "false").strip().lower() == "true"


def meeting_tasks_enabled() -> bool:
    """Whether the meeting-transcripts-to-GitHub-issues tool families are built.

    Covers the Google Calendar (``google_calendar_meetings``), Zoom
    (``zoom_meeting_transcripts``) and GitHub (``github_issues_local``) tools built
    per request by ``_build_meeting_tools`` in the inference API
    (``agents/local_tools/meeting_tasks.py``,
    ``docs/specs/meeting-transcripts-to-github-issues.md``). **Opt-in while the
    feature is in development**: only ``"true"`` (case-insensitive) enables it;
    unset, empty or anything else is off. AgentCore Runtime only; CDK sets it
    there, and only while on. No SPA switch: the tools surface through the
    existing tool picker and connector consent flow.

    It ANDs with RBAC: each family's catalog row is seeded
    ``enabledByDefault: false`` and not public, so on by default would still
    grant nobody anything until a role is granted the tool and an admin binds
    the row to a connector. Off, the tools are never built, so their specs
    never reach ``toolConfig`` and no catalog read is made for them.
    """
    return os.environ.get("MEETING_TASKS_ENABLED", "").strip().lower() == "true"


def projects_enabled() -> bool:
    """Whether Shared Projects exist in this environment.

    Covers app-api's ``/projects`` surface and the project harness everywhere it
    is reachable (``docs/specs/shared-projects.md``). **Default ON with a kill
    switch**: unset or empty resolves to enabled; only the literal ``"false"``
    (case-insensitive) disables. A **feature switch**: Projects is a product
    surface a deployment may not want. CDK sets it on app-api and the AgentCore
    Runtime from ``config.projects.enabled``. The SPA's matching switch is
    ``features.projects`` in ``frontend/ai.client/src/environments``.

    While off the routes 404 after authentication (the auth sweep requires a
    401 first), the harness refuses everyone, and existing rows are left untouched.
    """
    return os.environ.get("PROJECTS_ENABLED", "").strip().lower() != "false"


def client_turn_timing_enabled() -> bool:
    """Whether app-api records the SPA's own time-to-first-token for each turn.

    ``POST /telemetry/turn-timing`` (``apis/app_api/telemetry/routes.py``) takes
    the browser's send-to-first-token measurement and writes it as EMF into
    ``AgentCoreStack/TurnLatency``. It is the only metric that covers the whole
    wait a user sees: the browser, the app-api hop, Runtime routing and session
    start, which the server-side ``FirstTokenMs`` (handler entry onward) cannot
    see (``docs/specs/turn-path-ttft.md`` §6). **Default ON with a kill
    switch**: unset or empty resolves to enabled; only the literal ``"false"``
    (case-insensitive) disables; while off the route 404s after
    authentication. CDK sets it on app-api from
    ``config.clientTurnTiming.enabled``. The SPA's matching switch is
    ``features.clientTurnTiming``.

    A **feature switch**: it is observability a deployment may not want (a
    handful of custom metrics, one small log line per turn). It records timings
    and a model id, never message content, user ids or session ids.
    """
    return os.environ.get("CLIENT_TURN_TIMING_ENABLED", "").strip().lower() != "false"


def handoffs_enabled() -> bool:
    """Whether a mid-thread ``@``-mention hands off with context instead of sending at once.

    ``docs/specs/agent-handoffs-and-consults.md`` Phase 0. Gates app-api's
    ``/sessions/{id}/handoffs`` routes (404 after authentication while off),
    and, from PR-0.2, the Runtime's acceptance of ``handoff_context`` and
    ``deliveries`` on a turn, which a flag-off server ignores with a warning
    rather than refusing, so a stale SPA never bricks a thread. **Opt-in while
    the feature is in development** (CLAUDE.md "Feature flags"): only
    ``"true"`` (case-insensitive) enables it; unset or anything else is off.
    CDK sets it on app-api from ``config.handoffs.enabled``. The SPA's matching
    switch will be ``features.handoffs``.

    A **feature switch** once finished: off is today's immediate handoff into
    a new conversation, which is a product choice a deployment may keep.
    """
    return os.environ.get("HANDOFFS_ENABLED", "").strip().lower() == "true"


def handoff_brief_enabled() -> bool:
    """Whether a handoff's context card is a brief the source's own model writes.

    ``docs/specs/agent-handoffs-and-consults.md`` §4.5.1. While on, the Runtime
    answers a ``handoff_brief`` invocation by re-sending the source
    conversation's last request plus one instruction, so the history reads from
    the source's prompt cache; while off, that invocation answers with a
    ``flag_off`` fallback and the card stays the PR-0.1 excerpt. Meaningless
    without ``HANDOFFS_ENABLED``, so both must be on. **Opt-in while in
    development**: only ``"true"`` enables it. CDK writes it to the Runtime only
    while on, so the default spends none of the V2 environment budget.

    A **feature switch** once finished: it spends model tokens on every handoff,
    which a deployment may decline.
    """
    return handoffs_enabled() and os.environ.get("HANDOFF_BRIEF_ENABLED", "").strip().lower() == "true"


def handoff_suggestions_enabled() -> bool:
    """Whether the model may offer a handoff chip with ``suggest_handoff``.

    ``docs/specs/agent-handoffs-and-consults.md`` §4.4 (Phase 0c). While on, a
    turn whose tools include the ``suggest_handoff`` catalog id gets the tool,
    which writes a ``suggested`` ``HANDOFF#`` row and queues a
    ``handoff_suggested`` event; the turn continues. While off the tool is never
    built, so ``toolConfig`` is unchanged. Meaningless without
    ``HANDOFFS_ENABLED``, so both must be on. The catalog row is seeded
    ``enabledByDefault: false``, so nobody gets the tool until a role grants it
    and the user turns it on. **Opt-in while in development**: only ``"true"``
    enables it. AgentCore Runtime only, written there only while on.

    A **feature switch** once finished: a chip-happy model is worse than none,
    so whether to offer suggestions is a deployment's product choice.
    """
    return handoffs_enabled() and os.environ.get("HANDOFF_SUGGESTIONS_ENABLED", "").strip().lower() == "true"


def workflow_runs_enabled() -> bool:
    """Whether several Agents can be handed work from one review sheet, approved once.

    ``docs/specs/workflow-runs.md`` §13 (step 1). Gates app-api's
    ``/sessions/{id}/workflow-runs`` routes (404 after authentication while
    off) and the ``workflowRuns`` replay on ``GET /messages``. A step is an
    ordinary handoff turn, so the Runtime needs no copy. Meaningless without
    ``HANDOFFS_ENABLED``, so both must be on. **Opt-in while in development**:
    only ``"true"`` enables it; an unset GitHub variable arrives as ``""`` and
    is off. CDK sets it on app-api from ``config.workflowRuns.enabled``. The
    SPA's matching switch is ``features.workflowRuns``.

    A **feature switch** once finished: it multiplies what one click can
    spend, which a deployment may decline.
    """
    return handoffs_enabled() and os.environ.get("WORKFLOW_RUNS_ENABLED", "").strip().lower() == "true"


def workflows_enabled() -> bool:
    """Whether a user can save, read and edit workflows: a run's shape, kept to start again.

    ``docs/specs/workflow-designer.md`` §13. Gates app-api's ``/workflows``
    routes (404 after authentication while off). A workflow is a
    ``references/workflow.<name>.md`` file in a skill, and the check that such a
    file parses runs on every skill-file write whether or not this is on. A
    saved workflow runs as a workflow run, so this needs
    ``WORKFLOW_RUNS_ENABLED`` (and so ``HANDOFFS_ENABLED``) too. **Opt-in while
    in development**: only ``"true"`` enables it; an unset GitHub variable
    arrives as ``""`` and is off. CDK sets it on app-api from
    ``config.workflows.enabled``; the Runtime needs no copy. The SPA's matching
    switch is ``features.workflows``.

    The spec recommends folding it into ``WORKFLOW_RUNS_ENABLED`` once finished
    rather than keeping a second permanent switch (§13, open question 5).
    """
    return workflow_runs_enabled() and os.environ.get("WORKFLOWS_ENABLED", "").strip().lower() == "true"


def prompt_steps_enabled() -> bool:
    """Whether a saved workflow's prompt steps can run: one model call each, no Agent.

    ``docs/specs/workflow-designer.md`` §21. On app-api, run create accepts a
    workflow's prompt steps and opens a ``kind=prompt`` step row for each
    (refused as a sheet blocker while off); on the AgentCore Runtime, a
    ``workflow_prompt`` invocation runs them. **Opt-in while in development**:
    only ``"true"`` enables it; an unset GitHub variable arrives as ``""`` and
    is off. It needs ``WORKFLOWS_ENABLED`` (and so runs and handoffs) too.

    CDK writes ``PROMPT_STEPS_ENABLED`` on both services only while the whole
    chain is on (``promptStepsOn`` in ``infrastructure/lib/config.ts``). app-api
    also has ``WORKFLOWS_ENABLED``, so there this needs ``workflows_enabled()``.
    The Runtime has no copy of the workflow flags and gets none (it is near its
    50-variable cap), so where ``WORKFLOWS_ENABLED`` is absent from the
    environment this variable carries the chain by itself, behind
    ``HANDOFFS_ENABLED``. The SPA's matching switch is ``features.promptSteps``.

    A **feature switch** once finished: each step is a model call a run makes
    with no Agent's governance around it, which a deployment may decline.
    """
    if os.environ.get("PROMPT_STEPS_ENABLED", "").strip().lower() != "true":
        return False
    if "WORKFLOWS_ENABLED" in os.environ:
        return workflows_enabled()
    return handoffs_enabled()


def checklist_steps_enabled() -> bool:
    """Whether a saved workflow's checklist steps can run: named field sets over the run's files.

    ``docs/specs/workflow-designer.md`` §22. A checklist step runs one model call per field set,
    on the prompt-step invocation (§21), and returns typed values with quotes and
    ``source_provenance`` states. On app-api, run create accepts a workflow's checklist steps and
    opens a ``kind=checklist`` step row for each (refused as a sheet blocker while off); on the
    AgentCore Runtime, the ``workflow_prompt`` invocation runs them. **Opt-in while in
    development**: only ``"true"`` enables it; an unset GitHub variable arrives as ``""`` and is
    off. It runs on prompt steps' invocation, so it holds only while ``prompt_steps_enabled()``
    does, through the same chain (on app-api ``WORKFLOWS_ENABLED`` and its parents; on the Runtime,
    which has no workflow flags, ``PROMPT_STEPS_ENABLED`` behind ``HANDOFFS_ENABLED``).

    CDK writes ``CHECKLIST_STEPS_ENABLED`` on both services only while the whole chain is on
    (``checklistStepsOn`` in ``infrastructure/lib/config.ts``), so the Runtime's default spends none
    of the V2 environment budget. The SPA's matching switch is ``features.checklistSteps``.

    A **feature switch** once finished: each set is a model call a run makes with no Agent's
    governance around it, which a deployment may decline.
    """
    if os.environ.get("CHECKLIST_STEPS_ENABLED", "").strip().lower() != "true":
        return False
    return prompt_steps_enabled()


def agent_version_pinning_enabled() -> bool:
    """Whether a saved workflow's Agent step runs the Agent version its file records.

    ``docs/specs/workflow-designer.md`` §23. On app-api, the sheet judges each Agent step's
    recorded version by the pin rule (``apis.shared.assistants.version_pins``) and run create
    records the file's version on the run step and its ``HANDOFF#`` row; on the AgentCore Runtime,
    the step conversation's turns run that version for everyone, the Agent's owner included.
    **Opt-in while in development**: only ``"true"`` enables it; an unset GitHub variable arrives
    as ``""`` and is off. Off, everything is as before: a run records the Agent's current
    published version and runs it.

    CDK writes ``AGENT_VERSION_PINNING_ENABLED`` on app-api, and on the Runtime only while the
    whole chain is on (``agentVersionPinningOn`` in ``infrastructure/lib/config.ts``), so the
    Runtime's default spends none of the V2 environment budget. app-api also has
    ``WORKFLOWS_ENABLED``, so there this needs ``workflows_enabled()``; the Runtime has no copy
    of the workflow flags, so where ``WORKFLOWS_ENABLED`` is absent this variable carries the
    chain by itself, behind ``HANDOFFS_ENABLED`` (``prompt_steps_enabled``'s rule). The SPA's
    matching switch is ``features.agentVersionPinning``.

    A **feature switch** once finished: it decides whose review a workflow step runs under,
    which is a product choice a deployment may make differently.
    """
    if os.environ.get("AGENT_VERSION_PINNING_ENABLED", "").strip().lower() != "true":
        return False
    if "WORKFLOWS_ENABLED" in os.environ:
        return workflows_enabled()
    return handoffs_enabled()


def session_rewind_enabled() -> bool:
    """Whether a user can rewind a conversation to one of their earlier messages.

    ``docs/specs/conversation-rewind-and-fork.md`` §4. Gates app-api's
    ``POST /sessions/{id}/rewind`` (404 after authentication while off) and
    ``GET /messages``' span filtering, and on the AgentCore Runtime the
    restore-time filter and the head-of-turn in-place cut. **Default ON with a
    kill switch**: unset or empty resolves to enabled; only the literal
    ``"false"`` (case-insensitive) disables. A **feature switch**: it widens
    what users can do to a conversation's history. CDK sets it on app-api from
    ``config.sessionRewind.enabled`` and writes it to the Runtime only while
    off, so the default spends none of the V2 environment budget. The SPA's
    matching switch is ``features.sessionRewind``.

    Set it the same way on both services. A Runtime with it off ignores the
    spans app-api wrote, so the model would still see the turns the user
    rewound away.

    A rewound turn's facts may already be in AgentCore long-term memory
    (extraction runs about a minute after the turn), so the SPA's Rewind
    confirmation says so; the spans hide history, they do not unlearn it.
    """
    return os.environ.get("SESSION_REWIND_ENABLED", "").strip().lower() != "false"


def session_fork_enabled() -> bool:
    """Whether a user can fork a conversation from one of their earlier messages.

    ``docs/specs/conversation-rewind-and-fork.md`` §7. Gates app-api's
    ``POST /sessions/{id}/fork`` (404 after authentication while off) and, on
    the AgentCore Runtime, seeding a fork's first turn from its parent's live
    history so the shared prefix reads from the prompt cache. **Default ON
    with a kill switch**: unset or empty resolves to enabled; only the literal
    ``"false"`` (case-insensitive) disables. A **feature switch**: it widens
    what users can do. CDK sets it on app-api from ``config.sessionFork.enabled``
    and writes it to the Runtime only while off, so the default spends none of
    the V2 environment budget. The SPA's matching switch is
    ``features.sessionFork``.
    """
    return os.environ.get("SESSION_FORK_ENABLED", "").strip().lower() != "false"


def session_prewarm_enabled() -> bool:
    """Whether app-api warms a conversation's AgentCore Runtime session ahead of its first send.

    ``POST /chat/prewarm`` (``apis/app_api/chat/proxy_routes.py``) forwards a
    no-op ``warm`` invocation to ``/invocations`` with the conversation's
    affinity header, so the microVM the first real turn will use is restored
    (V2) or booted (V1) while the user is still reading or typing
    (``docs/specs/agentcore-runtime-v2.md`` §5a). **Opt-in while the feature is
    in development** (CLAUDE.md "Feature flags"): only ``"true"``
    (case-insensitive) enables it; while off the route 404s after
    authentication. CDK sets it on app-api from ``config.sessionPrewarm.enabled``.
    The SPA's matching switch is ``features.sessionPrewarm``.

    A **feature switch** once finished, not a rollout switch: it spends Runtime
    session time on conversations the user may never send, which is a cost a
    deployment may reasonably not want (cheap on V2, which reclaims idle
    memory; billed at peak memory on V1). The Runtime side needs no flag and no
    environment variable: the ``warm`` action is a no-op that returns before
    any work, so the app-api route is the whole gate.
    """
    return os.environ.get("SESSION_PREWARM_ENABLED", "").strip().lower() == "true"


def session_prewarm_prepare_enabled() -> bool:
    """Whether a prewarm may also build the turn's agent ahead of the send.

    With session prewarm on, ``POST /chat/prewarm`` may carry ``prepare: true``
    plus the selection the next send would carry (model, tools, skills and the
    like); app-api then forwards ``warm: true, prepare: true`` and that
    allowlisted selection, and the Runtime builds and caches the agent so the
    send finds it warm (``docs/specs/turn-path-ttft.md``). **App-api only**:
    the Runtime has no copy of this flag, the request field is its trigger and
    app-api is the gate, so the default spends none of the V2 environment
    budget.

    **In development, default off**: only ``"true"`` (case-insensitive,
    stripped) enables it; unset or ``""`` is off. It is on only while
    ``session_prewarm_enabled()`` is also on, since a prepare is a warm that
    does more. Once finished it becomes a rollout switch (the change is meant
    to be invisible to the user): retire it once it has shipped in a production
    release and then sat there two weeks never flipped, with the prepare
    readout recorded (``docs/specs/turn-path-ttft.md``).
    """
    if not session_prewarm_enabled():
        return False
    return os.environ.get("SESSION_PREWARM_PREPARE_ENABLED", "").strip().lower() == "true"


def session_prewarm_prepare_holdout_percent() -> int:
    """Percent of conversations whose prewarm prepare is withheld, for the A/B readout.

    Env ``SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT``: an integer clamped to
    0..100; unset, empty or unparseable is 0. App-api only. An experiment knob,
    not a flag: 0 means every prepare is treated (``apis/shared/sessions/prepare_arm.py``
    names the arm from the conversation id). It exists for the prepare readout
    and goes away with the rollout switch (``session_prewarm_prepare_enabled``).
    """
    raw = os.environ.get("SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT", "").strip()
    try:
        value = int(raw)
    except ValueError:
        return 0
    return max(0, min(100, value))


def quota_requests_enabled() -> bool:
    """Whether users can request more quota and admins can grant extensions.

    ``docs/specs/quota-requests-and-extensions.md``. Gates app-api's
    ``/quota/*`` user routes and the ``/admin/quota-requests`` and
    ``/admin/quota-extensions`` admin routes, which 404 after authentication
    while off. **Opt-in while the feature is in development** (CLAUDE.md
    "Feature flags"): only ``"true"`` (case-insensitive) enables it, so an
    unset GitHub variable (``""``) is off. CDK sets it on app-api from
    ``config.quotaRequests.enabled``. The SPA's matching switch will be
    ``features.quotaRequests``.

    **app-api only.** The Runtime gets no variable: quota resolution reads
    extensions wherever it runs, exactly as direct user grants are read, so
    turning this off stops new extensions without revoking existing ones and
    spends none of the Runtime's V2 environment budget.

    A **feature switch** once finished: whether users may ask for more is a
    product and budget choice a deployment may reasonably not want.
    """
    return os.environ.get("QUOTA_REQUESTS_ENABLED", "").strip().lower() == "true"


def compaction_settings_enabled() -> bool:
    """Whether admins set the default compaction level and users pick their own.

    ``docs/specs/compaction-threshold-settings.md``. Gates app-api's
    ``/admin/compaction`` routes, which 404 after authentication while off, and
    ``resolve_compaction_config``, which returns the deployment's own numbers
    without a read. **Opt-in while the feature is in development** (CLAUDE.md
    "Feature flags"): only ``"true"`` (case-insensitive) enables it, so an unset
    GitHub variable (``""``) is off. CDK sets it from
    ``config.compactionSettings.enabled``, on app-api always and on the Runtime
    only while on. The SPA's matching switch will be
    ``features.compactionSettings``.

    A **feature switch** once finished: letting users keep more context changes
    what a deployment spends.
    """
    return os.environ.get("COMPACTION_SETTINGS_ENABLED", "").strip().lower() == "true"


def aws_limits_enabled() -> bool:
    """Whether the AWS Limits admin page (Service Quotas monitoring) is served.

    GitHub issue #12. Gates app-api's ``/admin/aws-limits`` routes, which 404
    after authentication while off. The page lists the account's applied AWS
    quotas for the services this stack uses, with usage where AWS publishes a
    usage metric, and lets an admin request an increase through Service Quotas.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it, so an unset GitHub variable
    (``""``) is off. CDK sets it on app-api from ``config.awsLimits.enabled``,
    and grants the Service Quotas permissions only while it is on. The SPA's
    matching switch is ``features.awsLimits``.

    **app-api only.** The Runtime never reads quotas, so it gets no variable.

    A **feature switch** once finished: whether app admins may raise AWS
    account quotas from the app is a deployment's choice.
    """
    return os.environ.get("AWS_LIMITS_ENABLED", "").strip().lower() == "true"


def organize_lists_enabled() -> bool:
    """Whether members can hide and reorder items on the Agents and Projects pages.

    ``docs/specs/agent-project-organization.md``. Gates app-api's
    ``/users/me/arrangements/{surface}`` routes, which 404 after authentication
    while off. An arrangement is a personal view preference (sort, custom order,
    hidden ids); it never changes access.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it, so an unset GitHub variable
    (``""``) is off. CDK sets it on app-api from ``config.organizeLists.enabled``.
    The SPA's matching switch will be ``features.organizeLists``.

    **app-api only.** Nothing on the turn path reads an arrangement, so the
    Runtime gets no variable.
    """
    return os.environ.get("ORGANIZE_LISTS_ENABLED", "").strip().lower() == "true"


def user_grants_enabled() -> bool:
    """Whether the admin surface for direct user grants is mounted on app-api.

    A direct grant (``apis.shared.rbac.models.UserGrant``) hands tools, models
    and skills to one user beside their roles. **Default ON with a kill
    switch**: unset or empty resolves to enabled; only the literal ``"false"``
    (case-insensitive) disables. A **feature switch**: it is an access-control
    surface a deployment may want to keep to roles alone. CDK sets it on
    app-api from ``config.userGrants.enabled``. The SPA's matching switch is
    ``features.userGrants``.

    **This gates the write surface only.** Permission resolution reads a
    user's grant row wherever it runs — app-api and the AgentCore Runtime —
    without consulting this flag, for two reasons. The Runtime is at its
    environment-variable cap (and Runtime V2 caps the whole payload), so a
    second copy of the switch there would cost a slot the turn path needs
    more. And an absent row *is* the off state: a grant can only exist where
    an admin wrote one through these routes. Turning the flag off therefore
    stops new grants and edits but does not revoke what was granted — delete
    the grant to revoke it.
    """
    return os.environ.get("USER_GRANTS_ENABLED", "").strip().lower() != "false"


def conversation_index_enabled() -> bool:
    """Whether finished turns are written to the conversation archive.

    The write path of conversation search (``docs/specs/conversation-search.md``
    §4): the runtime's fire-and-forget put of each turn's user and assistant
    text after ``done``, and app-api's put of each copied turn when a shared
    conversation is forked. **Opt-in while the feature is in development**
    (CLAUDE.md "Feature flags"): only ``"true"`` (case-insensitive) enables it;
    unset or anything else is off. CDK sets it on app-api and the AgentCore
    Runtime from ``config.conversationIndex.enabled``.

    A feature switch, not a rollout switch: a deployment may legitimately not
    want a second copy of its transcripts. It gates writes only. Deleting a
    session's archived turns does not consult it, so a deployment that turns
    indexing off can still remove what it already wrote.
    """
    return os.environ.get("CONVERSATION_INDEX_ENABLED", "").strip().lower() == "true"


def conversation_search_enabled() -> bool:
    """Whether ``GET /sessions/search`` is served.

    The read path of conversation search (``docs/specs/conversation-search.md``
    §5): a lexical leg over the user's own session rows and a text leg over the
    shared ``conversations`` knowledge base. **Default ON with a kill switch**
    (CLAUDE.md "Feature flags"): unset or empty resolves to enabled; only the
    literal ``"false"`` (case-insensitive) disables it, and then the route
    404s. CDK sets it on app-api from ``config.conversationSearch.enabled``; the
    SPA's ``features.conversationSearch`` decides whether the modal is offered.

    A feature switch, not a rollout switch: a deployment may not want search at
    all. It is separate from :func:`conversation_index_enabled`, which stays
    opt-in because it keeps a second copy of every transcript and spends
    knowledge-base calls. With the index off and this on, the text leg is never
    called and search is title and opening-prompt matches only, at no
    knowledge-base cost. Rows written before ``titleLower`` existed match only
    once ``backend/scripts/backfill_session_search_attributes.py`` has run.
    """
    return os.environ.get("CONVERSATION_SEARCH_ENABLED", "").strip().lower() != "false"


def conversation_retention_prunes_sessions() -> bool:
    """Whether the retention setting also removes session rows.

    ``docs/specs/conversation-search.md`` §3: once a conversation's last turn is
    older than ``CONVERSATION_RETENTION_DAYS``, every copy of its content has
    expired, and the daily pruner deletes the row too (through the same cascade
    as a user's delete) so it leaves the sidebar instead of opening empty.
    **Default ON with a kill switch**: unset or empty is on, only the literal
    ``"false"`` (case-insensitive) turns it off. A feature switch, permanent: a
    deployment may prefer title-only shells to deletions.

    On is not the same as deleting. The pruner reports what it would delete and
    deletes nothing until :func:`conversation_retention_prune_armed` is set in
    that environment, and even then not before a dry run has been recorded
    there. Off, the pruner does not run its scan at all.
    """
    return os.environ.get("CONVERSATION_RETENTION_PRUNES_SESSIONS", "").strip().lower() != "false"


def conversation_retention_prune_armed() -> bool:
    """Whether the retention pruner may delete session rows, rather than only report.

    **Opt-in per environment, default off**, like ``MANAGED_KB_RECONCILER_ARMED``:
    the pruner deletes rows users can see, so every environment starts with
    report-only runs whose counts can be checked against real data first. Only
    an affirmative value arms it (``1``/``true``/``yes``/``on``); unset, empty and
    anything else are off, because an unset GitHub variable arrives as ``""``.
    """
    return os.environ.get("CONVERSATION_RETENTION_PRUNE_ARMED", "").strip().lower() in {"1", "true", "yes", "on"}


def compaction_summary_extract_enabled() -> bool:
    """Whether a compaction cut pins verbatim facts ahead of its summary.

    Extract-then-compress (``agents/main_agent/session/compaction_summary.py``):
    one extraction call copies standing instructions, decisions, identifiers
    and changed values verbatim into a pinned block, then the narrative is
    compressed into the rest of the budget; the two calls run concurrently.
    **Default ON with a kill switch** (house style, mirroring
    ``TOOL_SUMMARIES_ENABLED``): unset or empty resolves to enabled; only the
    literal ``"false"`` (case-insensitive) disables. Flipped from opt-in once
    the quality harness showed no loss against the full history and a forced
    cut on dev pinned and answered every planted fact (scoping doc
    ``2026-09-21-quality-veto-harness.md`` §9.2–9.3). There is no CDK entry
    and no SPA switch: a default-on flag needs no AgentCore Runtime env var
    slot, so setting ``=false`` in a deployed environment is an out-of-band
    Runtime update.

    Read once per session manager, through ``CompactionConfig.from_env``. It
    runs only when a cut advances the checkpoint, after the turn's final
    ``metadata`` event, so it adds nothing before the first token; the cut
    turn pays one extra side-channel call. The result is persisted verbatim,
    so the restore bytes stay stable. While off, the cut makes the single
    plain compression call. Needs ``AGENTCORE_MEMORY_COMPACTION_SUMMARY_MODEL_ENABLED`` on,
    and a summary model that can extract: Nova 2 Lite and Haiku 4.5 held
    every planted fact on the quality harness, Nova Micro 88%.
    """
    return os.environ.get("COMPACTION_SUMMARY_EXTRACT_ENABLED", "").strip().lower() != "false"


def agent_build_shared_session_enabled() -> bool:
    """Whether the agent build's SDK clients are built on one process-wide boto3 session.

    Three things on a first-turn build construct a fresh ``boto3.Session``
    and parse service models on it: the AgentCore Memory session manager
    (which builds a ``MemoryClient``, then a second session and clients that
    replace the first pair), ``_discover_strategy_ids``, and Strands'
    ``BedrockModel``. A fresh session re-parses every model it touches, and
    the parse is the cost. With this on, all three are handed the session
    from ``apis.shared.aws_clients.shared_boto_session``, which warm-up
    builds at container start together with its clients and the strategy
    ids, so the first turn finds them ready.

    **Default ON with a kill switch** (house style, mirroring
    ``agent_status_enabled``): unset or empty resolves to enabled; only the
    literal ``"false"`` (case-insensitive) disables. Off, every SDK builds its
    own session exactly as before, and warm-up skips the shared step.

    Measured on dev, 2026-09-30, 15 first turns per arm, interleaved, every
    turn a cold Runtime process (docs/specs/turn-latency-preamble.md PR-6):
    ``agent_build`` median 869ms → 372ms, time to first token at the client
    4211ms → 3564ms, and the two distributions did not overlap. Nothing
    reaches the prompt; the stamp on ``turn_prelude`` (``sharedSession``)
    is a property, never a dimension.
    """
    return os.environ.get("AGENT_BUILD_SHARED_SESSION_ENABLED", "").strip().lower() != "false"


def mcp_parallel_preflight_enabled() -> bool:
    """Whether external MCP servers are pre-flighted concurrently at agent build.

    Each external MCP server's client is started and its tools listed before
    the agent is built, and that handshake blocks its thread. Loaded one after
    another, two cold Lambda-URL servers cost 9.5s + 12s on a KB agent's first
    turn on dev (docs/specs/turn-path-ttft.md §5 P3). With this on, each
    pre-flight runs on its own worker thread and the build waits for the
    slowest, not the sum; clients are still returned in catalog order, so the
    tool order in ``toolConfig`` (the prompt-cache prefix) is unchanged.

    **Default ON with a kill switch** (house style): unset or empty resolves
    to enabled; only the literal ``"false"`` (case-insensitive) disables. Off,
    servers load one at a time on the build's loop, exactly as before. A build with a
    single external server always loads it inline.
    """
    return os.environ.get("MCP_PARALLEL_PREFLIGHT_ENABLED", "").strip().lower() != "false"


def kb_search_ahead_enabled() -> bool:
    """Whether an agent turn's knowledge-base search overlaps the agent build.

    The search used to be awaited in the route, before the stream opened, and
    the (deferred) agent build only started after it. The build reads neither
    the retrieved chunks nor the augmented message — only the stream does — so
    with this on the search starts where it always did and is awaited after
    the build, ahead of the citation frames. The augmented message and the
    citations are byte-identical either way; only when the round trip happens
    moves (docs/specs/turn-path-ttft.md §5 P3b).

    **Default ON with a kill switch** (house style): unset or empty resolves
    to enabled; only the literal ``"false"`` (case-insensitive) disables. Off,
    the search is awaited in the route, exactly as before.
    """
    return os.environ.get("KB_SEARCH_AHEAD_ENABLED", "").strip().lower() != "false"


def memory_retrieval_prefetch_enabled() -> bool:
    """Whether the long-term-memory lookup starts as soon as the user's message
    is added, overlapping the two Memory writes the SDK awaits first.

    On ``MessageAddedEvent`` the SDK awaits ``append_message`` and
    ``sync_agent`` (two ``CreateEvent`` calls) and only then runs the lookup —
    three network calls in series before the model is called, measured at
    450ms of a 1687ms warm first token on dev (docs/specs/turn-path-ttft.md
    P1b). With this on, ``TurnBasedSessionManager`` starts the lookup first and
    applies its result at the same point as before, so persisted and live
    message bytes are unchanged; only the round trip overlaps the writes.

    **Default ON with a kill switch** (house style): unset or empty resolves
    to enabled; only the literal ``"false"`` (case-insensitive) disables. Off,
    the lookup runs inline after the writes, exactly as before.
    """
    return os.environ.get("MEMORY_RETRIEVAL_PREFETCH_ENABLED", "").strip().lower() != "false"


def history_count_prefetch_enabled() -> bool:
    """Whether the per-turn history count runs off the critical path.

    Every turn counts the session's stored messages (a paginated
    ``ListEvents`` with payloads) to key its per-message metadata. Read at the
    head of the turn it cost ~62ms + 2.25ms per stored event before the model
    was called, ~390ms at 100+ events (docs/specs/turn-path-ttft.md §5 P4).
    With this on, the stream coordinator starts the read at the head of the
    turn and awaits it only where the index is used, counting messages created
    before the turn began so the number is the one the serial read gave.

    **Default ON with a kill switch** (house style): unset or empty resolves
    to enabled; only the literal ``"false"`` (case-insensitive) disables. Off,
    the count is read at the head of the turn, exactly as before.
    """
    return os.environ.get("HISTORY_COUNT_PREFETCH_ENABLED", "").strip().lower() != "false"


def inline_attachment_persist_enabled() -> bool:
    """Whether inline ``files`` bytes of a diverted class (spreadsheets, decks)
    are written to S3 and registered as session files before the turn runs.

    Covers ``apis.shared.files.inline_persist`` as called from the inference
    API's attachment phase. The SPA uploads first and sends ``file_upload_ids``,
    so this only ever fires for headless callers posting base64 ``files`` —
    without it their diverted attachments are dropped while the guidance note
    says the spreadsheet / PowerPoint tools can reach them. **Default ON with
    a kill switch** (house style): unset or empty resolves to enabled; only the
    literal ``"false"`` (case-insensitive) disables. Off, the pre-fix behaviour
    returns exactly: nothing is written and the note is unchanged.
    """
    return os.environ.get("INLINE_ATTACHMENT_PERSIST_ENABLED", "").strip().lower() != "false"


def converse_document_cap_enabled() -> bool:
    """Whether a Converse request is kept within Bedrock's five non-PDF documents.

    Covers ``apis.shared.models.document_cap``, installed by ``AgentFactory``
    on every Bedrock Converse model. A request over the limit has every
    non-PDF document after the fifth, in message order, sent as its text
    instead of failing with "You can't include more than 5 documents". A request
    within the limit is sent unchanged.

    **Rollout switch, default ON** (house style): unset or empty resolves to
    enabled; only the literal ``"false"`` (case-insensitive) disables. Off, an
    over-limit request is sent as before and Bedrock rejects it. Retires on the
    default condition: shipped in a production release, then two weeks there
    with the switch never flipped, and the ``document_cap:`` log line's count
    recorded as the readout.
    """
    return os.environ.get("CONVERSE_DOCUMENT_CAP_ENABLED", "").strip().lower() != "false"


def converse_documents_as_text_enabled() -> bool:
    """Whether a Converse request carries non-PDF attachments as text, not documents.

    Covers the ``as_text`` mode of ``apis.shared.models.document_cap``, the
    per-call projection ``AgentFactory`` installs on every Bedrock Converse
    model. On, every docx, txt, md, csv and html document block is sent as a
    text block the deployment rendered (``docx_markdown``, ``html_markdown``,
    UTF-8), the way Claude's own product treats files; PDFs stay native
    document blocks. There is then no five-document limit to reach. The stored
    conversation is unchanged: the user message keeps its document block, so
    the attachment card, restore, offload and the share and handoff views see
    what they always saw. The inference route renders a turn's new attachments
    in worker threads before the agent runs, so the parse stays off the event
    loop (``prerender_document_text``).

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it; unset arrives as ``""`` and
    is off. CDK sets it on the AgentCore Runtime only, and only while on, from
    ``config.converseDocumentsAsText.enabled``. No SPA switch: there is nothing
    to show.

    A **feature switch** once finished, not a rollout switch: whether Bedrock or
    the deployment renders a document is a choice a deployment may make either
    way. Turning it on or off takes a Runtime update, which replaces every
    container, so no warm conversation ever holds a prefix projected the other
    way.
    """
    return os.environ.get("CONVERSE_DOCUMENTS_AS_TEXT_ENABLED", "").strip().lower() == "true"


def source_provenance_enabled() -> bool:
    """Whether a cited passage is verified against the document it names
    (``docs/specs/source-provenance-verification.md``).

    On, a session that has a readable document also gets ``verify_sources``
    beside ``document_read``: the model names the value it is asserting and the
    passage it says supports it, and the backend answers two separate questions
    — is that passage in the document, and does the value actually appear in it
    — collapsing them into one of four states. The model is told only the state
    (a word per claim, so it can correct a ``quote_unsupported``); the quote,
    the locator and the method travel on the ``source_provenance`` SSE event and
    a ``SRCV#`` row, never on the message content blocks, because those are the
    cacheable prefix and a display string there is paid at model rates every
    later turn. Off, the tool is never built and nothing is emitted.

    **Default ON with a kill switch** (CLAUDE.md "Feature flags"): promoted
    after running in production from 1.36.0 (#1798). Only ``"false"``
    (case-insensitive) turns it off; unset or empty stays on. CDK sets it on
    app-api (which replays the rows on ``GET /messages``) and, only while off,
    on the AgentCore Runtime (which builds the tool, verifies and emits), so the
    default spends none of the V2 environment budget; both come from
    ``config.sourceProvenance.enabled``. The SPA's matching switch is
    ``features.sourceProvenance``.

    A **feature switch**, not a rollout switch, and therefore permanent: it adds
    a tool to ``toolConfig`` for sessions with a document, and it changes what
    the product asserts to a user about their own document — a judgement a
    deployment may reasonably decline. Nothing about it is meant to be
    invisible, so there is nothing for a rollout hedge to protect.
    """
    return os.environ.get("SOURCE_PROVENANCE_ENABLED", "").strip().lower() != "false"


def mcp_elicitation_enabled() -> bool:
    """Whether an MCP server may ask the user for input partway through a tool
    call (form elicitation, ``docs/specs/mcp-elicitation.md``).

    On, an external MCP server whose catalog row sets ``elicitationEnabled`` is
    told the client supports **form** elicitation, on 2026-07-28 connections
    only (never URL mode, never the legacy handshake). When the server answers a
    ``tools/call`` with an ``InputRequiredResult``, the turn pauses on an
    interrupt, the SPA shows the server's form (``mcp_elicitation_required``),
    and on resume the call is replayed with the user's answer. Nothing reaches
    the system prompt, ``toolConfig`` or history beyond the server's own result.
    Off, no elicitation callback is passed, the client's capabilities are
    byte-identical to before, and the middleware is never registered.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it; unset arrives as ``""`` and
    is off. CDK sets it on the AgentCore Runtime (written only while on) and on
    app-api from ``config.mcpElicitation.enabled``. The SPA's matching switch is
    ``features.mcpElicitation``.

    A **feature switch**, not a rollout switch, and therefore permanent: it
    widens what users can do (a server can expose tools gated on elicitation,
    such as GitHub's ``delete_repository``), which a deployment may reasonably
    decline.
    """
    return os.environ.get("MCP_ELICITATION_ENABLED", "").strip().lower() == "true"


def idle_return_trim_enabled() -> bool:
    """Whether a compaction summary names a searchable copy of the turns it replaced.

    The first part of the idle-return trim (docs/specs/idle-return-trim.md). On,
    a cut stores the turns it retires as text under the session's offload prefix
    and adds one line to the summary naming them; the model searches that copy
    with ``retrieve_offloaded_content``. The trim itself (an earlier cut for a
    conversation that has gone idle) will use the same flag. When a conversation
    is summarized does not change yet.

    Nothing runs before the first token, and ``toolConfig`` does not change. A
    summary written while this was on keeps its line after it is turned off.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it; unset arrives as ``""`` and
    is off. CDK sets it on the AgentCore Runtime only, and only while on, from
    ``config.idleReturnTrim.enabled``. No SPA switch. A **feature switch** once
    finished: it keeps a second copy of conversation text for up to 90 days.
    """
    return os.environ.get("IDLE_RETURN_TRIM_ENABLED", "").strip().lower() == "true"


def concurrent_tool_execution_enabled() -> bool:
    """Whether a model's tool batch runs concurrently instead of one call at a time.

    On, the chat agent is built with Strands' ``ConcurrentToolExecutor`` and
    ``ToolConcurrencyPlugin`` (``agents/main_agent/core/tool_concurrency.py``):
    calls to tools known to be read-only overlap, and every other call stays
    serialized behind one lock per agent, so nothing that writes a shared
    resource runs beside another such call. A batch of N independent reads
    then takes about the longest one instead of the sum. Nothing reaches the
    system prompt or ``toolConfig``, and Strands appends the batch's results in
    the order the model asked for them, so history is byte-identical to a
    sequential run's and the cached prefix never moves (a batch that pauses on
    an interrupt lists the results that finished before the pause first; that
    message is still written once). The other calls in a batch that pauses on
    an interrupt run beside it rather than after the answer. Nothing runs
    before the first token.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it; unset arrives as ``""`` and
    is off. CDK sets it on the AgentCore Runtime only, and only while on, from
    ``config.concurrentToolExecution.enabled``. No SPA switch: the SPA already
    keys tool rows and status by ``toolUseId``.

    A **rollout switch** once promoted: the change is meant to be invisible
    beyond speed. Retirement condition: shipped in a production release, then
    at least two weeks there with the switch never flipped, the release
    readout's turn duration and tool-error rate recorded, and harness-sdk#4713
    either fixed upstream or still covered by the plugin's guard.
    """
    return (
        os.environ.get("CONCURRENT_TOOL_EXECUTION_ENABLED", "").strip().lower()
        == "true"
    )


def web_search_default_max_results_enabled() -> bool:
    """Whether an AgentCore Web Search call that names no ``maxResults`` asks
    for 5 results instead of the connector's 10.

    On, ``WebSearchDefaultsHook`` fills in ``maxResults=5`` at
    ``BeforeToolCallEvent`` for any ``<target>___WebSearch`` call whose input
    leaves it out. A count the model chose passes through. Each result is about
    535 tokens, so an unqualified search drops from ~5.3k tokens of tool result
    to ~2.6k (``docs/specs/web-search-default-comparison-findings.md``). Nothing
    reaches the system prompt or ``toolConfig``, and the model's request in
    history stays as it wrote it: the hook hands Strands a copy.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it; unset arrives as ``""`` and
    is off. CDK sets it on the AgentCore Runtime only, and only while on, from
    ``config.webSearchDefaultMaxResults.enabled``. No SPA switch: there is
    nothing to show.

    A **feature switch**, not a rollout switch, and therefore permanent: how
    many results an unqualified search buys is a product choice between
    context spent and breadth of answer, which a deployment may reasonably
    make the other way.
    """
    return (
        os.environ.get("WEB_SEARCH_DEFAULT_MAX_RESULTS_ENABLED", "").strip().lower()
        == "true"
    )


def project_file_readiness_enabled() -> bool:
    """Whether a project turn tells the model which project files are not ready.

    On, a Shared Project harness turn whose files include any that are still
    being prepared (``provisioning`` → ``embedding``) or that ``failed`` gets a
    short ``<project_files_status>`` note in the user message
    (``apis.shared.assistants.kb_readiness``). Without it the model sees nothing
    for those files, because retrieval and full-context both skip a document
    until it is ``complete``, and answers as though the project had no such
    file. A turn whose files are all ready is byte-for-byte unchanged. The note
    rides the persisted user message like ``<project_member>``, never the
    system prompt or ``toolConfig``, so no cached prefix moves.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it; unset arrives as ``""`` and
    is off. CDK sets it on the AgentCore Runtime only, and only while on, from
    ``config.projectFileReadiness.enabled``. The SPA's matching switch,
    ``features.projectFileReadiness``, shows the readiness strip above a
    project chat's composer.

    A **feature switch** once finished: what the assistant says about files it
    cannot read yet, and whether the chat shows their progress, is a product
    choice a deployment may make the other way.
    """
    return os.environ.get("PROJECT_FILE_READINESS_ENABLED", "").strip().lower() == "true"


def document_extract_enabled() -> bool:
    """Whether a named field set can be run over a document as typed rows
    (``docs/specs/structured-extraction.md``).

    On, a turn whose active skills declare a field set also gets
    ``document_extract``: the model names a set and a document, and the backend
    resolves the set's fields server-side, makes **its own** constrained model
    call carrying the document text and the field schema, and verifies each
    extracted value through ``source_provenance`` — so every row carries one of
    the four states rather than a tidy value with nothing behind it. The field
    schema never enters the turn's ``toolConfig``: the agent-facing spec is one
    constant per deployment and the typed schema travels on a request of its
    own, which has no cacheable prefix to re-write (D1). The model gets the
    values and the states back, a few tokens each; the quotes, locators, the
    rendered table and the workbook travel on the ``document_extraction`` SSE
    event, an ``EXTR#`` row and an artifact. Off, the tool is never built.

    Its model is named separately by ``DOCUMENT_EXTRACT_MODEL_ID``, which must
    have a catalog row — without one the extraction call prices to ``None``,
    costs $0, counts against no quota and fires ``UnmeteredModelCall`` (§9).

    **Default ON with a kill switch** (CLAUDE.md "Feature flags"): promoted
    after running in production from 1.36.0 (#1798). Only ``"false"``
    (case-insensitive) turns it off; unset or empty stays on. CDK sets it on
    app-api (which replays the ``EXTR#`` rows on ``GET /messages``) and, only
    while off, on the AgentCore Runtime (which mounts the tool, extracts,
    verifies and emits); while on, the Runtime gets ``DOCUMENT_EXTRACT_MODEL_ID``
    instead. Both come from ``config.documentExtract.enabled``. The SPA's
    matching switch is ``features.documentExtract``. Still inert for a turn
    whose skills declare no field set.

    A **feature switch**, not a rollout switch, and therefore permanent: each
    run spends money on a model call whose input scales with the document, it
    adds a tool to ``toolConfig``, and it has the product assert typed values
    about a document on a user's behalf. Every one of those is a judgement a
    deployment may reasonably decline, so it is configuration rather than a
    rollout hedge, and it does not retire.
    """
    return os.environ.get("DOCUMENT_EXTRACT_ENABLED", "").strip().lower() != "false"


def document_extract_model_id() -> str:
    """The Bedrock-native Converse model id the extraction call uses (§6.6).

    Deliberately not the turn's model. The constrained call needs Converse's
    strict tool use, which a Mantle-hosted OpenAI model never receives — so the
    extraction builds its own dedicated ``BedrockModel`` and the turn's model,
    and its model *class*, are irrelevant to it. The cost of that is worth
    stating rather than hiding: extraction may run on a different (usually
    cheaper) model than the one the user picked, which is why the id travels on
    the SSE event.

    Empty when unset, which the caller reports as a configuration error rather
    than silently falling back — a wrong id here is an unmetered call (§9), and
    a default that looks like it works is how one ships.
    """
    return os.environ.get("DOCUMENT_EXTRACT_MODEL_ID", "").strip()


def field_set_authoring_enabled() -> bool:
    """Whether a user can write field sets through the structured routes
    (``docs/specs/field-set-authoring.md`` §7, D8).

    On, app-api serves ``/skills/mine/{skill_id}/field-sets`` (list, read, write
    and validate one set on a skill the caller owns), which 404 after
    authentication while off. The SPA's matching switch is
    ``features.fieldSetAuthoring``.

    Its own switch rather than ``DOCUMENT_EXTRACT_ENABLED``: "may this
    deployment run extractions" and "may users write their own extraction
    schemas" are different decisions, and a deployment can want admin-authored
    sets with no user editor.

    **app-api only.** The Runtime gets no variable, because how a turn resolves
    a field set does not change. Nor does what this guards: the check that a
    field-set file parses runs on every skill-file write whether or not this is
    on (§4.2, D6), so turning it off removes an editor, never a safeguard.

    **Default ON with a kill switch** (CLAUDE.md "Feature flags"): promoted
    after running in production from 1.36.0 (#1798). Only ``"false"``
    (case-insensitive) turns it off; unset or empty stays on. CDK sets it on
    app-api from ``config.fieldSetAuthoring.enabled``.

    A **feature switch**, not a rollout switch, and therefore permanent: turning
    it off takes an editor away from people, which is a product choice.
    """
    return os.environ.get("FIELD_SET_AUTHORING_ENABLED", "").strip().lower() != "false"


def skill_bundle_import_enabled() -> bool:
    """Whether a user can import a whole skill bundle into My Skills, from a
    ``.zip`` or a public GitHub path, and refresh it later
    (``docs/specs/skill-bundle-import.md``, D7).

    On, app-api serves ``POST /skills/mine/import/preview``,
    ``POST /skills/mine/import`` and ``POST /skills/mine/{skill_id}/import``,
    and their admin-catalog twins under ``/admin/skills/`` (``admin.skills``,
    spec §6a), all of which 404 after authentication while off. The SPA's
    matching switch is ``features.skillBundleImport``.

    **app-api only.** The Runtime gets no variable: an imported skill is stored
    exactly like a hand-built one, so a turn reads it the same way.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it; unset arrives as ``""`` and
    is off. CDK sets it on app-api from ``config.skillBundleImport.enabled``.

    A **feature switch**, not a rollout switch, and therefore permanent: it
    widens what users can do (app-api fetches from GitHub on a user's behalf),
    which a deployment may reasonably not want.
    """
    return os.environ.get("SKILL_BUNDLE_IMPORT_ENABLED", "").strip().lower() == "true"


def skill_version_history_enabled() -> bool:
    """Whether every content write to a skill is kept as a version, and (once its
    routes land) whether owners and admins can list and restore those versions
    (``docs/specs/skill-version-history.md``).

    While on, each write that changes what a skill does (its name, description,
    instructions, frontmatter or files) is captured as a ``SKILL#`` /
    ``VERSION#`` row through ``apis.shared.skills.history``, deduplicated by
    content, in both tiers and in the ``my_skill_*`` authoring tools. While off,
    versions are cut only when something pins the skill, as before.

    **app-api and the AgentCore Runtime.** The authoring tools write skills from
    the Runtime, so without its copy they would be the one write path that skips
    history. CDK writes the Runtime's copy only while on, so the default spends
    none of the V2 environment budget.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it; unset arrives as ``""`` and
    is off. CDK sets it from ``config.skillVersionHistory.enabled``.

    A **feature switch** once finished, and therefore permanent: restoring a
    version widens what users can do.
    """
    return os.environ.get("SKILL_VERSION_HISTORY_ENABLED", "").strip().lower() == "true"


def release_ledger_enabled() -> bool:
    """Whether each model call's cost row also bumps the version-keyed ledger
    rollups (``docs/specs/release-ledger.md`` §5.2, D3, D8).

    On, ``_update_system_rollups_async`` adds the call to ``LEDGER#VERSION``,
    ``LEDGER#MODEL#<month>``, ``LEDGER#TOOL#<month>``, ``LEDGER#AGENT#<month>``,
    ``LEDGER#PROJECT#<month>`` and, while the compaction settings are on,
    ``LEDGER#LEVEL#<month>`` in the existing ``system-cost-rollup`` table,
    beside the ``ROLLUP#`` bumps and with their fire-and-forget, log-and-swallow
    semantics: after the stream, never before the first token, and never able
    to fail a turn. Off, nothing is written. The per-row stamps (``appVersion``,
    ``build``) and the census weights are not behind it; they are attributes on
    rows that already exist.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it; unset arrives as ``""`` and
    is off. CDK sets it on app-api (which writes api-converse rows) and, only
    while on, on the AgentCore Runtime (which writes every chat, voice, brief
    and extraction row) from ``config.releaseLedger.enabled``. The SPA's
    matching switch, ``features.releaseLedger``, arrives with the Releases tab.

    A **feature switch** once finished, not a rollout switch, and therefore
    permanent: the writes are a per-call cost (three to six ``UpdateItem``
    calls) that a deployment may reasonably decline.
    """
    return os.environ.get("RELEASE_LEDGER_ENABLED", "").strip().lower() == "true"


def attachment_plan_enabled() -> bool:
    """Whether the attachment planner runs its ``token`` profile
    (``docs/specs/unified-attachment-delivery.md`` §4.3, §5.2, phase 3).

    On, each turn's attachments are decided in tokens against a per-model
    ``document_budget`` of half the compaction ceiling, costed in that model's
    own tokens: a PDF ``native`` within the model's page limit and the budget,
    every other renderable document as text within it, and anything over it
    ``on_demand`` (a digest plus ``document_read``). Off, the ``legacy``
    profile's byte rules decide, exactly as before. The flag selects a profile
    of the one planner (``apis.shared.files.attachment_plan.current_limits_profile``),
    never a second code path, and is read nowhere else.

    **Opt-in while the feature is in development** (CLAUDE.md "Feature flags"):
    only ``"true"`` (case-insensitive) enables it; unset arrives as ``""`` and
    is off. CDK writes it to the AgentCore Runtime (which plans the turn) and
    app-api (which reports the active profile on ``GET /files/limits``), the
    Runtime copy only while on. The SPA's matching switch is
    ``features.attachmentPlan``.

    A **rollout switch**: what a deployment chooses is the profile's limits,
    not whether a planner runs. **Retirement condition** (spec §9.1, #1422):
    shipped in a production release, then two weeks there with the switch never
    flipped and the ``attachment_delivery`` readout recorded; it retires in
    phase 6 together with the ``legacy`` profile.
    """
    return os.environ.get("ATTACHMENT_PLAN_ENABLED", "").strip().lower() == "true"


def analyze_sandbox_reuse_enabled() -> bool:
    """Whether ``analyze_spreadsheet`` reuses one Code Interpreter sandbox per turn.

    With this on, the sandbox (and the files already staged in it) lives for
    the rest of the agent turn, so a second call on the same file skips the S3
    download, the session start, the upload, the XLSX bootstrap and the schema
    probe (#259). Off, every call starts and stops its own sandbox, exactly as
    before. The event-loop fix (blocking S3 and Code Interpreter calls run in
    worker threads) is not behind this flag.

    **Default ON with a kill switch** (house style, a *rollout switch*: the
    change is meant to be invisible): unset or empty resolves to enabled; only
    the literal ``"false"`` (case-insensitive) disables.
    """
    return os.environ.get("ANALYZE_SANDBOX_REUSE_ENABLED", "").strip().lower() != "false"


def headless_action_audit_enabled() -> bool:
    """Whether an unattended run's calls that are not known to be read-only are audited.

    On, the Runtime's ``HeadlessActionAudit`` middleware
    (``agents/main_agent/core/action_audit.py``, docs/specs/proactive-trust.md §7)
    writes one ``RUNACT#{runId}#{toolUseId}`` row in sessions-metadata before each
    such call of a scheduled run, a Run now or an inbox resume runs, fails closed
    when it can't, and marks the call's ``tool_result`` frame ``audited``. Only the
    harness sends the request fields that make a run unattended, so an interactive
    turn is never audited and pays one dictionary lookup per tool call. Nothing
    reaches the prompt, ``toolConfig`` or history beyond the error on a failed write.

    **Default ON with a kill switch** (a rollout switch, §12 Q11): unset or empty
    resolves to enabled; only the literal ``"false"`` (case-insensitive) disables.
    Off, nothing is written and no frame is marked; a run's calls run as before.
    The watch-run write gate (§7.5) is not this switch's: it stays behind
    ``PROACTIVE_RUNS_ENABLED`` alone, and shares only the classification.

    **Retires** on the default condition (CLAUDE.md, tracking issue #1422): shipped
    in a production release, then at least two weeks there with the switch never
    flipped and the dev readout's action counts recorded.
    """
    return os.environ.get("HEADLESS_ACTION_AUDIT_ENABLED", "").strip().lower() != "false"


def push_notifications_enabled() -> bool:
    """Whether inbox rows reach the user's phone as push notifications.

    ``docs/specs/push-notifications.md`` (proactive-agent-gaps slice 3). Gates
    app-api's ``/auth/devices/current/push`` routes, which 404 after
    authentication while off, and the push sender Lambda, which CDK
    synthesizes only while on (with the projects table's stream and the APNs
    signing-key secret). **Opt-in while the feature is in development**
    (CLAUDE.md "Feature flags"): only ``"true"`` (case-insensitive) enables it,
    so an unset GitHub variable (``""``) is off. CDK sets it from
    ``config.pushNotifications.enabled``. No Runtime copy: nothing on the turn
    path reads it. A **feature switch** once finished: it adds AWS resources and
    is a product choice.

    The APNs configuration (``APNS_TEAM_ID``, ``APNS_KEY_ID``,
    ``APNS_BUNDLE_ID``) is a second switch beside it: empty means no iOS push
    (``apis.shared.push.config``).
    """
    return os.environ.get("PUSH_NOTIFICATIONS_ENABLED", "").strip().lower() == "true"


def notification_preferences_enabled() -> bool:
    """Whether a user can set notification preferences, and the bell applies them.

    ``docs/specs/proactive-trust.md`` §6 (PR 4.5) and ``push-notifications.md``
    P.3, built once. Not a variable of its own: the preferences serve the bell
    (slice 4, ``PROACTIVE_RUNS_ENABLED``) and the push sender (slice 3,
    ``PUSH_NOTIFICATIONS_ENABLED``), so they are on while either is. While off,
    ``/users/me/notification-preferences`` 404s after authentication and the
    bell reads no preferences, so its order and badge are as before. The push
    sender reads them whenever it runs, since it exists only while push is on.
    """
    return proactive_runs_enabled() or push_notifications_enabled()


def api_key_gateway_enabled() -> bool:
    """Whether the coding-tool gateway (``/v1/messages``, ``/v1/models``) is served.

    ``docs/specs/api-key-coding-tool-gateway.md`` §5.9. Gates app-api's ``/v1``
    routes, which 404 while off; they authenticate with the caller's platform
    API key. **Opt-in while the feature is in development** (CLAUDE.md "Feature
    flags"): only ``"true"`` (case-insensitive) enables it, so an unset GitHub
    variable (``""``) is off. CDK sets it on app-api from
    ``config.apiKeyGateway.enabled``. No Runtime copy: the gateway never reaches
    the Runtime. A **feature switch** once finished: letting key holders point
    coding tools at the platform is a budget choice a deployment may not want.

    The routes also 404 while quota enforcement is off
    (``ENABLE_QUOTA_ENFORCEMENT=false``), since quota is the gateway's only
    spend control (``apis.app_api.v1.common.gateway_available``).
    """
    return os.environ.get("API_KEY_GATEWAY_ENABLED", "").strip().lower() == "true"


def connector_tool_autoenable_enabled() -> bool:
    """Whether connecting a connector turns on its tools.

    ``POST /connectors/complete-consent`` turns on the tools whose
    ``requires_oauth_provider`` is the connector, when none of them are on
    (``ToolCatalogService.enable_connector_tools``). Without it a user can
    connect a connector with every tool off, and the agent never gets them.
    **Default ON with a kill switch**: it fixes that silent failure rather
    than adding a surface, so unset or empty resolves to enabled and only the
    literal ``"false"`` (case-insensitive) disables. A **rollout switch**:
    retire it once it has run a release without trouble. CDK sets it on
    app-api only, the one service that answers ``complete-consent``. No SPA
    or app switch: the clients read the result from the response.
    """
    return os.environ.get("CONNECTOR_TOOL_AUTOENABLE_ENABLED", "").strip().lower() != "false"
