# Workflow script steps: a step that runs a skill's script, with no model

**Status:** Proposal, 2026-12-01. Nothing here is built. §15 lists what the developer has to decide before S.1.
**Targets branch:** `develop`
**Read from code at:** `develop` `d69a12963` (2026-12-01)
**Related:**
- `docs/specs/workflow-designer.md`: the file format (§9.1), prompt steps (§21), checklist steps (§22) and
  version pinning (§23). A script step is a fourth kind beside `agent`, `prompt` and `checklist`
- `docs/specs/workflow-runs.md`: steps, runs, the approval sheet and its envelope (§3, §4), results (§7)
- `docs/specs/skill-code-sandbox.md`: the no-network sandbox (§3, D8), `run_code` (§4) and whose scripts run
  (§8). A script step is a second caller of that sandbox and of that trust verdict, with no model in between
- `docs/specs/multi-agent-patterns.md` §11: the worked example this spec finishes

---

## 0. Summary

A saved workflow can call a model three ways: an Agent, a prompt, a checklist. It has no way to run code. This
adds a step kind, `script`, that runs one `scripts/*.py` (or `.js`) file from the workflow's own skill in the code
sandbox. It makes no model call and has no conversation.

- **In the file** it is one more row: `kind = script`, `worker = scripts/build_review.py`, and `reads` as for
  every step.
- **Its inputs are files.** The run's files, and the **whole** result of each step it reads, are written into the
  sandbox before the script starts. A checklist step's result arrives as JSON with every quote and locator.
- **Its outputs are files.** What it writes under `outputs/` is saved to the conversation that started the run,
  and what it prints is its answer.
- **It runs on the Runtime**, on the invocation that already runs prompt and checklist steps, under the script
  trust rules `run_code` already uses.
- **A workflow whose result is a file needs no merge turn.** The script is the last step and the result card
  carries its file.

Two related changes are proposed with it, each as its own PR: a prompt step may name a field set as the shape of
its answer (§9), and a run with no Agent step may finish without the browser tab (§8.2).

## 1. Why

On 2026-12-01 a student's LangGraph "NSF Grant Reviewer" was rebuilt on dev as one saved workflow, "COEN NSF Quick
Review": four reviewer prompt steps, two checklist steps covering 114 criteria, a summary prompt step, then
`result: merge`, where the starting Agent runs a skill script with `run_code` to build an annotated review PDF.
It worked: 7 steps, about 4.5 minutes, $2.13, 27 of 27 notes placed on the right passage.

Three nodes of the original graph are plain code with no model: `ingest`, `aggregate_audits` and `build_review`.
The platform cannot run code as a step, so the port worked around it four ways:

| # | Workaround | What it costs |
|---|---|---|
| 1 | The merge turn's model retyped about 16,000 characters of step results into a `run_code` call, so the script could read them as files | About 4,000 output tokens a run, a model turn that adds nothing, and a copy the model can get wrong |
| 2 | Every step's answer is cut to `SEND_BACK_MAX_TOKENS` (2,000 tokens, 8,000 characters), so critiques were held to 900 words, inline notes to 26, and the audit was split across two checklist steps | The report is shorter than the original's, and two of the envelope's 8 steps go to one audit |
| 3 | A checklist step's quotes stay on `WFCHK#` display rows and never reach a later step | The script cannot print the evidence behind a failed criterion |
| 4 | A prompt step's answer is free text, so the summary step was told to answer in a line format the script parses | A format held together by an instruction |

The goal is wider than this one workflow: any workflow that ends in a built file (a marked-up PDF, a workbook, a
filled form, a deck), or that needs a deterministic step between model steps (combine, count, sort, validate), has
the same shape.

## 2. What already exists

| Piece | Where | What a script step reuses |
|---|---|---|
| A step with no Agent and no conversation: a `HANDOFF#` row claimed `open → running` once, finished or stopped by one conditional write | `apis/shared/handoff/prompt_steps.py`, `models.py` (`PROMPT_STEP_FIELDS`, `PROMPT_TRANSITIONS`) | The row, the claim, the moves |
| The `workflow_prompt` invocation: no agent build, no lease, a task that outlives the stream, a run re-read every 2 s for a stop, one frame per step | `inference_api/chat/workflow_prompt.py` (`PromptStepRun`), `workflow_checklist.py` (`ChecklistBranch`) | The invocation, the stop watch, the frames. A script branch sits beside the checklist branch |
| The sandbox: a `VPC`-mode interpreter with no route out, checked once per process, one process per run, `inputs/`, `skills/<slug>/`, `outputs/` | `agents/builtin_tools/code_sandbox/run_code_tool.py`, `sandbox_programs.py`, `office_mount.py` | Everything. Today these are private functions of the tool (S.1 lifts them out) |
| Whose scripts run: one verdict from the skill record and two rows, read per call and never cached | `apis/shared/skills/script_trust.py` (`decide`, `changed_scripts`) | The verdict, the staged-bytes check, the audit fields |
| Saving a generated file with the storage quota checked and counted | `agents/builtin_tools/office/_storage.py` (`_store_document`) | How `outputs/` become files |
| A checklist step's quotes, locators and methods | `apis/shared/handoff/checklist_rows.py` (`WFCHK#` rows, `read_checklist_sets`) | The structured result a script reads |
| A run result's parts, each with text, artifacts and files, and "a file handed back to the conversation it came from gets no row" | `apis/shared/handoff/delivery.py`, `send_back.py` | How a script step's files ride the result card |
| A format check that needs the skill, run on every skill-file write whatever the flags | `apis/shared/workflows/format.py` (`check_field_set_refs`), `field_set_refs.py` | The same check for a script's path |

Two facts from the code that shape the design:

- **Only the Runtime can reach the interpreter.** `CodeInterpreterAccess` is on the Runtime's execution role
  (`inference-agentcore-construct.ts`). app-api's role has no such grant, and the sandbox code lives under
  `agents/`, which app-api may not import.
- **`inference_api` may import `agents`**, and already does (`workflow_prompt.py` imports `FileSanitizer`). The
  import boundary is between those two and app-api.

## 3. The decisions, in one table

Each is argued in the section named. The developer's open choices are in §15.

| # | Question | Recommendation | § |
|---|---|---|---|
| S1 | How is a script step written in the file? | `kind = script`, `worker = scripts/<path>`, `reads` as usual, and an optional `Args:` line opening its `## Step:` section | 4 |
| S2 | How do inputs reach the script? | As files at fixed paths, described by one `run.json`. The script takes no input from a model | 5 |
| S3 | Which copy of a read step's result? | The whole one. Never the 2,000-token `outputText` | 5.2 |
| S4 | Where is a whole result kept? | A prompt step's: a `WFRES#` row in sessions-metadata, written only when a script step reads it. A checklist step's: its `WFCHK#` rows, already there. An Agent step's: its conversation, already there | 5.3 |
| S5 | What are its outputs? | Files under `outputs/` become files of the source conversation, listed on the step's row. stdout is its `outputText`, under the existing cap | 6 |
| S6 | Which service runs it? | The Runtime, on the `workflow_prompt` invocation, in a sandbox session of its own per step | 7.1 |
| S7 | Whose scripts run? | `script_trust.decide` for the person starting the run, with no Agent scope. The run records the script set's hash at the sheet and the Runtime refuses a different one | 7.3 |
| S8 | Who may use one? | Anyone who can use the workflow's skill, plus the `run_code` grant when the skill is the starter's own or imported | 7.4 |
| S9 | Can a last script step replace `result: merge`? | Yes, with `result: card` reading that step. No new result mode | 8.1 |
| S10 | Can the tab close? | Not from this alone. A separate, optional change lets a run with no Agent step finish on the Runtime | 8.2 |
| S11 | Should a prompt step take an output shape? | Yes: one field set, answered as rows, through one constant strict tool. After script steps, as its own PR | 9 |
| S12 | The flag | `SCRIPT_STEPS_ENABLED`, in development, on app-api and the Runtime, on only while prompt steps and the code sandbox both are | 10.4 |

