---
name: cutting-a-release
description: >-
  Cut a new release of this monorepo. Use whenever the user wants to make, cut,
  ship, or prep a release, bump the version, or update RELEASE_NOTES.md /
  CHANGELOG.md — e.g. "let's cut a release", "make a new release", "bump the
  version and update the release notes", "ship the next version". Covers the
  release-branch workflow, the pre-merge DynamoDB GSI check, the SemVer bump +
  version sync, identifying what changed across the divergent main/develop
  histories, writing the changelog and release notes sized to the release, the
  squash-merge PR into main, and the required backmerge into develop.
---

# Cutting a Release

Single source of truth for cutting a release. Three concerns move together: the
**branch/PR workflow**, the **version bump**, and the **two release documents**
(`RELEASE_NOTES.md` + `CHANGELOG.md`). Do the steps in order, all on one
`release/x.y.z` branch cut from `develop`.

Three pre-merge gates run in CI on every PR into `main`, and each has a local
command. Run all three before you open the PR (§1, §1b, §1c):

```bash
node scripts/release/check-gsi-update-limit.mjs      # one GSI per existing table
node scripts/release/check-pending-backfills.mjs     # every new backfill named in the notes
node scripts/release/check-new-feature-flags.mjs     # every new flag named in the notes
```

Detailed format templates live in reference files — load them when you reach §6:

- Release-notes structure, section order, and spotlight template →
  [references/release-notes-format.md](references/release-notes-format.md)
- Changelog structure and per-release entry skeleton →
  [references/changelog-format.md](references/changelog-format.md)

---

## 0. Shape of a release

```
develop (PR-only)                     main (PR-only, squash)
   │  1. pull latest develop           │
   │  2. cut release/x.y.z ────────────┐
   │       bump VERSION + sync         │
   │       write CHANGELOG + NOTES     │
   │       commit + push               │
   │            3. PR release/x.y.z ──▶ main   (squash-merge after review)
   │  4. backmerge ◀────────────────────┤  (branch off develop, merge main in,
   │       (PR to develop, MERGE COMMIT)│   PR into develop, MERGE COMMIT)
   ▼                                    ▼
```

Two hard rules of this repo's branch model:

1. **Never commit directly to `develop` or `main`.** Both are PR-only — the
   release bump and the backmerge each land through a branch + PR.
2. **After the squash-merge into `main`, you MUST backmerge `main` → `develop`**
   (§7). Skipping it leaves the branches divergent and every future release
   conflicts on the release-artifact files.

---

## 1. Pre-merge prerequisite — the DynamoDB GSI limit

**Ask before opening the release PR: does any table that ALREADY EXISTS in
production gain more than one Global Secondary Index in this release?**

If yes, the release **must be split into two deploys** — ship one index, wait for
it to report `ACTIVE`, then ship the next. That split has to happen **before the
merge**, not after a rollback.

### Why one is the limit

DynamoDB's `UpdateTable` API permits **exactly one GSI creation or deletion per
call**. CloudFormation issues one `UpdateTable` per changed table, so a template
that adds two indexes to an existing table fails with:

```
Cannot perform more than one GSI creation or deletion in a single update
```

The limit applies to **`UpdateTable` only**. `CreateTable` accepts any number of
indexes, so **a brand-new table with five GSIs is fine** — which is exactly why
the question is "does an *existing* table gain more than one?" and not "are there
new indexes?".

The blast radius is the whole stack, not the table: when the update fails,
CloudFormation rolls back **every other resource in the deploy** with it.
Meanwhile `backend.yml` and `frontend-deploy.yml` are separate workflows that
succeed on their own, so the release ends up running **new application code
against old infrastructure**.

### Why an incremental environment cannot reveal this

`dev` deploys on every merge into `develop`. Two indexes that arrive in two
separate PRs therefore get **two separate platform deploys**, one index each —
both succeed, and dev looks completely healthy.

`main` only ever sees the *aggregate*. A release collapses a whole batch of
merges into a single CloudFormation update, so the two indexes that dev applied
one at a time arrive at prod **in the same `UpdateTable` call**. Only an
environment that jumps a whole release at once is exposed, which means **no
amount of dev soak time will surface it** and passing CI proves nothing here.
Reviewing the release diff is the only place it can be caught.

