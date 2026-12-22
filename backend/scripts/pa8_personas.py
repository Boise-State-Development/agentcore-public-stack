#!/usr/bin/env python3
"""PA.8's simulated users: seed them, seed their worlds, and set up their assistants.

``docs/specs/personal-assistants.md`` §14 (PA.8). Two Cognito-native users, a faculty member
and a student, each in their own role and offered the starting blueprint written for them
(§3.4), with the eval world (§14.1) as their sources. The staff user is a real person who sets
up through the app; this script never touches that account.

- ``seed``: for each persona, an app role (``pa8_faculty`` / ``pa8_student``) mapped to its own
  Cognito group, granting the world's three source rows and the blueprint's model, and a
  Cognito user with a permanent password stored only as an SSM SecureString
  (``/<prefix>/pa8-<persona>/credentials``), never printed. Idempotent, like
  ``seed_eval_user.py``, whose helpers it uses.
- ``world``: replace each persona's world with its committed week
  (``evals/fixtures/pa8/<persona>.world.json``), day 0 being ``--start`` (a Monday), in the
  persona's zone.
- ``setup``: sign each persona in through the Hosted UI (the scripted login ``smoke_turns.py``
  uses), turn on scheduled runs (``POST /runs/grant``), and set up the assistant it is offered
  (``POST /assistant``) with its "about you", the world as its sources and a 07:00 brief.
  A persona that already has an assistant is left alone.
- ``status``: each persona's assistant, version, schedules and whether scheduled runs are on.
- ``simulate``: turn the simulator (§14.3) on for each persona from day 0 (``--start``) to the
  end of day 6, with its committed script (``evals/fixtures/pa8/<persona>.script.json``), times
  resolved; ``--off`` turns it off. It writes one ``SIM`` / ``PERSONA#<key>`` row per persona
  in the eval world's table; the simulator Lambda reads nothing else to know who to be.

Usage (from ``backend/``, with credentials for the deployment's account)::

    uv run python scripts/pa8_personas.py seed --prefix dev-boisestateai-v2
    uv run python scripts/pa8_personas.py world --prefix dev-boisestateai-v2 --start 2026-12-14
    uv run python scripts/pa8_personas.py setup --prefix dev-boisestateai-v2 --base-url https://dev.example.edu/api
    uv run python scripts/pa8_personas.py status --prefix dev-boisestateai-v2 --base-url https://dev.example.edu/api
    uv run python scripts/pa8_personas.py simulate --prefix dev-boisestateai-v2 --start 2026-12-14
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

FIXTURES = Path(__file__).resolve().parent.parent / "evals" / "fixtures" / "pa8"
DEFAULT_MODEL = "us.anthropic.claude-haiku-5-5"
SOURCES = ("eval_mail", "eval_tasks", "eval_calendar")
TIMEZONE = "America/Boise"
BRIEF_HOUR = 7


@dataclass(frozen=True)
class Persona:
    key: str
    role_id: str
    group: str
    username: str
    email: str
    about_user: str

    @property
    def world_file(self) -> Path:
        return FIXTURES / f"{self.key}.world.json"

    @property
    def script_file(self) -> Path:
        return FIXTURES / f"{self.key}.script.json"


PERSONAS: Dict[str, Persona] = {
    "faculty": Persona(
        key="faculty",
        role_id="pa8_faculty",
        group="pa8-faculty",
        username="pa8-faculty",
        email="pa8-faculty@example.invalid",
        about_user=(
            "I'm an associate professor of computer science. This term I teach CS 210 (Monday, "
            "Wednesday and Friday at 10) and hold office hours Tuesday and Thursday from 2 to 3:30. "
            "I have an NSF proposal going in, a replication study with a collaborator at another "
            "university, and I'm on the curriculum committee. Thursday mornings from 8 to 10 are my "
            "writing time. My TA is Avery Kim."
        ),
    ),
    "student": Persona(
        key="student",
        role_id="pa8_student",
        group="pa8-student",
        username="pa8-student",
        email="pa8-student@example.invalid",
        about_user=(
            "I'm a sophomore biology major. I'm taking Calculus (Monday, Wednesday and Friday at 9), "
            "History (Tuesday and Thursday at 11) and a Biology lab on Tuesday afternoons. I work at "
            "the library Monday and Wednesday from 4 to 8. My advisor is Taylor Grant, and I'm "
            "applying for summer internships."
        ),
    ),
}


def account_for(persona: Persona):
    from seed_eval_user import Account

    return Account(persona.username, persona.email, f"pa8-{persona.key}")


def build_role(persona: Persona, model_id: str):
    """The persona's role: the world's sources and the blueprint's model, nothing else. Pure."""
    from apis.shared.rbac.models import AppRole, EffectivePermissions

    tools = sorted(SOURCES)
    return AppRole(
        role_id=persona.role_id,
        display_name=f"PA.8 {persona.key}",
        description=(f"PA.8's simulated {persona.key} user (docs/specs/personal-assistants.md §14). Seeded by backend/scripts/pa8_personas.py."),
        jwt_role_mappings=[persona.group],
        inherits_from=[],
        granted_tools=tools,
        granted_models=[model_id],
        granted_skills=[],
        effective_permissions=EffectivePermissions(tools=tools, models=[model_id], skills=[], quota_tier=None),
        priority=10,
        is_system_role=False,
        enabled=True,
        created_by="pa8-personas",
    )


