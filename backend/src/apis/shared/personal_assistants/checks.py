"""What a blueprint needs before it can be published (docs/specs/personal-assistants.md §3).

``check_blueprint`` returns findings rather than raising, so the admin page can
show every problem with a draft at once. *Blocking* findings refuse a publish;
the rest are warnings.

**Models.** There is one model-access rule, ``grants_model_access``, and this
module never writes a second. "Does the model have a usable catalog row?" is the
rule asked for a wildcard holder: it refuses exactly an uncataloged or disabled
row, whoever asks. "Will this role's members be able to run it?" is the rule
asked with the role's own grants. Retirement resolves first, as on every caller:
a blueprint names a live model, never one that only runs through a redirect.

**Tools.** Every id (scoped refs included, by their base id) must be a catalog
tool, a forbidden tool can't also be required or recommended, and a required
tool an assigned role doesn't grant is a warning: the copy drops it with notice
(§5.3), because a blueprint can't give a user a tool their role doesn't.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Sequence, Set

from apis.shared.memory.templates import TEMPLATES, is_valid_template
from apis.shared.models.retirement import resolve_effective_model
from apis.shared.rbac.model_access import grants_model_access
from apis.shared.rbac.models import AppRole
from apis.shared.tools.models import ToolDefinition, ToolStatus
from apis.shared.tools.scoped_ids import base_tool_id

from .materialize import is_forbidden
from .models import BlueprintContent, BlueprintIssue

logger = logging.getLogger(__name__)


def _issue(code: str, field: str, message: str, *, blocking: bool = True) -> BlueprintIssue:
    return BlueprintIssue(code=code, field=field, message=message, blocking=blocking)


def _role_label(role: AppRole) -> str:
    return role.display_name or role.role_id


async def _load_tool_catalog() -> Optional[Dict[str, ToolDefinition]]:
    from apis.shared.tools.repository import get_tool_catalog_repository

    try:
        tools = await get_tool_catalog_repository().list_tools()
    except Exception:
        logger.warning("Tool catalog unavailable while checking a blueprint", exc_info=True)
        return None
    return {tool.tool_id: tool for tool in tools}


async def check_model(content: BlueprintContent, roles: Sequence[AppRole]) -> List[BlueprintIssue]:
    if not content.model_id:
        return [_issue("model_missing", "modelId", "Choose the model the assistant runs on.")]

    effective = await resolve_effective_model(content.model_id)
    assert effective is not None  # a non-empty id always resolves
    if not effective.catalog_read:
        return [
            _issue(
                "catalog_unavailable",
                "modelId",
                "The model catalog couldn't be read. Try again in a moment.",
            )
        ]
    if effective.denied:
        return [_issue("model_retired", "modelId", f"{content.model_id} is retired. Choose another model.")]
    if effective.redirected:
        return [
            _issue(
                "model_retired",
                "modelId",
                f"{content.model_id} is retired and now runs as {effective.model_id}. Choose {effective.model_id}.",
            )
        ]

    record = effective.record
    # The single access rule, asked for a holder of every grant: refused only for a
    # model with no catalog row (unmetered) or one an admin switched off.
    if not grants_model_access(effective.model_id, record, {"*"}, set()):
        if record is None:
            return [
                _issue(
                    "model_uncataloged",
                    "modelId",
                    f"{content.model_id} has no row in the model catalog, so it can't be priced or run.",
                )
            ]
        return [_issue("model_disabled", "modelId", f"{record.model_name or content.model_id} is turned off.")]

    issues: List[BlueprintIssue] = []
    for role in roles:
        if not grants_model_access(
            effective.model_id,
            record,
            set(role.effective_permissions.models or role.granted_models),
            set(role.jwt_role_mappings),
        ):
            issues.append(
                _issue(
                    "role_model_not_granted",
                    "modelId",
                    f"{_role_label(role)} doesn't grant {record.model_name or content.model_id}, "
                    "so its members' assistants won't run until it does.",
                    blocking=False,
                )
            )
    return issues


def _role_grants_tool(role: AppRole, tool_id: str) -> bool:
    granted: Set[str] = set(role.effective_permissions.tools or role.granted_tools)
    return "*" in granted or base_tool_id(tool_id) in granted or tool_id in granted


async def check_tools(content: BlueprintContent, roles: Sequence[AppRole]) -> List[BlueprintIssue]:
    tools = content.tools
    act_catalog_ids = {entry.partition("/")[0] for s in content.schedules for entry in s.act_without_asking}
    if not (tools.required or tools.recommended or tools.forbidden or act_catalog_ids):
        return []

    catalog = await _load_tool_catalog()
    if catalog is None:
        return [_issue("catalog_unavailable", "tools", "The tool catalog couldn't be read. Try again in a moment.")]

    issues: List[BlueprintIssue] = []
    for list_name, ids in (
        ("required", tools.required),
        ("recommended", tools.recommended),
        ("forbidden", tools.forbidden),
    ):
        field = f"tools.{list_name}"
        for tool_id in ids:
            tool = catalog.get(base_tool_id(tool_id))
            if tool is None:
                issues.append(_issue("tool_unknown", field, f"{tool_id} isn't in the tool catalog."))
            elif tool.status == ToolStatus.DISABLED and list_name != "forbidden":
                issues.append(_issue("tool_disabled", field, f"{tool.display_name or tool_id} is disabled."))
            elif tool.status == ToolStatus.DEPRECATED and list_name != "forbidden":
                issues.append(
                    _issue(
                        "tool_deprecated",
                        field,
                        f"{tool.display_name or tool_id} is deprecated.",
                        blocking=False,
                    )
                )

    # The copy's own rule (``materialize.is_forbidden``), so a blueprint can never
    # require or recommend what every copy would then refuse to bind.
    for list_name, ids in (("required", tools.required), ("recommended", tools.recommended)):
        for tool_id in ids:
            if is_forbidden(tool_id, tools.forbidden):
                issues.append(
                    _issue(
                        "tool_conflict",
                        f"tools.{list_name}",
                        f"{tool_id} is both {list_name} and forbidden.",
                    )
                )
    for tool_id in tools.recommended:
        if tool_id in tools.required:
            issues.append(
                _issue(
                    "tool_redundant",
                    "tools.recommended",
                    f"{tool_id} is already required.",
                    blocking=False,
                )
            )

    for catalog_id in sorted(act_catalog_ids):
        if catalog_id not in catalog:
            issues.append(
                _issue(
                    "tool_unknown",
                    "schedules.actWithoutAsking",
                    f"{catalog_id} isn't in the tool catalog.",
                )
            )

    for role in roles:
        missing = [t for t in tools.required if not _role_grants_tool(role, t)]
        if missing:
            issues.append(
                _issue(
                    "role_tool_not_granted",
                    "tools.required",
                    f"{_role_label(role)} doesn't grant {', '.join(missing)}. "
                    "Its members' assistants will run without them, with a notice.",
                    blocking=False,
                )
            )
    return issues


async def check_blueprint(content: BlueprintContent, roles: Sequence[AppRole] = ()) -> List[BlueprintIssue]:
    """Every finding for ``content``, assigned to ``roles``. Blocking findings first."""
    issues: List[BlueprintIssue] = []
    if not content.instructions.strip():
        issues.append(_issue("instructions_missing", "instructions", "Write the assistant's instructions."))
    if not is_valid_template(content.memory_template):
        issues.append(
            _issue(
                "memory_template_unknown",
                "memoryTemplate",
                f"Choose one of: {', '.join(sorted(TEMPLATES))}.",
            )
        )
    issues.extend(await check_model(content, roles))
    issues.extend(await check_tools(content, roles))
    if not any(s.role == "brief" for s in content.schedules):
        issues.append(
            _issue(
                "no_brief",
                "schedules",
                "There's no brief schedule, so users won't get a morning brief.",
                blocking=False,
            )
        )
    for role in roles:
        if not role.enabled:
            issues.append(
                _issue(
                    "role_disabled",
                    "roles",
                    f"{_role_label(role)} is disabled, so nobody is offered this through it.",
                    blocking=False,
                )
            )
    issues.sort(key=lambda i: not i.blocking)
    return issues
