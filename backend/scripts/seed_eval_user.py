"""Seed the eval harness's own user on a deployed stack (docs/specs/eval-harness.md D7).

The harness runs as a dedicated user so that what it does never lands in a
person's conversation list or long-term memory, and so that "the eval user's
grants" is a fixed thing a baseline can describe. This writes, idempotently:

* the ``eval_harness`` app role, mapped to the Cognito group ``eval-harness``
  and granting exactly the tools and skills the golden set names
  (``required_grants`` over ``backend/evals/cases``) plus every model. It goes
  through ``AppRoleRepository`` like the admin console, so the grant rows and
  ``effective_permissions`` land together;
* a Cognito-native user ``eval-harness`` in that group, with a permanent
  password. The password is generated here, stored only as an SSM
  SecureString (``/<prefix>/eval-harness/credentials``), and never printed.
  A re-run reuses the stored password, so the user and the parameter never
  drift apart;
* a standing quota: the ``eval-harness`` tier (``--monthly-limit``, $300 by
  default) assigned to the ``eval_harness`` app role, so both eval users keep
  a budget sized for the nightly and the k=3 release runs from one month to
  the next. Before this, the eval user lived on the $10 default tier plus
  hand-made overrides and extensions; when those ran out on dev (2026-11-15)
  every nightly eval stopped and every smoke row failed. An active override
  still wins over the tier, and extensions still stack on top of it;
* the user's settings with long-term memory off. Retention cases plant facts
  ("the gate code is 7319"), and a user whose memory kept them would let a
  later run answer from memory instead of the conversation — a pass that
  proves nothing. With memory off, conversation history still persists within
  a session, which is what the retention family measures.

The harness signs in as this user with the scripted Hosted UI login
(``eval_harness.py run --auth cognito``), which needs the pool's classic
Hosted UI and the COGNITO provider on the BFF client (both are the defaults).

Usage (from ``backend/``, with credentials for the stack's account):

    uv run python scripts/seed_eval_user.py --prefix dev-boisestateai-v2
    uv run python scripts/seed_eval_user.py --prefix <prefix> --dry-run   # print the role, write nothing
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import logging
import os
import secrets
import string
import sys
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Optional, Sequence

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts", "common"))

from platform_resources import read_resource_name  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("seed_eval_user")

ROLE_ID = "eval_harness"
GROUP = "eval-harness"
USERNAME = "eval-harness"
#: ``.invalid`` is reserved (RFC 2606): nothing is ever delivered there, and
#: the pool's required ``email`` attribute is satisfied without a real address.
EMAIL = "eval-harness@example.invalid"


@dataclasses.dataclass(frozen=True)
class Account:
    """One seeded eval account: its Cognito username, email and SSM parameter name."""

    username: str
    email: str
    parameter: str


#: The eval user, and the second member the project-memory cases need (spec
#: D16): a project shared with someone else, a viewer's proposal, and a
#: personal memory that must not leak to another member. Same group, same
#: role, long-term memory off for both.
MAIN = Account(USERNAME, EMAIL, "eval-harness")
MEMBER2 = Account("eval-harness-2", "eval-harness-2@example.invalid", "eval-harness-2")
ACCOUNTS = (MAIN, MEMBER2)
DEFAULT_MODELS = ["*"]
#: The eval users' quota tier and its app-role assignment. Fixed ids, so a
#: re-run finds and updates the same rows instead of adding more.
QUOTA_TIER_ID = "eval-harness"
QUOTA_ASSIGNMENT_ID = "eval-harness-app-role"
#: The three-model nightly is about $6 a night (~$180 a month), and a k=3
#: release run on four models about $20; the rest is ad-hoc measurement.
DEFAULT_MONTHLY_LIMIT = Decimal("300")
#: Default priority for an app-role assignment (QuotaAssignment's table).
APP_ROLE_PRIORITY = 250
CASES_DIR = Path(__file__).resolve().parent.parent / "evals" / "cases"


def credentials_parameter(prefix: str, account: Account = MAIN) -> str:
    return f"/{prefix}/{account.parameter}/credentials"


def grants_from_golden_set(cases_dir: Path = CASES_DIR) -> Dict[str, List[str]]:
    """The tools and skills every case in the golden set may offer the model."""
    from apis.shared.evals.cases import load_cases, required_grants

    return required_grants(load_cases(cases_dir))


def build_role(*, tools: Sequence[str], skills: Sequence[str], models: Sequence[str]):
    """The role as the repository will write it. Pure, so the test can pin it."""
    from apis.shared.rbac.models import AppRole, EffectivePermissions

    tools = sorted(set(tools))
    skills = sorted(set(skills))
    models = sorted(set(models))
    return AppRole(
        role_id=ROLE_ID,
        display_name="Eval Harness",
        description=(
            "The evaluation harness's own account (docs/specs/eval-harness.md). Grants exactly the "
            "tools and skills the golden set offers, plus every model; seeded by "
            "backend/scripts/seed_eval_user.py."
        ),
        jwt_role_mappings=[GROUP],
        inherits_from=[],
        granted_tools=tools,
        granted_models=models,
        granted_skills=skills,
        effective_permissions=EffectivePermissions(tools=tools, models=models, skills=skills, quota_tier=None),
        priority=10,
        is_system_role=False,
        enabled=True,
        created_by="eval-harness-seed",
    )


def generate_password(length: int = 32) -> str:
    """A password that satisfies any Cognito policy: every character class, no ambiguity in a shell."""
    symbols = "!#%*+-=?@^_"
    alphabet = string.ascii_letters + string.digits + symbols
    while True:
        candidate = "".join(secrets.choice(alphabet) for _ in range(length))
        if (
            any(c.islower() for c in candidate)
            and any(c.isupper() for c in candidate)
            and any(c.isdigit() for c in candidate)
            and any(c in symbols for c in candidate)
        ):
            return candidate


def read_credentials(ssm, prefix: str, account: Account = MAIN) -> Optional[Dict[str, str]]:
    try:
        value = ssm.get_parameter(Name=credentials_parameter(prefix, account), WithDecryption=True)["Parameter"]["Value"]
    except ssm.exceptions.ParameterNotFound:
        return None
    return json.loads(value)


def ensure_credentials(ssm, prefix: str, account: Account = MAIN) -> Dict[str, str]:
    """The stored credentials, created on first run. Never logged."""
    stored = read_credentials(ssm, prefix, account)
    if stored and stored.get("username") == account.username and stored.get("password"):
        return stored
    creds = {"username": account.username, "password": generate_password()}
    ssm.put_parameter(
        Name=credentials_parameter(prefix, account),
        Value=json.dumps(creds),
        Type="SecureString",
        Overwrite=True,
        Description="Eval harness user credentials (backend/scripts/seed_eval_user.py)",
    )
    return creds


def ensure_cognito_user(
    idp,
    pool_id: str,
    password: str,
    account: Account = MAIN,
    group: str = GROUP,
    group_description: str = "Eval harness account (maps to the eval_harness app role)",
) -> str:
    """Create or confirm the user with a permanent password, in the group. Returns its ``sub``."""
    try:
        idp.get_group(UserPoolId=pool_id, GroupName=group)
    except idp.exceptions.ResourceNotFoundException:
        idp.create_group(UserPoolId=pool_id, GroupName=group, Description=group_description)
    try:
        idp.admin_get_user(UserPoolId=pool_id, Username=account.username)
    except idp.exceptions.UserNotFoundException:
        idp.admin_create_user(
            UserPoolId=pool_id,
            Username=account.username,
            MessageAction="SUPPRESS",
            UserAttributes=[
                {"Name": "email", "Value": account.email},
                {"Name": "email_verified", "Value": "true"},
            ],
        )
    # Permanent, so the scripted login never meets a forced password change;
    # re-applying the stored password keeps the user and the parameter in step.
    idp.admin_set_user_password(UserPoolId=pool_id, Username=account.username, Password=password, Permanent=True)
    idp.admin_add_user_to_group(UserPoolId=pool_id, Username=account.username, GroupName=group)
    attrs = idp.admin_get_user(UserPoolId=pool_id, Username=account.username)["UserAttributes"]
    return next(a["Value"] for a in attrs if a["Name"] == "sub")


async def upsert_role(role, repository) -> str:
    existing = await repository.get_role(role.role_id)
    if existing is None:
        await repository.create_role(role)
        return "created"
    await repository.update_role(role)
    return "updated"


async def ensure_quota(repository, monthly_limit: Decimal, *, now: str) -> str:
    """Upsert the eval tier and its app-role assignment. Returns ``created``, ``updated`` or ``current``."""
    from agents.main_agent.quota.models import QuotaAssignment, QuotaAssignmentType, QuotaTier

    outcomes = []
    tier = await repository.get_tier(QUOTA_TIER_ID)
    if tier is None:
        await repository.create_tier(QuotaTier(
            tier_id=QUOTA_TIER_ID, tier_name="Eval harness",
            description="The eval harness users (seed_eval_user.py): the nightly and release eval runs",
            monthly_cost_limit=monthly_limit, enabled=True, created_at=now, updated_at=now,
            created_by="seed_eval_user",
        ))
        outcomes.append("created")
    elif tier.monthly_cost_limit != monthly_limit or not tier.enabled:
        await repository.update_tier(QUOTA_TIER_ID, {"monthlyCostLimit": monthly_limit, "enabled": True})
        outcomes.append("updated")

    assignment = await repository.get_assignment(QUOTA_ASSIGNMENT_ID)
    if assignment is None:
        await repository.create_assignment(QuotaAssignment(
            assignment_id=QUOTA_ASSIGNMENT_ID, tier_id=QUOTA_TIER_ID,
            assignment_type=QuotaAssignmentType.APP_ROLE, app_role_id=ROLE_ID,
            priority=APP_ROLE_PRIORITY, enabled=True, created_at=now, updated_at=now,
            created_by="seed_eval_user",
        ))
        outcomes.append("created")
    elif (assignment.tier_id != QUOTA_TIER_ID or assignment.app_role_id != ROLE_ID
            or assignment.assignment_type != QuotaAssignmentType.APP_ROLE or not assignment.enabled):
        # A whole-row put, not a partial update: it rebuilds the GSI keys the resolver reads by role.
        await repository.create_assignment(QuotaAssignment(
            assignment_id=QUOTA_ASSIGNMENT_ID, tier_id=QUOTA_TIER_ID,
            assignment_type=QuotaAssignmentType.APP_ROLE, app_role_id=ROLE_ID,
            priority=APP_ROLE_PRIORITY, enabled=True, created_at=assignment.created_at, updated_at=now,
            created_by=assignment.created_by,
        ))
        outcomes.append("updated")
    return "created" if "created" in outcomes else "updated" if outcomes else "current"


async def turn_memory_off(user_id: str, repository) -> None:
    await repository.update_settings(user_id, {"memoryMode": "off"})


def _ssm_value(ssm, name: str, default: Optional[str] = None) -> str:
    try:
        return read_resource_name(ssm, name)
    except Exception:  # noqa: BLE001 — fall back to the naming convention
        if default is None:
            raise
        return default


def eval_user_id(prefix: str, region: str) -> Optional[str]:
    """The seeded eval user's ``sub`` on ``prefix``, or ``None`` when it has not been seeded."""
    import boto3

    ssm = boto3.client("ssm", region_name=region)
    idp = boto3.client("cognito-idp", region_name=region)
    pool_id = _ssm_value(ssm, f"/{prefix}/auth/cognito/user-pool-id")
    try:
        attrs = idp.admin_get_user(UserPoolId=pool_id, Username=USERNAME)["UserAttributes"]
    except idp.exceptions.UserNotFoundException:
        return None
    return next((a["Value"] for a in attrs if a["Name"] == "sub"), None)


