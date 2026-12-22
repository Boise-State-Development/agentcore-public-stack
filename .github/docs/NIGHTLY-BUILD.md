# Nightly and Weekly Workflows

Two scheduled workflows check `develop` between releases.

| Workflow | When | What it runs |
|---|---|---|
| `nightly.yml` | Every night, 2 AM Mountain (9 AM UTC) | Backend and frontend tests with coverage; the eval harness and turn smoke matrix against the `development` deployment |
| `weekly.yml` | Sundays, 4 AM Mountain (11 AM UTC) | Playwright E2E against the `development` deployment; a Trivy scan of every backend image |

Neither deploys anything. The nightly used to deploy a fresh stack every night and tear it down; that track was retired because it failed far more often on account limits and teardown leftovers than on code. dev and prod deploy through `platform.yml`, `backend.yml` and `frontend-deploy.yml`.

## Nightly (`nightly.yml`)

**Fork safety**: if the `NIGHTLY_TRACKS` repository variable is not set, no tracks run.

### Tracks

Tracks are a comma-separated string in the `NIGHTLY_TRACKS` repository variable (scheduled runs) or the `tracks` input (manual runs, which ignore the variable).

| Track | Description |
|-------|-------------|
| `test-backend-<branch>` | Backend pytest suite under coverage, against `<branch>` |
| `test-frontend-<branch>` | Frontend `ng test --coverage`, against `<branch>` |
| `eval-develop` | The eval harness at k=1 on each model in `EVAL_MODEL_IDS`, then the turn smoke matrix, against the `development` deployment as its eval user. Non-blocking. Publishes `LEDGER#EVAL` and `LEDGER#SMOKE` rows where `CDK_RELEASE_LEDGER_ENABLED` is on; the admin Evaluations page reads them |
| `all` | Both test tracks on `develop`. Not `eval-develop`, which spends against a real environment and is always named on its own |

`<branch>` must be `main` or `develop`. Anything else fails the run: the workflow runs in the default branch's context, where checking out an arbitrary ref risks Actions cache poisoning (see the note at the top of `nightly.yml`). `test_nightly_ref_allowlist.py` holds that boundary.

The retired tokens `deploy-*`, `e2e-*`, `scan-images-*` and `merge-validation*` log a warning and run nothing.

The value this repository uses:

```
test-backend-develop,test-frontend-develop,eval-develop
```

### Jobs

1. **resolve-tracks** parses the tracks into flags and literal branch refs.
2. **install-backend / install-frontend** restore or build the dependency caches.
3. **test-backend / test-frontend** run each suite with coverage (`scripts/backend/test.sh`, `scripts/frontend/test.sh`) and upload the reports, whether or not a test failed.
4. **eval** runs `scripts/nightly/eval-harness.sh`, then `scripts/nightly/turn-smoke.sh`. Both steps are `continue-on-error`.
5. **summary** writes a status table and the total line coverage of each suite (`scripts/nightly/coverage-percent.py`). A test failure fails the run; an eval or smoke regression marks it partial.

### Coverage

The backend suite runs serially under `pytest --cov`, unlike the parallel PR gate in `tests.yml`. Coverage instrumentation slows every line, so a test that measures wall time or races threads can pass on a PR and fail here. Such a test needs a budget that allows for a tracer, or a deterministic clock or lock, not a retry.

## Weekly (`weekly.yml`)

### e2e

Runs the Playwright suite (`playwright.ci.config.ts`) against the `development` deployment through `scripts/weekly/e2e-test.sh`:

1. Resolves the frontend URL from `/<prefix>/frontend/url` in SSM and checks `/api/health`.
2. Seeds the E2E user (`scripts/weekly/seed-e2e-user.sh`): creates or confirms it with a permanent password, adds it to the `e2e-users` Cognito group, and writes the `e2e_user` role (`backend/scripts/seed_e2e_role.py`), which grants every model plus `calculator` and `ask_user_question`. All idempotent.
3. Runs the suite with Chromium and uploads `playwright-report-weekly`.

Nothing else on the deployment changes. dev has its own domain, so its CORS origins, BFF callback URLs and Cognito callback list already match.

The admin Playwright projects run only when `ADMIN_USERNAME` is set, and that account must already be an admin on the target. The weekly run sets only the regular user.

**Fork safety**: the scheduled e2e job runs only where the repository variable `WEEKLY_E2E_ENABLED` is `true`. A manual run always runs it.

**Required** (in the `development` environment): `AWS_ROLE_ARN` (or the access-key pair), `E2E_USER_USERNAME`, `E2E_USER_PASSWORD`, and the variables `AWS_REGION` and `CDK_PROJECT_PREFIX`.

### scan-images

One matrix job per `backend/Dockerfile.*`, each built on a runner of the architecture it ships for (`ubuntu-24.04` for app-api, `ubuntu-24.04-arm` for the rest). Two Trivy steps per image:

- **Report**: every CRITICAL and HIGH finding, fixed or not, written to `trivy-scan-report-<image>` and the job summary. Never fails.
- **Gate**: fails the job on a CRITICAL finding that has a fixed version available. Unfixed CRITICALs stay in the report; nothing can be upgraded to clear them.

`test_docker_scanning.py` fails when a Dockerfile is added without a matrix entry.

## Manual runs

**Actions → Nightly Build & Test → Run workflow**, with `tracks` (default `all`).

**Actions → Weekly E2E & Image Scan → Run workflow**, with `jobs`: `all`, `e2e` or `scan-images`.

## Artifacts

| Artifact | Workflow | Retention |
|----------|----------|-----------|
| `backend-coverage` | nightly | 30 days |
| `frontend-coverage` | nightly | 30 days |
| `eval-harness-report-dev` | nightly | 90 days |
| `turn-smoke-report-dev` | nightly | 90 days |
| `playwright-report-weekly` | weekly | 30 days |
| `trivy-scan-report-<image>` | weekly | 30 days |

## Troubleshooting

### No tracks run on schedule
Check that `NIGHTLY_TRACKS` is a repository **variable**, not a secret.

### A backend test fails only in the nightly
See [Coverage](#coverage). Reproduce with `uv run python -m pytest <test> --cov=src` in the dev container.

### E2E auth setup fails
- Download `playwright-report-weekly` for screenshots and traces.
- Check the `E2E_USER_*` secrets in the `development` environment.
- dev's login page must still show **Sign in with Cognito**; the setup clicks it and fills the Cognito managed login form (`e2e/auth-user.setup.ts`).

### The image scan fails
Open the failing image's job summary. Each CRITICAL row names the package and the fixed version; bump the base image digest or the dependency and re-run with `jobs: scan-images`.