## 4. The file format

### 4.1 The row and its section

```markdown
| step         | kind   | worker                  | reads                                              |
|--------------|--------|-------------------------|----------------------------------------------------|
| build_review | script | scripts/build_review.py | files, review_summary, audit_proposal, audit_award |

## Step: build_review

Args: --title "COEN NSF Quick Review" --max-notes 40

Builds the annotated review: the summary's notes on the proposal's pages, then the audit table with the
evidence behind each failed criterion.
```

- **`worker`** is the script's manifest path in the **same skill** as the workflow file. It has no version: a
  script's version is the skill's script set, recorded on the run (§7.3).
- **`reads`** means what it means for every step: `request`, `files`, and other steps by name. It is still the
  whole graph. A script step may read any kind of step, another script step included, and any kind may read it
  (§6.3 says what a model step gets from one).
- **`Args:`** is optional and opens the `## Step:` section, as `Field sets:` opens a checklist step's. It is split
  the way a shell splits words (`shlex`), into the script's `argv`. Nothing is substituted into it: a run's own
  values reach the script through `run.json` (§5.1), not through a template.
- **The rest of the section** is a description for people. The sheet and the designer show it. Nothing sends it
  anywhere, and the script never sees it. The section is optional.

In the model, `WorkflowStep` gains `script_path` and `argv`, and `worker` returns the path for a script step.
`request` holds the description.

### 4.2 What the parser refuses

These are pure checks in `format.py`, run on every file and every definition, whatever the flags say:

- a `worker` that is not `scripts/<path>` ending in `.py`, `.js`, `.cjs` or `.mjs`; one with `..`, a leading `/`,
  a backslash or whitespace; one longer than 200 characters; one with `@ <version>`;
- an `Args:` line that does not parse (an unclosed quote), holds more than 32 arguments, or is over 4 KB as JSON
  (`run_code`'s `MAX_ARGV_BYTES`);
- an `Args:` line on a step that is not a script, and a `Field sets:` line on one that is;
- everything the envelope already refuses: more than 8 steps, a name used twice, a read of a step that does not
  exist, a step reading itself, a cycle.

A script step counts toward the 8 steps like any other.

One check needs the skill, so it runs where `check_field_set_refs` runs, on every skill-file write whatever the
flags say: **the script must be a manifest entry of kind `script` in the same skill** (`check_script_refs`). A
workflow that names `scripts/x.py` is refused until that file is in the skill, with a message that names the step
and the path. Run create checks again, because a script can be removed after the workflow is saved.

Run create refuses a script step while the flag is off, as a sheet blocker, the way it refuses a prompt or
checklist step.

## 5. Inputs

### 5.1 What the script finds

Decision S2: **everything a script step reads is a file at a fixed path, and one manifest says what is where.**
A script written against this layout needs no arguments to find its inputs.

```
run.json                     what is where, and how each read step ended
request.md                   the run's request, when the step reads `request`
inputs/<filename>            each of the run's files, when the step reads `files`
reads/<step>.md              the whole answer of an Agent or prompt step it reads
reads/<step>.json            the rows of a checklist step it reads (§5.4), or of a prompt step with an output shape (§9)
reads/<step>/<filename>      the files a script step it reads wrote, with its stdout as reads/<step>.md
skills/<slug>/…              the workflow's skill, whole: scripts/, references/, assets/
outputs/                     what the script writes (§6)
```

`inputs/`, `skills/<slug>/` and `outputs/` are `run_code`'s own folders with the same naming rules
(`_input_name`), so a script that runs in chat runs as a step. The script starts as `run_code` starts one: as
`__main__` with `argv` set and its own folder first on `sys.path`, or with `node` for a JavaScript file.

`run.json`:

```json
{
  "schema": 1,
  "step": "build_review",
  "workflow": {"name": "coen-nsf-quick-review", "title": "COEN NSF Quick Review", "version": 6},
  "request": "request.md",
  "files": [
    {"path": "inputs/proposal.pdf", "filename": "proposal.pdf", "mimeType": "application/pdf", "sizeBytes": 1482011}
  ],
  "reads": {
    "review_summary": {"kind": "prompt", "status": "done", "path": "reads/review_summary.md", "truncated": false},
    "audit_proposal": {"kind": "checklist", "status": "done", "path": "reads/audit_proposal.json"},
    "audit_award": {"kind": "checklist", "status": "stopped", "stoppedReason": "timeout"}
  }
}
```

- `request` is `null` when the step does not read it, and `files` is empty when it does not read `files`.
- **A read step that stopped is named with its reason and has no file.** The script still runs, as a model step
  that reads a stopped step still runs today, and decides what a missing input means. A script that cannot go on
  exits non-zero, and the step reads `script_failed`.
- **No ids** of users, conversations or runs go into the sandbox. A script has no use for them.
- `schema` lets the layout grow. A change to it that an existing script would misread is a new number.

Limits, which are `run_code`'s: at most 10 run files and 100 MB of inputs in all (a script step's read files
count), and a skill bundle of at most 25 MB. Over a limit, the step stops `too_large` before anything runs.

### 5.2 The whole result, never the capped copy

Decision S3. A model step that reads another step gets that step's `outputText`, cut to
`SEND_BACK_MAX_TOKENS`. That cap exists because the text becomes prompt tokens: in a later step's message, and in
the source conversation's history for the rest of its life once the result card is sent.

None of that applies to a file in a sandbox. So a script step reads each step's **whole** result:

| The step it reads | What it gets | From where |
|---|---|---|
| A prompt step | The whole answer as the model wrote it, up to the 16,000 output tokens a step may write | The step's `WFRES#` row (§5.3) |
| A checklist step | Every field of every set: value, state, method, quote and locator | The step's `WFCHK#` rows (§5.4) |
| An Agent step | The whole text of its answer as it stood when the step first finished (`answer_message` at `finished_by`) | The step's conversation, read when the script is staged |
| A script step | Its whole stdout, and the files it wrote | Its `WFRES#` row and its `outputFiles` (§6) |

An Agent step's conversation is checked as a run result's sender is checked today (the caller's own, linked to
the source, not a Shared Project task). Only its answer's text is staged in the first version: its artifacts and
files are not (§16).

**Model readers are unchanged.** A prompt, checklist or Agent step that reads another step still gets the capped
`outputText`, and so does the result card. Whether to raise that is open question 3.

### 5.3 Where a whole result is kept

Decision S4. The step's row cannot hold it. A `HANDOFF#` row is read on every run refresh and replayed on
`GET /messages`, and a whole answer can be 64,000 characters, so every reader of the run would pay for text only a
script wants.

