# AGENTS.md

Repo memory for agents. Read first; append to "Learned".

## Learned

### 2026-12-07 — backend venv must be Python 3.13, not the system 3.14

`agentcore-stack[dev]` pins `numpy==2.2.6`, which has no CPython 3.14 wheel and
fails to build from source on this machine (`meson.build:41:12: ERROR: Python
dependency not found`). The system interpreter here is 3.14.4, so a bare
`uv run` / `uv sync` silently resolves without the dev group and then reports
`No module named pytest` and `Failed to spawn: ruff`. Fix:

```bash
cd backend && uv sync -p 3.13 --extra agentcore --extra dev
```

After that `.venv/bin/python -V` is 3.13.16 and plain `uv run …` works. Do not
"fix" this by editing `pyproject.toml`.

### 2026-12-07 — DynamoDB reserved words in this codebase

Reserved-word matching is case-insensitive on the **whole** attribute name, not
on substrings. `STATUS` is reserved, which is why every expression touching
`status` aliases `#status` (`kb_migration/ingestion_consumer.py`,
`kb_backend/byte_cap.py`). `committedBytes`, `stagedContentHash`,
`ingestedContentHash`, `byteCapRefunded`, `sizeBytes`, `PK` and `SK` are **not**
reserved, so they are projected and filtered literally. List:
https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/ReservedWords.html

### 2026-12-07 — managed-KB byte ledger: who writes which `DOC#` attribute

- `committedBytes` — `byte_cap.record_commit` / `settle_as_committed`, re-stamped
  by `ingestion_consumer._complete_reingest`. Its presence (plus no
  `byteCapRefunded`) **is** the ledger's membership for `storedBytes`; status is
  deliberately not consulted, because the consumer commits before writing
  `complete` and a delete writes `deleting` before refunding.
- `byteCapRefunded` — `byte_cap.refund_once` only.
- `stagedContentHash` — only `kb_sync/records.update_document_sync_fields`
  (`staged_content_hash=`), written **before** the S3 object is overwritten, and
  `REMOVE`d again by `rollback_document_sync_fields` if the stage failed. A
  document with no sync policy never has it.
- `ingestedContentHash` — only `ingestion_consumer._complete_reingest`, in the
  same conditional write as the new `committedBytes`. So
  `stagedContentHash != ingestedContentHash` means "S3 holds bytes the knowledge
  base never ingested".

### 2026-12-07 — reconciler test conventions (`backend/tests/lambdas/test_kb_reconciler.py`)

`FakeS3(sizes)` defaults `assistant_id="ast-s3"` and asserts the `Prefix` it is
handed, so tests using it must use that assistant id. `_run(client, table, …)`
defaults `now=NOW` and `stored_bytes_resolver=lambda _a: None`; pass
`stored_bytes_resolver=lambda a: rec.stored_bytes_from_s3(a, bucket="b", s3_client=s3)`
for an end-to-end refresh. Test classes in this feature carry a `MUTATION GUARD:`
line in their docstring naming the test that fails if the behaviour is removed —
follow that when adding tests here.
