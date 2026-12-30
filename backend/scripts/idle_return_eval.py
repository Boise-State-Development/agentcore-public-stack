"""Idle-return eval: does trimming the context on return lose facts, and does a recoverable original fix it?

Design and results: docs/one-pagers/idle-return-policy.md, "The recoverable-original test".

Replays the synthetic corpus of ``compaction_quality`` through the production compaction code with a
ten-minute pause before every turn, then asks for each planted fact. Arms:

  full          no compaction (control)
  today         production's compaction defaults
  trim          cut above 40k, down to about 20k of history
  trim_ref      the same history and summary, plus one line naming a searchable copy of the dropped turns
  trim_fb, trim_ref_fb   as the two above, with the first-line fallback summary in place of a model-written one

The lookup is a stand-in: production has no copy of summarized turns yet. It answers through the search
code of the Strands offloader, so its result format and size bound are the real ones.

``run`` makes real Bedrock calls. It stops before any call once ``--cap`` dollars are spent, and refuses to
start without ``--yes``. Rerunning with the same ``--out`` resumes. Calls already in flight when the cap is
reached still finish, so a run can end slightly over it.

Usage:
    cd backend
    AWS_PROFILE=dev-ai uv run python scripts/idle_return_eval.py run --out /tmp/idle --yes \\
        --model-id us.anthropic.claude-haiku-5-5 --window 100000 --conversations 30:12 --k 3 --cap 12
    uv run python scripts/idle_return_eval.py score --out /tmp/idle
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from strands.vended_plugins.context_offloader.search import _search_content  # noqa: E402

from agents.main_agent.session.compaction_models import CompactionConfig  # noqa: E402
from agents.main_agent.session.compaction_summary import bound_summary  # noqa: E402
from compaction_quality.arms import Arm, history_tokens, simulate  # noqa: E402
from compaction_quality.corpus import (  # noqa: E402
    TOOL_SPECS, CorpusConfig, Plant, Transcript, build_corpus, message_text,
)
from compaction_quality.records import build_records  # noqa: E402
from compaction_quality.score import contains_any, is_correct, mcnemar_exact  # noqa: E402

HAIKU_5_5 = "us.anthropic.claude-haiku-5-5"
# Per MTok input and output, cache-read multiplier, long-context line and multiplier. Source of truth:
# curated-models.ts. A cache write is 1.25x input on all of them.
RATES: Dict[str, Tuple[float, float, float, Optional[int], int]] = {
    HAIKU_5_5: (0.11, 0.55, 0.10, 100_000, 5),
    "us.anthropic.claude-sonnet-5-5": (2.20, 11.00, 0.05, None, 1),
    "us.anthropic.claude-sonnet-5-6": (2.20, 11.00, 0.05, None, 1),
}

ARM_NAMES = ("full", "today", "trim", "trim_ref", "trim_fb", "trim_ref_fb")
TRIGGER_TOKENS = 40_000
FLOOR_RATIO = 0.5
MAX_LOOKUP_TOKENS = 4_000  # Defaults.TOOL_RESULT_OFFLOAD_MAX_TOKENS
MAX_ROUNDS = 8

SYSTEM_PROMPT = (
    "You are the assistant in the ongoing conversation above, helping the user with a grant proposal. "
    "Answer the user's latest question about this conversation. Reply with only the requested value, no explanation. "
    "If you cannot find it, reply exactly: UNKNOWN."
)
REFERENCE = "conversation_turns_1"
POINTERS = {
    "original": (
        f"\n\nThe full text of the summarized turns is stored under reference `{REFERENCE}`. The summary may omit "
        "details; look them up with retrieve_offloaded_content (a pattern search is cheapest) before saying "
        "something is missing."
    ),
    # Written after reading the first run's misses, so its result is exploratory.
    "direct": (
        f"\n\nThe full text of the summarized turns is stored under reference `{REFERENCE}`. The summary omits "
        "details. If something said earlier in this conversation is not in view, search that reference first with "
        "retrieve_offloaded_content and a pattern; other tools do not contain this conversation."
    ),
}
LOOKUP_TOOL: Dict[str, Any] = {"toolSpec": {
    "name": "retrieve_offloaded_content",
    "description": (
        "Retrieve offloaded content by reference. When content was too large to keep in context, it was stored "
        "externally and replaced with a shorter form and a reference. With pattern: matching lines with line numbers "
        "and surrounding context. With line_range: that span of lines. Without either: the full content (use "
        "sparingly, re-injects all tokens)."
    ),
    "inputSchema": {"json": {
        "type": "object",
        "properties": {
            "reference": {"type": "string"},
            "pattern": {"type": "string", "description": "Regex or keyword to grep for."},
            "line_range": {
                "type": "object",
                "properties": {"start": {"type": "integer"}, "end": {"type": "integer"}},
                "required": ["start", "end"],
            },
            "context_lines": {"type": "integer", "description": "Lines before and after each match. Default 5."},
        },
        "required": ["reference"],
    }},
}}
# The same on every arm, so a difference between arms is never the tool list.
TOOL_CONFIG = {"tools": [*TOOL_SPECS, LOOKUP_TOOL]}


class CapReached(RuntimeError):
    """The run has spent its budget."""


def price(model_id: str, usage: Dict[str, Any]) -> float:
    """What one call cost, on the long-context rate card when its prompt passes the model's line."""
    rate_in, rate_out, read, line, multiplier = RATES[model_id]
    fresh = usage.get("inputTokens") or 0
    cached = usage.get("cacheReadInputTokens") or 0
    written = usage.get("cacheWriteInputTokens") or 0
    factor = multiplier if line and fresh + cached + written > line else 1
    prompt = (fresh + cached * read + written * 1.25) * rate_in
    return factor * (prompt + (usage.get("outputTokens") or 0) * rate_out) / 1e6