**A prompt step's whole answer goes on a row of its own, `WFRES#<runId>#<stepId>`, in sessions-metadata**, shaped
like the `WFCHK#` row:

```
PK:     USER#<user_id>
SK:     WFRES#<run_id>#<step_id>
GSI_PK: SESSION#<source_session_id>    (SessionLookupIndex)
GSI_SK: WFRES#<run_id>#<step_id>
```

- **Fields:** `text`, `format` (`markdown`, or `json` for §9's rows), `textHash`, `chars`, `truncated`,
  `createdAt`, `ttl` (365 days, the run's).
- **Bound:** 300,000 bytes of UTF-8, cut at a character boundary with `truncated: true`. A prompt step cannot
  reach it: 16,000 tokens is about 64,000 characters. A script's stdout can, and a script with that much to say
  writes a file.
- **Written only when a script step of the run reads the step.** The Runtime has the run in hand when it finishes
  a step, so it knows. A run with no script step writes nothing new, and costs nothing new.
- **Written before the step's `done`**, as `WFCHK#` rows are, so a reader that sees `done` finds the row.
- **Deleted** with the session's cascade beside the run's other rows, and expired with them.
- **No new table, index or resource.** ⚠️ **Verify first:** that the Runtime's grant on sessions-metadata covers
  the new sort-key prefix. It writes `WFCHK#` and `EXTR#` rows under the same partition today, and the role's
  only `LeadingKeys` conditions are on other tables, so it should.

The step's own row gains `resultChars`, so a reader can tell a fuller copy exists without reading it.

**Should prompt and checklist steps keep a whole result beside the capped one?** A checklist step already does:
its `WFCHK#` rows are the whole result, and nothing new is stored. A prompt step should, on the rule above: when a
script step reads it. Keeping one for every prompt step of every run would add a write to runs that never use it.
Showing the whole answer on the run's row ("Show full answer") would be a reason to always keep it. That is a
follow-up, not part of this.

An object in the user-files bucket was considered and set aside. It has no size limit, but it needs a lifecycle
rule and its own delete in the cascade, and nothing a step returns as text is larger than one item.

### 5.4 A checklist step's rows, as JSON

`reads/<step>.json` is the step's `WFCHK#` rows, one entry per field set in the step's authored order:

```json
{
  "schema": 1,
  "step": "audit_proposal",
  "sets": [
    {
      "fieldSet": "project-description",
      "title": "Project description",
      "version": "4",
      "modelId": "<model id>",
      "status": "done",
      "quotesOmitted": false,
      "fields": [
        {
          "name": "broader_impacts_heading",
          "title": "Has a separate Broader Impacts section",
          "type": "enum",
          "value": "fail",
          "state": "supported",
          "method": "exact",
          "quote": "…the passage the model cited…",
          "locator": {"kind": "page", "value": 18, "precision": "exact"}
        }
      ]
    }
  ]
}
```

- It is `ChecklistSetRow` as the run view already serves it, less the ids. `state` is one of
  `source_provenance`'s four, and `locator.precision` is always present, as everywhere else.
- A set that failed on its own is there with `status: "error"` and its `error` code, and no fields.
- `quotesOmitted: true` marks a set whose quotes were dropped to fit the item limit when the row was written.
- **This does not weaken the rule that quotes never reach a model.** The file is read by a script in a sandbox
  with no network. If the script prints a quote, that text is in its stdout and so in its capped `outputText`,
  which is the author's choice and is bounded like every step answer.

## 6. Outputs

### 6.1 Files

Decision S5. **Each new file under `outputs/` becomes a file of the conversation that started the run**, saved
by `_store_document` exactly as `run_code` saves one: an S3 object, a `FileMetadata` row with `source: "agent"`,
and the user's file storage quota checked first and counted after.

- **Limits** are `run_code`'s: at most 5 files a step, 25 MB each, and only types the app already stores and
  serves (`ALLOWED_EXTENSIONS`). A file over a limit is not saved and is named in the step's answer.
- **Why the source conversation.** A script step has no conversation of its own, and a file has to live in one.
  The source is where the run's files came from and where the result is going.
- **The step's row lists them**: `outputFiles: [{uploadId, filename, mimeType, sizeBytes}]`, written in the
  `done` write. If that write fails after files were saved, they are deleted, so a step that did not finish
  leaves nothing in Files.
- **Storage quota.** A file that would pass the user's limit is not saved, and the step stops `storage_quota`.
  Files saved before it stay, and the answer names both.
- **On the result.** The step's part of the run result carries its `outputFiles` as `DeliveryFile` entries whose
  `sessionId` is the receiving conversation. The delivery code already treats that as "the file is already here"
  and writes no reference row. `_prepare_run_result` gains a script branch: a script part's files are taken from
  the step's row, never from the request, and each must be the caller's own file in the receiving conversation.
  A run result still carries at most 10 files (`RUN_RESULT_MAX_FILES`).
- **To the model**, when the card is sent: the part's text and one `<file …/>` line per file, as for any
  delivered file.

### 6.2 What it prints

**stdout is the step's answer**: its `outputText`, cut by `cap_delivery_text` like every step's. The sandbox
programs today write stdout and stderr to one file, which is right for a tool result and wrong for an answer: a
library's warning would become part of what the next step reads. So the entry program gains a mode that keeps
them apart (a field in `request.json`; `run_code` does not set it and is unchanged).

- **Exit code 0:** the answer is stdout. A script that printed nothing answers "The script finished and printed
  nothing.", so the part is never empty when files are the whole result.
- **A non-zero exit:** the step stops `script_failed`, and its `outputText` is the last 4,000 characters of
  stdout and stderr together (`run_code`'s rule), so the author sees the traceback on the run's row.

### 6.3 What a later step gets from a script step

- **A script step** that reads it gets its files and its whole stdout (§5.1).
- **A model step** (prompt, checklist or Agent) that reads it gets its `outputText` as a text part, like any
  other step's. It does not get its files as documents (§16).
- **The result** gets its part: the text and the files.

## 7. Where and how it runs

### 7.1 On the Runtime, on the `workflow_prompt` invocation

Decision S6. A script step is claimed, run and settled by the invocation that runs prompt and checklist steps.
The request does not change: `workflow_prompt: {runId, stepIds}` on the run's source session.

- **app-api cannot run it.** Its role cannot reach the interpreter, it may not import the sandbox code, and a
  two-minute process does not belong in a request there (§2).
- **The invocation is already the right shape**: no agent build, no session lease, a claim that makes a step run
  once, a task that finishes when the tab closes, and a stop within 2 s.
- **A new module**, `inference_api/chat/workflow_script.py`, holds a `ScriptBranch` beside `ChecklistBranch`. It
  runs on `PromptStepRun`'s slots, stop watch and frames.
- **The sandbox mechanics come out of `run_code_tool.py`** into `code_sandbox/sandbox_run.py`: the isolation
  check, the session start with the office mount, staging, the one `executeCommand`, the result parse and the
  output read. `run_code` and the script branch both call it. This is S.1, a refactor with no behaviour change.

Script steps are set apart before the invocation reads the run's documents for its model steps. A script step
stages a file's bytes and never sends them to a model, so the document token budget (`too_large` on a model's
window) does not apply to it.

### 7.2 One step, start to finish

1. **Candidates and claim**, as today: the step is in the run and kept, every step it reads has settled, and
   `open → running` is claimed with `kind = script`.
2. **Quota.** The invocation's one quota check covers every step it claimed. A user over quota runs nothing: the
   model steps stop `quota`, and so do script steps.
3. **The skill.** `run.workflow.skillId` is read again and must still be the caller's to use (their own, or an
   active skill `resolve_accessible_skill_ids` reaches), by the rule `read_run_field_sets` applies. The script
   must still be a `script` entry in its manifest, at most 1 MiB. Otherwise: `script_missing`.
4. **The version.** The script set's hash is compared with the one the run recorded (§7.3).
5. **Access and trust** (§7.3, §7.4).
6. **The sandbox.** The interpreter must be confirmed isolated (`VPC` mode), or the step stops
   `sandbox_unavailable`. The step takes one of the run's slots and starts a **session of its own**, with
   LibreOffice mounted when `CODE_SANDBOX_OFFICE_ENABLED` is on.
7. **Staging.** The control programs, the skill's bundle (each script's bytes checked against the manifest
   hashes the verdict used), then §5.1's files.
