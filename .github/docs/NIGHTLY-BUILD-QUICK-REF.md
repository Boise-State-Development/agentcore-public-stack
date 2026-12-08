# Nightly and Weekly Quick Reference

| | `nightly.yml` | `weekly.yml` |
|---|---|---|
| When | Every night, 9 AM UTC | Sundays, 11 AM UTC |
| Runs | Backend + frontend tests with coverage; eval harness + turn smoke on dev | Playwright E2E on dev; Trivy scan of every backend image |
| Enabled by | `NIGHTLY_TRACKS` variable (unset = nothing runs) | Scan always; scheduled E2E needs `WEEKLY_E2E_ENABLED=true` |
| Fails on | A test failure (eval and smoke are non-blocking) | An E2E failure; a CRITICAL vulnerability with a fix available |

Neither workflow deploys anything.

## Nightly tracks

| Track | What it does |
|-------|-------------|
| `test-backend-<branch>` | Backend tests + coverage (`main` or `develop`) |
| `test-frontend-<branch>` | Frontend tests + coverage (`main` or `develop`) |
| `eval-develop` | Eval harness k=1 + turn smoke against dev, published to dev's ledger |
| `all` | Both test tracks on `develop` |

This repository's value: `test-backend-develop,test-frontend-develop,eval-develop`

## Manual runs

- **Nightly Build & Test → Run workflow**: `tracks` (default `all`)
- **Weekly E2E & Image Scan → Run workflow**: `jobs` = `all`, `e2e` or `scan-images`

## Debugging

| Problem | Fix |
|---------|-----|
| Nothing runs on schedule | Set the `NIGHTLY_TRACKS` repository variable |
| A test fails only in the nightly | It runs serially under coverage; reproduce with `pytest <test> --cov=src` |
| E2E login fails | Check `E2E_USER_*` in the `development` environment; download `playwright-report-weekly` |
| Scan fails | The image's job summary lists each CRITICAL and its fixed version |

See [NIGHTLY-BUILD.md](./NIGHTLY-BUILD.md) for details.
