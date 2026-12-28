"""Which Claude models will Bedrock count tokens for, and where?

    cd backend && AWS_PROFILE=dev-ai uv run python scripts/probe_bedrock_count_tokens.py

The context meter splits a prompt into system / tools / messages with native
token counts. Bedrock refuses to count newer Claude models, so for those the
hook in ``agents/main_agent/session/hooks/context_attribution.py`` shows an
estimate scaled from Sonnet 4.6. This probe says when that can stop: it asks
both Bedrock surfaces to count "hi" for each model and compares the answers with
``KNOWN``, the support seen last time. Counting is free and runs no model.

Exit 0: nothing changed. Exit 1: something changed, so act on
``docs/kaizen/standing-watches.md`` ▸ 2c and update ``KNOWN`` in the same PR.
Exit 2: some answers were inconclusive (credentials, access, a timeout), which
is never evidence that a model is unsupported.
"""

import json
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Optional, Tuple

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

HOME_REGION = "us-west-2"
TIMEOUT_SECONDS = 20

#: Base ids. Add a model here when it is curated.
MODELS = (
    "anthropic.claude-haiku-4-5",
    "anthropic.claude-sonnet-4-6",
    "anthropic.claude-opus-4-8",
    "anthropic.claude-sonnet-5",
    "anthropic.claude-sonnet-5-5",
    "anthropic.claude-haiku-5-5",
    "anthropic.claude-opus-5-5",
    "anthropic.claude-sonnet-5-6",
    "anthropic.claude-opus-5-6",
)
#: CountTokens wants the dated id for this one; Mantle wants the short one.
RUNTIME_IDS = {"anthropic.claude-haiku-4-5": "anthropic.claude-haiku-4-5-20251001-v1:0"}

RUNTIME = "bedrock-runtime CountTokens"
MANTLE = "bedrock-mantle count_tokens"
SURFACES = ((RUNTIME, HOME_REGION), (MANTLE, HOME_REGION), (MANTLE, "us-east-1"))

#: What each surface counted on 2026-12-28.
KNOWN = {
    (RUNTIME, HOME_REGION): {"anthropic.claude-haiku-4-5", "anthropic.claude-sonnet-4-6"},
    (MANTLE, HOME_REGION): {"anthropic.claude-haiku-4-5"},
    (MANTLE, "us-east-1"): {
        "anthropic.claude-haiku-4-5",
        "anthropic.claude-opus-4-8",
        "anthropic.claude-sonnet-5",
        "anthropic.claude-opus-5-5",
    },
}

#: ``(supported, detail)``; ``None`` when the answer says nothing about support.
Answer = Tuple[Optional[bool], str]


def ask_runtime(session: boto3.Session, region: str, model: str) -> Answer:
    client = session.client(
        "bedrock-runtime", region_name=region, config=Config(read_timeout=TIMEOUT_SECONDS, connect_timeout=5)
    )
    try:
        response = client.count_tokens(
            modelId=RUNTIME_IDS.get(model, model),
            input={"converse": {"messages": [{"role": "user", "content": [{"text": "hi"}]}]}},
        )
        return True, str(response["inputTokens"])
    except ClientError as exc:
        if "support counting tokens" in str(exc):
            return False, "refused"
        return None, exc.response.get("Error", {}).get("Code", "ClientError")
    except BotoCoreError as exc:
        return None, type(exc).__name__


def ask_mantle(session: boto3.Session, region: str, model: str) -> Answer:
    url = f"https://bedrock-mantle.{region}.api.aws/anthropic/v1/messages/count_tokens"
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": "hi"}]}).encode()
    headers = {"content-type": "application/json", "anthropic-version": "2023-06-01"}
    try:
        signed = AWSRequest("POST", url, data=body, headers=headers)
        SigV4Auth(session.get_credentials().get_frozen_credentials(), "bedrock-mantle", region).add_auth(signed)
        request = urllib.request.Request(url, data=body, headers=dict(signed.headers))
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            # An unknown operation can answer 200 with an error body.
            tokens = json.loads(response.read()).get("input_tokens")
        return (True, str(tokens)) if isinstance(tokens, int) else (None, "no input_tokens")
    except urllib.error.HTTPError as exc:
        return (False, "no such model") if exc.code == 404 else (None, f"HTTP {exc.code}")
    except (OSError, ValueError, AttributeError, BotoCoreError) as exc:
        return None, type(exc).__name__


def main() -> int:
    session = boto3.Session()
    jobs = [(surface, region, model) for surface, region in SURFACES for model in MODELS]

    def run(job: Tuple[str, str, str]) -> Answer:
        surface, region, model = job
        return (ask_runtime if surface == RUNTIME else ask_mantle)(session, region, model)

    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(run, jobs))

    changed = inconclusive = 0
    for (surface, region, model), (supported, detail) in zip(jobs, answers):
        note = ""
        if supported is None:
            inconclusive += 1
            note = "  <- inconclusive"
        elif supported != (model in KNOWN[surface, region]):
            changed += 1
            note = "  <- CHANGED: now counted" if supported else "  <- CHANGED: no longer counted"
        mark = {True: "yes", False: "no", None: "?"}[supported]
        print(f"{surface:<28} {region:<10} {model:<30} {mark:<4} {detail}{note}")

    print(f"\n{changed} changed, {inconclusive} inconclusive")
    return 1 if changed else 2 if inconclusive else 0


if __name__ == "__main__":
    sys.exit(main())