8. **The run.** One `executeCommand`, under `timeout` (§7.5).
9. **Collection.** The result line, the new files under `outputs/`, stdout.
10. **The writes.** The `WFRES#` row when a later script step reads this one, then `done` with `outputText`,
    `outputFiles`, `exitCode` and `sandboxMs`. Or `stopped` with its reason.
11. **Always:** the session is stopped, one `skill.script_run` audit record is written, and the step's frame is
    sent.

**Why a session of its own.** The turn's pooled sandbox is keyed on `(session, user)` and stopped when the turn
ends. The user can keep chatting in the source while a run is going, so a step that shared that sandbox could be
stopped by an unrelated turn ending, and a turn's `run_code` could see a step's inputs. A private session per step
costs about a second to start (§10.2) and shares nothing.

### 7.3 Whose scripts run

Decision S7. **The verdict is `script_trust.decide(skill, starter, scope_id=None)`**, the function `run_code`
calls, read when the step runs and never cached.

| The workflow's skill | Verdict for the person starting the run | Today |
|---|---|---|
| Their own, hand-written | `own`: runs | Reachable |
| Their own, imported | `imported`: runs | Reachable. This is the worked example |
| An admin-catalog skill a role grants them | `admin`: runs | Reachable |
| Someone else's | `accepted` if they turned its scripts on, otherwise refused `not_trusted` | **Not reachable.** A workflow lists only for skills the caller owns or a role grants. Direct skill sharing is not built |

- **There is no Agent scope.** A workflow's skill reaches the starter through their own access, never through an
  Agent's or project's binding, so a review recorded for an Agent (`reviewed`) does not apply and is not looked
  up. When direct sharing is built, a shared workflow with a script step follows `skill-code-sandbox.md` §8.1's
  `accepted` row with no change here.
- **Switches apply.** A script turned off by its author or an admin refuses for everyone (`off_by_author`,
  `off_by_admin`), and an unreadable trust row refuses (`check_failed`).
- **The `admin` trust policy changes nothing here.** `SKILL_SCRIPT_TRUST_POLICY=admin` (`skill-code-sandbox.md`
  D11, specified and not yet in the code) governs `reviewed` and `accepted` only.
- **What was approved is what runs.** The sheet shows the script and the skill's script-set version
  ("version 3f2a9c1e"), run create writes that hash on the step's row as `scriptsHash`, and the Runtime refuses a
  script set with a different hash (`script_refused`, `refusedReason: changed`). This is §23's idea for an Agent
  step, applied to a script: an edit between the sheet and the run cannot change what the starter agreed to. The
  staged-bytes check (`changed_scripts`) still runs after it.