async def main_async(args: argparse.Namespace) -> int:
    grants = grants_from_golden_set()
    role = build_role(tools=grants["tools"], skills=grants["skills"], models=args.models.split(","))
    if args.dry_run:
        print(json.dumps(dataclasses.asdict(role), indent=2, default=str))
        return 0

    import boto3

    ssm = boto3.client("ssm", region_name=args.region)
    idp = boto3.client("cognito-idp", region_name=args.region)
    prefix = args.prefix

    roles_table = _ssm_value(ssm, f"/{prefix}/rbac/app-roles-table-name")
    settings_table = _ssm_value(ssm, f"/{prefix}/settings/user-settings-table-name", f"{prefix}-user-settings")
    pool_id = _ssm_value(ssm, f"/{prefix}/auth/cognito/user-pool-id")
    os.environ["DYNAMODB_APP_ROLES_TABLE_NAME"] = roles_table
    os.environ["DYNAMODB_QUOTA_TABLE"] = f"{prefix}-user-quotas"
    os.environ["DYNAMODB_QUOTA_EVENTS_TABLE"] = f"{prefix}-quota-events"
    os.environ["DYNAMODB_USER_SETTINGS_TABLE_NAME"] = settings_table
    os.environ.setdefault("AWS_REGION", args.region)

    from agents.main_agent.quota.repository import QuotaRepository
    from apis.shared.rbac.repository import AppRoleRepository
    from apis.shared.timestamps import utc_now_iso
    from apis.shared.user_settings.repository import UserSettingsRepository

    outcome = await upsert_role(role, AppRoleRepository(table_name=roles_table))
    try:
        quota_outcome = await ensure_quota(QuotaRepository(), args.monthly_limit, now=utc_now_iso())
    except Exception as exc:  # noqa: BLE001 — a missing quota grant must not stop tonight's run
        logger.warning("could not write the eval quota tier (%s); the users keep whatever quota they have", exc)
        quota_outcome = "not written"
    users = {}
    for account in ACCOUNTS:
        creds = ensure_credentials(ssm, prefix, account)
        users[account.username] = ensure_cognito_user(idp, pool_id, creds["password"], account)
        await turn_memory_off(users[account.username], UserSettingsRepository(table_name=settings_table))

    logger.info("%s role %s: group=%s", outcome, ROLE_ID, GROUP)
    logger.info("  tools:  %s", ", ".join(role.granted_tools))
    logger.info("  skills: %s", ", ".join(role.granted_skills))
    logger.info("  models: %s", ", ".join(role.granted_models))
    logger.info("%s quota tier %s: $%s a month, assigned to role %s (an active override still wins)",
                quota_outcome, QUOTA_TIER_ID, args.monthly_limit, ROLE_ID)
    for account in ACCOUNTS:
        logger.info("user %s (user id %s) is in group %s, long-term memory off", account.username,
                    users[account.username], GROUP)
        logger.info("credentials: SSM SecureString %s", credentials_parameter(prefix, account))
    return 0


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--prefix", help="CDK project prefix, e.g. dev-boisestateai-v2")
    p.add_argument("--region", default=os.environ.get("AWS_REGION", "us-west-2"))
    p.add_argument("--models", default=",".join(DEFAULT_MODELS), help="comma-separated model ids ('*' = all)")
    p.add_argument("--monthly-limit", type=Decimal, default=DEFAULT_MONTHLY_LIMIT,
                   help=f"the eval users' monthly quota in USD (default {DEFAULT_MONTHLY_LIMIT})")
    p.add_argument("--dry-run", action="store_true", help="print the role, write nothing")
    args = p.parse_args(argv)
    if not args.dry_run and not args.prefix:
        p.error("--prefix is required unless --dry-run")
    return args


if __name__ == "__main__":
    sys.exit(asyncio.run(main_async(parse_args())))