def setup_request(persona: Persona, blueprint_id: str) -> Dict[str, Any]:
    """``POST /assistant``'s body for this persona. Pure."""
    return {
        "blueprintId": blueprint_id,
        "aboutUser": persona.about_user,
        "sources": list(SOURCES),
        "brief": {"hourLocal": BRIEF_HOUR},
        "timezone": TIMEZONE,
    }


# --------------------------------------------------------------------------
# AWS and the app
# --------------------------------------------------------------------------


def _clients(region: str):
    import boto3

    return boto3.client("ssm", region_name=region), boto3.client("cognito-idp", region_name=region)


async def seed(prefix: str, region: str, model_id: str, personas: Sequence[Persona]) -> None:
    from seed_eval_user import _ssm_value, ensure_cognito_user, ensure_credentials, upsert_role

    ssm, idp = _clients(region)
    roles_table = _ssm_value(ssm, f"/{prefix}/rbac/app-roles-table-name", f"{prefix}-app-roles")
    pool_id = _ssm_value(ssm, f"/{prefix}/auth/cognito/user-pool-id")
    os.environ["DYNAMODB_APP_ROLES_TABLE_NAME"] = roles_table
    from apis.shared.rbac.repository import AppRoleRepository

    repository = AppRoleRepository(table_name=roles_table)
    for persona in personas:
        outcome = await upsert_role(build_role(persona, model_id), repository)
        account = account_for(persona)
        creds = ensure_credentials(ssm, prefix, account)
        ensure_cognito_user(
            idp,
            pool_id,
            creds["password"],
            account,
            group=persona.group,
            group_description=f"PA.8 simulated {persona.key} user (maps to {persona.role_id})",
        )
        print(f"{persona.key:8} role {persona.role_id} {outcome}; user {persona.username} in {persona.group}")


def persona_sub(prefix: str, region: str, persona: Persona) -> str:
    from seed_eval_user import _ssm_value

    ssm, idp = _clients(region)
    pool_id = _ssm_value(ssm, f"/{prefix}/auth/cognito/user-pool-id")
    attrs = idp.admin_get_user(UserPoolId=pool_id, Username=persona.username)["UserAttributes"]
    return next(a["Value"] for a in attrs if a["Name"] == "sub")


def seed_worlds(prefix: str, region: str, start: date, personas: Sequence[Persona]) -> None:
    import eval_world

    for persona in personas:
        world = json.loads(persona.world_file.read_text())
        sub = persona_sub(prefix, region, persona)
        items = eval_world.world_items(world, sub, start, TIMEZONE)
        print(f"{persona.key:8} seeded {eval_world.seed_world(prefix, sub, items)} items")


def simulation_row(prefix: str, persona: Persona, sub: str, start: date, script: Dict[str, Any]) -> Dict[str, Any]:
    """The simulator's row for one persona (§14.3): who to sign in as, whose world, the week. Pure."""
    import eval_world
    from seed_eval_user import credentials_parameter

    return {
        "PK": "SIM",
        "SK": f"PERSONA#{persona.key}",
        "key": persona.key,
        "username": persona.username,
        "credentialsParameter": credentials_parameter(prefix, account_for(persona)),
        "sub": sub,
        "timezone": TIMEZONE,
        "from": eval_world.resolve_time("@D0 00:00", start, TIMEZONE),
        "until": eval_world.resolve_time("@D7 00:00", start, TIMEZONE),
        "enabled": True,
        "script": {
            "done": [{"item": e["item"], "at": eval_world.resolve_time(e["at"], start, TIMEZONE)} for e in script.get("done") or []],
            "replies": [{"at": eval_world.resolve_time(e["at"], start, TIMEZONE), "text": e["text"]} for e in script.get("replies") or []],
        },
    }