- **The sheet is the consent.** A person approves every run, and a script step's row on the sheet says it runs
  code, names the file, and says where the skill came from ("Your skill", "Imported by you", "Provided by your
  organization"). Nobody is asked anything during the run.

### 7.4 Who may use a script step

Decision S8. `run_code` has its own catalog row, off by default, because running code is something a deployment
grants on purpose. A script step is narrower than `run_code` (one named file, no model-written code), but for a
skill the starter wrote or imported it comes to the same thing: they chose the code.

**Recommended rule:**

- **The starter's own or imported skill:** the step needs the `run_code` grant. Without it, a user with no access
  to `run_code` could run any code they like by putting it in a workflow.
- **An admin-catalog skill:** the role's grant of the skill is enough. An admin who puts a workflow with a script
  in the catalog and grants it to a role has decided that those people may run it. Requiring `run_code` as well
  would force a deployment to hand out model-written code execution in chat to let people run one curated script.

It is checked as the starter at run create (a sheet blocker) and again on the Runtime before the run
(`no_access`), the way a prompt step's model is checked twice. The simpler rule, always requiring `run_code`, is
open question 1.

### 7.5 Time limits and stop

- **The run:** 120 s, the limit a script has in `run_code` (`CALL_TIMEOUT_SECONDS`), so a script that works in
  chat works as a step. `timeout` ends it and the step stops `timeout`.
- **The whole step:** 180 s, a model step's `STEP_TIMEOUT_SECONDS`, covering staging, the run and collection. On
  dev a 16 MB write took 8.5 s and a session start about 1 s. A step that reaches it has its session stopped and
  reads `timeout`. Keeping the model step's number keeps the invocation's longest shape inside the 600 s stream.
- **Stop run:** the stop watch that cancels model calls stops the step's sandbox session, which ends the process.
  The step reads `user_stopped`, within about 2 s.
- **A closed tab** cancels nothing, as today.
- **The session's own timeout** is the pool's backstop for a session that is never stopped.

### 7.6 The step's row

A `HANDOFF#` row of kind `script`, moving as a prompt step moves: `open → running → done | stopped`, each one
conditional write. Its fields are named once in `models.py` as `SCRIPT_STEP_FIELDS`:

| Field | Written | Holds |
|---|---|---|
| `scriptPath`, `argv` | At create | What runs, from the file |
| `scriptsHash` | At create | The skill's script-set hash as the sheet showed it |
| `outputText`, `outputHash` | `done`, and `script_failed` | stdout, capped. On a failure, the output's tail |
| `outputFiles` | `done` | The saved files |
| `exitCode`, `sandboxMs` | When the script ran | The exit status, and the session's time from start to stop |
| `resultChars` | `done` | The whole stdout's length, when a `WFRES#` row was written |
| `stoppedReason`, `refusedReason` | `stopped` | Below |
| `updatedAt` | Every move | The finish time collect reads |

It has no `modelId` and no `outputTokens`. `agentName` is the script's file name, so every reader that names a
step's worker names it.

**Why a script step stopped** (`stoppedReason`):

| Reason | When | Did the script run? |
|---|---|---|
| `user_stopped` | The run was stopped | Maybe, and it was ended |
| `quota` | The starter is over their usage quota | No |
| `too_large` | The inputs pass a staging limit (§5.1) | No |
| `script_missing` | The skill or the script is gone, or no longer the starter's to use | No |
| `no_access` | The starter lacks the `run_code` grant the skill needs (§7.4) | No |
| `script_refused` | The trust verdict refused, or the script set is not the one approved. `refusedReason` holds `script_trust`'s code: `not_trusted`, `off_by_author`, `off_by_admin`, `changed`, `unreviewable`, `pending_admin_review` or `check_failed` | No |
| `sandbox_unavailable` | The interpreter is not configured, not confirmed isolated, or a session would not start | No |
| `timeout` | The run passed 120 s, or the step 180 s | Yes, and it was ended |
| `script_failed` | A non-zero exit. `exitCode` and the output's tail are on the row | Yes |
| `storage_quota` | An output would pass the user's file storage limit | Yes |
| `error` | Anything else | Maybe |

`stopped` is final, as it is for a prompt step. Running a stopped script step again is open question 6.

**`is_model_step` does not cover it.** Today `Handoff.is_model_step` and `WorkflowRunStep.is_model_step` are the
test for "a step with no Agent and no conversation". A script step has neither, and is not a model call. S.2 adds
`is_side_step` (prompt, checklist or script) for that meaning, keeps `is_model_step` for "has a model id, a
catalog row and a price", and moves each caller to the one it means. `PromptStepStore.claim` takes the wider set.

### 7.7 The stream and the audit

- **`workflow_prompt_step`** gains `kind: "script"` and the reasons above. Both are additive values on an
  existing frame. A `skipped` script step reads `not_prompt` while the flag is off, as a checklist step does.
- **Three clients read the SSE table.** The terminal client and the iOS app never send `workflow_prompt`, so they
  never see the frame. ⚠️ **Verify first** that whatever the iOS app decodes of the `workflowRuns` replay on
  `GET /messages` tolerates a new `kind` and a new `stoppedReason`. A shipped build cannot be changed.
- **Audit.** One `skill.script_run` record per step, as `run_code` writes one: the script's path and hash, the
  outcome (`ok`, `failed`, `refused` or `timeout`), the verdict's fields, `tool: "workflow_script"`, and the run
  and step ids. Ids and hashes only.

## 8. The result without a merge

### 8.1 A last script step replaces `result: merge`

Decision S9. **Yes, and it needs no new result mode.** A workflow whose result is a file is written as:

```markdown
---
result: card
---

## Result

Reads: build_review
```

- The script step is the last stage. When it finishes, its file is already in the conversation's Files and is
  shown on the step's line in the run's row.
- The run's result is collected by itself, as today, into one card with one part: the script's text and its
  file. No turn runs. The user downloads the file from the run's row or the card.
- The card waits on the composer like any result card. Sent with the user's next message, it tells the model
  what was built, which is what a follow-up question needs. It can be removed.
- **`result: merge` still works** with a script step in the run, for a workflow that wants a written answer about
  the file. The merge then reads the script's part like any other.

A third mode, `result: files`, that puts no card on the composer was considered. It would save the tokens of one
short part on a later turn, at the price of a mode whose only difference is what is not shown. Open question 9.

### 8.2 Closing the tab

Decision S10. **A script step alone does not make the tab optional.** Steps are started by the tab's run queue:
it sends the `workflow_prompt` invocation for the steps that are ready, and sends the next one when those settle.
With the tab closed, the invocation in flight finishes and nothing starts the next stage.

For a run with **no Agent step**, a small change closes that gap, proposed as the last, optional PR (S.6):

- **`workflow_prompt` gains `drain: true`.** With it, when the invocation's claimed steps have settled, it reads
  the run again and claims every prompt, checklist and script step whose reads have now settled. It repeats until
  none is ready, the run is stopped, or a step it would need is an Agent step.
- The tab sends one invocation at Start and then only watches. A closed tab changes nothing: the work is already
  a task that outlives its stream.
- **Collecting the result still needs a client**, because collect is an app-api route. A closed tab means the
  card is made when the user comes back to the conversation. The file itself is saved by the step, so it is in
  Files whether or not anyone collects.
- ⚠️ **Verify first:** how long a task may run on the Runtime after its stream has closed. A run of 8 steps in
  stages can take several minutes. The invocation holds the container busy (`tracker.enter()`), and the stream's
  600 s limit is known, but the session's own limit on work with no open request is what bounds a drained run and
  has not been measured.
- A run with an Agent step still needs the tab for that step, until `workflow-runs.md` §6.2's server-side
  executor exists. Drain does not replace it.

For the worked example this means: Start, close the tab, and the review PDF is in the conversation a few minutes
later.

## 9. A prompt step with an output shape

Decision S11. **Yes, as its own change after script steps work.**

The need is workaround 4. The summary step has to hand the script a list of notes, each with a page, a quote to
anchor on, and the note. As free text that is a format the instruction describes and the script parses. A field
set already is a named, typed, versioned shape that lives in the workflow's own skill, so it is the natural way
to name one.

### 9.1 The design

```markdown
## Step: review_summary

Output: inline-note

Merge the four reviews into inline notes. Keep each reviewer's strongest point and say where they disagree.
```

- **`Output:`** opens a prompt step's section and names **one** field set in the same skill, checked on every
  skill-file write as a checklist step's sets are.
- **The answer is rows of that set**: one row or many. A list of notes is many rows, and a single record is a
  list of one. A field set's own `list` type holds strings, not records, so "rows" is what makes a list of
  records possible.
- **The call** carries one constant strict tool, `record_rows`, whose input is
  `{rows: [{fields: [{name, value}]}]}` with `value` a string, an array of strings or null. That is
  `record_checklist`'s shape with rows and without quotes. The field list goes in the instruction, as
  `extractor._prompt` writes it. `toolChoice` is `auto`, since Sonnet 5.5 refuses a forced choice (§22.1).
- **Each row is checked in Python** against the field set, as a checklist reply is: coerced by type, validated
  with the set's model, unknown names dropped. A row that does not validate is dropped and counted. No tool call
  gets one retry.
- **No provenance.** A row's quote, where a set has one, is an ordinary field the script uses, not a claim the
  platform verifies. A step that should verify quotes against the document is a checklist step.
- **What is stored.** The rows as JSON on the step's `WFRES#` row (`format: "json"`, always written for a step
  with an output shape), and a Markdown table of them as `outputText`, capped as ever, for model readers and the
  card. A script reads `reads/<step>.json`:
  `{"schema": 1, "fieldSet": "inline-note", "version": "2", "rows": [{"page": 4, "anchor": "…", "note": "…"}], "dropped": 0}`.
- **A frame of its own.** The prompt step's system prompt tells the model to answer in Markdown in under 1,200
  words. A step with an output shape gets a constant frame without that line, bounded by the step's
  `maxTokens` and a cap of 200 rows.

### 9.2 Why a constant tool, and what to measure first

§22.1 measured this on dev: a schema per branch, as a strict tool or as native output, sits ahead of the documents
in the request and ends the sharing of the cached document, so every branch writes it again. One generic strict
tool keeps the sharing, and so does JSON written in the reply. §22.2 chose the generic tool because Bedrock then
guarantees the reply's shape. The same reasoning applies here.

The cost is the same one §22.2 accepted: the tool list sits ahead of the documents, so on one model, prompt steps
with a shape are their own warm group, beside plain prompt steps and checklist steps.

**Measure before building** (S.5a), on the worked example's summary step:

- whether one constant list, `[record_checklist, record_rows]`, can serve both checklist steps and shaped prompt
  steps, so the two share one warm group. It would change the checklist's `toolConfig` once per deployment, a
  deliberate rewrite of a prefix that lives five minutes;
