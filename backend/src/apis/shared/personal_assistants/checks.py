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

**Loop sources** (PA.6b, §6.4). Each names the read call a brief uses to check a loop on
that source. It must be one call of a catalog tool, not forbidden, and **read-only** by
the one judgement every other caller uses (``apis.shared.tools.read_only.is_read_only``):
a known read-only built-in, or an MCP tool its catalog entry marks ``readOnly``. App-api
holds no live MCP session, so a server's own ``readOnlyHint`` can't be read here; an
admin who has checked it marks the entry. Every finding is blocking, because a copy
binds the read call as a required tool and the brief would otherwise check loops with
a call that may write, or with none.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Sequence, Set

from apis.shared.memory.templates import TEMPLATES, is_valid_template
from apis.shared.models.retirement import resolve_effective_model
from apis.shared.rbac.model_access import grants_model_access
from apis.shared.rbac.models import AppRole
from apis.shared.tools.models import ToolDefinition, ToolProtocol, ToolStatus
from apis.shared.tools.read_only import is_read_only
from apis.shared.tools.scoped_ids import base_tool_id, parse_scoped_tool_id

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
    if not (tools.required or tools.recommended or tools.forbidden or act_catalog_ids or content.loop_sources):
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

    issues.extend(check_loop_sources(content, catalog))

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
        unchecked = [
            loop.read_tool
            for loop in content.loop_sources
            if _role_reaches_source(role, loop.source, tools.required)
            and not _role_grants_tool(role, loop.read_tool)
        ]
        if unchecked:
            issues.append(
                _issue(
                    "role_tool_not_granted",
                    "loopSources",
                    f"{_role_label(role)} doesn't grant {', '.join(unchecked)}. "
                    "Its members' briefs can't check those loops and will say so.",
                    blocking=False,
                )
            )
    return issues


def _role_reaches_source(role: AppRole, source: str, required: Sequence[str]) -> bool:
    """Whether a member of ``role`` can have ``source`` on their copy: the blueprint
    requires it, or the role grants it whole or any one of its tools."""
    if any(base_tool_id(ref) == source for ref in required):
        return True
    granted: Set[str] = set(role.effective_permissions.tools or role.granted_tools)
    return "*" in granted or any(base_tool_id(tool_id) == source for tool_id in granted)


def _server_config(tool: ToolDefinition):
    """The MCP server config behind a catalog tool (external or Gateway), or ``None`` for a built-in."""
    protocol = getattr(tool, "protocol", None)
    if protocol == ToolProtocol.MCP_EXTERNAL:
        return getattr(tool, "mcp_config", None)
    if protocol == ToolProtocol.MCP_GATEWAY:
        return getattr(tool, "mcp_gateway_config", None)
    return None


def check_loop_sources(content: BlueprintContent, catalog: Dict[str, ToolDefinition]) -> List[BlueprintIssue]:
    """Each loop source's read call: a real, allowed, read-only call of its source (§6.4)."""
    issues: List[BlueprintIssue] = []
    field = "loopSources"
    for loop_source in content.loop_sources:
        read = loop_source.read_tool
        tool = catalog.get(loop_source.source)
        if tool is None:
            issues.append(_issue("tool_unknown", field, f"{loop_source.source} isn't in the tool catalog."))
            continue
        label = tool.display_name or tool.tool_id
        if tool.status == ToolStatus.DISABLED:
            issues.append(_issue("tool_disabled", field, f"{label} is disabled."))
            continue
        if is_forbidden(read, content.tools.forbidden):
            issues.append(_issue("tool_conflict", field, f"{read} checks loops but is forbidden."))
            continue
        _base, name = parse_scoped_tool_id(read)
        config = _server_config(tool)
        if config is not None and name is None:
            issues.append(
                _issue(
                    "loop_read_whole_server",
                    field,
                    f"Name the one tool of {label} that reads a loop's item, as {tool.tool_id}::toolName.",
                )
            )
            continue
        if config is None:
            # A built-in is called by its catalog id.
            call_name, marked = (name or tool.tool_id), False
        else:
            entries = {entry.name: entry for entry in config.tools}
            entry = entries.get(name or "")
            if entries and entry is None:
                issues.append(_issue("tool_unknown", field, f"{label} has no tool named {name}."))
                continue
            target = getattr(config, "target_name", None)
            call_name = f"{target}___{name}" if config is getattr(tool, "mcp_gateway_config", None) and target else str(name)
            marked = bool(entry is not None and entry.read_only and not getattr(entry, "writes", False))
        if not is_read_only(call_name, catalog_read_only=marked):
            issues.append(
                _issue(
                    "loop_read_not_read_only",
                    field,
                    f"{read} isn't known to only read, so it can't check loops. If it only reads, "
                    f"mark it Read-only on {label}'s tool entry; otherwise choose its read call.",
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
