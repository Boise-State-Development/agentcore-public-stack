# Document offload: the plain ceiling against the hard ceiling while the cache is live

**Date:** 2026-11-28 · **Issue:** #2547 · **Specs:** `docs/specs/document-context-offload.md` decision 21,
`docs/specs/unified-attachment-delivery.md` §6
**Code:** `TurnBasedSessionManager._document_offload_reason` / `_offload_ceiling`, on this branch against `develop`
**Target:** two local inference-api stacks with dev's Runtime environment and dev's data plane, one on `develop`
(the `over_ceiling` gate) and one on this branch (the `hard_ceiling` gate). Dev's Runtime was not changed.
**Model:** Sonnet 5.5 (`us.anthropic.claude-sonnet-5-5`), default ceiling (100k ceiling, 150k hard ceiling on a 1M window)
**Spend:** $6.65 for the A/B as the `C#` rows price it (`develop` $3.38, branch $3.27), plus $1.89 for a pilot
that sized the cells, **$8.54 in all**. The harness estimated $0.72–0.79 per invocation, ~$3.0 for the A/B:
it under-prices Sonnet 5.5's cache writes on documents by about 2.2×.

```bash
cd backend
# one stack per gate, each started from its own src with dev's Runtime environment exported:
PYTHONPATH=. .venv/bin/python -m uvicorn apis.inference_api.main:app --port 8031   # develop's src
PYTHONPATH=. .venv/bin/python -m uvicorn apis.inference_api.main:app --port 8022   # this branch's src
AWS_PROFILE=dev-ai PYTHONPATH=src .venv/bin/python scripts/eval_harness.py run --out /tmp/ab-branch \
    --auth cognito --base-url https://dev.boisestate.ai/api --prefix dev-boisestateai-v2 \
    --invocations-url http://127.0.0.1:8022 --ceiling default --model-id us.anthropic.claude-sonnet-5-5 \
    --family attachment_delivery --match '\.(reattach|band)_' --k 1 --workers 1 --yes
```

Samples with byte-identical prefixes share Bedrock cache writes, which would hide exactly the re-write this
measures. So each arm ran one sample per cell per invocation, the arms alternated, and every invocation
started at least 330 s after the last one ended (two rounds: develop, branch, branch, develop).

## Recommendation

**Ship the hard-ceiling gate.** While the cache is live, the offload waits for the threshold the parked
cut waits for. Quality was 8/8 on both gates. On the prod pattern the change saves about 8% of the
conversation and removes one full re-write. In the opposite case it costs about $0.01 per warm turn
until the next pause, and the token profile, live in prod, cannot produce that case.

## The cells

- **`reattach_md_30k_native_warm`:** the prod pattern. A ~30k-token Markdown document (~42k on Sonnet 5.5)
  is held `native` and attached again on turns 2 and 3. That puts the input at ~133k, between the
  ceilings, and compaction parks a cut. Then the ceiling cells' lookups, two asides, and the late fact.
  Every turn is inside the cache TTL.
- **`band_md_80k_native_warm`:** the other side of the trade. One ~80k-token document (~113k on Sonnet 5.5)
  sits alone between the ceilings, with little after it, so an offload re-writes little. Only the legacy
  byte profile sends a document this size native; the token profile sends anything over its 50k budget
  on demand.

## Results (k=2 per gate, every sample passed)

| Cell | Gate | Pass | $ per conversation | Turns 4–6 | Warm re-write |
|---|---|---|---|---|---|
| reattach | `over_ceiling` (develop) | 2/2 | 1.103, 1.120 | $0.476, $0.476 | turn 5: offload of 2 copies (85k evicted), 43k written |
| reattach | `hard_ceiling` (branch) | 2/2 | 1.024, 1.024 | $0.379, $0.380 | none: turns 5–6 read 132k each |
| band | `over_ceiling` (develop) | 2/2 | 0.579, 0.581 | $0.011, $0.012 | turn 4: offload of 113k, 1k written |
| band | `hard_ceiling` (branch) | 2/2 | 0.612, 0.611 | $0.043, $0.044 | none: turns 4–6 read 118k each |

- **Re-attach: −$0.088 per conversation (−8%)** on six turns, all of it on turns 5 and 6 ($0.128 → $0.031).
  The old gate's offload re-wrote the two later copies behind the first; holding them costs
  0.05× input to read. Prod's version of this conversation re-wrote 75–106k three times (~$0.63).
- **Band: +$0.031 per conversation (+5%)**, about $0.0105 per warm turn held. The old gate's offload
  cost one 1k write. The held copy also made turn 6's first token slower (1.2–3.6 s against 1.1 s). The
  next pause past the TTL offloads it for free either way.
- **Quality was equal.** On develop the band cell's turn 6 needed a `document_read` call (two model
  calls) to find the late fact after the offload. On the branch it read it from the held copy.
- **Costs repeat to the cent** between rounds (the writes are deterministic), so k=2 settles the
  direction. It cannot price prod's mix.

## Why the gate is the cut's and not a cost model

An offload between the ceilings pays for itself only if the conversation stays warm for more than
`(1.25 − r) × R / (r × D)` more turns. Here `R` is the prefix after the first evicted document, `D` is
the evicted tokens, and `r` is the model's cache-read ratio (0.05 on Sonnet 5.5, 0.1 on most others).

- **Under the token profile**, every held document fits the 50k budget. To be over the 100k ceiling,
  then, `R` must be comparable to `D`, which puts break-even at 8–24 warm turns. By then a pause or the
  hard ceiling usually comes first, and either offloads for free alongside the cut.
- **The band cell** is the one shape where `R ≪ D`, and it needs a document the token profile would not
  hold.

A per-turn cost estimate would win both cells, but it would mean walking the history on the path
before the first token, and it would break decision 21's single predicate. Not worth $0.01 a turn
on the legacy profile.

## Not covered

- Models with a cache-read ratio of 0.1 (Haiku, Opus), where holding costs twice as much a turn. The
  sign of each cell's result does not change: the re-attach cell's re-write alone outweighs 4 turns of
  held reads at 0.1×.
- OpenAI Responses models, whose cache lives longer than the session manager's 300 s judgement. That is
  a separate follow-up (#2547's last criterion).
