#!/usr/bin/env python3
"""Seed personal assistant blueprints for staff, faculty and students.

``docs/specs/personal-assistants.md`` §3. A blueprint is deployment data, so nothing loads these
on its own: an operator runs this script against a deployment, and the admin page
(``/admin/personal-assistants``) owns them from then on.

What's committed (``scripts/seed_personal_assistants/<persona>.json``) is the **behaviour**: the
name, pitch, instructions, the ``aboutPrompt`` question, the brief and check-in schedules and
the default standing instructions. What depends on the deployment comes from the command line
or a deployment file, never the tree: the model, the tools (catalog ids differ everywhere) and
loop sources, and which roles are offered which blueprint.

A deployment file (``--deployment``)::

    {
      "modelId": "us.anthropic.claude-haiku-5-5",
      "personas": {
        "staff": {
          "tools": {"required": [], "recommended": ["<calendar tool id>"], "forbidden": []},
          "loopSources": [{"source": "<mail tool id>", "readTool": "<mail tool id>::get_thread"}],
          "roles": ["<role id>"]
        }
      }
    }

Every key is optional; ``--model`` overrides ``modelId``. A persona the file doesn't mention gets
no tools, no loop sources and no roles.

For each persona the script:

1. finds the blueprint by name (or by ``--blueprint-id persona=bp-…``), creating it if missing,
   or saving the draft (a no-op save writes nothing);
2. with ``--publish``, publishes the draft if it differs from the live version and the checks
   pass (a blocking finding is printed, and that persona is skipped);
3. with roles in the deployment file, sets exactly those roles (only once it is published).

It goes through ``BlueprintService``, so every write runs the same checks and audit rows as the
admin page.

Usage (from ``backend/``, with credentials for the deployment's account)::

    uv run python scripts/seed_personal_assistant_blueprints.py --prefix <prefix> --model <id> --dry-run
    uv run python scripts/seed_personal_assistant_blueprints.py --prefix <prefix> --model <id> --publish
    uv run python scripts/seed_personal_assistant_blueprints.py --prefix <prefix> \\
        --deployment path/to/deployment.json --persona faculty --publish
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

SEED_DIR = Path(__file__).resolve().parent / "seed_personal_assistants"
PERSONAS = ("staff", "faculty", "student")
#: The deployment-specific keys a persona entry may carry.
DEPLOYMENT_KEYS = {"tools", "loopSources", "roles"}

SEED_ACTOR_ID = "personal-assistant-seed"
SEED_ACTOR_EMAIL = "personal-assistant-seed@example.invalid"


def load_seed(persona: str, seed_dir: Path = SEED_DIR) -> Dict[str, Any]:
    """One persona's committed behaviour, with ``instructions`` joined into one text."""
    raw = json.loads((seed_dir / f"{persona}.json").read_text())
    if raw.get("key") != persona:
        raise ValueError(f"{persona}.json: key must be {persona!r}")
    doc = {k: v for k, v in raw.items() if k != "key"}
    if isinstance(doc.get("instructions"), list):
        doc["instructions"] = "\n".join(doc["instructions"])
    forbidden = sorted(set(doc) & (DEPLOYMENT_KEYS | {"modelId"}))
    if forbidden:
        raise ValueError(f"{persona}.json sets {forbidden}: those belong to the deployment file")
    return doc


def load_deployment(path: Optional[Path]) -> Dict[str, Any]:
    if path is None:
        return {}
    doc = json.loads(path.read_text())
    unknown = set(doc.get("personas", {})) - set(PERSONAS)
    if unknown:
        raise ValueError(f"unknown personas in {path}: {sorted(unknown)}")
    for persona, entry in doc.get("personas", {}).items():
        extra = set(entry) - DEPLOYMENT_KEYS
        if extra:
            raise ValueError(f"{path}: personas.{persona} has unknown keys {sorted(extra)}")
    return doc


def build_content(persona: str, deployment: Mapping[str, Any], model_id: Optional[str], seed_dir: Path = SEED_DIR):
    """The ``BlueprintContent`` this persona's blueprint should hold on this deployment."""
    from apis.shared.personal_assistants.models import BlueprintContent

    entry = (deployment.get("personas") or {}).get(persona) or {}
    doc = load_seed(persona, seed_dir)
    doc["modelId"] = model_id or deployment.get("modelId")
    if not doc["modelId"]:
        raise ValueError("no model: pass --model or set modelId in the deployment file")
    doc["tools"] = entry.get("tools") or {}
    doc["loopSources"] = entry.get("loopSources") or []
    return BlueprintContent.model_validate(doc)


def roles_for(persona: str, deployment: Mapping[str, Any]) -> Optional[List[str]]:
    """The roles to assign, or ``None`` to leave assignments as they are."""
    entry = (deployment.get("personas") or {}).get(persona) or {}
    return list(entry["roles"]) if "roles" in entry else None


@dataclass
class Outcome:
    persona: str
    blueprint_id: Optional[str] = None
    steps: List[str] = field(default_factory=list)
    blocking: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


