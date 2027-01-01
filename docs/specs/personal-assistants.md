# Personal Assistants: A Chief of Staff for Every User, Set Up by an Admin

**Status:** In progress. PA.1 (flag and blueprints), PA.2 (the copy), PA.3 (memory), PA.4 (sources), PA.5 (schedules), PA.6 (notes and memory split), PA.7 (clients), PA.7b (onboarding) and PA.6b (loop sources) built; PA.8's eval world, simulated users, simulator, eval family and readout script (PA.8a–8d, §14.1–14.5) built, and the week's readout in progress. OL.1, OL.2 and OL.3 built under standing threads.
**Date:** 2026-12-03
**Targets branch:** `develop`
**Builds on:** `docs/specs/chief-of-staff-thread.md` (standing threads, the notes sweep), `docs/specs/quiet-watcher.md` (watch runs, `report`), `docs/specs/quiet-watcher-triage.md` (replaying read-only calls), `docs/specs/proactive-trust.md` (budgets, standing instructions, the action audit), `docs/specs/hold-for-brief-and-daily-limit.md` (`includeHeld`, urgency), `docs/specs/user-markdown-memory.md` (Memory Spaces and their templates), `docs/specs/shared-projects.md` §9.6 (degrade with notice)
**Flag:** `PERSONAL_ASSISTANTS_ENABLED` / `CDK_PERSONAL_ASSISTANTS_ENABLED`, `features.personalAssistants`. In development: off by default, only `"true"` enables, true only while `STANDING_THREADS_ENABLED` is on (§11).

---

## 1. What a user gets

Today a chief of staff exists only for someone who can build one: a solo Shared Project, a harness with the right instructions and tools, two watch schedules with the right switches (`mode: "watch"`, `postToThread`, `includeHeld`, a budget), and a memory space. That is the dev setup that proved the loop. Almost no user will put it together.

With a **personal assistant**:

- The user taps **Set up your assistant** on the phone's Today tab or on the web. They choose the sources it may read (their calendar, their course site, their repositories), say when they want a morning brief, and are done in under a minute.
- What they get works exactly like the dev chief of staff: a morning brief, check-ins during the day, one ongoing thread, a memory of their people and priorities, and asking before anything is sent, changed or deleted.
- **The admin decides how it behaves.** Instructions, model, schedules, budget, and which tools are required, recommended or off limits come from a **blueprint** the admin writes once and assigns to roles. Students, faculty and staff can each have their own.
- **The user decides what it reads.** The sources are theirs to add and remove, within what their role allows. They can also tell it about themselves and adjust the brief's time, but they can't change the rules it follows.
- **It notices what the user handled elsewhere.** If the user replies to an email themselves, the next brief sees the reply and drops the reminder instead of raising it again (§6.4).
- When the admin improves the blueprint, every user's assistant gets the improvement. Nothing the user chose changes.

The primitive is a **blueprint and a per-user copy**. "Chief of staff" is one blueprint a deployment writes. Nothing in the tree names a persona or an institution (§10).

## 2. Why neither existing shape fits

| Shape | What breaks for a fleet of users |
|---|---|
| **An Agent** | No memory: Agents can't bind a Memory Space since 1.28.0 (#1621). If an admin makes and shares one Agent, its tools are the author's, by design ("An Agent's tools are the Agent's", `inference_api/chat/agent_binding_resolver.py`), so users can't choose their own sources. If an admin template is copied into a normal private Agent, the user can rewrite the instructions in Agent Designer, and later blueprint improvements never reach the copy. |
| **A solo Shared Project per user** | Several of the proactive features are personal-schedule only: the daily budget hold (`scheduled_prompts/budget.py:176`), OAuth reconnect (`reconnect.py:50`) and watch behaviour on an answer-from-inbox resume (`resume_run.py:233`), and a paused project schedule notifies through the project's path rather than the owner's bell (`pausing.py:46`). Projects also bring team machinery (members, roles, an audit trail, files ingested into a managed knowledge base) and appear in the Projects list as something the user didn't make. |

The copy in this spec is an Agent record, so the turn path, the agent cache, the binding resolver and the standing thread all treat it as one. It reaches memory the way a project harness does, by scope rather than by binding, so #1621 stays as it is. Its schedules are personal schedules, so every proactive feature applies.

## 3. The blueprint (admin)

### 3.1 What it holds

A blueprint is a versioned record in the existing agent-templates table, under its own prefix so the public template picker never lists it:

```
PK = BLUEPRINT#{blueprintId}   SK = METADATA          the live pointer: name, status, latestVersion, roles
PK = BLUEPRINT#{blueprintId}   SK = VERSION#{n}       one immutable version
```

As built (PA.1, `apis/shared/personal_assistants/`): the id is `bp-` and 12 hex digits, and `VERSION#` is zero-padded to six digits so versions sort. `METADATA` also holds the editable `draft` (the same fields as a version), so editing never touches a published version. Publishing checks the draft (§3.3), refuses a draft identical to the live version (409, since a no-op version would cost every copy a cache rewrite on adoption), and writes `VERSION#{n}` and the pointer in one transaction conditioned on `latestVersion = n − 1`, so two publishes never make the same number. `METADATA.name` and `emoji` follow the published version; the draft's show only in the editor. The template picker's scan reads `TEMPLATE#` items only, so a blueprint never reaches it.

| Field (on a version) | Meaning |
|---|---|
| `name`, `emoji`, `description` | The assistant's default display name and avatar, which the user may rename |
| `instructions` | The locked behaviour: how to brief, when to post, what needs a yes. Same cap as Agent instructions |
| `aboutPrompt` | The question the setup flow asks to fill the user's own part ("What should your assistant know about your work?") |
| `modelId` | The model each turn and run uses. Must have a catalog row (`grants_model_access`) |
| `memoryTemplate` | The Memory Space template the user's space starts from (`apis/shared/memory/templates.py`; `chief-of-staff` already exists) |
| `tools.required` | Catalog tool ids every copy carries, which the user can't remove |
| `tools.recommended` | Ids pre-ticked in setup, if the user's role grants them |
| `tools.forbidden` | Ids the user can't add even if their role grants them (for example a tool that sends mail without asking) |
| `schedules[]` | Each `{role: "brief" \| "watch", promptText, cadence, hourLocal?, weekday?, intervalValue?, intervalUnit?, activeHours?, includeHeld, maxCostPerDay, actWithoutAsking}`, all with `mode: "watch"` and `postToThread: true`. `activeHours` (PA.5) is an interval schedule's run window, read in each user's time zone; `weekday` is a weekly one's day, Monday when unset |
| `standingInstructions` | Default standing instructions for the watch schedules, which the user may edit |
| `loopSources[]` | Each `{source, readTool}` (PA.6b, §6.4): for a source tool that can carry an open loop, the read call that checks one, `source::toolName` for an MCP server or the source itself for a built-in. At most 20, one per source, and each read call must be read-only |

`tools.required` is the floor for the assistant's own behaviour, not a way to grant access. A required tool the user's role doesn't grant is dropped with notice (§5.3), as it is for a project member. A blueprint can't give a user a tool their role doesn't.

### 3.2 Who gets which blueprint

Assignment follows role pins (`apis/shared/assistants/role_pins.py`): `ROLE#{roleId}` / `PA_BLUEPRINT#{blueprintId}` items on the app-roles table, with an `order`. Each user is offered **one** blueprint (§12 Q1, decided), chosen by one deterministic rule (`apis/shared/personal_assistants/assignment.py`, pinned by `tests/shared/test_personal_assistant_blueprints.py`):

1. Rank the user's roles by `priority`, highest first, then by role id, the tie-break quota tiers use.
2. The first role in that order with any assignment decides. A lower-priority role's blueprint is never offered to a user who has a higher one with an assignment.
3. Within that role, the lowest `order` wins, then the lowest blueprint id. A new assignment gets the role's highest `order` plus one, so adding a blueprint to a role never displaces the one it already offers.

Only a published blueprint can be assigned (the roles route refuses a draft), so every assignment names a version. Assignments are not inherited from a parent role, and the rule reads the live role records, so a change to a role's priority or a user's roles moves the offer with no backfill. The role items are authoritative; `METADATA.roles` is a display projection written in the same transaction (one `TransactWriteItems` across both tables, conditioned on the projection it replaces), so one save changes at most 99 roles. A role deleted after it was assigned leaves its id in the projection; the next save drops it rather than refusing it as unknown, and only an unknown id being newly assigned is refused. Deleting a role does not clean up its assignments, as with role pins. The same rule as role pins applies: **an assignment is not a permission.** It decides what setup offers and never what a turn may use.

### 3.3 Admin surface

`/admin/personal-assistants` under a new delegable scope, `admin.personal_assistants`: list, create, edit a draft, publish a version, assign to roles, and see how many copies each version has. Publishing shows what the change costs: "N assistants will each rewrite their cached prompt once, about $X in all", using the model's cache-write rate and the version's instruction tokens (§9).

Routes: `GET/POST /admin/personal-assistants`, `GET/PUT /admin/personal-assistants/{id}` (the draft), `POST /admin/personal-assistants/{id}/publish`, `PUT /admin/personal-assistants/{id}/roles`. Each is audited (`personal_assistant.blueprint_published`, `…roles_changed`).

As built (PA.1): routes authenticate first (`require_admin_scope("admin.personal_assistants")`) and 404 after that while the flag is off. Also `GET /admin/personal-assistants/{id}/versions/{n}`, one published version. There is no delete in v1. Audited as `personal_assistant.blueprint_created`, `…blueprint_updated`, `…blueprint_published` and `…roles_changed`, with ids, version numbers, content hashes and changed field names only. Every read of a blueprint returns its **checks**, and publish refuses (400, with the list) while any is blocking:

| Check | Blocking |
|---|---|
| `modelId` has no enabled catalog row, after retirement (`resolve_effective_model`, then `grants_model_access`, never a second check) | yes |
| A tool id is not in the catalog, is disabled, or is both forbidden and required or recommended | yes |
| `memoryTemplate` is not a known template; an `actWithoutAsking` entry names an unknown catalog tool | yes |
| An assigned role can't use the model, or doesn't grant a required tool (both through the shared predicates) | no: the user gets the drop-with-notice of §5.3 |
| A tool is deprecated; no brief schedule; an assigned role is disabled | no |

The page lists blueprints with their version and roles, and a "What each role is offered" table that applies the rule within each role and names the blueprints a role holds but doesn't offer. Which role wins across a user's roles depends on that user, so the page states the rule rather than listing users. As built (PA.2): each blueprint's `METADATA` counts its copies per version as `copiesV{n}`, moved in the same transaction as every setup, adoption and delete (§4.3), so the list shows each blueprint's assistants and the editor each version's. While the draft differs from the live version, the editor states the preview: "N assistants will each rewrite their cached prompt once, about $X", from `publishPreview` on the detail response (`copies`, `instructionTokens` at four characters a token, the draft model's cache-write rate, or 1.25× its input rate when the row has none). An unreadable catalog still shows the count, without a price.


### 3.4 Starting blueprints (seed)

`backend/scripts/seed_personal_assistant_blueprints.py` creates or updates three blueprints, **Staff assistant**, **Faculty assistant** and **Student assistant**, through `BlueprintService`, so they get the same checks and audit rows as the admin page. Nothing runs it on deploy: an operator does, once, and the admin page owns the blueprints after that.