> **This is what took production down on 2026-08-01.** Release 1.12.0 (#814)
> added `AgentDirectoryIndex` and `AgentReportsIndex` to the existing
> `{prefix}-rag-assistants` table in one update. They had reached `develop` in
> separate merges (`02d0f2e9`, `a128831d`) and dev had deployed each one
> cleanly. The prod update failed, rolled back the rest of the deploy including a
> brand-new audit-log table, and left the agent store returning 500 against
> already-deployed new code. Recovery took two more patch releases. The 1.12.0
> release notes *did* flag GSI backfill timing — but not the per-update limit.

### How to check

CI enforces this on every PR into `main` (`.github/workflows/gsi-update-limit.yml`).
To check locally before you open the PR:

```bash
node scripts/release/check-gsi-update-limit.mjs
```

It diffs `infrastructure/gsi-inventory.json` — a committed, synth-generated
inventory of every DynamoDB table and its indexes — between `origin/main` and
your branch, and fails when a table present in **both** needs more than one index
operation. Tables that appear only on your branch are exempt (`CreateTable`), as
are tables dropped entirely (`DeleteTable`).

Note it counts **creations and deletions together**, because the API limit is one
GSI *operation* per update: renaming an index — one add plus one drop — fails
exactly like adding two does.

The inventory is regenerated and verified by the infrastructure test suite, so a
GSI added in code without the inventory updated fails `npx jest` first:

```bash
cd infrastructure && UPDATE_GSI_INVENTORY=1 npx jest gsi-update-limit
```

> The check reports **SKIPPED** when `main` has no inventory to diff against —
> true only until the first release carrying `gsi-inventory.json` lands. For that
> one release, answer the question by reading the diff yourself.

**The automation does not replace the question.** It compares committed
inventories, so it only sees what `git` sees. Read the `gsi-inventory.json` diff
in the release PR: one added line under an existing table is fine, two is a split.

### If the answer is yes — split the release

Ship the indexes in separate releases, each merged and deployed on its own:

1. Release N carries **one** of the new indexes. Merge, deploy, and confirm the
   index reports `ACTIVE` before continuing — CloudFormation reporting
   `UPDATE_COMPLETE` is **not** the same as the index being usable:

   ```bash
   aws dynamodb describe-table --table-name <prefix>-rag-assistants \
     --query 'Table.GlobalSecondaryIndexes[].{Name:IndexName,Status:IndexStatus}'
   ```

2. Release N+1 adds the second index, once the first is `ACTIVE`.

Prefer doing this **on the release branch before the merge**: drop the second
index from the release branch, ship it, then restore it in the next release.

### Recovery, if it has already failed

Each half needs its **own patch release** — there is no way to ship them as one
PR and no way to skip the version bump. `.github/workflows/version-check.yml`
fails any PR into `main` whose `VERSION` is unchanged, and it has **no label,
flag, or skip path**. So a failed two-index deploy costs two patch releases
(1.12.0 → 1.12.1 added the first index alone, 1.12.2 restored the second).

> **Do NOT stack PR 2 on PR 1.** After PR 1 squash-merges into `main`, the
> merge-base for a branch cut from PR 1 does not move. PR 1's removal and PR 2's
> restoration then **cancel out in the three-dot diff GitHub shows and merges** —
> the PR looks correct, CI passes, and the restore silently no-ops. The index
> never comes back.
>
> Open PR 2 **only after PR 1 has merged**, branched fresh from `main`, as a
> `git revert` of PR 1's squash commit:
>
> ```bash
> git fetch origin main
> git switch -c release/x.y.z origin/main
> git revert --no-commit <pr-1-squash-sha>   # restores the second index
> ```

---

## 1b. Pre-merge prerequisite — data backfills

A backfill script is not code that runs itself. Someone has to run it, against
each environment, in a window that matters. **If this release adds one, the
release notes must name it** — that is the only place an operator looks.

### Why this is its own gate

The failure is silent, and in the same shape as §1. Backfills populate a sparse
index or a new attribute, and the read path does not error when the data is
missing — a sparse index returns **fewer rows**, not an exception. An unrun
backfill therefore looks like a short list, not an outage: the tool catalog
missing half its tools, the artifact library missing the older entries. Nothing
goes red, and no alarm fires.

`develop` cannot surface it either. Whoever wrote the script ran it against dev
by hand the day they wrote it, so dev is always fine. **Prod is the environment
with nobody assigned**, and the release is the last moment the instruction can
still reach someone.

### How to check

CI enforces this on every PR into `main`
(`.github/workflows/pending-backfills.yml`). Locally:

```bash
node scripts/release/check-pending-backfills.mjs
```

It diffs `backend/scripts/backfill_*.py` between `origin/main` and your branch
and fails when a script added in the range is not named in `RELEASE_NOTES.md`.

It cannot verify the backfill was actually **run** — no CI job can know that.
It guarantees the instruction reaches the person who can.

### What to write

Name the script, the command, and the environments. Not "a backfill is
required" — that is the note that sends someone digging through `git log`:

> **Manual step — run before/with this deploy.** Populates `EntityTypeIndex`
> for tool rows written before it existed. Idempotent; dry-run by default.
>
> ```bash
> AWS_PROFILE=<env> backend/.venv/bin/python backend/scripts/backfill_tool_catalog_index.py \
>     --table <prefix>-app-roles --region us-west-2 --apply
> ```
>
> Verify `skipped=0 failed=0`, then confirm with a live Query on the index.

Two details that cost real time on the v1.21.0 prod run, both worth carrying
into whatever backfill note you write:

- **Give the backend venv's interpreter, not a bare `python`.** These scripts
  need `boto3`, which is not in the system Python — a bare `python` fails with
  `ModuleNotFoundError: No module named 'boto3'` before it does anything. All
  six `backfill_*.py` scripts are runnable as
  `backend/.venv/bin/python backend/scripts/<script>.py …` from the repo root
  (`uv run --project backend python …` works too).
- **Never tell an operator to verify with `describe-table` `ItemCount`.**
  DynamoDB refreshes table and index item counts roughly every **six hours**,
  so a correct backfill still reports `0` immediately afterwards and reads as a
  failure. Name a live `query … --select COUNT` instead, and pair it with a
  scan for rows the backfill missed — a *partial* backfill is silent, and is
  exactly what a sparse-index read path's fallback does not cover.

### Ordering, when the release also switches a read onto the backfilled data

Deploy → backfill → *then* the read. If the release carries both the backfill
and the code that depends on it, the backfill runs **inside the release
window**, not afterwards. A fresh deployment is exempt only if its seed path
already writes the new keys — check, do not assume: `seed_bootstrap_data.py`
hand-builds its items rather than going through the model.

---

## 1c. Pre-merge prerequisite — new feature flags

**Does this release add a feature flag?** A new `*_ENABLED` reader in
`backend/src/apis/shared/feature_flags.py`, a new field on `FeatureFlags` in
`frontend/ai.client/src/environments/feature-flags.ts`, or a new `CDK_*_ENABLED`
variable in `platform.yml`. **If yes, the release notes must name every one**,
in its own **Feature flags** table (see the release-notes format), with:

| Column | What goes there |
|---|---|
| Flag | the backend variable, the `CDK_*` variable and the SPA field, so an operator can type all three |
| Default | `OFF (in development)`, `OFF`, or `ON` (and what unset means) |
| Set on | app-api, the AgentCore Runtime, a Lambda, the SPA build — and whether both sides must match |
| Kind | feature switch (permanent) or rollout switch (retires; name the condition and the tracking issue) |
| What on does | one sentence, benefit first |

Also list any flag whose **default changed** in this release (in-development →
default-on is a product change for every deployment) and any flag **retired**
(as a CHANGELOG `Removed` entry naming the variable, because a deployment that
set it `=false` loses that opt-out).

**For every flag under Default changes that has a Runtime copy, read the
inference construct before you cut** (`inference-agentcore-construct.ts`). The
promotion release must still write the explicit `"true"` while the flag is on.
Moving the copy to "written only while off" belongs to the **next** release.
The reason is deploy order: the platform deploy changes the Runtime's
environment before the backend deploy swaps its image, and the old image reads
an absent variable as off. 1.41.0 shipped with both changes in one release, and
structured extraction and `verify_sources` were off on prod for the ~25 minutes
between the two deploys (#2569). If you find the copy already dropped, restore
the explicit `"true"` on the release branch, and list the drop for the next
release's notes. Apply the same check to any service whose environment can
change before its code.

**And account for every flag that is on in prod but still off by default**, in a
**Still opt-in** line under the table, whether or not this release touched it.
These are the features a fresh install does not get, and "promote it later" is
the step that gets forgotten. The gate derives the SPA half of the list from the
environment files (`true` in `environment.production.ts`, `false` in
`environment.ts`) and fails the release unless the **newest** notes entry names
each one; the full list, including backend-only flags it cannot see, with each
flag's promotion condition, is issue #1798. For each flag write one of: promoted
to default-on in this release (then it also goes under **Default changes**), or
the reason it stays opt-in (waiting on a readout; a cost or retention decision
each deployment makes). Turning a flag on in prod in this release adds it to the
line and to #1798.

### Why this is its own gate

New or in-development features default **off** (CLAUDE.md "Feature flags") so
half-finished work never switches itself on for the organizations that deploy
this stack. The other half of that rule is that a finished feature nobody is
told about never gets turned on. An un-set flag is not an error, it is the
default, so nothing goes red. And dev cannot surface it: whoever built the
feature set the variable on the `development` GitHub environment the day they
built it. Prod and every other deployment are the environments nobody told.

### How to check

CI enforces this on every PR into `main`
(`.github/workflows/new-feature-flags.yml`). Locally:

```bash
node scripts/release/check-new-feature-flags.mjs
```

It diffs `feature_flags.py` and `feature-flags.ts` between `origin/main` and
your branch and fails when an added flag is not named in `RELEASE_NOTES.md`, and
it compares `environment.production.ts` with `environment.ts` and fails when a
flag on in prod but off by default is not named in the newest notes entry. It
checks the literal variable name and the literal SPA field, because that is what
an operator has to type. It cannot check that the note says the right default or
services — read the reader's docstring and `infrastructure/lib/config.ts` for
each one, and copy what they say. The docs-site flags page
(`docs-site/src/content/docs/configuration/feature-flags.md`) should already
have the row; if it does not, add it in the release PR.

---

## 2. Branch workflow

```bash
git switch develop
git pull --ff-only origin develop     # release must contain all of develop
git switch -c release/x.y.z           # branch name == version being shipped (no v prefix)
```

The branch name **corresponds to the version being pushed** (`release/1.2.0` ships
`1.2.0`) and carries **all commits currently on `develop`**.

Then, on the release branch: create a task list, determine the bump (§4), bump
`VERSION` + sync (§3), write both docs (§5–§6), run the three gates (§1–§1c).
Keep every edit on the release branch — `develop` stays untouched. Commit and
push (the sync also writes the TUI and iOS manifests, so add those too):

```bash
git add VERSION backend/pyproject.toml backend/uv.lock \
        frontend/ai.client/package.json frontend/ai.client/package-lock.json \
        infrastructure/package.json infrastructure/package-lock.json \
        tui/pyproject.toml tui/uv.lock tui/src/aps_tui/__init__.py \
        ios/Config/Version.xcconfig \
        CHANGELOG.md RELEASE_NOTES.md README.md
git status --short      # must be empty after the add: the sync touches every manifest
git commit -m "Release/x.y.z" -m "<one-paragraph summary + bullet notes>"
git push -u origin release/x.y.z
```

Open a PR `release/x.y.z` → `main`. After prerequisites (§1) + code review pass, it is
**squash-merged** into `main` (the version-check gate passes because `VERSION`
changed). Then do the backmerge (§7).

**Quality evidence before the PR.** `develop` is what dev runs, so the release
branch's code is already deployed there. Run the smoke pass
(`docs/testing/smoke-regression.md`, the `/smoke-regression` skill) and the eval
harness's full golden set as the eval user, then paste the `score` table into the
PR body. A `GATE: FAIL` is a release blocker until `--explain` shows why.

Run it once for **each model that is the catalog default in some environment**.
Each has its own committed baseline in `backend/evals/baselines/`. Read each
environment's default from Admin → Models (the row marked default) rather than
assuming it, and drop a model from the loop once no environment defaults to it:

```bash
cd backend
for model in us.anthropic.claude-haiku-5-5 us.anthropic.claude-haiku-4-5-20251001-v1:0; do
  AWS_PROFILE=dev-ai uv run python scripts/eval_harness.py run --out /tmp/eval-release-x.y.z-${model} \
      --auth cognito --base-url https://dev.boisestate.ai/api --prefix dev-boisestateai-v2 \
      --model-id "${model}" --yes
  AWS_PROFILE=dev-ai uv run python scripts/eval_harness.py score --out /tmp/eval-release-x.y.z-${model} \
      --publish --track release
done
```

`--publish --track release` writes the run into dev's release ledger as a
`LEDGER#EVAL` row with each case's outcome, so the Evaluations page can draw
the release pass as its own trend, apart from the k=1 nightly runs. It is
best-effort and never changes the exit code.

Re-promote the baseline (`eval_harness.py baseline`) only on purpose — after a
deliberate model or prompt change — in its own PR with the score output.

**Publish the benchmark.** The docs site's Benchmarks page and the README's
headline table are cut from the release run, so publishing them is part of the
release, not a marketing chore. Run the full set at `--k 3` (the default) for
each model the page lists, today Haiku 5.5, Sonnet 5.5 and Opus 5.5, one after
another so no run's timings carry another's load (about $13 and 70 minutes in
all, measured 2026-11-13: Haiku 5.5 $0.27, Sonnet 5.5 $3.52, Opus 5.5 $9.39). Then:

```bash
cd backend
AWS_PROFILE=dev-ai uv run python scripts/eval_harness.py publish \
    --out /tmp/eval-release-x.y.z-us.anthropic.claude-haiku-5-5 \
    --out /tmp/eval-release-x.y.z-us.anthropic.claude-sonnet-5-5 \
    --out /tmp/eval-release-x.y.z-us.anthropic.claude-opus-5-5 \
    --json ../docs-site/src/data/benchmarks.json --markdown /tmp/headline.md
```

Commit `benchmarks.json` on the release branch and replace the README's
**Measured in the open** table with `headline.md`. `publish` refuses an
incomplete run and anything that would carry a session id, user id or the
deployment prefix; never hand-edit the JSON. A failing case stays in the table
with its id: hiding one is the thing the page exists not to do.

**Ledger readout of the outgoing release.** The smoke pass and the eval say
whether this branch works; the release ledger says whether the release *now
being replaced* quietly cost more or answered worse than the one before it,
over every real turn. Run the `/release-readout` skill for the outgoing release
against its predecessor (cutting `1.35.0`: candidate `1.34.0`, baseline
`1.33.0`) and paste its `readout.md` plus the one-word verdict (ship / watch /
investigate) into the release PR body under a **Ledger readout** heading. So
each release PR carries the previous release's verdict, and a reviewer sees a
trend before the next one ships.

```bash
cd backend
AWS_PROFILE=dev-ai .venv/bin/python scripts/release_readout.py \
    --profile dev-ai --prefix dev-boisestateai-v2 \
    --version <outgoing> --baseline <the release before it> --out /tmp/readout-<outgoing>
```

- **Which environment.** Prod's ledger once `RELEASE_LEDGER_ENABLED` is on there
  and backfilled (`docs/specs/release-ledger.md` §7.2), since prod is where the
  outgoing release actually ran as itself; until then, dev, and say so in the
  PR. On dev the outgoing version label covers every `develop` merge since it
  was cut, not one image.
- **Content-free.** The markdown already labels agents and projects by rank;
  never add a session id, user id or title to it. Don't pass `--show-ids` for
  a PR body.
- **Not a gate.** An **investigate** verdict is a reason to look before
  merging, not a CI failure: read the skill's §4 and decide with the user.

---

## 3. Version bump

Single `VERSION` file at the repo root is the source of truth. Format:
`MAJOR.MINOR.PATCH[-PRERELEASE]` (SemVer 2.0), no `v` prefix.

1. Edit `VERSION`.
2. `bash scripts/common/sync-version.sh`
3. `bash scripts/common/sync-version.sh --check` → must print `[PASS]`.
4. Commit `VERSION` **and every file the sync touched, including lockfiles**.

The sync script propagates the version into `backend/pyproject.toml`,
`frontend/ai.client/package.json`, `infrastructure/package.json`,
`tui/pyproject.toml`, `tui/src/aps_tui/__init__.py`, `ios/Config/Version.xcconfig`,
the `README.md` badge + "Current release" line, and **regenerates**
`backend/uv.lock`, `tui/uv.lock` and both `package-lock.json`. Run it inside the dev container (needs `uv` + `npm` at pinned
versions).

- **PR gate:** PRs to `main` fail CI if `VERSION` is unchanged vs `main` or the
  manifests are out of sync.
- **CI handles the rest:** Docker image tags, AWS resource tags, health-endpoint
  versions, frontend version display, and the `vX.Y.Z` git tag. Just bump + sync.

---

## 4. Decide the bump — SemVer + release sizing

Pick the tier from what shipped, then size the write-up to match.

| Bump | When | Notes depth |
|---|---|---|
| **Patch** `x.y.Z` | Bug fixes, security/dep bumps, CI/CD, docs, internal refactors — no new user-facing capability | **Brief.** 2–4 sentence Highlights + compact per-category bullets + one deployment note. No spotlights, no per-layer subsections. |
| **Minor** `x.Y.0` | New features, endpoints, pages, capabilities (even if flag-gated/preview) | **Deep.** Highlights + one spotlight per major feature (backend/frontend/infra/tests) + per-category bullets. |
| **Major** `X.0.0` | Breaking changes, architecture shifts, migrations | **Deepest.** Above + prominent migration/upgrade section and breaking-change callouts. |

Rules of thumb: don't pad a patch; don't starve a feature; size to the largest
single change; turning a dark feature **on by default** or completing a preview
capability counts as user-facing → **minor**.

---

## 5. Identify what changed (the divergent-history trap)

`develop` is squash-merged → `main`, so **`main` and `develop` have divergent
histories**; a squash collapses a whole release into one commit on `main` whose
SHA matches nothing on `develop`.

> **Do NOT use `git log main..develop`.** Even after a backmerge makes `main` an
> ancestor of `develop`, main's *squashed* history means develop's granular
> commits are never reachable from main — so `main..develop` returns the entire
> project history, not the release delta.

Use the previous release's cut point (or tag) as the boundary:

```bash
git tag --list 'v*' --sort=-creatordate | head
git log <prev-release-cut-or-tag>..develop --no-merges --reverse --format='%h %s'
git log <prev-release-cut-or-tag>..develop --merges --format='%s'   # PR numbers
```

Exclude commits a prior **backmerge** dragged in (the previous `Release/x.y.z`
squash commit, direct-to-main hotfixes) — they aren't new work. For every
non-trivial commit **read the diff, not the message** (`git show --stat <sha>`).
Bucket each change:

| Category | Emoji | Use for |
|---|---|---|
| New | 🚀 | New features, endpoints, pages, capabilities |
| Improved | ✨ | Enhancements to existing features |
| Fixed | 🐛 | Bug fixes |
| Changed | ⚠️ | Breaking changes, removals, deprecations, migrations |
| Security | 🔒 | CVE patches, CodeQL fixes, auth hardening |
| Performance | ⚡ | Latency/throughput/cost wins users notice |
| Infrastructure | 🏗️ | CDK/IaC changes, new AWS resources, deploy-order changes |
| Dependencies | 📦 | Package upgrades (grouped in a table) |
| CI/CD | 🔧 | Workflow/pipeline/tooling changes |
| Docs | 📚 | Documentation worth calling out |

Then sweep for the two things a commit list hides, because each is one line in a
big diff and each is a step somebody has to take:

```bash
git diff <cut>..develop -- backend/src/apis/shared/feature_flags.py \
    frontend/ai.client/src/environments/ infrastructure/lib/config.ts \
    .github/workflows/platform.yml                      # new / changed flags (§1c)
git diff --name-status <cut>..develop -- backend/scripts/   # new backfill_*.py (§1b)
git diff <cut>..develop -- backend/scripts/seed_bootstrap_data.py  # seed changes = a re-seed step
```

**Include** user/operator-facing changes, bug fixes people hit, security updates,
breaking changes, dependency upgrades. **Changelog-only:** minor dep bumps with no
behavior change, internal test additions. **Exclude from both:** pure internal
refactors, typo/comment/formatter churn.

---

## 6. Write the two documents

Same pass, same categorized list. Write `CHANGELOG.md` first (factual log), then
`RELEASE_NOTES.md` (narrative). Cross-check every changelog line maps to something
in the notes (except the changelog-only items above).

- **`CHANGELOG.md`** — [Keep a Changelog], terse, one line per change, PR-linked
  `(#NNN)` when known, grouped by category emoji. New version at top; omit empty
  categories; never invent PR numbers. Full skeleton →
  [references/changelog-format.md](references/changelog-format.md).
- **`RELEASE_NOTES.md`** — narrative, benefit-first with technical depth. New
  release at top; **never modify previous entries.** Lead each item with the
  user/operator outcome, then the mechanism (files, endpoints, classes). Section
  order + spotlight template → [references/release-notes-format.md](references/release-notes-format.md).

**Translate technical → benefit.** "Implemented tool-catalog caching" → "Tool
admin changes now propagate to chat on the next turn (was: required a restart).
Backed by a TTL-cached DynamoDB snapshot."

**Link hygiene:** GitHub renders `{#custom-anchor}` heading suffixes literally —
don't use them; prefer plain text over fragile intra-doc anchors.

**Before finalizing:** `sync-version.sh --check` passes, the three gate scripts
pass (§1–§1c), the notes carry a **Feature flags** table and a **Manual steps**
section (each may say "none"), both docs lead with the new version above the
untouched previous entries, and the PR body carries the outgoing release's
**Ledger readout** (§2).

---

## 7. Backmerge `main` → `develop` (required)

After the release PR squash-merges into `main`, reconcile the branches — PR-based,
you cannot push directly to `develop`.

```bash
git fetch origin main develop
git switch develop && git merge --ff-only origin/develop
git switch -c backmerge/main-into-develop-x.y.z
git merge --no-commit --no-ff origin/main               # preview conflicts
```

If there are conflicts they're only the release-artifact files (`VERSION`,
`CHANGELOG.md`, `RELEASE_NOTES.md`, `README.md`, manifests, lockfiles) — resolve
in **main's favor** (main holds the canonical post-release state; develop's copy
is pre-release plus any stale `[Unreleased]`-style content that has now shipped):