def simulate(prefix: str, region: str, start: Optional[date], personas: Sequence[Persona], *, on: bool) -> None:
    import eval_world

    table = eval_world._world_table(prefix)
    for persona in personas:
        key = {"PK": "SIM", "SK": f"PERSONA#{persona.key}"}
        if not on:
            table.update_item(
                Key=key,
                UpdateExpression="SET enabled = :f",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues={":f": False},
            )
            print(f"{persona.key:8} simulator off")
            continue
        sub = persona_sub(prefix, region, persona)
        row = simulation_row(prefix, persona, sub, start, json.loads(persona.script_file.read_text()))
        table.put_item(Item=row)
        print(f"{persona.key:8} simulator on {row['from']} → {row['until']}")


async def _signed_in(prefix: str, region: str, base_url: str, persona: Persona):
    import smoke_turns
    from seed_eval_user import read_credentials

    ssm, _ = _clients(region)
    creds = read_credentials(ssm, prefix, account_for(persona))
    if not creds:
        raise SystemExit(f"no credentials for {persona.key}; run `seed` first")
    transport = smoke_turns.AppApiTransport(base_url, label=persona.key)
    await transport.login_cognito(persona.username, creds["password"], "")
    return transport


async def _call(transport, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
    response = await transport._client.request(method, path, json=body, headers=transport._headers())
    if response.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> {response.status_code}: {response.text[:300]}")
    return response.json() if response.content else None


async def set_up(prefix: str, region: str, base_url: str, personas: Sequence[Persona]) -> None:
    for persona in personas:
        transport = await _signed_in(prefix, region, base_url, persona)
        state = await _call(transport, "GET", "/assistant")
        if state.get("assistant"):
            print(f"{persona.key:8} already has an assistant; left alone")
            continue
        offer = state.get("offer")
        if not offer:
            print(f"{persona.key:8} is offered no blueprint; assign one to {persona.role_id}")
            continue
        await _call(transport, "POST", "/runs/grant")
        made = await _call(transport, "POST", "/assistant", setup_request(persona, offer["blueprintId"]))
        assistant = made.get("assistant") or {}
        print(
            f"{persona.key:8} set up {offer['name']} v{offer['version']}: "
            f"{len(made.get('schedules') or [])} schedules, scheduled runs "
            f"{made.get('scheduledRunsEnabled')}, sources {assistant.get('sources')}"
        )


async def status(prefix: str, region: str, base_url: str, personas: Sequence[Persona]) -> None:
    for persona in personas:
        transport = await _signed_in(prefix, region, base_url, persona)
        state = await _call(transport, "GET", "/assistant")
        assistant = state.get("assistant")
        if not assistant:
            offer = state.get("offer") or {}
            print(f"{persona.key:8} no assistant; offered {offer.get('name') or 'nothing'}")
            continue
        schedules = [f"{s.get('role')}:{s.get('state')}" for s in state.get("schedules") or []]
        print(
            f"{persona.key:8} {assistant.get('name')} v{assistant.get('blueprintVersion')} "
            f"schedules {schedules} scheduled runs {state.get('scheduledRunsEnabled')}"
        )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("seed", "world", "setup", "status", "simulate"):
        p = sub.add_parser(name)
        p.add_argument("--prefix", required=True)
        p.add_argument("--region", default="us-west-2")
        p.add_argument("--persona", action="append", choices=sorted(PERSONAS))
        if name == "seed":
            p.add_argument("--model", default=DEFAULT_MODEL)
        if name == "world":
            p.add_argument("--start", required=True, type=date.fromisoformat, help="day 0, a Monday")
        if name == "simulate":
            p.add_argument("--start", type=date.fromisoformat, help="day 0, a Monday (the world's)")
            p.add_argument("--off", action="store_true", help="turn the simulator off")
        if name in ("setup", "status"):
            p.add_argument("--base-url", required=True, help="app-api, e.g. https://<host>/api")
    args = parser.parse_args(argv)
    personas = [PERSONAS[k] for k in (args.persona or sorted(PERSONAS))]
    if args.command == "seed":
        asyncio.run(seed(args.prefix, args.region, args.model, personas))
    elif args.command == "world":
        if args.start.weekday() != 0:
            parser.error("--start must be a Monday: the timelines put classes on weekdays")
        seed_worlds(args.prefix, args.region, args.start, personas)
    elif args.command == "simulate":
        if not args.off and (args.start is None or args.start.weekday() != 0):
            parser.error("--start is required and must be the world's day 0, a Monday")
        simulate(args.prefix, args.region, args.start, personas, on=not args.off)
    elif args.command == "setup":
        asyncio.run(set_up(args.prefix, args.region, args.base_url, personas))
    else:
        asyncio.run(status(args.prefix, args.region, args.base_url, personas))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