class MeteredClient:
    """Converse with a hard spending cap, and a ledger in ``--out`` that survives a restart."""

    def __init__(self, client: Any, ledger: Path, cap_usd: float) -> None:
        self._client, self._ledger, self._cap = client, ledger, cap_usd
        self._lock = threading.Lock()
        self.spent = sum(row["usd"] for row in read_jsonl(ledger))

    def check(self) -> None:
        if self.spent >= self._cap:
            raise CapReached(f"spent ${self.spent:.2f} of ${self._cap:.2f}")

    def record(self, model_id: str, usage: Dict[str, Any]) -> float:
        usd = price(model_id, usage)
        with self._lock:
            self.spent += usd
            append_jsonl(self._ledger, {"modelId": model_id, "usd": usd})
        return usd

    def converse(self, **request: Any) -> Dict[str, Any]:
        self.check()
        response = self._client.converse(**request)
        response["usd"] = self.record(request["modelId"], response["usage"])
        return response


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def append_jsonl(path: Path, row: Dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as sink:
        sink.write(json.dumps(row) + "\n")


def build_arms(client: MeteredClient) -> Dict[str, Arm]:
    async def summarize(records: Sequence[str], budget_tokens: int, **kwargs: Any) -> Any:
        client.check()
        kwargs.update(
            model_id=HAIKU_5_5, effort="low", send_temperature=False,
            on_call=lambda response: client.record(HAIKU_5_5, response.get("usage") or {}),
        )
        return await bound_summary(records, budget_tokens, **kwargs)

    base: Dict[str, Any] = {"summary_model_enabled": True, "summary_extract_enabled": True}
    return {
        "full": Arm("full", None, "No compaction."),
        "today": Arm("today", CompactionConfig(**base), "Production defaults.", summarize),
        "trim": Arm(
            "trim", CompactionConfig(ceiling_cap_tokens=TRIGGER_TOKENS, floor_ratio=FLOOR_RATIO, **base),
            "Cut on return above 40k.", summarize,
        ),
    }


def transcript_text(transcript: Transcript, turns: Sequence[int]) -> str:
    """The dropped turns as the text a lookup searches."""
    lines: List[str] = []
    for index in turns:
        for message in transcript.turns[index]:
            lines += [f"[turn {index + 1}, {message['role']}]", message_text(message), ""]
    return "\n".join(lines)


def add_pointer(history: List[Dict[str, Any]], summary: str, pointer: str) -> List[Dict[str, Any]]:
    """``history`` with ``pointer`` after the summary its first message carries. Never mutates."""
    pointed = copy.deepcopy(history)
    for block in pointed[0]["content"]:
        if summary and summary in block.get("text", ""):
            block["text"] = block["text"].replace(summary, summary + pointer, 1)
            return pointed
    raise ValueError("the history carries no summary to point from")


def build_histories(
    transcript: Transcript, records: List[Dict[str, Any]], arms: Dict[str, Arm], *, window: int, pointer: str,
) -> List[Dict[str, Any]]:
    """Every arm's context at question time. ``*_ref`` shares its twin's simulation, summary included."""
    def available(turn: int) -> List[str]:
        return [r["text"] for r in records if r["endTurn"] < turn]

    histories: List[Dict[str, Any]] = []
    for name, arm, mode in (
        ("full", "full", "records"), ("today", "today", "records"),
        ("trim", "trim", "records"), ("trim_fb", "trim", "fallback"),
    ):
        run = simulate(
            transcript, arms[arm], pace="restore", context_window=window,
            summary_mode=mode, records_for_turn=available,
        )
        built = {
            "variant": transcript.variant, "turns": len(transcript.turns), "arm": name, "history": run.history,
            "store": None, "cuts": run.cuts, "historyTokens": history_tokens(run.history),
            "dropped": [i for i, start in enumerate(transcript.turn_starts) if start < run.live_offset],
        }
        histories.append(built)
        if name.startswith("trim"):
            histories.append({
                **built, "arm": name.replace("trim", "trim_ref"),
                "history": add_pointer(run.history, run.summary or "", pointer),
                "store": transcript_text(transcript, built["dropped"]),
            })
    return histories


def lookup(store: Optional[str], arguments: Dict[str, Any]) -> str:
    """What ``retrieve_offloaded_content`` would return. Raises ``ValueError`` as the plugin does."""
    if store is None or str(arguments.get("reference", "")).strip().strip("`") != REFERENCE:
        raise ValueError("reference not found")
    pattern, span, context = (arguments.get(k) for k in ("pattern", "line_range", "context_lines"))
    if pattern is None and span is None and context is None:
        return store
    context = 5 if context is None else int(context)
    if span is not None:
        line_range: Optional[Tuple[int, int]] = (int(span["start"]), int(span["end"]))
    else:
        line_range = (1, max(1, context)) if pattern is None else None
    return _search_content(
        store, pattern=pattern, line_range=line_range, context_lines=context, max_chars=MAX_LOOKUP_TOKENS * 4,
    )


def ask(client: MeteredClient, model_id: str, built: Dict[str, Any], plant: Plant, sample: int) -> Dict[str, Any]:
    """One question on one history, following tool calls until the model answers."""
    messages = copy.deepcopy(built["history"])
    messages[-1]["content"].append({"cachePoint": {"type": "default"}})
    messages.append({"role": "user", "content": [{"text": plant.question}]})
    answer, usd, first, calls = "", 0.0, None, []
    for _ in range(MAX_ROUNDS):
        response = client.converse(
            modelId=model_id, system=[{"text": SYSTEM_PROMPT}], messages=messages,
            toolConfig=TOOL_CONFIG, inferenceConfig={"maxTokens": 3_000},
        )
        usd += response["usd"]
        first = first or {**response["usage"], "usd": response["usd"]}
        message = response["output"]["message"]
        if response["stopReason"] != "tool_use":
            answer = " ".join(b["text"] for b in message["content"] if "text" in b).strip()
            break
        results = []
        for use in (b["toolUse"] for b in message["content"] if "toolUse" in b):
            text, status = "No matching sources.", "success"
            if use["name"] == "retrieve_offloaded_content":
                try:
                    text = lookup(built["store"], use["input"])
                except (ValueError, KeyError, TypeError, re.error) as exc:
                    text, status = f"Error: {exc}", "error"
            calls.append({
                "name": use["name"], "input": use["input"], "status": status, "found": contains_any(text, plant.expected),
            })
            results.append({"toolResult": {
                "toolUseId": use["toolUseId"], "content": [{"text": text}], "status": status,
            }})
        messages += [message, {"role": "user", "content": results}]
    return {
        "key": job_key(built, plant, sample), "turns": built["turns"], "variant": built["variant"], "arm": built["arm"],
        "plantId": plant.plant_id, "sample": sample, "dropped": plant.turn in built["dropped"],
        "expected": list(plant.expected), "answer": answer[:300],
        "correct": is_correct(answer, plant.expected, plant.forbidden),
        "abstained": not answer or "UNKNOWN" in answer.upper(),
        "calls": calls, "usd": usd, "first": first,
    }


def job_key(built: Dict[str, Any], plant: Plant, sample: int) -> str:
    return f"{built['turns']}|{built['variant']}|{built['arm']}|{plant.plant_id}|{sample}"


def parse_conversations(spec: str) -> List[Tuple[int, int]]:
    """``30:6,48:6`` → ``[(30, 6), (48, 6)]``: turns, then how many conversations."""
    return [(int(turns), int(count)) for turns, count in (part.split(":") for part in spec.split(","))]


def cmd_run(args: argparse.Namespace) -> int:
    if args.model_id not in RATES:
        print(f"no rates for {args.model_id}; add them to RATES so the cap can hold", file=sys.stderr)
        return 2
    wanted = [a.strip() for a in args.arms.split(",")]
    if unknown := sorted(set(wanted) - set(ARM_NAMES)):
        print(f"unknown arm(s): {unknown}; known: {list(ARM_NAMES)}", file=sys.stderr)
        return 2
    if not args.yes:
        print(f"This makes real Bedrock calls, up to ${args.cap:.2f}. Add --yes to run it.")
        return 1

    import boto3
    from botocore.config import Config

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    settings = {k: getattr(args, k) for k in ("model_id", "window", "conversations", "k", "pointer")}
    manifest = out / "manifest.json"
    if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8")) != settings:
        print(f"{out} holds a run with other settings; use a new --out", file=sys.stderr)
        return 2
    manifest.write_text(json.dumps(settings, indent=2), encoding="utf-8")

    client = MeteredClient(
        boto3.client("bedrock-runtime", region_name=args.region, config=Config(
            read_timeout=180, retries={"max_attempts": 8, "mode": "adaptive"}, max_pool_connections=20,
        )),
        out / "spend.jsonl", args.cap,
    )
    try:
        run_eval(client, args, out, wanted)
    except CapReached as exc:
        print(f"Stopped at the cap: {exc}. Finished answers are kept.")
        return 1
    print(f"Done. Spent ${client.spent:.2f}.")
    return 0


def run_eval(client: MeteredClient, args: argparse.Namespace, out: Path, wanted: Sequence[str]) -> None:
    transcripts = [
        t for turns, count in parse_conversations(args.conversations) for t in build_corpus(count, CorpusConfig(turns=turns))
    ]

    def records_for(transcript: Transcript) -> List[Dict[str, Any]]:
        path = out / f"records-{len(transcript.turns)}-{transcript.variant}.json"
        if not path.exists():
            path.write_text(json.dumps(build_records(
                client, transcript, model_id=HAIKU_5_5, chunk_turns=2, max_words=600, effort="low",
            )), encoding="utf-8")
        return json.loads(path.read_text(encoding="utf-8"))

    with ThreadPoolExecutor(12) as pool:
        records = list(pool.map(records_for, transcripts))

    arms = build_arms(client)
    groups: List[Tuple[Dict[str, Any], List[Plant]]] = []
    # One at a time: ``simulate`` swaps the module-level summarizer for the arm it runs.
    for transcript, rows in zip(transcripts, records):
        path = out / f"histories-{len(transcript.turns)}-{transcript.variant}.json"
        if not path.exists():
            path.write_text(json.dumps(build_histories(
                transcript, rows, arms, window=args.window, pointer=POINTERS[args.pointer],
            )), encoding="utf-8")
        groups += [(b, transcript.plants) for b in json.loads(path.read_text(encoding="utf-8")) if b["arm"] in wanted]

    results = out / "results.jsonl"
    done = {row["key"] for row in read_jsonl(results)}
    lock = threading.Lock()

    def ask_group(group: Tuple[Dict[str, Any], List[Plant]]) -> None:
        built, plants = group
        jobs = [(p, s) for s in range(args.k) for p in plants if job_key(built, p, s) not in done]

        def ask_one(job: Tuple[Plant, int]) -> None:
            row = ask(client, args.model_id, built, *job)
            with lock:
                append_jsonl(results, row)

        if not jobs:
            return
        ask_one(jobs[0])  # alone, so it writes the cache the rest read
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(ask_one, jobs[1:]))

    with ThreadPoolExecutor(5) as pool:
        list(pool.map(ask_group, groups))