- rows that validate, and notes that land on the right passage, against JSON written in the reply.

**What works without any of this:** once a script step reads the whole answer (S.3), an instruction can ask for
JSON and the script can `json.loads` it. §22.1 saw 40 of 40 such replies parse. Nothing guarantees the shape,
which is what `Output:` adds.

### 9.3 No flag of its own

`Output:` is an optional line on a prompt step. A file without it runs exactly as today, and prompt steps already
have their switch. By CLAUDE.md's rule that is a finished extension of something a deployment already chose, so
the recommendation is no new flag, with the proof in its place: the measurement above, a test pinning the
`record_rows` spec's digest, and the dev check. It is the developer's call (open question 4).

## 10. Cost, latency, metering and the flag

### 10.1 The turn path

**Nothing here runs before a first token, and nothing reaches a prompt.**

- A script step runs on an invocation that is not a turn. No agent is built, and no `Before*` hook exists on it.
- No tool spec, no system prompt and no history changes. The round-trip inventory test
  (`test_turn_path_io_inventory.py`) does not move.
- The source conversation's cached prefix is untouched. A script step's answer reaches it only on the result
  card, appended like any other part.
- **One effect on a later turn, which is today's.** A file saved to the source conversation can turn on a tool
  gate on the conversation's next turn (a workbook turns on Spreadsheet Analysis), which changes `toolConfig`
  once. The merge turn's `run_code` saves the same file to the same conversation today, so this is not new.

### 10.2 What a script step costs

- **No model call.** No tokens, no `C#` row.
- **Sandbox time.** AWS bills Code Interpreter for the time a session runs. A step's session lives for its
  staging, its run and its collection. On dev a session start took 0.84 to 1.18 s, or about 2.5 s with the
  LibreOffice mount (`skill-code-sandbox.md` §11, §11.2). S.3's dev check measures the worked example's
  `build_review` step end to end and states the seconds and the price in the PR.
- **What it replaces.** In the worked example, the merge: the Agent turns were $0.16 of the run's $2.13, about
  4,000 of their output tokens were the retyped results, and the merge was the run's last stage of waiting.
- **Storage.** One `WFRES#` item per read step, and the output files, which count against the user's quota.

### 10.3 How it is metered and shown

- **Not charged to the user's usage quota.** That quota is model spend. Nothing meters sandbox time today, for
  `run_code` or `analyze_spreadsheet` either: no such counter exists in `backend/src`. Pricing sandbox time into
  quota would be a change to all three, and is open question 8.
- **On the step's row:** `sandboxMs` and `exitCode`. The run's row shows "Script · 14 s".
- **On the sheet:** "Runs code in a sandbox with no network, for up to 2 minutes. No model cost." The run's
  estimate adds nothing for it.
- **For operators:** the `skill.script_run` audit record per step, and one EMF line per step (count and seconds,
  by outcome) in the existing namespace, so a deployment can see how much sandbox time workflows use.
- **The release ledger** counts `C#` rows, so script steps are not in it. A run's model steps are counted as
  today.

### 10.4 The flag

Following CLAUDE.md's Feature Flags section: this lands over several PRs, so it is an in-development flag, off by
default.

| Side | Name | Where it is read |
|---|---|---|
| Backend | `SCRIPT_STEPS_ENABLED` / `CDK_SCRIPT_STEPS_ENABLED` | `script_steps_enabled()` in `apis/shared/feature_flags.py`. On app-api: run create and the sheet (a script step is a blocker while off). On the Runtime: the invocation's script branch |
| SPA | `features.scriptSteps` | The designer's Script kind, the sheet's row, the run row's script line |

- **Only `"true"` enables it**, and an unset GitHub variable arrives as `""`, which is off.
- **The chain.** It is on only while prompt steps and the code sandbox both are:
  `scriptStepsOn = promptStepsOn && codeSandbox.enabled && workflows.scriptStepsEnabled` in
  `infrastructure/lib/config.ts`. CDK writes the variable on both services only while the whole chain is on.
  app-api has no copy of `CODE_SANDBOX_ENABLED`, and the Runtime has no copy of the workflow flags, so on each
  service this one variable carries the half of the chain that service cannot see.
