# Strands 1.71.0 → 1.72.0 readout
> Reviewed 2027-01-01 with the `strands-release-review` skill, during the scheduled `kaizen-research` run (unattended). Pin: 1.71.0 (`backend/pyproject.toml:77`, #2938). Releases in range: python/v1.72.0 (2026-12-31).
> Wheels: sha256 verified from PyPI. Python files changed: 12 (none new), all in `bidi/`, `multiagent/swarm.py` and `vended_interventions/cedar/`. Requires-Dist: the `bidi-openai-live` extra is gone and `websockets` leaves the OpenAI voice extras. We install `[bidi]` only, whose requirements didn't change.

## Verdict
**Bump to 1.72.0 when convenient. No gates, no code change.** The only part that reaches us is voice: a Nova Sonic session that fails to start now cleans up after itself, and can no longer get stuck while closing. Everything on the chat path is unchanged. The 1.71.0 bump still owes one real voice session on dev (#2937), so bumping first lets one session cover both.

## Prompt-cache impact
- **Bedrock Claude (measured):** no request bytes change. `test_bedrock_golden_requests.py` passes on both wheels.
- **Every other family (from the diff):** nothing under `strands/models/`, `strands/event_loop/` or `strands/tools/` changed, so no request changes.
- **Deploy cost:** no prefix rewrite.

## Changes
| # | Upstream | Verdict | Where it lands for us | Why |
|---|---|---|---|---|
| 1 | #7589 clean up after a failed start (Nova Sonic, `BidiAgent`) | **Adopt** | `agents/main_agent/voice_agent.py:466`; `apis/inference_api/chat/voice_routes.py:861,920` | When Bedrock refuses a voice session, our route calls `stop()` in its `finally`, with no time limit. Upstream says ending the prompt on a stream that failed to start "would block"; 1.72.0 skips that step. The original error is still raised, so `_is_capacity_error` still sees it. Read from the code, not reproduced |
| 2 | #7589 `BidiAgentStopEvent` fires only if the session had started | Accept | AgentCore's session manager flushes and syncs on that event (`session_manager.py:954,984,1001` in the installed SDK) | After a failed start, that flush no longer runs. No message has been exchanged at that point, so there should be nothing to save |
| 3 | #7630 Swarm clears its shared context on a fresh run | Inert | none | We don't run `strands.multiagent` (no import in `backend/src`). It matters to the patterns doc: before 1.72.0, one Swarm run's handoff context leaked into the next |
| 4 | #7176 OpenAI Realtime moves to the OpenAI client; #7594 ElevenLabs through it | Inert | none | Our voice agent uses `BedrockNovaSonicModel` only |
| 5 | #7243 a namespace option for Cedar authorization | Inert | none | No import of `strands.vended_interventions` |

Dropped leads: #7222, #7294 and #7174 are labelled Rust, and their PR file lists contain nothing under `strands-py/src/` or `shared/`. The `cli` and `harness` lines are other packages.

## Unlocks
| Upstream | Unlocks | Lands on | Costs speed / quality / cost | Next step |
|---|---|---|---|---|
| #7594 ElevenLabs Realtime voice models | A second voice provider behind the same `BidiAgent` | `voice_agent.py:332` | Unknown. It is a separate vendor with its own key and price, and audio leaves AWS | Watch. Nobody has asked for it |

## model_info.json (curated ids)
Byte-identical in both wheels.

## The bump PR must carry
- [ ] Both pins (`strands-agents`, `strands-agents[bidi]`), `uv.lock`, and the scheduled-runs Lambda requirements
- [ ] The full suite on the new pin
- [ ] One real voice session on dev, which also settles the one owed by #2937
- [ ] Smoke interrupt/resume rows on dev, also still owed by #2937
- [ ] No benchmark needed: `format_request` and `ModelProxy` are unchanged in the diff

## Test runs (2027-01-01)
Voice agent, voice plan, voice routes, golden requests and the Strands/AgentCore pairing test: **138 pass on 1.71.0, 138 pass on 1.72.0.** They ran from another worktree already synced to 1.71.0, with the wheel under test first on the path. Its voice and golden-request files match `origin/develop`.

## Not checked
- The full suite on 1.72.0, and a live voice session. The bump PR owes both.
- Whether a refused voice session actually hangs on 1.71.0. Nobody has reported it.
- Strands docs MCP: not used. No Adopt row or unlock needed it.