- **What's committed** (`backend/scripts/seed_personal_assistants/<persona>.json`) is behaviour only: the name, pitch, `aboutPrompt`, instructions, the default standing instructions, and two schedules. The schedules are a 07:00 brief with `includeHeld` ($0.10 a day) and a check-in every 2 hours from 08:00 to 20:00 ($0.15 a day). The three share one core (what earns a post, check before you remind, how to write, ask before acting, memory) and differ in a "Their work" section and their prompts.
- **What the deployment supplies** is the model (`--model`), plus, per persona in an optional `--deployment` file, the tools, loop sources and roles. Catalog ids differ in every deployment, so a seed file that names one is refused.
- **Idempotent.** It finds each blueprint by name (or `--blueprint-id persona=bp-…`) and re-saves the draft, which is a no-op when nothing changed. `--publish` publishes only a draft that differs from the live version and has no blocking finding. Roles are set exactly as listed, and only once a version is published.

## 4. The copy (the user's)

### 4.1 The record

The copy is an Agent record with `kind: "personal"`, next to today's `kind: "project"` (`apis/shared/assistants/models.py:487`):

| Field | Value |
|---|---|
| `kind` | `"personal"` |
| `ownerId` | The user. Visibility is forced `PRIVATE`. It can't be shared, published or listed |
| `blueprintId`, `blueprintVersion` | The version it currently follows |
| `aboutUser` | The user's own text, up to 2,000 characters |
| `instructions` | **Materialized**: the version's `instructions`, then a fixed separator, then `aboutUser` (§4.2) |
| `modelConfig` | The version's `modelId` |
| `bindings` | The user's sources plus the required tools (§5) |
| `personalSpaceId` | The user's Memory Space for this assistant, created at setup (§6) |

Like a project harness, it never appears in agent lists, pins, the store or Agent Designer. That is more than one more value in a filter: `is_project_harness` (`apis/shared/assistants/service.py`) has about 34 call sites, and some of them mean "hidden from Agent surfaces" while others mean "access resolves through project membership", which must never apply to a personal copy. PA.2 adds `is_hidden_agent` (either kind) and sorts each call site into one meaning or the other, with a test per site that a personal copy takes the right branch. A user has at most one copy, guarded by a conditional write on a `USER#{userId}` / `PERSONAL_ASSISTANT` pointer in the assistants table.

As built (PA.2, `apis/shared/personal_assistants/{adoption,copies,materialize}.py`): the pointer carries `assistantId` and `blueprintId`; its SK has no blueprint id because §12 Q1 settled one assistant per user. The table's scans filter on `SK = METADATA` or `KB#`, so the pointer reaches none of them. The copy's owner resolves as **`viewer`**, not `owner`, in `get_assistant_with_access_check` and `resolve_assistant_permission`, and anyone else gets nothing whatever the visibility. The owner can run it, and every generic Agent write path, which needs `owner` or `editor`, refuses it without a check of its own. The copy also stores `sources` (the user's picks, in their order) beside `bindings`, so an edit or an adoption can recompute the bindings without telling a source from a required tool. `modelConfig` is `{modelId, provider}`, the provider read from the catalog at publish and kept on the version as `modelProvider` (outside the content hash), since the worker can't read the catalog. The call sites, as sorted:

| Meaning | Sites |
|---|---|
| Hidden from Agent surfaces (`is_hidden_agent`) | Agent update (both route families), Agent delete and `assert_deletable`, share / update share / unshare, `list_shared_with_user`, pin and the pin list, duplicate, skill pins, marketplace listing, share disclosure, a workflow's Agent shares (reason `personal`) |
| Access through project membership (`is_project_harness`, unchanged) | the access check and permission resolution (a copy has its own owner-only branch beside them), `is_disabled_project_harness`, the project turn's activity check, harness bindings writes, `projects/harness_gateway.py` |
| Degrade with notice (§5.3) | the turn's `resolve_agent_invocation(degrade=…)`: a harness **or** a copy |

`list_user_assistants` already filtered out any record with a `kind`, and skill reach (`skills/reach.py`) is untouched, since a copy binds no skills.

### 4.2 Why the instructions are materialized

A copy could read its blueprint version on every turn, but that adds a round trip before the first token for every cold process, and the turn-path IO inventory test would rightly fail it. Instead the composed text is written onto the copy whenever it changes: at setup, when the user edits `aboutUser`, and when the copy adopts a new version. The Runtime reads `instructions` from the Agent record as it does for every Agent and needs no change. The cached prefix moves only on those three events.

### 4.3 Adopting a new version

A copy adopts the blueprint's `latestVersion` at the first of these that happens after a publish. All of them are off the turn path.

- app-api's `GET /assistant` (the setup and settings surfaces, and the Today tab's first load) sees the copy is behind and re-materializes it before answering.
- The scheduled-runs worker, before it invokes a run of the copy, does the same check.

Adoption is one conditional `UpdateItem` on `blueprintVersion`, so two adopters converge. It rewrites `instructions`, `modelConfig` and the required tools. It never touches `aboutUser`, the user's sources or the memory space. A forbidden tool the user had added is removed, and the next `GET /assistant` says so once. There is no fan-out job: a copy nobody opens and no schedule runs stays on its old version, which costs nothing.

As built (PA.2): adoption is one `TransactWriteItems`, an `UpdateItem` on the copy conditioned on `blueprintVersion = :current AND kind = personal` and an `ADD` that moves one from `copiesV{current}` to `copiesV{latest}`; the loser of a race re-reads the copy and writes nothing. It also rewrites `bindings` and `sources` (a forbidden source dropped) and removes `modelConfig` if the version names no model. The notice is `adoptionNotice` on the copy, `{fromVersion, toVersion, removedSources, at}`; an adoption before the last one was shown folds into it, and `GET /assistant` returns it and removes it conditioned on its `at`, so a newer one is kept for the next read. The worker calls `adopt_before_run` for a personal schedule with an Agent and no project, while the flag is on: one `GetItem`, and a run whose adoption fails still runs, on the old version. Its grant is `GetItem` and `UpdateItem` on the assistants and agent-templates tables, present only while `personalAssistantsOn`.

### 4.4 Setup

`POST /assistant` with `{blueprintId, name?, aboutUser?, sources[], brief: {hourLocal}, timezone}`:

1. Checks that the flag is on, that the blueprint is assigned to one of the caller's roles, and that the caller has no copy yet.
2. Checks every source as an Agent binding is checked today (`app_api/agent_designer/services/binding_validation.py`), against the caller, and refuses a forbidden one.
3. Writes the copy (§4.1) and creates the Memory Space from `memoryTemplate`.
4. Creates the blueprint's schedules as the caller's **personal** schedules: `assistantId` = the copy, no `projectId`, the brief at the chosen hour, the caller's time zone, the blueprint's budget and switches. Each carries `blueprintScheduleRole` so a later version can update its `promptText` (§7).
5. Leaves the user with a live headless grant (`apis/shared/harness/grants.py`), which the runs act through. PA.5 confirms setup gets one the same way creating a schedule from the app does, and tests that the first run doesn't fail for want of it.

It returns the copy and the list of sources that need an OAuth sign-in, which the client walks the user through (§8). Setup also starts the standing thread, with a hello (§8.2).

`GET /assistant` returns the caller's copy (or the blueprint they're offered, if none). `PATCH /assistant` edits `name`, `aboutUser` and `sources`. `DELETE /assistant` deletes the copy, its schedules and its thread pointer, and offers to export the memory space first (the existing space export).