- **The Runtime's environment budget:** about 26 bytes, written only while on.
- **The parser accepts `script` whatever the flag**, like every parse check.
- **Wiring:** the reader, CDK config and its test, the `platform.yml` variable, the docs-site row, the three
  environment files (`false` locally and in prod, `true` in dev once dev's backend is on), and `allFlagsOn()` in
  `platform-ceilings.test.ts`.
- **When finished,** the recommendation is to retire it rather than keep a third permanent switch: a script step
  would then be on wherever prompt steps and the code sandbox both are, and §7.4's grant decides who may use one.
  Open question 2.

## 11. What the user sees

- **The designer.** Add step's Kind choice gains **Script**, under `features.scriptSteps`. Its Step tab has a
  picker of the skill's `scripts/` files, an Arguments field, a Description field, and the reads checkboxes. A
  skill with no scripts shows "This workflow's skill has no scripts yet" with a link to the skill's files. The
  graph card shows the file name.
- **The sheet.** A script step's row leads with the step's name, then "Script · build_review.py · reads …", the
  description, where the skill came from and its script version, and §10.3's line. Its blockers: the flag is
  off, the script is not in the skill, the starter lacks the grant, the verdict refuses (with who can fix it, in
  `trust_refusal`'s words), and the sandbox is off.
- **The run's row.** "build_review · Script · 14 s", its files as download chips, and its printed output in a
  block that opens. A stopped step says why in a sentence, and a `script_failed` step shows the output's tail.
- **The result card.** The script's part with its text and file chips, labelled with the step and "Script"
  (`delivery_part_label`). The Python and TypeScript renderers gain a script case in the shared fixture.

Copy for each stopped reason is written in S.4, in the repo's plain style, and measured in both themes and at
375 px like the rest of the run UI.

## 12. The worked example

### 12.1 The file

The COEN NSF Quick Review, rewritten. The four reviewers, the two audits and the summary are unchanged. The merge
is gone, and `build_review` is a step.

```markdown
---
title: COEN NSF Quick Review
version: 6
files: one
result: card
---

| step               | kind      | worker                  | reads                                                       |
|--------------------|-----------|-------------------------|-------------------------------------------------------------|
| generalist         | prompt    | <model id>              | request, files                                              |
| colleague          | prompt    | <model id>              | request, files                                              |
| emotional_outsider | prompt    | <model id>              | request, files                                              |
| fiscal_outsider    | prompt    | <model id>              | request, files                                              |
| audit_proposal     | checklist | <model id>              | files                                                       |
| audit_award        | checklist | <model id>              | files                                                       |
| review_summary     | prompt    | <model id>              | generalist, colleague, emotional_outsider, fiscal_outsider  |
| build_review       | script    | scripts/build_review.py | files, review_summary, audit_proposal, audit_award          |

## Request

Review this proposal the way an NSF panel would.

## Step: generalist

(the reviewer's prompt, as today; likewise for the other three)

## Step: audit_proposal

Field sets: (the eight proposal sets, as today)

## Step: audit_award

Field sets: (the seven award sets, as today)

## Step: review_summary

(the summary's instruction, as today)

## Step: build_review

Builds the annotated review PDF: the summary's notes placed on the proposal's pages, then the audit table with
the evidence behind each failed criterion.

## Result

Reads: build_review
```

The stages are: the four reviewers and the two audits, then the summary, then `build_review`. It is 8 steps, the
envelope's limit.

### 12.2 What the script reads

`build_review.py` today takes paths as arguments and reads files the merge model wrote for it. As a step it reads
the same things from fixed paths:

```python
import json

run = json.load(open("run.json"))
proposal = run["files"][0]["path"]                              # inputs/proposal.pdf

summary = open(run["reads"]["review_summary"]["path"]).read()   # the whole answer, not a retyped copy

audits = []
for name in ("audit_proposal", "audit_award"):
    read = run["reads"][name]
    if read["status"] == "done":
        audits.append(json.load(open(read["path"])))

failed = [f for a in audits for s in a["sets"] for f in s["fields"] if f["value"] == "fail"]
# each has f["quote"] and f["locator"]: the evidence line the report could not print before

# ... build the PDF with reportlab, pypdf, pdfplumber and pypdfium2, all already in the sandbox ...
# write it to outputs/review.pdf, and print a few lines saying what was built
```

### 12.3 The three code nodes

| The original graph's node | Here |
|---|---|
| `ingest` (the PDF to numbered text) | Not needed. Model steps read the PDF natively, and the port anchors each note on a quote and a page, which placed 27 of 27 |
| `aggregate_audits` | Inside `build_review`, from the two JSON files. It could be a script step of its own if the envelope had room |
| `build_review` | The `build_review` script step |

### 12.4 What each workaround becomes

| # | Today | With a script step |
|---|---|---|
| 1 | The merge model retypes about 16,000 characters into a `run_code` call | Gone. The results are staged as files by the platform, byte for byte. The merge turn, its Agent and its `run_code` grant on that Agent are not needed: the workflow starts from any conversation |
| 2 | Answers cut to 2,000 tokens: critiques held to 900 words, notes to 26, the audit split in two | The script reads whole results, so nothing it reads is cut. **The audit split is no longer forced:** its 15 sets fit one checklist step (the limit is 16), which would bring the workflow to 7 steps. The file above keeps the two steps so the port is like for like. **Two limits remain** for model steps: `review_summary` still reads each critique's capped copy, and the prompt frame still asks every answer to stay under 1,200 words. So the note count rises to what one answer under that frame holds, not without limit. §9's shaped step has a frame without that line. Open question 3 covers the capped copy |
| 3 | Quotes stay on `WFCHK#` rows | `reads/audit_proposal.json` and `reads/audit_award.json` hold every field's quote, locator, state and method. The report prints the evidence behind each failed criterion |
| 4 | The summary answers in a line format the script parses | From S.3: the same format, but the script reads the model's own text, whole. From S.5: `Output: inline-note`, and the script reads `reads/review_summary.json` as rows |

Not changed by this spec: the audit runs on Sonnet 5.5 because an 80K-token native PDF is too large for a
Haiku 5.5 call, and the sheet's estimate ($0.10 against a measured $2.13) is still far off.

## 13. PR plan

Each PR's own session validates it on dev after merge, as for D.6 and D.7.

| PR | Side | Needs | What it ships |
|---|---|---|---|
| S.0 | Docs | — | This spec, and the note in `workflow-designer.md` |
| S.1 | Runtime (`agents/`) | — | The sandbox mechanics lifted out of `run_code_tool.py` into `code_sandbox/sandbox_run.py`. No behaviour change, no flag |
| S.2 | Backend (shared, app-api), infra | — | The format's `script` kind, `Args:` and `check_script_refs`. The `script` `HANDOFF#` kind, `SCRIPT_STEP_FIELDS`, `is_side_step`. Create, approve and the sheet with its blockers, the trust line and `scriptsHash`. Collect and prepare with a script part and its files. The flag |
| S.3 | Runtime | S.1, S.2 | `workflow_script.py`: staging, `run.json`, whole results, `WFRES#` rows, the checklist JSON, trust and the hash check, the run, outputs, the row's writes, stop, the frame's `kind`, audit, the EMF line. The SSE table row and CLAUDE.md's flag paragraph |
| S.4 | SPA | S.2, S.3 | `features.scriptSteps`: the queue (a script step rides the prompt branch), the run row, the sheet's row, the designer's Script kind, the result card's part |
| S.5a | Measurement, then backend and Runtime | S.3 | §9: measure first. Then `Output:` in the format, `record_rows`, the shaped frame, row checks, the JSON result |
| S.5b | SPA | S.5a | The designer's Output picker, the run row's table for a shaped step |
| S.6 | Runtime, SPA | S.4 | §8.2's `drain`, after its verify-first. Optional |

S.1 and S.2 can run in parallel: S.1 owns `agents/builtin_tools/code_sandbox/`, and S.2 owns
`apis/shared/workflows/`, `apis/shared/handoff/` (except a new `script_steps.py`, which S.3 owns), `app_api/`,
`feature_flags.py` and infra.

### S.1 The sandbox, callable by two callers

- **Tests:** `run_code`'s whole suite passes unchanged. Its tool spec digest is pinned and unchanged. The new
  module has direct tests for staging, the command, the result parse and the output read.
- **Dev check:** one `run_code` turn that runs a skill script and one that runs model-written code, each with an
  input file and an output file, and the smoke pass's `run_code` row.

### S.2 The format, the row and the sheet

- **Tests:**
  - every refusal in §4.2, each with its message, and a round trip of a file with a script step through
    `read_workflow_file` and `serialize_workflow` that changes no byte;
  - `check_script_refs` against a manifest with and without the script, on each skill-file write path, with the
    flag on and off;
  - run create: a blocker while the flag is off, for a missing script, for a starter without the grant (own skill)
    and none for a catalog skill, and for each refusing verdict; `scriptsHash` written on the row;
  - `is_side_step` and `is_model_step` on all four kinds, and each moved caller;
  - collect and prepare: a script part with files taken from the row, a file not in the receiving conversation
    refused, the 10-file limit, and the parity fixture's script case in Python and TypeScript;
  - CDK: the chain (`scriptStepsOn`), both services' variables written only while it holds, and `allFlagsOn()`.
- **Dev check:** with the flag off, the sheet JSON for an existing workflow is byte-identical to before, and a
  workflow file with a script step saves but shows the blocker. With it on: the sheet shows the step, its script
  version and where the skill came from.

### S.3 The step runs

- **Tests:**
  - the claim runs a step once (two invocations, one runs);
  - staging: `run.json` for each read kind, a stopped read named with no file, the whole answer and not
    `outputText`, the checklist JSON's shape pinned against `ChecklistSetRow`, an Agent step's answer at
    `finished_by`, no ids in the sandbox;
  - `WFRES#`: written only when a script step reads the step, before `done`, bounded, and deleted by the cascade;
  - every row of §7.6's reason table, with "did the script run" asserted for each;
  - trust: a verdict never read from anything cached (turn the switch off between two steps, and the second is
    refused), the recorded hash against a changed set, the staged-bytes check;
  - outputs: saved to the source conversation, listed on the row, the storage quota, the limits, files deleted
    when the `done` write fails;
  - stdout kept apart from stderr, and the failure's tail;
  - stop within the poll, and a session stopped on every path (ok, failure, timeout, stop, an exception);
  - the session is never the turn's pooled one;
  - the frame's `kind`, and `not_prompt` while the flag is off.
- **Dev check:** the worked example through the API on a local stack against dev, then on dev: the rewritten
  workflow's `build_review` step reads the whole summary and both audits' JSON and writes the PDF. Compare the
  PDF with the merge-built one from 2026-12-01. State in the PR: the step's seconds and what they cost, that the
  network probes from `skill-code-sandbox.md` §11.1 still fail from a step's session, and the `C#` rows of the
  run's model steps (their cache reads must be what they were).

### S.4 The SPA

- **Tests:** the queue sends a ready script step with the ready model steps and settles it from its frame; every
  stopped reason has copy; the run row's files and output; the sheet's blockers; the designer's Script kind
  saves what the server expects; unknown `kind` and `stoppedReason` values render as a generic step and a generic
  stop.
- **Dev check, the end-to-end one:** design the rewritten workflow in the designer, start it from a plain
  conversation with the 32-page fixture, and get the PDF with no merge turn. Then: Stop run during the script, a
  script that exits non-zero, a script that sleeps past the limit, a starter without the grant. Both themes and
  375 px. State the run's time and cost beside 2026-12-01's 4.5 minutes and $2.13.

### S.5 The output shape

- **Before building:** §9.2's two measurements, with their cost stated.
- **Tests:** the format's `Output:` checks; `record_rows`'s digest pinned; row coercion and validation; dropped
  rows counted; the JSON result's shape; a shaped step and a plain one never sharing a tool list by accident;
  `C#` rows with the right call kind and a stateless key that includes the tool.
- **Dev check:** the summary step with `Output: inline-note`, the script reading rows, and every note placed.
  The `C#` rows show one write per warm group and reads after it.

### S.6 Drain

- **Before building:** §8.2's verify-first, measured on dev with a run of three stages.
- **Tests:** a drained invocation claims each stage as it becomes ready, stops at an Agent step, stops with the
  run, and never claims a step twice beside a second invocation.
- **Dev check:** start the worked example, close the tab, and find the PDF in Files and the card on return.

## 14. Alternatives considered

| Alternative | Why not |
|---|---|
| Keep the merge turn, and give `run_code` a way to read step results by reference | It removes the retyping (workaround 1) and nothing else. The run still needs an Agent, a model turn and an open tab, and the script still cannot see quotes |
| Run the script on app-api, or in a Lambda | Neither can reach the interpreter, and a Lambda would be a new place for user-steered code to run, with its own isolation to prove. The sandbox's whole safety case is the one VPC |
| A script step that is an Agent step with a fixed instruction ("run this script") | A model call to start a program, with the model free not to. The platform runs the shape so that every step runs |
| Pass results to the script as arguments or environment variables | A whole result does not fit, and anything pasted into a command line is a quoting bug. `run_code` already passes `argv` as data in a file for that reason |
| Let the script call back for what it wants (a local API in the sandbox) | The sandbox has no network by design. Files written before the run are simpler and can be inspected |
| Store whole results as objects in the user-files bucket | §5.3 |
| Raise `SEND_BACK_MAX_TOKENS` for everyone | It is a prompt-cost bound on every result card and every later step. The script is the reader that does not pay per token, so it is the one that gets the whole text |
| Inline code in the workflow file | A workflow file is a table a person can read and diff. Code belongs in `scripts/`, where the trust hash, the review sheet and the version history already cover it |

## 15. Open questions

The developer's to decide. Each has a recommendation.

1. **Who may use a script step (§7.4).** Recommended: the `run_code` grant for the starter's own or imported
   skill, and the skill's role grant alone for an admin-catalog skill. Or always require `run_code`, which is
   simpler and means a curated workflow cannot be offered to people who should not have code execution in chat.
2. **The flag when finished (§10.4).** Recommended: retire it, so a script step is on wherever prompt steps and
   the code sandbox both are. Or keep it as a feature switch.
3. **Model readers and the 2,000-token copy (§5.2, §12.4).** Recommended: leave it for now. A prompt step that
   reads four steps whole could add tens of thousands of input tokens to one call, and the frame's 1,200 words
   would still bound what each step writes. If the worked example still reads short after S.4, the next step is a
   measured change to both numbers for prompt steps only, as its own PR.
4. **`Output:` on a prompt step (§9).** Recommended: build it as S.5, as rows of one field set, with no flag of
   its own. CLAUDE.md says to ask when in doubt about a flag, so this is the question.
5. **Closing the tab (§8.2).** Recommended: build S.6 for runs with no Agent step once S.4 is validated. Or wait
   for the server-side executor in `workflow-runs.md` §6.2, which covers Agent steps too.
6. **Running a stopped script step again.** A script fails more often while it is being written than a model
   call does, and a rerun costs no model spend. Recommended: not in the first version, where a test run from the
   designer is the retry. Add a "Run again" on a stopped script step if authors ask.
7. **The time limit (§7.5).** Recommended: 120 s for every script step, `run_code`'s number. Or a `Timeout:`
   line, up to some ceiling, for a step that renders a long document.
8. **Sandbox time and quota (§10.3).** Recommended: show the seconds, charge nothing, as for `run_code` today.
   Pricing sandbox time into quota would cover `run_code` and `analyze_spreadsheet` too, and is its own decision.
9. **A `result: files` mode (§8.1).** Recommended: no. `result: card` reading the script step does the job.
10. **A script step's files as documents for a later model step (§16).** This is what the original graph's
    `ingest` node would need. Recommended: not now. It breaks the shared document prefix that makes a run's model
    steps cheap, and the worked example does not need it.

## 16. Non-goals

- **Model-written code as a step.** A script step runs a file stored in the skill, by name. `run_code`'s `code`
  mode stays in chat.
- **A script from another skill.** The workflow's own skill only, as a checklist step's field sets are.
- **Network access, or installing packages.** The sandbox has neither, and this changes nothing about it.
- **A script step's files as a model step's documents**, and **an Agent step's files or artifacts as a script's
  inputs**. Text crosses between kinds in the first version, and files cross only from the run's inputs and
  between script steps.
- **Branches, loops, conditions, or a script that adds a step.** The step list is fixed at approval. A script
  decides what it writes, not what runs next.
- **A longer envelope.** 8 steps stands. The worked example fits, and fits in 7 with one audit step.
- **Fixing the sheet's cost estimate or the audit's model.** Both were found by the same port and are separate.

## 17. What this changes elsewhere

Each is edited by the PR that builds the thing it describes.

| Where | Change | PR |
|---|---|---|
| `workflow-designer.md` §3.1, §9.1 | A fourth kind in the parts table and the grammar | S.2 |
| `format.py`'s module docstring | The grammar and the envelope's script rules | S.2 |
| `workflow-runs.md` §3.1, §6.4 | A step's worker may be a script | S.2 |
| `skill-code-sandbox.md` §2, §9 | A second caller of the sandbox and of `skill.script_run` | S.1, S.3 |
| CLAUDE.md, Feature Flags | The `SCRIPT_STEPS_ENABLED` paragraph | S.2 |
| CLAUDE.md, SSE table, `workflow_prompt_step` | `kind: "script"` and the new reasons | S.3 |
| `docs-site/…/feature-flags.md` | The flag's row and its kind | S.2 |
| `multi-agent-patterns.md` §11 | The worked example's code nodes are steps | S.4 |