def _trimmed(text: str) -> str:
    """An answer without a leading "the" or "Room", or a trailing "pages"."""
    text = re.sub(r"[^a-z0-9$ -]", "", text.lower().strip())
    return re.sub(r"^(the|room)\s+|\s+pages?$", "", text).strip()


def is_right(row: Dict[str, Any]) -> bool:
    """The exact match, or the same value but for the words ``_trimmed`` drops. Same rule on every arm."""
    return row["correct"] or any(_trimmed(row["answer"]) == _trimmed(value) for value in row["expected"])


def score(rows: List[Dict[str, Any]], baseline: str = "full") -> List[Dict[str, Any]]:
    """Per arm: facts by majority vote, paired against ``baseline``, and what the answers cost."""
    facts: Dict[str, Dict[Tuple[int, int, str], List[Dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        facts[row["arm"]][(row["turns"], row["variant"], row["plantId"])].append(row)
    recalled = {
        arm: {key: 2 * sum(map(is_right, samples)) > len(samples) for key, samples in by_fact.items()}
        for arm, by_fact in facts.items()
    }
    report = []
    for arm in (a for a in ARM_NAMES if a in facts):
        answers = [row for samples in facts[arm].values() for row in samples]
        shared = [k for k in recalled[arm] if k in recalled.get(baseline, {})]
        losses = sum(recalled[baseline][k] and not recalled[arm][k] for k in shared)
        wins = sum(recalled[arm][k] and not recalled[baseline][k] for k in shared)
        cold = [r["first"] for r in answers if r["first"].get("cacheWriteInputTokens")]
        with_calls = [r for r in answers if r["calls"]]
        extra = sum(r["usd"] - r["first"]["usd"] for r in with_calls)
        report.append({
            "arm": arm, "facts": len(recalled[arm]), "recalled": sum(recalled[arm].values()),
            "answers": len(answers), "right": sum(map(is_right, answers)),
            "losses": losses, "wins": wins, "pValue": mcnemar_exact(losses, wins),
            "abstained": sum(r["abstained"] for r in answers),
            "answersWithCalls": len(with_calls),
            "coldTokens": sum(f["cacheWriteInputTokens"] for f in cold) // len(cold) if cold else None,
            "coldUsd": sum(f["usd"] for f in cold) / len(cold) if cold else None,
            "usdPerAnswerWithCalls": extra / len(with_calls) if with_calls else None,
        })
    return report


def cmd_score(args: argparse.Namespace) -> int:
    rows = read_jsonl(Path(args.out) / "results.jsonl")
    if not rows:
        print(f"no results in {args.out}", file=sys.stderr)
        return 1
    print(f"{'arm':12} {'facts':>9} {'answers':>9} {'lost/won':>9} {'p':>6} {'abstain':>8} {'tool use':>9} "
          f"{'cold tokens':>12} {'cold $':>8} {'extra $':>8}")
    for r in score(rows):
        cold = f"{r['coldTokens']:>12,} {r['coldUsd']:>8.4f}" if r["coldTokens"] else f"{'—':>12} {'—':>8}"
        extra = f"{r['usdPerAnswerWithCalls']:>8.4f}" if r["usdPerAnswerWithCalls"] is not None else f"{'—':>8}"
        print(f"{r['arm']:12} {r['recalled']:>4}/{r['facts']:<4} {r['right']:>4}/{r['answers']:<4} "
              f"{r['losses']:>4}/{r['wins']:<4} {r['pValue']:>6.3f} {r['abstained']:>8} {r['answersWithCalls']:>9} "
              f"{cold} {extra}")
    print("\ncold = the first call per history, which writes the cache. extra = later rounds, per answer that called a tool.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="Build the histories and ask the questions (spends).")
    run.add_argument("--out", required=True)
    run.add_argument("--model-id", default=HAIKU_5_5)
    run.add_argument("--window", type=int, default=100_000, help="The row's maxInputTokens: 100000 Haiku 5.5, 1000000 Sonnet.")
    run.add_argument("--conversations", default="30:12", help="turns:count, comma separated.")
    run.add_argument("--k", type=int, default=3, help="Answers per question.")
    run.add_argument("--cap", type=float, required=True, help="Dollars, across every rerun of this --out.")
    run.add_argument("--arms", default=",".join(ARM_NAMES))
    run.add_argument("--pointer", choices=sorted(POINTERS), default="original")
    run.add_argument("--region", default="us-west-2")
    run.add_argument("--yes", action="store_true")
    run.set_defaults(func=cmd_run)
    scored = sub.add_parser("score", help="Print the table (free).")
    scored.add_argument("--out", required=True)
    scored.set_defaults(func=cmd_score)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