As built (PA.2, `app_api/personal_assistant/`): the routes authenticate first and 404 while the flag is off. `POST` takes `{blueprintId, name?, aboutUser?, sources[]}`; the memory space, schedules and grant (steps 3–5) arrive with PA.3 and PA.5. A blueprint other than the one the rule offers is 403, a second copy 409 (the pointer's conditional put), and a forbidden source 400. Sources go through `validate_agent_write` as the caller. The blueprint's model and required tools are never refused: every response carries `access` (`modelAvailable`, `unavailableTools`), checked with `grants_model_access` and the caller's tool grants, so a client can say what a turn will leave out. The copy, its pointer and its count are one transaction. `PATCH` adopts first, then checks only the sources it adds; a save that changes nothing writes nothing, so the cached prefix stays. `DELETE` removes the pointer, the copy and its count in one transaction, then the thread pointer; a pointer whose copy is gone is removed on the next read, and setup is offered again. Every response is `{assistant?, offer?, notice?, access?}`.

As built (PA.3, memory): `POST` creates the space before the copy (`MemorySpaceService.create_assistant_space`, the blueprint version's `memoryTemplate`, an unknown one falling back to the default) and writes its id as `personalSpaceId` in the copy's transaction; a lost transaction or any failure purges the space it made. While `MEMORY_SPACES_ENABLED` is off, or when the space can't be created, the copy is set up without one, and `GET` backfills it later with one conditional write (`attribute_not_exists(personalSpaceId)`), so two racing reads leave one space and the loser purges its own. `DELETE` purges the space after the copy, before the schedules (§7), each step best effort; a setup whose schedules fail removes the copy and then its space. The export offer is the client's (PA.7). A space can still be left behind when a purge fails after the copy is gone, or when a `GET` backfill races a `DELETE`. Once no copy names it (`copies.copy_names_space`, one consistent read, failing closed), its owner can delete it from the Memory page. Sharing stays refused.

## 5. Sources (tools)

### 5.1 The rule

A copy's `bindings` **are** its toolset, as for any Agent, and the binding resolver resolves them against the invoker. The invoker is always the owner, because nobody else can open the copy. So "the user picks the tools" needs no change to the resolver's rule: the user is the author of their copy's bindings, within the blueprint's required and forbidden lists. One Agent conversation still never changes depending on who is chatting.

### 5.2 Setup and editing

The **Sources** screen lists every catalog tool the user's role grants, grouped by connector, minus `forbidden`. `required` tools are shown ticked and locked, `recommended` ones pre-ticked. Each OAuth connector shows whether the user has signed in. Saving is `PATCH /assistant {sources}`, validated as at setup. A change rewrites `toolConfig` once, as editing an Agent's tools does today. The screen says that changes take effect on the next message.

Scoped refs (`toolId::mcpToolName`) work as on any Agent, so a blueprint can recommend only a server's read tools.

As built (PA.4, `apis/shared/personal_assistants/materialize.py`, `app_api/personal_assistant/service.py`): the blueprint's three lists are applied on every write to a copy (setup, `PATCH` and adoption) by the same pure functions, which the scheduled-runs worker bundles:

- **Forbidden.** A ref is forbidden when the blueprint forbids it exactly, forbids its whole server, or, for a whole-server ref, forbids any one of that server's tools (`is_forbidden`), because binding `gmail` whole would carry a forbidden `gmail::send` with it. Setup and `PATCH` refuse it with 400 ("Choose gmail's tools one by one: your assistant can't use gmail::send."), and adoption drops it with the notice of §4.3. The blueprint check uses the same rule, so a blueprint can't require or recommend a server one of whose tools it forbids.
- **Required.** Always bound, first, and never stored as the user's own source: setup, `PATCH` and adoption strip a source the required list already covers (the same ref, or the required server whole, `own_sources`), so naming one is never checked against the user's access, and a `PATCH` can't remove one. A source a required server covers is never bound a second time.
- **Recommended.** Offered, never enforced. The offer's `recommendedTools` lists only those the caller's role grants, since a pre-ticked tool they can't use would fail their setup, and nothing is added unless the user picks it.
- **The user's own access.** Every new source is checked as an Agent binding is (`validate_agent_write`, as the caller); an assignment is not a permission.
- **Refs are canonical.** Every ref is read as the binding resolver reads it (`canonical_ref`, pinned to `parse_scoped_tool_id`): `"gmail:: send"` is `gmail::send` and `"gmail::"` is the whole server, so whitespace can't slip a forbidden tool past the rule.
- **Copies made before PA.4.** A copy carries `sourcesRule`, the version of these rules it was last written under. The adoption check (`GET /assistant`, `PATCH`, the worker) re-applies the rules once, on the copy's **current** version, to a copy whose `sourcesRule` is older. A forbidden tool bound through a whole server is then dropped with the usual notice, without waiting for a publish and without moving the version counts. A copy with nothing to drop only gets the marker. After that, each check is the usual `latestVersion` read.
- **One rule for covered sources.** Setup, `PATCH` and adoption all drop a source a required ref covers (`own_sources`): the required tool is the blueprint's, not the user's pick. The copy still binds it, so no notice names it. If a later version stops requiring it, the user picks it again. A `PATCH` writes only the fields that changed, so re-sending the same sources (canonically) writes nothing.

`GET /assistant/sources` is the Sources screen's data: every catalog tool the caller's role grants, in the catalog's order, minus a forbidden server and hidden system tools, each `{toolId, displayName, description, category, requiresOauthProvider, required, recommended, selected, wholeServer, serverTools[]}`. `wholeServer` is false when one of the server's tools is forbidden, and that tool is left out of `serverTools` (each `{name, ref, description, required, recommended, selected}`, each inheriting the server's own state when the server is bound whole), so the client never applies the forbidden rule itself. A server left with no pickable tool is not listed. It lists against the copy's version, adopted first as `GET /assistant` does, or the offered blueprint's latest before setup (404 when nothing is offered), and names `unavailableRequired`. `access` on every `/assistant` response gains `signIns: [{providerId, toolIds}]`, the OAuth connectors the copy's usable tools need, for setup's last screen (§4.4, §8). Whether the user has signed in stays the client's read of `GET /connectors/{providerId}/status`, which needs the OAuth callback header.

### 5.3 When access changes

A copy resolves with **degrade with notice**, as a project harness does (`agent_binding_resolver`, `degrade=True`): a tool the user's role no longer grants is dropped, the turn continues, and `agent_notice` says what was dropped. Block-with-message would stop a morning brief because an admin removed one tool from a role. That is the one resolver change: `degrade` is true for `kind in ("project", "personal")`. Built in PA.2 rather than PA.4, since it is one boolean and a copy that blocked would be the worse default. Access is checked per server, so a denied server drops every ref of it, scoped refs included. PA.4 made the notice say whose setup it is: "Some of your assistant's setup isn't available to your account…" for a copy, where it had said "this project's" (`AgentNoticeEvent.from_unavailable(personal=…)`, no I/O).

A headless run that needs a sign-in the user hasn't given pauses with `oauth_required` and is reconnected the way personal schedules already are (`reconnect.py`). That works because the copy's schedules are personal.

## 6. Memory and open loops

### 6.1 One personal space, reached by scope

Each copy has one Memory Space owned by the user, created from the blueprint's `memoryTemplate` at setup. A turn of the copy reaches it the way a project harness reaches its `mine` space: through the scope-addressed tools in `agents/builtin_tools/memory_spaces/project_tools.py`, with only the `mine` scope, closing over the copy and the space id. Its `MEMORY.md` index goes into the system prompt behind its own cache point (`project_memory.py`), so a memory edit doesn't rewrite the static prompt.

This revives no `memory_space` binding kind. The space is found from `personalSpaceId` on the Agent record the turn has already read, so the only new turn-path read is the space's META and `MEMORY.md`. That is the same lean read a project member's first turn makes, started as a task so it overlaps binding resolution (`load_project_memory`). The agent cache key carries the space id through `memory_binding_digest` as for a harness. On dev after PA.3 a warm copy turn logged `loadMs=436 waitedMs=115`: the load built a new `boto3.resource("dynamodb")` every turn, so each turn paid a fresh TLS handshake before its `GetItem`. Both memory loads now read on the process-cached resource (`turn_path_memory_service`); from a laptop against dev that took the two reads from a 209 ms median to 95 ms.

Memory lint (`CDK_MEMORY_LINT_MODE`) runs on every save into the space, as for project memory, because headless runs read untrusted text (mail, issues) and then save.

As built (PA.3): the space row carries `assistantId`, which makes it an **assistant space** (`MemorySpace.is_assistant_space`). Such a space is linted like project memory (`lint_mode_for(..., assistant=True)`), can't be shared or deleted from the Memory page while its copy names it (it goes with the copy), and is read only through `read_assistant_space_index`, which checks the copy id, the owner and the scope. The tools are `agents/builtin_tools/memory_spaces/personal_tools.py`: `memory_list`, `memory_read`, `memory_query` and `memory_save`, with **no scope argument and no propose tool**, sharing their bodies with the project tools (which are byte-identical to before). Their spec is digest-pinned at about 1,000 tokens (3,984 JSON characters), built once per `(copy, space, user)` and memoized. The block (`render_assistant_memory`) has its own intro, leaves out the template's italic guidance lines, is empty until the user saves something, and is capped at 2,000 tokens behind the memory cache point. The turn's load (`apis/inference_api/chat/personal_memory.py`) is a task started in `resolve_turn_agent` for a `kind: "personal"` record with a `personalSpaceId`, on its owner's own turn only (never a reviewer preview), awaited at prompt assembly and logged as `personal_memory … loadMs waitedMs`; `memory_binding_digest` keys it as `["personal", assistantId, personalSpaceId]`, a paused turn's snapshot replays it, and a voice session on the copy gets the same block and tools from the same load (`voice_agent_plan._personal_session`). The turn-path inventory's `personal_turn` scenario adds two concurrent calls (the space's META `GetItem` and its `MEMORY.md` `GetObject`) and no awaited one. `personal_tools` is in the Runtime's warm-up imports, so the first build in a process doesn't block the event loop on the import (about 40–90 ms before, 2 ms after).

Nobody reviews a headless run's saves, so two things stand in for a reviewer. First, a scheduled run can't rewrite the whole `MEMORY.md`: it saves a file, and the file's line is added to the index. Second, the Memory page shows the content check's findings on each file of an assistant's space as it is read (`read_entry_for_page`), so in `warn` mode the owner sees what a run saved. `block` refuses the save outright.

### 6.2 What goes in memory and what stays in the thread's notes

The standing thread's notes (`chief-of-staff-thread.md` §7.1) and the memory space would otherwise overlap in one section. The split:

| Holds | Where | Why |
|---|---|---|
| People, priorities, preferences, how the user likes things done: what stays true | **Memory space** | Durable, the user curates it, every turn reads its index |
| Open loops: who owes whom what, each tied to the email or item it came from (§6.4) | **Thread notes**, structured | Opens and closes on events outside the thread. Shared by the brief and the watcher, which a schedule's own `tracking` (on `SCHEDSTATE#`) is not |
| For the brief, Talked through, What lands, Requests: what the assistant said and how it landed | **Thread notes** | Changes daily. Reaches the model only in a user message, so the nightly sweep can rewrite it without touching the cached prefix. A memory edit every night would rewrite each thread's history behind the memory cache point |

So for a scope with a memory space, the sweep (`apis/shared/threads/sweep.py`) **writes no "About the user" section**. During the thread's turns the assistant saves durable facts itself with `memory_save`, which is what the tool and the blueprint's instructions are for. Scopes without a memory space (an ordinary Agent's thread) keep the section as today. This is one branch in the sweep's request on a fact the worker already has (the scope's Agent record), and the notes cap and validation are unchanged.

As built (PA.6): "a scope with a memory space" is a personal copy whose record carries `personalSpaceId` (`adoption.has_memory_space`). A project harness keeps the section: its memory is the project's, reached through propose and review, and the notes' "About the user" is about one member. A copy set up while Memory Spaces were off keeps it too, until `GET /assistant` backfills a space. A scheduled run already reads the copy's record before it runs (`adopt_before_run`), so it passes the answer on and adds no read. An inbox resume or a task card's result has read no record, so a rotation it causes reads the copy's record once (`scope_has_memory_space`), and only if the day is swept and personal assistants are on. For such a scope, the sweep's request has `memorySpace: true` and no "About the user" lines in `<notes>`. Its user message gets one `<memory_space>` note between the notes and the day, saying the section stays empty. Every other thread's message is byte-identical, and the system prompt and `write_notes` are unchanged (the prefix digest is still pinned). The worker is what holds the rule: `apply_sweep(keep_about_user=True)` keeps the section exactly as stored, whatever the sweep proposed, an empty list included. So a Runtime from before the field, which ignores it, can't add a line either. **An existing "About the user" section is kept, read-only to the sweep.** The sweep can't add, change or drop a line in it. The user can still edit or clear it in Notes, and runs still see it in the `<thread>` block and the seed. Nothing is moved into memory automatically, since that would be a memory write nobody reviewed.

### 6.3 Requests and standing instructions

"Stop telling me about bot PRs" is a lasting rule, which is what a watch schedule's `standingInstructions` hold (`proactive-trust.md` §3). The notes' **Requests** section stays the short-lived inbox. When a request has appeared in two sweeps, the sweep proposes it as a standing-instruction change through the existing `instructionSuggestion` path, which only the user's Accept applies. Lasting rules then live in one place the user controls.

As built (PA.6, `apis/shared/threads/request_suggestions.py`), for every scope:

- **"Appeared in two sweeps"** means kept in Requests by two sweeps of different days. The count lives on the `THREAD#` pointer as `requestSweeps`, beside the notes and never in them, so no model sees it: `{key: {sweeps, lastDay, suggestedAt?, outcome?, suggestionId?}}`. The key hashes the request's content words, so a re-dated or re-spaced line keeps its count. A sweep counts each request it kept once, on its day. A request the sweep dropped loses its count. The counts are written after the notes, with one `UpdateItem` of their own, conditional only on the pointer existing; rotation is single-flight, and a user's notes edit never touches them. A rotation where the user's edit won skips this step. No new table, index or read.
- **What is proposed** is the rotating schedule's current standing instructions with the request (its date prefix removed) added as a new line, validated as an edit would be. Past 2,000 characters nothing is proposed. A request whose words are mostly in the instructions already is marked `covered` and never proposed. The reason names the day the request was noted.
- **Bounded and never twice.** At most one suggestion a sweep, oldest request first, on the schedule whose run rotated the thread (a watch schedule that posts there). `record_suggestion`'s own condition keeps one pending suggestion a schedule and none within seven days of the last. A request put to the user is marked `suggestedAt` and never put again, whether they accept, dismiss or ignore it. Marks for requests no longer in the notes are kept, newest first, within 20 entries. A suggestion the cooldown refused marks nothing, so a later sweep tries again. A rotation by a task card's result has no schedule, so it only counts.
- An accepted suggestion leaves the Requests line in the notes; the user or a later sweep drops it.

### 6.4 Open loops: what happened outside the thread

**The gap, seen on dev (2026-12-03).** The dev chief of staff's notes kept three "user needs to reply to…" lines for days after the user had dealt with them by email. When asked, the assistant searched sent mail, and it could only *guess* from senders and keywords: one item looked handled, and two had a newer message from the other person that the reminder never noticed. The cause is in the design, not the model:

- **Only the nightly sweep writes the notes, and it has no tools.** It sees the old notes, the day's thread conversation and the landing signals (`chief-of-staff-thread.md` §7.3), all of which come from inbox and thread rows. A reply sent from the user's mail app leaves no trace in any of them, so the sweep can't close the line.
- **The runs that can read mail can't change the notes.** The brief and the watcher read the notes in their `<thread>` block and are told not to re-raise what was talked through. Nothing asks them to check a line is still true, and `report` has no way to say "this one is done". `chief-of-staff-thread.md` §13 decision 4 (no thread-only notes tool in v1) left the sweep as the only writer.
- **The lines are free text.** "Reply to Sam about the deadline extension" carries no message id, so checking it means guessing.
- **There were two homes.** The model also looked in an empty "open loops" page in project memory (`email-triage-project-epic.md` §5.2) while the real list was in the notes.

For a fleet this matters more than for one developer. Most of a user's real follow-through happens in their mail, calendar and course site, not in the thread. And a reminder for something already done is the quickest way to teach a user to stop reading the brief.

This is standing-threads work and helps every scope, so it is planned as its own PRs (OL.1–OL.3, §13) that the personal assistant then relies on.

**1. Open loops become a structured section of the notes.** A new `openLoops` section, at most 15 entries, each:

```
{id, text, ref: {source, kind, id}, waitingOn: "user" | "other", since, due?}
```

Each `text` is at most 200 characters, and the section has its own cap outside the notes' 6,000-character total, so loops never crowd out the other sections. `source` is the catalog tool id the item came from and `kind`/`id` name the thing itself (a mail thread, a calendar event, an issue), so nothing here is specific to one provider. A loop is born with its reference: a watch run's `report` items already carry a stable `key` and a `source`, and the sweep may open a loop from a post (which carries its items) but never from free text without a reference. Loops replace commitments that land in For the brief today. The chief-of-staff Memory Space template drops its open-loops page, so there is one home.

**2. The brief checks each loop before raising it.** Before listing a loop, the brief run opens the exact referenced item and checks whether the user has acted since the other party's last message. It reports through a new, additive `report.state.loopUpdates: [{id, status: "closed" | "still_open" | "changed" | "unchecked", toolUseId?, reason?, evidence}]`. `evidence` is one line, for example "replied Dec 2, 4:10 PM". `toolUseId` names the call that checked the loop and is required for `closed` and `changed` (see "What a run needs" below). `reason` is required for `unchecked`: `tool_missing`, `auth` or `error`. The worker applies the updates to the notes under `notesVersion`, as it applies `wakeAt` and `instructionSuggestion` today. A closed loop becomes a What lands line ("Tue Dec 2: replied to Alex about the budget"), and a changed one is raised with what changed ("Jordan wrote back after your reply").

- Cost: one lookup per open loop, once a day, capped at 10. It runs headless, so nothing is added to any interactive turn's path.
- A loop whose source the user hasn't connected, or has removed, is kept and shown as "can't check", never closed silently. The Sources screen (§5.2) warns before removing a source that open loops depend on.
- `report` is an existing tool and this is an optional argument, so per CLAUDE.md it needs no flag of its own: a test pinning the new spec's digest and `measure_tool_spec_tokens.py` re-run against dev, with the growth stated in the PR.

**3. The user can close a loop at once.** A **Done** control on each loop in the web Notes panel, and swipe-to-done (with a VoiceOver Mark done action) in the iOS Notes sheet on the Today tab, both through `POST /threads/{scope}/loops/{loopId}/done` (`apis/shared/threads/loop_done.py`). The server, not the client, rebuilds the notes: it removes the loop, adds a dated What lands line ("Fri Dec 4: Marked done: …", held to the section's and the notes' caps by the sweep's own trim rule), writes under `notesVersion`, re-reads and tries once more on a conflict with a sweep, a brief's `loopUpdates` or another device (then 409), and answers with the new notes. A loop that is no longer open answers 200 with the notes as they stand, so a retried tap or a second device is harmless. It was not built on `PUT /threads/{scope}/notes`, because that replaces the whole body, so each client would have to rebuild the notes and iOS would go from reading them to encoding them. Both clients are optimistic: the loop leaves at once and comes back where it was, with a message, if the server refuses. Saying "handled that by email" in the thread still takes effect only at the night's sweep. Closing it immediately would need a small thread-only `close_loop` tool, which reopens decision 4. Revisit that after the ST.7 readout.

**4. Later: cheap checks between briefs.** Triage (`quiet-watcher-triage.md`) already replays a watcher's read-only calls and compares fingerprints without a model call. It could re-fetch each loop's referenced item the same way, and call the model only for loops whose item changed. That gives same-hour updates for a few fingerprints per run. It depends on the source's read tool being read-only for triage (`PARALLEL_SAFE_TOOLS` or an MCP `readOnlyHint`), which the dev watcher's tools aren't today. Provider push (for example a Gmail watch on Pub/Sub) is not proposed: it is new infrastructure per provider, and the brief's check plus the watcher's cadence is close enough.

**What a run needs to check a loop.** A headless run acts as the user: the worker mints a Cognito token from the user's headless grant (`apis/shared/harness/auth.py`), which forward-auth MCP servers accept, and vault OAuth connectors get the user's own token. A run of an Agent uses that Agent's bindings. A read call is never blocked: a tool with no read-only annotation is `unclassified`, audited and otherwise unchanged (`agents/main_agent/core/action_audit.py`). That is most of it, but four things have to be guaranteed, or a loop is either never checked or closed with no check behind it.

1. **The brief is shown the loops.** The `<thread>` block shows a brief only the sections in `_BRIEF_SECTIONS` (`apis/shared/threads/run_block.py`). OL.1 adds `openLoops` to it, each loop with its `id` and `ref`, and the watcher's block shows loops too, so it doesn't report as new something already tracked as a loop.
2. **A missing tool never reads as a closed loop.** An MCP server that refuses the `tools/list` pre-flight simply doesn't register its tools. Interactively the user sees a Connect prompt; a headless run has no one to show it to. A missing OAuth consent pauses the whole run as waiting on the user, so one connector can stop the brief. And on dev, Canvas (forward-auth) didn't register on a headless run on 2026-11-26, for a reason never found. So a loop the run can't check comes back `unchecked` with its reason and stays open, and the brief says it couldn't check rather than leaving it out. The worker counts `unchecked` per source on the notes. After three runs in a row it posts one connection-health line in the thread ("I can't reach your mail. Reconnect it in Sources."), once until the source checks again.
3. **No closure without a check behind it.** The worker joins each `closed` or `changed` update's `toolUseId` with the run's tool trace, the way it joins the triage probe (`watch_probe.py`). It refuses the update, and logs it, unless the trace has a successful call with that id to a tool of the loop's `ref.source` on this run. A model that wants a tidy list can't close loops it never looked at. This is the one guard instructions can't provide.
4. **The run can report.** `report` is built only on a headless `run_mode: "watch"` turn, so only a watch-mode brief can reconcile loops. A blueprint's schedules are all watch mode (§3.1). For other scopes, a standard-mode brief still reads the loops in its block but can't update them, which the brief schedule's settings say.

Two smaller points. **Loop sources' read tools should be marked read-only** (an MCP `readOnlyHint`, or the catalog's entry), which drops the audit row per check and is a prerequisite for step 4. A blueprint requires it of each loop source. And **setup and version adoption check** that each loop source's read call is actually in the copy's bindings, including when a binding is scoped to only some of a server's tools (`toolId::mcpToolName`), so a blueprint can't name a check its users' copies can't make.

**What the blueprint adds.** A blueprint names its **loop sources**: for each source tool that can carry a loop, the read call that checks one (for example a mail tool's "get thread", an issue tool's "get issue"). The read tool for each loop source the user connected is added to the copy's required tools, and the reconcile step is part of the brief's locked prompt, so every user's assistant checks before it reminds. PA.8's readout measures the **stale reminder rate**: briefs that raised a loop the user had already acted on.

As built (PA.6b, `materialize.py`, `checks.check_loop_sources`, `apis/shared/tools/read_only.py`):

- **One read-only judgement.** `is_read_only` (`apis/shared/tools/read_only.py`) is what `runs_in_parallel` asks for concurrency, the action audit, the watch probe and triage, and what the blueprint check asks about a read call. app-api holds no live MCP session, so it can't see a server's `readOnlyHint`, and a loop source's read call needs the catalog's mark even when its server declares the hint. A catalog tool entry gains **`readOnly`**, an admin's tick beside `writes` (never both), which the admin tool form now sends and which the Runtime honours too. The agent build records each MCP client's marked names where it records its `writes` names (`register_catalog_read_only`, a weak map keyed on the client, filled by the external-MCP integration and `resolve_gateway_tools`), and `runs_in_parallel` reads that map, so the check and the Runtime cannot disagree. A server's `destructiveHint` still wins, and an entry stored with both marks reads as a write (fail closed); the admin form shows Read-only disabled on a row marked as a write. No entry is marked today, so no call changes class until an admin ticks one; from then on that call overlaps its batch, writes no `RUNACT#` audit row, and can be in a watcher's triage probe. The form also stopped dropping an entry's `writes` on save.
- **The blueprint's check.** The draft's shape is validated on save (a source named twice, a read call on another source, a source with `::`, more than 20). Every read returns the blocking checks, field `loopSources`, and publish refuses while any blocks: an unknown or disabled source, a read call its server's curated list doesn't name (`tool_unknown`), an MCP source with no tool (`loop_read_whole_server`), a forbidden read call (`tool_conflict`), and a read call that isn't read-only by the function above (`loop_read_not_read_only`). A role assigned the blueprint that grants a loop source (whole or any of its tools) or is required to have it, but not its read call, gets a non-blocking `role_tool_not_granted` on `loopSources`, as a required tool does: its members' briefs would report those loops `unchecked`. The read call's name is the one the model calls: `<target>___<tool>` on the Gateway, the tool's name on an external server, the id for a built-in. The editor's **Loop checks** field takes one read call per line.
- **On the copy.** Setup, `PATCH` and adoption (app-api and the worker) apply `effective_required`: the read call of each loop source the copy connects, through a required ref or a user source (a whole server or any of its tools), joins the required tools, canonicalized through `parse_scoped_tool_id`, and leaves the user's sources if it was there. It is skipped when forbidden or already covered, and a source the user picked only as its own read call stays their pick. Then `unbound_loop_reads` confirms each connected source's read call is covered by the bindings, scoped refs included. **Decision:** everything a blueprint can get wrong is refused at publish, and on a copy the rule always binds the read call, so a miss there can only be a bug: it is logged (`personal_assistant_loop_read_unbound`) and the copy is still written. A role that doesn't grant the read call is the existing degrade with notice (`access.unavailableTools`, §5.3), and the brief then reports that loop `unchecked`, never closed. `SOURCES_RULE` is not bumped: only versions that carry `loopSources` change a copy, and they reach it through adoption.
- **Removing a source. Decision: a 409 the user confirms.** A `PATCH /assistant` whose sources would leave unbound a server the copy binds today, while open loops in the copy's thread notes name it as `ref.source`, answers 409 `{detail, code: "open_loops", openLoops: [{id, text, source}]}`, and the client sends the same change again with `confirmOpenLoops: true`. The notes are read (one `GetItem` on the `THREAD#` pointer) only on that path and only when the save unbinds something; an unreadable thread doesn't block the save. The web shows the loops under the Sources picker with **Keep it checkable** and **Remove anyway**, and iOS as an alert. A loop whose source was removed stays open and reads `unchecked`.
- **The brief's prompt.** OL.2's `<loop_check>` block (`build_watch_prompt`) already tells a brief shown loops to check each one before it reminds, for every scope, so the locked prompt is unchanged.
- **Cost.** A copy's required tools are in its `toolConfig`, so a version that adds a loop source rewrites each copy's cached prefix once, when it adopts that version, never per turn. Nothing is added to the turn path (`test_turn_path_io_inventory.py` is unchanged).

**What is code and what is instructions.** The code decides where loop state lives and who may change it. The instructions decide how the agent judges a loop.

| Piece | Kind | Why |
|---|---|---|
| `report.state.loopUpdates`, applied by the worker under `notesVersion` | Code: **the one architectural choice** | Makes headless runs a second writer to the notes, beside the sweep, through `report` and checked by the worker. Without it nothing a run learns persists: the brief can see a loop is handled but can't record it, so it re-checks (and pays) every day and the sweep keeps the line |
| A closure must cite a call in the run's tool trace | Code | The worker refuses a `closed` or `changed` update with no matching call to the loop's source (guarantee 3 above), so a model can't close loops it never checked |
| `ref: {source, kind, id}` on each loop | Code (schema and validation) | Lets a run check the exact item rather than guess by keyword. A reference squeezed into free text would work for the model but not for the worker |
| Loops opened only from posts with a reference | Both | The sweep is told to, and the worker drops a loop without one |
| What counts as handled, which call checks it, how a changed loop is worded | Instructions | The brief's prompt; for a personal assistant, the blueprint's locked text |
| Loop sources | Configuration | Blueprint data an admin enters (§3.1), no per-provider code |
| Done controls (step 3) | Code, optional | A small route of its own, so neither client rebuilds the notes |
| Triage re-checks (step 4) | Code, optional, later | An optimization |

**Deliberately not chosen: per-provider checkers in code.** A Python check per connector (for example "is the last message in this mail thread from the user?") would be cheaper and more reliable per check. But it adds code for every connector a deployment might bind, which works against §10. So the model checks with whatever read tool the source provides, and the code only gives the answer somewhere to go. Step 4 sits between the two: code fetches and fingerprints the item, and the model judges only when it changed.

**The smallest fix** is the reference field plus `loopUpdates` and the worker applying them, with the tool-trace check on closures: OL.1 and OL.2 without the client controls. Everything else here is instructions, configuration, or polish that can wait.

**Until OL.2 ships**, a deployment can approximate step 2 with the brief's standing instructions, for example: "Before listing anything I owe someone, search my sent mail for a reply after their last message. If I've replied, say it looks handled instead." It matches by keyword, so it is fuzzy, but it stops most false reminders.

## 7. Schedules

The copy's schedules are ordinary personal watch schedules. Budgets, the action audit, auto-pause, reconnect, answer-from-inbox, triage, push and the daily push limit all apply unchanged. What the blueprint adds:

- **Defaults at setup** (§4.4), including `maxCostPerDay`, which is required under a 60-minute interval anyway.
- **No `enabledTools` snapshot.** A schedule's own tool list is for the default agent. A run of the copy uses the copy's bindings, so a source the user adds reaches the next run without editing any schedule.
- **`blueprintScheduleRole`** (`"brief"` or `"watch"`) on each, so adopting a new version (§4.3) can update `promptText` and `standingInstructions` **only if the user hasn't edited them**. The schedule keeps a hash of the last blueprint text it was given (`blueprintPromptHash`). If the current text matches it, the update applies; if not, the user's edit wins and the schedule screen offers the new default.
- The user may change times, pause a schedule, or delete one. Deleting the brief doesn't delete the assistant. The assistant's settings can add the blueprint's schedule back (PA.7).

The Schedules tab (iOS) and page (web) show the copy's schedules like any others, labelled with the assistant's name.

As built (PA.5, `apis/shared/personal_assistants/schedules.py`):

- **Setup** (`POST /assistant {…, brief: {hourLocal}, timezone}`) makes each of the version's schedules with `create_scheduled_prompt`, as the caller's: `assistantId` the copy, no `projectId`, `mode: "watch"`, `postToThread`, no `enabledTools` and no `modelId` (a run uses the copy's bindings and model, so an adoption reaches the next run with no schedule write), `ownerEmail`, and the blueprint's `includeHeld` (brief only), `actWithoutAsking` (only the entries the caller's own grants would let them add on the Schedules page, `exemption_granted`, shared with that page's check), `activeHours` (interval only), the version's `standingInstructions` and its `maxCostPerDay`, or the deployment's `SCHEDULE_DEFAULT_MAX_COST_PER_DAY` where one is required and the version has none. The brief takes the user's hour; every schedule takes their zone. Labels are "{assistant name}: brief" and "{name}: check-in" ("check-in 2" for a second watch schedule). Setup refuses before writing anything (400) without a `timezone` when the blueprint has schedules, or when they would pass the user's schedule cap; if a schedule write fails after the copy is written, the schedules made so far and the copy are removed (503), so a retry isn't refused as a second copy. Before it counts room it removes any schedule still tied to an assistant this user no longer has (a delete that failed partway), and `DELETE /assistant` with no copy does the same sweep. Setup makes no schedules unless scheduled runs, proactive runs (watch mode) and standing threads (`postToThread`) are all on; a copy made while they were off, or a PA.2 copy made before this, has none until PA.7's "add it back". Adoption never creates them, since it can't tell "never had them" from "deleted them".
- **The interval floor.** A blueprint's interval under `MIN_INTERVAL_MINUTES` (15) is refused at save, and `create_scheduled_prompt` refuses one for every caller, as the schedule routes already did.
- **The headless grant** (§4.4 step 5): creating a schedule on the web never made a grant; the Schedules page's *Enable scheduled runs* does (`POST /runs/grant`). Setup does the same through `enable_grant_if_possible` (`app_api/runs/grant_access.py`, where grant resolution now lives for `/runs` and its other callers too), the same pin from a web session, and the phone or the terminal use an active grant as they do for Run now. With none, setup still succeeds and answers `scheduledRunsEnabled: false`, so a client can send the user to turn scheduled runs on; the first run would otherwise pause with `reauth_required`.
- **Ids.** Every blueprint schedule has a stable `id` (`s-` and 8 hex), assigned when a draft is saved and kept across edits and versions; the editor sends it back, and a client that sends none keeps the draft's id for the schedule in the same place with the same role. A draft saved before ids gets them once, at its next publish. Reordering, adding or removing schedules never moves a copy's schedule onto a different blueprint schedule.
- **The link.** Each schedule carries `blueprintScheduleId`, `blueprintScheduleRole`, `blueprintVersion`, and per text a hash and the version it came from: `blueprintPromptHash` / `blueprintPromptVersion` and `blueprintInstructionsHash` / `blueprintInstructionsVersion` (sha256, 16 hex, of the text with line endings normalized to LF, so a CRLF text from the API still matches). The two texts are judged apart, so a user who rewrites the standing instructions still gets the admin's better prompt. `customized` means a text no longer matches the version its hash came from, so an edit reverted by hand reads as not customized again. A schedule made from a version with no ids carries no id or hashes and never follows.
- **Adoption.** A schedule behind its copy's version syncs against the blueprint schedule with its id: a text that still hashes to what the blueprint gave becomes the new version's, and an edited one is kept; `blueprintVersion` moves either way. `actWithoutAsking` only narrows: an entry the admin removed between the schedule's version and the new one is removed from the schedule, and nothing is ever added, so a user's own exemptions stay. Each sync is one conditional `UpdateItem` on the version, the texts and hashes it read and `actWithoutAsking`, so an edit that lands between read and write wins (a text the user cleared is conditioned on `attribute_not_exists`), and a lost or failed sync leaves the version behind for the next read. A version whose blueprint no longer has that id **detaches** the schedule: its hashes and text versions are removed, so it never follows again and is never re-pointed; it stays the user's. A version that adds a schedule creates nothing (PA.7's "add it back" is the path). Times, budget, window, `includeHeld` and switches are the user's and never synced. `GET` and `PATCH /assistant` sync every schedule of the copy after adopting; the scheduled-runs worker syncs the schedule it is about to run right after `adopt_before_run`, so that run already sends the new prompt (`sync_before_run`, which never raises). Both responses list the copy's schedules (`schedules[]`, with `role` and `customized`).
- **Add it back** (PA.7). `GET`, `PATCH` and `POST /assistant` list `missingSchedules`: each schedule of the copy's version that no schedule of the copy links to by `blueprintScheduleId`, as a summary (`id`, `role`, `label` in the copy's name, `cadence`, `hourLocal` unless an interval, `weekday` for weekly, `intervalValue`/`intervalUnit`, `activeHours`). It is empty while setup would make no schedules, and when the copy's schedules can't be read, so a failed read never offers a duplicate; a schedule with no id is never listed. `POST /assistant/schedules {blueprintScheduleId, timezone, hourLocal?}` (cookie session, 404 after auth while the flag is off) adopts first, then makes that one schedule exactly as setup would, label included (`setup_schedule_args(..., only_id=)`), checks the user's schedule cap first, turns scheduled runs on like setup, and answers the state (201). It refuses 400 while setup would make no schedules, 404 with no copy or an id the current version doesn't have, 409 when the copy already has it, and 503 when the copy's schedules can't be read. The offer also lists the version's schedules (`offer.schedules`, the same summary) so setup can default the brief's hour and show what will be made.
- **Delete.** `DELETE /assistant` removes every personal schedule whose `assistantId` is the copy, after the copy; schedules a failed delete left behind are swept by the next `DELETE` or setup.
- **Cost.** Nothing reaches the turn path. A watch run's user message changes only when an adoption changes its text, which is a new message, not a cached prefix.

## 8. Clients

The flow is the same on both clients, and nothing in it is specific to a deployment.

- **Entry:** while the flag is on and `GET /assistant` offers a blueprint, the Today tab's empty state (`ios/AgentCore/TodayView.swift`, "Nothing here yet") becomes **Set up your assistant**. The Today tab is then shown even before any thread exists. On the web, a sidebar entry and, from PA.7b, the assistant's own page (§8.1).
- **Setup:** the blueprint's name and pitch; the `aboutPrompt` question; Sources (§5.2); brief time (defaulting to the blueprint's hour, time zone from the device or browser); and a final screen that walks through the sign-ins the chosen sources need. The setup ends by asking for notification permission, from this offer only (as `push-notifications.md` requires).
- **Settings:** name, about, sources, schedules, a link to the memory space, and Delete. From PA.7b they are on the assistant's page on the web, not under the user's Settings (§8.1).
- The thread, posts, task cards, the task list (`chief-of-staff-thread.md` §9.11) and the composer are the standing thread's, unchanged.

As built (PA.7, web): everything sits behind `features.personalAssistants` (the `FEATURES` token, `canMatch` on both routes). `PersonalAssistantService` (`src/app/personal-assistant/`, `providedIn: 'root'`) holds the `GET /assistant` state in signals, loads once per tab, and reads a 404 (flag off server-side) as nothing offered. The sidebar's **Set up your assistant** entry shows only while there is an offer and no copy. `/assistant/setup` is three steps (about, Sources with recommended ticked, the brief's hour defaulting to the blueprint's with the browser's zone) and a last screen listing `access.signIns` with Sign in through the existing consent flow, and a link to the Schedules page when `scheduledRunsEnabled` is false. The web asks for no notification permission here: browser notifications are asked for only from the needs-input offer or Settings (see `CLAUDE.md`, Handoffs). Settings → Assistant edits name and about, Sources (Save sends `PATCH` only when something changed), lists the copy's schedules with *Customized* and *No longer updated* notes and the `missingSchedules` with **Add it back**, links to the memory space, shows the adoption notice until dismissed, and deletes behind a confirmation that first offers the space's export (`GET /memory/spaces/{id}/export`, the existing zip). The Sources picker groups by category, locks required sources ticked, says per OAuth source whether the user is signed in, lists a narrowed server (`wholeServer: false`) tool by tool, and opens a whole server's tools when one of them is picked or required on its own (a blueprint can recommend one tool of a server), so a pick is never hidden. A copy's conversation never offers Pin (`launchCardView`, any `kind`).

As built (PA.7, iOS, `PersonalAssistantModel` and `SourceSelection` in AgentCoreKit, `AssistantSetupView` and `AssistantSettingsView`): a 404 from `GET /assistant` reads as nothing offered, and every field decodes leniently. With no thread yet, Today shows the offer's emoji, name and pitch with **Get started**, then "Your assistant is ready" until the first post. The setup sheet asks the name and the `aboutPrompt` question, lists Sources (recommended on, required on and locked, a narrowed server tool by tool, a whole server with tools picked on their own marked "Some of its tools" and kept), the brief's hour in the phone's zone, and ends on the sign-ins (the existing connector flow), the scheduled-runs warning when the server says so, and **Turn on notifications**, the only place setup asks. **Assistant settings** in the menu on the thread's name in Today opens settings: name, about, Sources (`PATCH` with only what changed), the adoption notice until dismissed, schedules with *Edited — keeps your version* and *No longer updated by your admin*, **Add it back**, and Delete on its own sheet, which first offers the memory zip through the share sheet.

Known gap, left for later: `notice.removedSources` are refs, so a source the blueprint now forbids (no longer in the Sources list) shows by its ref. PA.7b closed the other two PA.7 left: `scheduledRunsEnabled` now comes on `GET` and `PATCH` too, and the copy's view carries the blueprint's `aboutPrompt` (§8.1).

### 8.1 Onboarding (PA.7b)

PA.7 let a user set an assistant up, but never said what they were setting up. The brief, the thread, memory and asking before acting went unexplained, and the settings sat under the user's own Settings, away from the assistant. PA.7b adds an onboarding that teaches those four things while it collects what the assistant needs, moves the settings onto the assistant's own page, and gives the phone a first-run flow. It needs no new flag: everything stays behind `features.personalAssistants` / `PERSONAL_ASSISTANTS_ENABLED`, and a 404 from `GET /assistant` still means nothing is offered.

**What the onboarding says and asks (web and iOS).** Five steps. Nothing is written until the last input step.

| Step | What it shows | What the user enters |
|---|---|---|
| **1. Welcome** | "Create your personal assistant", the offered blueprint's emoji, name and description, and four short lessons (below). **Get started** and **Not now** | Nothing |
| **2. About you** | What the assistant is told at the start, and that this is where its memory begins | Its **name** (the blueprint's by default) and the answer to the blueprint's `aboutPrompt` (at most 2,000 characters) |
| **3. Sources** | "What may it read?" It reads only what is ticked; required sources are locked on; some ask for a sign-in, done at the end | **Sources** (§5.2), recommended ones ticked |
| **4. Brief and check-ins** | Every schedule the blueprint makes, that they post to the thread, and that a check-in stays quiet unless it finds something | The **brief's hour**, in the browser's or the phone's time zone |
| **5. Ready** | When the first brief arrives and where the thread will be; the sign-ins the chosen sources need; scheduled runs, if they aren't on; notifications (iOS only) | Sign-ins, and on iOS **Turn on notifications** |

The four lessons, the same words on both clients and again on the assistant's page under **How it works**:

- **A morning brief and check-ins.** "Each morning it reads your sources and sends a short brief. During the day it checks in only when something needs you."
- **One ongoing thread.** "Everything it sends lands in one thread, like a text conversation. Reply there and it picks up from what you said."
- **It remembers.** "It keeps notes on your people, priorities and open loops. You can read, change or delete them at any time."
- **It asks first.** "It reads on its own. Before it sends, changes or deletes anything it asks you, unless that action is already allowed on its schedule."

Then one line that says who decides what: "You choose what it reads. Your admin sets how it behaves." The last lesson is hedged on purpose: a blueprint's `actWithoutAsking` (§7) can exempt a call, so "always asks" would be untrue for some deployments.

The web shows steps 2–4 with "Step *n* of 3"; Welcome and Ready aren't counted. On the phone, Welcome is one screen, steps 2–4 are PA.7's one form (each section's footer carries that step's explanation), and Ready is the last screen.

**Discovery: the web sidenav.** The assistant's slot sits above Threads (`AssistantEntryComponent`) and reads the one `GET /assistant` the sidebar already makes.

| State | The slot shows | A click goes to |
|---|---|---|
| The flag is off, the route 404s, the read failed, or neither `assistant` nor `offer` | Nothing | |
| `offer` and no `assistant` (not onboarded) | **Create a personal assistant**, and under it "A morning brief and check-ins in one thread" | `/assistant/setup`, the onboarding |
| `assistant` (onboarded) | The assistant's emoji and name; under it the thread's newest line with its unread dot, or **Start chatting** while there is no thread | The thread's current day session, started first if there is none (§8.2). A gear on the row always opens `/assistant` |

It is shown without the user adding it, and it isn't one of the entries the user arranges under Edit sidebar: it is an offer, and after setup it is a conversation, not a page link. Its text is the client's, not the blueprint's, so it reads the same in every deployment (§10). Once the slot shows the assistant, its thread is left out of the Threads list below, so it is never listed twice; if the assistant's state can't be read, the thread stays in Threads.

**The assistant's page, and where each setting moved.** The settings live on a page of the assistant's own, `/assistant` (`canMatch` on the flag). Settings → Assistant is gone, and `/settings/assistant` redirects to `/assistant`.

*Why a page and not the thread view.* The thread is made by its first post (§4.4), so a user who finishes onboarding in the afternoon has no thread until the next morning, and would have nowhere to change a source or fix a sign-in. The thread's top bar is also the conversation's: it has room for a name and Notes, not for Sources and schedules. So the page is the assistant's home and the two link to each other: the page's header opens the thread, and a thread whose scope is the user's assistant shows **Settings** beside Notes, in the menu on its name.

| PA.7 (Settings → Assistant) | PA.7b (`/assistant`) |
|---|---|
| A heading and one line | A header with the emoji, name and description, **Open thread**, and when the next brief arrives |
| | **Thread**: what the thread is, **Open thread**, **Notes** (the thread's own Notes dialog, also in the menu on the thread's name), and a link to Settings → Notifications where that page exists. Before the first post it says the first brief starts the thread |
| Name, About you | **About you**. The question is the blueprint's `aboutPrompt`, which the copy's view now carries |
| Sources and sign-ins | **Sources**, unchanged |
| Schedules, Add it back | **Brief and check-ins**, unchanged, plus whether scheduled runs are on, with **Turn on scheduled runs** (`POST /runs/grant`, as the Schedules page does) when they aren't |
| Memory link | **Memory**, unchanged |
| | **How it works**: the four lessons, for someone who skipped them or set up on the phone |
| The update notice, Delete | Unchanged |

With no assistant, `/assistant` shows the offer and **Get started**, or says none is offered. `/assistant/setup` with an assistant says so and links to the page.

**Two small backend changes**, both additive, both off the turn path, and both closing gaps PA.7 listed:

- `assistant.aboutPrompt` on every `/assistant` answer: the copy's version's question, read from the version item the state already reads, so no new call. The page and the phone's settings ask the blueprint's question where they said "About you".
- `scheduledRunsEnabled` on `GET` and `PATCH /assistant`, where only `POST` sent it: one read of the caller's headless grant (`get_active_grant`), made only when the copy has a schedule, and `null` when it can't be read, which a client treats as unknown and shows nothing for. A user who set up on the phone, which can't turn scheduled runs on, now sees that on the web page and can fix it there.

**Browser notifications.** The web onboarding asks for no notification permission. An assistant's posts reach the user as the thread's unread dot, the bell and the phone's push, and none of those needs the browser's permission; that permission is still asked only from the needs-input offer and Settings → Chat Preferences (root `CLAUDE.MD`, Handoffs). Where `features.pushNotifications` is on, Ready adds one line saying the phone app can notify them.

**iOS: first run.** Once the signed-in tabs have read `GET /assistant` and the push status, they decide one of three things. The decision is a pure function in AgentCoreKit (`AssistantOnboarding.prompt`), tested without a UI.

- **Onboarding**, as a sheet over Today: an assistant is offered, the user has none, and this phone hasn't shown the onboarding to this user. **Not now** closes it. It isn't shown again by itself, and Today keeps its **Create a personal assistant** entry, which opens the same sheet.
- **Device setup**: the user already has an assistant (set up on the web or another phone) and this phone hasn't been set up for it. "*{name}* is on this iPhone": its brief and check-ins post to the Today tab; **Turn on notifications**, from this step and never at launch (`push-notifications.md`); the sign-ins it still needs; a note when its schedules run in another time zone than the phone's; and a note when scheduled runs are off, which only the web turns on. It appears only when the phone has something to do, which is when the server sends push and iOS hasn't asked yet, or a sign-in is missing, or scheduled runs are off. Otherwise the phone is recorded as set up and no sheet is shown.
- **Nothing**: no offer, the flag off, a read that failed (decided again at the next launch), or both already recorded.

The assistant's settings on the phone (from the menu on the thread's name) gain **Notifications**, the same switch for this phone the account sheet has (shown when the server sends push), and **How it works**. A notification that was tapped to open the app goes first: the first-run check is skipped for that launch and made on the next.

**How the phone remembers.** Whether a user has onboarded is the server's answer: `assistant` on `GET /assistant`. It is the same on every client and survives a reinstall, so nothing about it is stored on the phone. What only the phone knows is whether it has *shown* the onboarding and whether it has been *set up* for the assistant. Those two booleans are kept in `UserDefaults` (required reason CA92.1, already declared) under one key per server and user, `assistantOnboarding.<server URL>.<first 16 hex of sha256(user id)>`, so a second account on the phone, or the same account on another server, is asked separately, and no user id is stored in the clear. Setting the assistant up on the phone records both. Deleting the assistant clears the record, so a later offer is shown again.

**Open-source lens.** Every string above is the client's own and generic, in the SPA's templates and the String Catalog; the blueprint supplies the name, emoji, pitch and question. No persona, institution or provider is named. A deployment with no blueprint sees none of it, and a deployment without push or without the phone app loses only the lines that mention them.

As built (PA.7b): web in `src/app/personal-assistant/` (`AssistantPage`, `AssistantSetupPage`, `AssistantEntryComponent`, `AssistantHowItWorksComponent`, `onboarding.ts` for the lessons and the first-brief wording); iOS in `AssistantOnboardingView.swift` (Welcome, device setup, the lessons) and `AssistantSetupView` (the form and Ready), presented by `SignedInTabs`, with `AssistantOnboarding`, its `UserDefaults` store and `PersonalAssistantModel.onboardingPrompt` in AgentCoreKit.

### 8.2 The hello: a thread to talk in from the start

Setup used to end with no way to talk to the assistant. The thread was made by the first post, so a user who finished in the afternoon had nothing to open until the next morning's brief, and a blueprint with no schedules never got a thread at all.

- **Setup starts the thread** with one post of kind `hello`, best effort: a failure never fails setup. The text is fixed (`personal_assistants/hello.py`), so it costs **no model call**. It greets by first name when the display name is plainly one, says when the brief arrives and that it checks in (only for active schedules, and only while scheduled runs aren't known to be off), and asks one question.
- **`POST /assistant/thread`** `{timezone?}` answers `{assistantId, sessionId, created}`: the thread as it stands, or started with its hello when there is none. Safe to repeat; two racing starts leave one hello (the pointer's conditional put). 404 with no assistant, 503 while thread storage is unavailable. It covers assistants set up before this and a thread the user deleted. The day turns over in the schedules' time zone, else the caller's.
- **No turn starts by itself.** The sources' sign-ins come after setup, so an automatic first turn would run without them, and it would bill every setup. The user's first message carries the hello to the model as a check-in, like any post.
- **Editing the settings never posts a hello.**
- **The thread goes by the assistant's name.** `GET /threads` answers with the copy's current name and stores it on the pointer when that is stale, which covers a rename and a thread first made under its schedule's label ("*{name}*: brief"). A thread the worker makes takes the name too. Days already past keep their titles.
- The nightly sweep ignores a `hello`, so one nobody answered never costs a model call.
- With no schedules, nothing rotates the thread: it stays one conversation, and compaction handles its growth.

**Web.** Ready's main button is **Chat with *{name}***. Where there is no thread, `/assistant` has **Start chatting** and the sidebar row starts it. Under the hello are three starters ("What needs my attention today?", "Help me plan my week", "What can you do for me?"), until the user writes; pressing one sends it as an ordinary message. They are the client's own constants (`HELLO_STARTERS`), not on the post.

**iOS.** A shipped build shows the hello as an ordinary post (an unknown kind reads as a finding). Starters there need an app change.

## 9. Cost and latency

**Turn path.** No new awaited call before the first token beyond the memory read a project harness already makes (§6.1), started as a task. The instructions are materialized (§4.2), the sources are the Agent's bindings, and degrade-with-notice is a resolver argument. The turn-path IO inventory changes only by the memory-space read for `kind: "personal"`, which PA.3 measures at dev scale and states in its PR.

**Prompt cache.** A copy's prefix moves only when the user edits `aboutUser` or sources, saves to memory (behind its own cache point), or adopts a new version. A publish costs one cache write per active copy, which the admin is shown before publishing (§3.3). Sources are bindings, so their order follows the existing deterministic ordering of an Agent's tools.

**Running cost.** Each user's assistant costs what the dev chief of staff costs: about $0.0075 per brief and $0.004 per watch run on Haiku 5.5 (dev, 2026-11-29), so about $0.20 a day at a 30-minute cadence. The blueprint's cadence and budget are the levers, and an admin rolling this out to 1,000 users is choosing roughly $200 a day at that cadence. The admin page shows the projection (`copies × schedules × runs a day × measured cost per run`). Duet's cadence, a brief plus a check-in every three hours in waking hours, would be about a sixth of that. The blueprint should default to something similar (§12 Q3).

## 10. Open-source lens

- No institution or role name is in the tree. A blueprint's name, instructions and assignments are deployment data, created through the admin page. The setup copy in the clients is generic ("your assistant") and comes from the String Catalog and the SPA's own strings. The one exception is opt-in: three generic starting blueprints (staff, faculty, student) that an operator may seed (§3.4). Nothing loads them, and they name no institution, tool id, model or role.
- `docs-site/` documents how a deployment writes a blueprint, and gives the dev chief of staff's instructions as a worked example with no institution in it.
- A deployment that never writes a blueprint sees nothing: setup is offered only when `GET /assistant` returns one.

## 11. Flag

`PERSONAL_ASSISTANTS_ENABLED` (app-api from PA.1, and the scheduled-runs worker from PA.2) / `CDK_PERSONAL_ASSISTANTS_ENABLED`, `features.personalAssistants`. In development: off by default and in prod, `true` only in the `development` GitHub environment and `environment.development.ts` once PA.1 is merged, so the admin page can be checked there; nothing reaches users before PA.2. It is true only while `STANDING_THREADS_ENABLED` is on, since the assistant's whole surface is the thread.

**No Runtime copy.** The Runtime branches on the Agent record (`kind: "personal"`, `personalSpaceId`), which only the flagged writer creates, as standing threads branch on `threadScope`. That spends none of the V2 environment budget.

It is a **feature switch** once finished: it costs money per user and is a product choice.

## 12. Open questions

1. **One assistant per user, or several?** *Decided (PA.1): one per user, chosen by the rule in §3.2.* v1 offers one blueprint per user. A faculty member who also advises students might want two, but each one doubles their watchers' cost, and the standing thread already supports one thread per scope, so allowing more later is additive.
2. **Should a version update ask first?** §4.3 adopts silently, because the locked part is the admin's to change. The alternative is a "Your assistant was updated" line in the thread. Recommendation: post one `fyi` line in the thread on adoption, with no push.
3. **Run windows.** *Addressed.* Duet runs check-ins only in waking hours. Our schedules ran all day, and quiet hours only hold pushes (`notification_prefs`), so night runs still cost money. An `interval` schedule now takes an optional `activeHours: {start, end}` window, `"HH:MM"` in its own `timezone` (it may cross midnight), and a run that would land outside it moves to the window's next opening, so the closed hours cost nothing (`apis/shared/scheduled_prompts/active_hours.py`, `quiet-watcher.md` §3.1). No flag of its own: absent is today's behaviour. A blueprint's schedules (PA.5) should set one, for example 07:00–22:00, which cuts a 30-minute watcher from 48 runs a day to 30.
4. **The dev chief of staff.** Migrate its project harness, memory and schedules into the first copy (a one-off script), or keep it as the reference and set up a fresh copy beside it. Recommendation: keep it until PA.8's readout, then retire it.
5. **Admin visibility.** Should an admin see a user's assistant settings (sources, schedules) for support? v1 says no beyond counts and cost; the memory space and thread stay the user's.
6. **Many connectors.** Every source's tool definitions are sent on every run, and past 100,000 tokens Haiku 5.5 bills 5x. Proposed: a blueprint `toolLoading: "search"` that keeps a few tools loaded and lets the assistant find the rest (`tool-search-token-bloat-strategy.md`, the design section). Not built.

## 13. PR plan

| PR | Scope | Depends on |
|---|---|---|
| **PA.1: flag and blueprints** (built) | Flag plumbing (app-api, worker, CDK, `platform.yml`, SPA flag); `BLUEPRINT#` store with versions; admin routes and page; role assignment; scope `admin.personal_assistants`. As built: the flag reaches app-api only (`personalAssistantsOn`, true only while standing threads are on); the worker gets it with PA.2, the first change that reads it there. The store, checks and the one-assistant rule (§3.2) live in `apis/shared/personal_assistants/`, the routes in `app_api/admin/personal_assistants/`, the page at `/admin/personal-assistants` (admin chrome, `canMatch` on `features.personalAssistants`). The template picker's scan was narrowed to `TEMPLATE#` items. Publish cost preview and copy counts move to PA.2 | — |
| **PA.2: the copy** (built) | `kind: "personal"` on the Agent model; `is_hidden_agent` and the `is_project_harness` call-site audit (§4.1); the `PERSONAL_ASSISTANT` pointer; `GET/POST/PATCH/DELETE /assistant`; materialized instructions; version adoption (§4.3) in app-api and the worker. As built: the owner resolves as `viewer`, so generic Agent writes refuse the copy; one pointer per user (SK `PERSONAL_ASSISTANT`); per-version counts `copiesV{n}` on the blueprint, moved in every setup, adoption and delete transaction; `modelProvider` kept on each version for the worker; degrade with notice for a copy (moved here from PA.4); the worker gets the flag, the two table names and a `GetItem`/`UpdateItem` grant only while `personalAssistantsOn`; the publish cost preview and copy counts on the admin page | PA.1 |
| **PA.3: memory** (built) | Space from the template at setup; the `mine`-only scope tools and prompt block for `kind: "personal"`; memory lint; the turn-path measurement. As built (§4.4, §6.1): an assistant space is marked by `assistantId`, linted, unshareable, and deletable on its own only once no copy names it; four scope-less tools with no propose; the load is two concurrent reads and no awaited one | PA.2 |
| **PA.4: sources** (built) | Required, recommended and forbidden enforced on write (PA.2 already refuses a forbidden source and drops one on adoption); degrade with notice moved to PA.2. As built (§5.2): a whole server one of whose tools is forbidden is refused at setup and `PATCH` and dropped on adoption, and the blueprint check uses the same rule; refs are canonicalized as the resolver reads them; a copy made before PA.4 is re-checked once on its current version (`sourcesRule`); a required tool is never stored or checked as a source; the offer pre-ticks only recommended tools the caller's role grants; `GET /assistant/sources` lists the Sources screen; `access.signIns` names the connectors the copy needs; a copy's `agent_notice` names "your assistant's" setup. Nothing on the turn path | PA.2 |
| **PA.5: schedules** (built) | Schedules created at setup; `blueprintScheduleRole` and `blueprintPromptHash`; updates on adoption. As built (§7): `brief.hourLocal` and `timezone` on setup; personal watch schedules on the copy with no tool snapshot; a stable `id` on each blueprint schedule, linked as `blueprintScheduleId` (a schedule whose id leaves the blueprint detaches); `blueprintVersion` and a hash plus source version per text, so prompt and standing instructions follow apart; `actWithoutAsking` narrows on removals only, and setup keeps only exemptions the caller is granted; sync in app-api's `GET`/`PATCH` and the worker before each run, conditional on what it read; a 15-minute interval floor in the blueprint and `create_scheduled_prompt`; no schedules unless proactive runs and standing threads are on; setup undoes itself on a failed write; setup turns scheduled runs on (`scheduledRunsEnabled`); `DELETE` removes the schedules; blueprint schedules gain `activeHours` and `weekday`, in the model and the admin editor | PA.2 |
| **PA.6: notes and memory split** (built) | The sweep skips "About the user" for scopes with a memory space; repeated Requests proposed as standing instructions. As built (§6.2, §6.3): a copy with `personalSpaceId` is the only such scope; a scheduled run passes the copy's record it already read, and a resume's or task card's rotation reads it once; the request says `memorySpace` in its user message only (prefix digest unchanged), and the worker keeps an existing "About the user" read-only to the sweep; a request kept by two sweeps is proposed once, through `record_suggestion`, to the rotating schedule, counted in `requestSweeps` on the `THREAD#` pointer | PA.3, standing threads ST.5 |
| **OL.1: open loops in the notes** (built; standing threads, any scope) | The `openLoops` section and its validation; the sweep opens loops only from posts with a reference; `openLoops` in the brief's and the watcher's `<thread>` block with ids and refs; the chief-of-staff memory template drops its open-loops page. As built (`chief-of-staff-thread.md` §7.1–§7.2): the loop id is derived from `ref.source` and `ref.id`; `apply_loops` keeps a new loop only if its ref names one of the day's post items and its text shares a content word with that item (date words aside); a brief post's own item is never offered | ST.5 |
| **OL.2: the brief checks loops** (built) | `report.state.loopUpdates` with `unchecked` and `toolUseId` (digest pinned, tokens measured); the worker joins closures with the run's tool trace and refuses one with no matching call; applies the rest under `notesVersion` and writes What lands lines; counts `unchecked` per source and posts the connection-health line after three runs. As built (`chief-of-staff-thread.md` §8.4): the Runtime stamps each unattended call's `tool_result` with its catalog tool id, which is the one mapping from a call to a source; `report.items[].toolUseId` carries that stamp onto a post item, so a loop opened from it is checkable; the spec grew 230 tokens | OL.1 |
| **OL.3: Done from the clients** (built) | `POST /threads/{scope}/loops/{loopId}/done` (removes the loop, adds a "Marked done" What lands line under `notesVersion`, one retry on a conflict, idempotent); Done in the web Notes panel; a read-only Notes sheet on iOS's Today tab with swipe-to-done | OL.1 |
| **PA.6b: loop sources** (built) | The blueprint's loop sources, each required to be read-only; their read tools added to the copy's required tools; setup and adoption check each read call is in the copy's bindings, scoped refs included; the warning on removing a source with open loops. As built (§6.4): one read-only judgement (`is_read_only`) for the Runtime and the blueprint check, with a catalog `readOnly` mark both honour; publish refuses a loop source that can't be checked; the read call of a connected source is required on the copy, and a miss only logs; removing a source open loops name is a 409 `open_loops` until confirmed, on the web and iOS; `<loop_check>` already asks the brief to reconcile | OL.2, PA.4 |
| **PA.7: clients** (built) | Setup, Sources and Settings on the web and iOS; the Today tab's entry state. As built (§7, §8): `POST /assistant/schedules` adds back a blueprint schedule the copy lacks (`missingSchedules` on the state, `offer.schedules` on the offer); the web's sidebar entry, `/assistant/setup` and Settings → Assistant; iOS's Today entry, setup sheet and Assistant settings; Delete offers the memory export first; no Pin on a copy | PA.2–PA.5 |
| **PA.7b: onboarding** (built) | An onboarding on the web and iOS that teaches the brief, the thread, memory and asking first while it collects the name, about you, Sources and the brief's hour; the sidenav's **Create a personal assistant** entry and its onboarded row; Settings → Assistant moved to `/assistant` (the old path redirects) with the thread's Notes, the scheduled-runs state and How it works; **Settings** in the assistant's thread header; iOS's first-run onboarding and device setup, remembered per server and user on the phone; `assistant.aboutPrompt`, and `scheduledRunsEnabled` on `GET` and `PATCH` (§8.1) | PA.7 |
| **PA.8: readout** (in progress, §14) | Three dev users on one blueprint for a week: setup time, sign-ins completed, cost per user per day, posts acted on (What lands), and the stale reminder rate (§6.4) | PA.7 |

## 14. PA.8: the readout

**Decided (2026-12-08).** Three dev users on one blueprint for a week: the developer as the **staff** user with real sources, and simulated **faculty** and **student** users. Simulation is there for what real use can't give: ground truth. A simulated world knows exactly when the user answered a message or finished a task, so its stale reminder rate (§6.4) is exact. What it can't measure is whether a post was worth reading: its "posts acted on" grades the assistant against a script. The staff user's numbers are the real signal, and setup time and sign-ins are measured on that user only. The same world also gives the eval harness a `personal_assistant` family (`eval-harness.md`), so later changes are measured against a committed baseline.

| Piece | Choice |
|---|---|
| Simulated users | Cognito-native dev users with `example.invalid` addresses, seeded like the eval user (password only in SSM, scripted sign-in, a headless grant). Not the persona-override stack: the brief and watcher are dispatched by dev's scheduler to the deployed Runtime, which no `X-Persona` header reaches |
| Their sources | The **eval world** (§14.1), one synthetic MCP server |
| The human | A scripted simulator, a small Lambda on an EventBridge schedule three times a day inside the eval world's construct (not a scheduled GitHub workflow: GitHub fires those only from the default branch, `main`): it acts on each post as the persona's script says (reply in the thread, Done, Useful / Not useful, ignore) and declines every write approval; the world's timeline plays the user's replies in mail and tasks. No model calls (§14.3) |
| Blueprints | The three starting blueprints (§3.4), one per user, so each is measured on the blueprint written for them. All three run Haiku 5.5 with the same schedules and $0.25 a day, so cost per user per day compares like with like; only the instructions, prompts and sources differ. The readout's caveat: a difference between users is a difference of persona *and* blueprint |
| The dev chief of staff | Its schedules paused for the week, retired after the readout (§12 Q4) |

### 14.1 The eval world (PA.8a)

`infrastructure/lambda-assets/eval-world/handler.py`, deployed by `EvalWorldConstruct` only where `CDK_EVAL_WORLD_ENABLED=true` (test infrastructure, default off, 8 resources: a table, a Lambda, its log group, role and policy, a function URL and its invoke permissions; the simulator, §14.3, adds 6 more). It is an MCP server (streamable HTTP, stateless, the 2025-06-18 handshake) with five read tools (`list_messages`, `get_thread`, `list_events`, `list_tasks`, `get_task`) and two writes (`send_reply`, `complete_task`).

- **Who it serves.** It is registered as an external MCP catalog row with `forwardAuthToken`, so every call carries the caller's Cognito access token. The handler checks the RS256 signature against the pool's JWKS (stdlib only, no package bundled), the issuer, expiry, `token_use: access` and the BFF client, and serves the world under `WORLD#{sub}`. The function URL is public; the token check is the gate, and the data is synthetic either way.
- **Time is the timeline.** A world is seeded from a committed file whose times are relative (`@D<n> HH:MM` in the user's zone), and a message, task or event is visible once its time has passed. A seeded week unfolds on its own, and each item may carry a `truth` map (when it was answered, for example) that no tool returns and the readout reads.
- **What it records.** Every call writes a `LOG#` row (tool, item id, time, 30-day TTL), so the readout can tell which items a run actually opened.
- **Operating it.** `backend/scripts/eval_world.py`: `url`, `register`, `seed` and `clear`. A world file with an address outside the reserved example domains is refused.
- **Three sources, one server.** `register` writes three catalog rows on the one URL, as real connectors are split: `eval_mail` (`list_messages`, `get_thread`, `send_reply`), `eval_tasks` (`list_tasks`, `get_task`, `complete_task`) and `eval_calendar` (`list_events`). Reads are marked `readOnly`, so they can be loop checks, and writes are marked `writes`, so they ask first. One row would not do, because a blueprint names one loop-check read call per source (§6.4), and a mail loop and a task loop each need their own. Each row's URL carries `?source=mail|tasks|calendar`, which the server ignores: the agent loads rows that would open the very same connection as one server with the first row's tools (`_same_server_key`), so on one bare URL a turn got only the mail tools.

### 14.2 The simulated users (PA.8b)

`backend/scripts/pa8_personas.py` seeds and sets up the two simulated users. The staff user is a person and sets up through the app, which is what setup time measures.

- **Users.** `pa8-faculty` and `pa8-student` are Cognito-native users with `example.invalid` addresses. Their passwords exist only as SSM SecureStrings (`/<prefix>/pa8-<persona>/credentials`). Each is in its own group, mapped to its own role (`pa8_faculty`, `pa8_student`), which grants the world's three sources and Haiku 5.5 and nothing else.
- **Their weeks.** `backend/evals/fixtures/pa8/<persona>.world.json` holds 28 items each: threads, tasks and events, day 0 a Monday. Every thread and task carries `truth`: its `kind` (`owes_reply`, `owes_task`, `owed_to_user`, `fyi`), any deadline, and `handledAt`, the time the user's reply or completion appears. A test pins `handledAt` to the world itself, so the readout's stale reminder count can't disagree with what the assistant could see. Each week mixes items handled fast, handled late, never handled, and FYI. The user's own replies are in the timeline, so the world plays the user's side in mail and tasks by itself, and only app actions are left to the simulator (PA.8b-2).
- **Their blueprints.** `backend/evals/fixtures/pa8/blueprints.dev.json` is the dev deployment file for the starting blueprints (§3.4):
  - faculty and student: the world's three sources, with `eval_mail::get_thread` and `eval_tasks::get_task` as loop checks;
  - staff: Gmail, Calendar and GitHub Issues, with `google_workspace_gmail::get_thread` and `github_issues::issue_read` as loop checks, assigned to `system_admin`.

  Dev's catalog marks those two read calls Read-only. That is a change for every dev user: they now run alongside the rest of their batch and write no `RUNACT#` row on an unattended run. It was accepted for dev.
- **Setup.** `setup` signs each persona in through the Hosted UI, turns on scheduled runs (`POST /runs/grant`), and sets up the offered assistant (`POST /assistant`) with the persona's "about you", the three sources, a 07:00 brief and `America/Boise`. It runs just before day 0, because the schedules start spending once it does.
- **Turning on the simulator.** `simulate --start <day 0>` writes each persona's row for the simulator (§14.3), from day 0 to the end of day 6; `simulate --off` stops it.

### 14.3 The simulator (PA.8b-2)

`infrastructure/lambda-assets/eval-world-simulator/simulator.py`, a second Lambda in `EvalWorldConstruct` (6 resources: the function, its log group, role and policy, an EventBridge rule and its invoke permission) on one rule at 08:30, 13:30 and 18:30 Boise time (a UTC cron, so it moves an hour in March). It plays what the world can't: the person in the app. No model calls; every choice is a rule.

- **Who it is.** One `SIM` / `PERSONA#<key>` row per simulated user, written by `pa8_personas.py simulate`: the username, the SSM parameter holding the password (the Lambda can read only `/<prefix>/pa8-*/credentials`), the world's `sub`, the week (`from`, `until`, `enabled`) and the script with its times resolved. Without a row the tick is one Query. A deployment with no domain gets the function idle, so the resource count never depends on one.
- **How it signs in.** As a person does: `/auth/login`, the Hosted UI's form, `/auth/callback`, then app-api with the session cookie and CSRF token, the scripted login `smoke_turns.py` uses, in stdlib.
- **What it does each tick**, through the routes the web app calls:
  - **Useful / Not useful** on each `agent_item` finding from the last two days that has no answer yet. The finding is matched to a world item by an id the assistant copied into its key, else by the most content words its title shares with one item's subject (two at least, no tie). It is **Useful** if the user still owed it (or was owed it) when it was posted, and **Not useful** if it was already handled then, in the world (`handledAt`) or outside it (`handledOutside`). A notice, an event or a finding that names no item gets no answer, as most people leave most of them.
  - **Decline** every approval, question or form a run waits on (`POST /notifications/{id}/respond`): `declined`, `{skipped: true}`, `{action: "decline"}`. A wait the bell can't answer is left alone.
  - **Done** on the open loop for each scripted item whose time has passed: things the user handled where the world can't see (a paper form, a conversation after class). Each such item carries the same time as `truth.handledOutside`, which a test pins, so the readout and the simulator agree on when it was handled. A loop that isn't open yet is looked for again next tick.
  - **A reply in the thread** for each scripted line whose time has passed: one ordinary turn of the user's assistant on the thread's day session, metered like any turn.
- **The record.** Each action writes one `SIM#<key>` / `ACT#<action>#<id>` row before it acts, conditionally, so a retried or repeated tick never acts twice: the notification, loop or reply, the world item it matched, the verdict and its reason, the post, and the app's status, with a 30-day TTL. A finding's title is read to match it and never stored. The readout (PA.8d) joins these rows with the assistant's posts.
- **Its scripts.** `backend/evals/fixtures/pa8/<persona>.script.json`: two Done items and two thread replies each.

### 14.4 The eval family (PA.8c)

`personal_assistant` in the eval harness (`eval-harness.md` §20). Each case is one headless watch run of the eval user's own copy, built with the worker's own message builders, against a committed faculty world (`backend/evals/fixtures/personal_assistant/world.json`). It is scored on the `report` call: the outcome, the items, and one correct `loopUpdates` entry per open loop. A `closed` or `changed` entry must rest on a read of the loop's item.
- **The copy** comes from `[eval] personal assistant`: the faculty blueprint with no schedules, assigned to the eval role. `backend/scripts/seed_eval_personal_assistant.py` publishes it and sets up the copy.
- **The world** is reseeded before every run, from the run's own day.
- **How it runs.** Advisory and opt-in, because the world is dev-only.
- **The baseline**, k=3 on Haiku 5.5, follows once the eval user's dev quota allows.

### 14.5 The readout script (PA.8d)

`backend/scripts/pa_readout.py --prefix <dev prefix> --start <day 0>` reads the week's rows and prints the readout. The counting rules are in `apis/shared/personal_assistants/readout.py`, which is pure. It is content-free: it prints labels (faculty, student, staff), dates, counts and dollars, never an id, a post, a title or a note. It runs on partial data: a window still inside its week reads as "day N of 7", and a user with no copy or thread yet reads as such, never as zero.

- **Cost per user per day** is the standing thread's own readout (`threads.readout.summarize`, through `thread_readout.py`'s readers): the posting schedules' runs, the thread's turns and the sweep, over the days elapsed.
- **Posts acted on.** A finding, brief or waiting post counts as acted on if the user answered it in the thread (`deliveredAt`), marked Useful or Not useful on any of its items (the `agent_item` inbox rows), or ran a task from it (`runClaimedAt`).
- **The stale reminder rate**, exact for the simulated users. A post item is matched to a world item by the simulator's own matcher, loaded from its Lambda asset, so the two can't disagree on which item a finding is about. It is **stale** if the user had handled it (`truth.handledAt` or `handledOutside`, whichever is first) at least 15 minutes before the post. The rate is stale over stale plus open. Items handled inside those 15 minutes, FYI items, items about nothing owed and unmatched items are counted apart. The staff user has no world, so the Not useful marks are the only proxy, alongside their own tally.
- **The simulator's record.** Its `SIM#` rows are counted by action. Its Useful / Not useful verdicts are joined to the posts and compared with the readout's; the simulator applies no grace, so the two differ only on an item handled just before a post.
- **Open loops** at the end of the window, and how many of them are about a world item already handled.
- **Setup.** The copy's `createdAt` for everyone. The staff user's setup time has no stored start mark and no request log names the user, so it is passed in as measured (`--staff-setup-seconds`), as are the sign-ins still outstanding (`--staff-sign-ins`, from `GET /assistant`'s `access.signIns`).

