# TEMPORARY (issue #642): live cache probe for Mantle models. Delete before this reaches main.
# Run from backend/:  uv run python repro_642_mantle_cache.py  (with PYTHONPATH=src)
"""Do Grok and Gemma 4 on Bedrock Mantle report cached tokens?

LIVE: makes real inference calls on Bedrock Mantle and costs a few cents.
Per model it sends the same ~3,000-token system prompt twice, a few seconds
apart, and prints each turn's usage after our normalization (the same
``build_mantle_model`` path the app uses).

Reading the result:
- Turn 2 cacheReadInputTokens > 0: the model caches implicitly.
- Turn 2 cacheReadInputTokens == 0 or missing: no cache hit reported.
- cacheWriteInputTokens should stay absent or 0 (no write SKU for these models).

Flags:
  --dry-run   build the models and format a request, no network call
  --models    comma-separated subset, e.g. --models xai.grok-4.6
"""

import argparse
import asyncio
import json
import os
import time
import uuid

os.environ.setdefault("AWS_REGION", "us-west-2")

from apis.shared.models.mantle import MantleApiMode, build_mantle_model  # noqa: E402

# (model id, API mode, native params). Small output caps keep the cost down;
# usage is reported even when a reasoning model hits the cap.
PROBES = [
    ("xai.grok-4.6", MantleApiMode.RESPONSES, {"max_output_tokens": 256, "reasoning": {"effort": "low"}}),
    ("xai.grok-4.3", MantleApiMode.RESPONSES, {"max_output_tokens": 256, "reasoning": {"effort": "low"}}),
    ("google.gemma-4-31b", MantleApiMode.CHAT_COMPLETIONS, {"max_tokens": 64}),
]

PARAGRAPH = (
    "Boise State University runs an AI assistant platform for students, faculty and staff. "
    "The assistant answers questions about courses, research computing, campus services and "
    "policies, and it cites the source documents it used. It never invents policy details. "
)


def build_system_prompt() -> str:
    # A fresh nonce at the front makes the prefix unique to this run, so turn 1
    # cannot read a cache entry left by an earlier run.
    nonce = uuid.uuid4().hex
    return f"Run id {nonce}.\n" + PARAGRAPH * 70  # about 3,000 tokens


async def one_turn(model, system_prompt: str) -> dict:
    messages = [{"role": "user", "content": [{"text": "Reply with the single word: ready"}]}]
    usage: dict = {}
    async for event in model.stream(messages, None, system_prompt):
        if isinstance(event, dict) and "metadata" in event:
            usage = dict(event["metadata"].get("usage") or {})
    return usage


async def probe(model_id: str, mode: MantleApiMode, params: dict, dry_run: bool) -> None:
    model = build_mantle_model(model_id=model_id, api_mode=mode, params=params)
    system_prompt = build_system_prompt()
    print(f"\n== {model_id} ({mode.value}) -> {type(model).__name__}")
    if dry_run:
        # OpenAIResponsesModel formats through `_format_request`,
        # OpenAIModel through a public `format_request`.
        fmt = getattr(model, "_format_request", None) or model.format_request
        request = fmt([{"role": "user", "content": [{"text": "hi"}]}], None, system_prompt)
        print("  dry run, request keys:", sorted(request))
        return
    for turn in (1, 2):
        try:
            usage = await one_turn(model, system_prompt)
        except Exception as e:  # noqa: BLE001 - report and move on to the next model
            print(f"  turn {turn}: ERROR {type(e).__name__}: {e}")
            return
        print(f"  turn {turn}: {json.dumps(usage)}")
        if turn == 1:
            time.sleep(3)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--models", default="")
    args = parser.parse_args()
    wanted = {m.strip() for m in args.models.split(",") if m.strip()}
    for model_id, mode, params in PROBES:
        if wanted and model_id not in wanted:
            continue
        await probe(model_id, mode, params, args.dry_run)


if __name__ == "__main__":
    asyncio.run(main())
