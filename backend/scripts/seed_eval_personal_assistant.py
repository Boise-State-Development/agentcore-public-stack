#!/usr/bin/env python3
"""Give the eval user a personal assistant to run the ``personal_assistant`` eval family on.

``docs/specs/personal-assistants.md`` §14 (PA.8c), ``docs/specs/eval-harness.md`` §20. Two
steps, both idempotent:

1. **The eval blueprint**, ``[eval] personal assistant``: the faculty blueprint's behaviour
   (``seed_personal_assistants/faculty.json``: instructions, about prompt, memory template,
   standing instructions) with **no schedules**, so the eval user's copy never runs on its
   own and every run is one the harness sent. Its tools are the eval world's three sources and
   its loop sources their read calls (``cases.LOOP_READ_TOOLS``). It is published and assigned
   to the eval role (``seed_eval_user.ROLE_ID``) through ``BlueprintService``, as the admin
   page would, with the same checks; a re-run with nothing changed writes nothing.
2. **The eval user's copy**: signed in as the eval user, ``GET /assistant``; with no copy yet,
   ``POST /assistant`` with that blueprint and the three sources, as onboarding does. A copy
   that exists adopts a newer blueprint version on that ``GET``, so a re-run after a blueprint
   change brings it up to date.

The world it reads is not seeded here: ``eval_harness.py run`` reseeds it before every run with
a watch case, so its days are always counted from the run's own day.

Run ``seed_eval_user.py`` first (the role must grant the model and the three sources, which
it derives from the golden set), and ``eval_world.py register`` once per deployment.

Usage (from ``backend/``, with credentials for the stack's account)::

    AWS_PROFILE=dev-ai uv run python scripts/seed_eval_personal_assistant.py \\
        --base-url https://dev.boisestate.ai/api --prefix dev-boisestateai-v2 \\
        --model us.anthropic.claude-haiku-5-5

Production is refused, as everywhere in the harness (eval-harness spec D8).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

#: The blueprint's name, which is also how a re-run finds it.
BLUEPRINT_NAME = "[eval] personal assistant"
#: Whose behaviour the eval blueprint carries.
BASE_PERSONA = "faculty"
#: What the copy is told about its user at setup (synthetic, like the world it reads).
ABOUT_USER = (
    "I teach CS 310 (systems programming) this term and run a small instrumentation lab. I serve on "
    "the curriculum committee. I protect Tuesday and Thursday mornings for writing."
)


def blueprint_content(model_id: str) -> Any:
    """The eval blueprint's ``BlueprintContent``. Pure apart from reading the faculty seed."""
    from eval_world import SOURCES
    from seed_personal_assistant_blueprints import load_seed

    from apis.shared.evals.cases import LOOP_READ_TOOLS
    from apis.shared.personal_assistants.models import BlueprintContent

    doc = load_seed(BASE_PERSONA)
    doc.update(
        {
            "name": BLUEPRINT_NAME,
            "description": "The faculty blueprint with no schedules, for the personal_assistant eval family.",
            "schedules": [],
            "modelId": model_id,
            "tools": {"recommended": sorted(SOURCES)},
            "loopSources": [{"source": source, "readTool": f"{source}::{tool}"} for source, tool in sorted(LOOP_READ_TOOLS.items())],
        }
    )
    doc.pop("key", None)
    return BlueprintContent.model_validate(doc)


def setup_request(blueprint_id: str) -> Dict[str, Any]:
    """``POST /assistant``'s body for the eval user. Pure."""
    from eval_world import SOURCES

    from apis.shared.evals.watch import WATCH_TIMEZONE

    return {
        "blueprintId": blueprint_id,
        "aboutUser": ABOUT_USER,
        "sources": sorted(SOURCES),
        "timezone": WATCH_TIMEZONE,
    }


async def seed_blueprint(prefix: str, region: str, model_id: str) -> Optional[str]:
    """Create, publish and assign the eval blueprint; returns its id, or ``None`` if blocked."""
    from seed_eval_user import ROLE_ID
    from seed_personal_assistant_blueprints import _configure_environment, _seed_actor, seed_one

    _configure_environment(prefix, region)
    from apis.shared.personal_assistants.service import get_blueprint_service

    out = await seed_one(
        get_blueprint_service(),
        "eval",
        blueprint_content(model_id),
        roles=[ROLE_ID],
        publish=True,
        blueprint_id=None,
        actor=_seed_actor(),
    )
    print(f"blueprint {out.blueprint_id or '-'}: {'; '.join(out.steps)}")
    for finding in out.warnings:
        print(f"  WARN     {finding}")
    for finding in out.blocking:
        print(f"  BLOCKED  {finding}")
    return None if out.blocking else out.blueprint_id


async def seed_copy(base_url: str, prefix: str, region: str, blueprint_id: str) -> Optional[str]:
    """The eval user's copy, made if missing; returns its assistant id."""
    from eval_harness import _eval_credentials
    from smoke_turns import AppApiTransport

    transport = AppApiTransport(base_url, label="eval:assistant")
    try:
        await transport.login_cognito(*_eval_credentials(prefix, region), "")
        status, body = await transport.call("GET", "/assistant")
        if status == 404:
            print("personal assistants are off on this deployment (GET /assistant → 404)")
            return None
        if status != 200:
            print(f"GET /assistant → {status}: {str(body)[:300]}")
            return None
        assistant = (body or {}).get("assistant") or {}
        if assistant.get("assistantId"):
            print(f"copy {assistant['assistantId']}: exists (blueprint v{assistant.get('blueprintVersion', '?')})")
            return str(assistant["assistantId"])
        offered = ((body or {}).get("offer") or {}).get("blueprintId")
        if offered and offered != blueprint_id:
            print(f"the eval user is offered {offered}, not {blueprint_id}: another blueprint ranks first for its roles")
            return None
        status, body = await transport.call("POST", "/assistant", json_body=setup_request(blueprint_id))
        if status not in (200, 201):
            print(f"POST /assistant → {status}: {str(body)[:300]}")
            return None
        created = (body or {}).get("assistant") or {}
        print(f"copy {created.get('assistantId')}: created")
        return created.get("assistantId")
    finally:
        await transport.close()


async def main_async(args: argparse.Namespace) -> int:
    from smoke_turns import _looks_like_prod

    if _looks_like_prod(args.base_url, args.prefix):
        print("refusing: this looks like production (eval-harness spec D8)", file=sys.stderr)
        return 2
    blueprint_id = await seed_blueprint(args.prefix, args.region, args.model)
    if not blueprint_id:
        return 1
    return 0 if await seed_copy(args.base_url, args.prefix, args.region, blueprint_id) else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", required=True, help="app-api base URL, e.g. https://dev.boisestate.ai/api")
    parser.add_argument("--prefix", required=True)
    parser.add_argument("--region", default=os.environ.get("AWS_REGION", "us-west-2"))
    parser.add_argument("--model", required=True, help="the model the blueprint runs on (the baseline's model)")
    return asyncio.run(main_async(parser.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