```bash
git checkout --theirs -- VERSION CHANGELOG.md RELEASE_NOTES.md README.md \
  backend/pyproject.toml backend/uv.lock \
  frontend/ai.client/package.json frontend/ai.client/package-lock.json \
  infrastructure/package.json infrastructure/package-lock.json
git add -A
bash scripts/common/sync-version.sh --check     # must PASS
git commit --no-edit
```

Verify `git merge-base --is-ancestor origin/main HEAD` succeeds, push, and open a
PR into `develop`.

> **Merge the backmerge PR with a MERGE COMMIT, not a squash** — the point is to
> make `main` a genuine ancestor of `develop`. Squashing recreates the divergence
> and the conflicts return next release. (Feature branches into `develop` squash
> as usual; the backmerge is the deliberate exception.)

A clean auto-merge happens when `develop` never touched the release artifacts
since the last reconciliation and `main` only *added* on top. Verify the result
anyway (VERSION + both docs correct, feature code intact) before committing.

---

## 8. Common pitfalls

- **Adding two GSIs to an existing table in one release** — `UpdateTable` allows
  one per call, and dev's per-merge deploys never show it (§1). Split the release.
- **Stacking the second GSI PR on the first** — the three-dot diff cancels the two
  commits and the restore silently no-ops (§1). Revert off `main` instead.
- **`git log main..develop`** returns all history, not the delta (§5) — use the
  prior release cut point.
- **Trusting commit messages** — read the diff for non-trivial commits.
- **Forgetting lockfiles** — `sync-version.sh` regenerates `uv.lock` + both
  `package-lock.json`; commit them or CI drifts.
- **Squashing the backmerge** — recreates divergence; use a merge commit.
- **Committing straight to `develop`/`main`** — both are PR-only.
- **Padding a patch / starving a feature** — size the notes to the release (§4).
- **Inventing PR numbers or fragile `{#anchor}` links** — omit / use plain text.
- **Shipping a flag or a backfill the notes don't name** — an un-set flag and an
  unrun backfill both fail silently, as a default and a short list (§1b, §1c).
  The gates catch the omission; only reading the diff catches a wrong default.
- **Forgetting the TUI and iOS manifests** — `sync-version.sh` writes them too;
  `git status --short` after the add must be empty.
- **Skipping the backmerge** — the #1 cause of next-release conflict pain.

[Keep a Changelog]: https://keepachangelog.com/en/1.1.0/