async def seed_one(
    service: Any,
    persona: str,
    content: Any,
    *,
    roles: Optional[Sequence[str]],
    publish: bool,
    blueprint_id: Optional[str],
    actor: Any,
) -> Outcome:
    """Create or update one blueprint, then publish and assign it as asked. Never raises on a finding."""
    from apis.shared.personal_assistants.service import BlueprintError

    out = Outcome(persona)
    if blueprint_id is None:
        listing = await service.list()
        matches = [b for b in listing.blueprints if b.name == content.name or b.draft.name == content.name]
        if len(matches) > 1:
            out.blocking.append(f"{len(matches)} blueprints are named {content.name!r}; pass --blueprint-id")
            return out
        blueprint_id = matches[0].blueprint_id if matches else None

    if blueprint_id is None:
        detail = await service.create(content, actor)
        out.steps.append("created")
    else:
        # A no-op save writes nothing, so ``updatedAt`` moves only when the draft changed.
        updated_before = (await service.get(blueprint_id)).blueprint.updated_at
        detail = await service.save_draft(blueprint_id, content, actor)
        out.steps.append("draft saved" if detail.blueprint.updated_at != updated_before else "draft unchanged")
    out.blueprint_id = detail.blueprint.blueprint_id
    out.warnings = [f"{i.field}: {i.message}" for i in detail.issues if not i.blocking]

    if publish:
        blocking = [f"{i.field}: {i.message}" for i in detail.issues if i.blocking]
        if blocking:
            out.blocking.extend(blocking)
            return out
        if detail.has_unpublished_changes:
            detail = await service.publish(out.blueprint_id, actor)
            out.steps.append(f"published v{detail.blueprint.latest_version}")
        else:
            out.steps.append(f"v{detail.blueprint.latest_version} is current")

    if roles is not None:
        if detail.blueprint.latest_version < 1:
            out.blocking.append("roles: publish before assigning roles")
            return out
        if sorted(detail.blueprint.roles) == sorted(roles):
            out.steps.append("roles unchanged")
        else:
            try:
                await service.set_roles(out.blueprint_id, roles, actor)
            except BlueprintError as e:
                out.blocking.append(f"roles: {e}")
                return out
            out.steps.append(f"roles set to {sorted(roles)}")
    return out


def _configure_environment(prefix: str, region: str) -> None:
    os.environ.setdefault("AWS_REGION", region)
    os.environ["PROJECT_PREFIX"] = prefix
    os.environ.setdefault("DYNAMODB_AGENT_TEMPLATES_TABLE_NAME", f"{prefix}-agent-templates")
    from apis.shared.config.runtime_environment import hydrate_derived_environment

    hydrate_derived_environment()


def _seed_actor():
    from apis.shared.auth.models import User

    return User(email=SEED_ACTOR_EMAIL, user_id=SEED_ACTOR_ID, name="Blueprint seed", roles=["system_admin"])


def _parse_ids(pairs: Sequence[str]) -> Dict[str, str]:
    ids: Dict[str, str] = {}
    for pair in pairs:
        persona, _, blueprint_id = pair.partition("=")
        if persona not in PERSONAS or not blueprint_id:
            raise SystemExit(f"--blueprint-id takes persona=bp-…, got {pair!r}")
        ids[persona] = blueprint_id
    return ids


async def main_async(args: argparse.Namespace) -> int:
    deployment = load_deployment(args.deployment)
    personas = args.persona or list(PERSONAS)
    contents = {p: build_content(p, deployment, args.model) for p in personas}
    if args.dry_run:
        for persona, content in contents.items():
            print(f"== {persona}")
            print(json.dumps(content.canonical(), indent=2, ensure_ascii=False, default=str))
            print(f"   roles: {roles_for(persona, deployment)}")
        return 0

    _configure_environment(args.prefix, args.region)
    from apis.shared.personal_assistants.service import get_blueprint_service

    service = get_blueprint_service()
    ids = _parse_ids(args.blueprint_id)
    failed = False
    for persona, content in contents.items():
        out = await seed_one(
            service,
            persona,
            content,
            roles=roles_for(persona, deployment),
            publish=args.publish,
            blueprint_id=ids.get(persona),
            actor=_seed_actor(),
        )
        print(f"{persona:8} {out.blueprint_id or '-':16} {'; '.join(out.steps)}")
        for finding in out.warnings:
            print(f"{'':8} WARN     {finding}")
        for finding in out.blocking:
            failed = True
            print(f"{'':8} BLOCKED  {finding}")
    return 1 if failed else 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--prefix", help="the deployment's resource prefix (not needed with --dry-run)")
    parser.add_argument("--region", default="us-west-2")
    parser.add_argument("--model", help="model id every blueprint runs on (overrides the deployment file)")
    parser.add_argument("--deployment", type=Path, help="tools, loop sources and roles per persona")
    parser.add_argument("--persona", action="append", choices=PERSONAS, help="seed only these (repeatable)")
    parser.add_argument("--blueprint-id", action="append", default=[], help="persona=bp-… to update that blueprint")
    parser.add_argument("--publish", action="store_true", help="publish each draft that changed and passes the checks")
    parser.add_argument("--dry-run", action="store_true", help="print what would be written, write nothing")
    args = parser.parse_args(argv)
    if not args.dry_run and not args.prefix:
        parser.error("--prefix is required unless --dry-run")
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
