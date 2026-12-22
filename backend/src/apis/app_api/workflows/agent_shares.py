"""The Agents a shared workflow needs, and sharing the owner's own with its people (``workflow-designer.md`` §11.2).

A workflow share grants the workflow, never its Agents (§11.1): an Agent has its own owner, and
sharing it also exposes the owner-authored skills bound to it. So the share dialog shares them,
every one the owner can share, with no opt-out (#2862). It lists every Agent the workflow uses
(the workflow's own, then each Agent step's), says who among the workflow's people can't use each
one yet, and shares the ones the workflow's owner owns, at Can use, in the same action as the
people are added.

- **Only the owner's own Agents are shared.** Each is read with ``get_assistant(id, owner)``, the
  ownership check every Agent share write uses. An Agent someone else owns is listed as
  ``not_yours`` so the owner knows whom to ask; a project's harness, whose audience is its project,
  as ``project``.
- **Nothing is narrowed or downgraded.** Only people with no share row get one, at ``viewer``, so an
  existing Can edit share stays. A PUBLIC Agent needs nothing. A PRIVATE one is widened to SHARED
  first, as the Agent's own dialog does when someone is added, because a viewer row on a PRIVATE
  Agent grants nothing (``get_assistant_with_access_check``).
- **Unsharing a workflow unshares no Agent**: the Agent may be shared for its own sake.

Reads are one Agent read and one share query per Agent, issued together; a workflow holds at most
nine Agents. Nothing here runs on a turn.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Dict, List, Literal, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from apis.app_api.agent_designer.services.share_disclosure import skills_exposed_by_sharing
from apis.shared.assistants.service import (
    get_assistant,
    get_assistant_with_access_check,
    is_hidden_agent,
    is_personal_assistant,
    list_assistant_shares,
    share_assistant,
    update_assistant,
)
from apis.shared.auth import User
from apis.shared.workflows.format import Workflow

logger = logging.getLogger(__name__)

AgentShareBlock = Literal["not_yours", "project", "personal", "unavailable"]


class WorkflowAgentShare(BaseModel):
    """One Agent a workflow uses, as its owner's share dialog shows it."""

    model_config = ConfigDict(populate_by_name=True)

    agent_id: str = Field(..., alias="agentId")
    name: Optional[str] = Field(None, description="Absent when the owner can't open the Agent either")
    emoji: Optional[str] = None
    runs_in: bool = Field(
        False, alias="runsIn", description="The workflow's own Agent (agent:), whose conversation the run opens in"
    )
    steps: List[str] = Field(default_factory=list, description="The Agent steps it is, in table order")
    can_share: bool = Field(..., alias="canShare", description="The workflow's owner owns it, so the dialog can share it")
    reason: Optional[AgentShareBlock] = Field(
        None, description="Why it can't be shared from here: someone else's, a project's harness, a personal assistant, or unreadable"
    )
    visibility: Optional[str] = Field(None, description="PRIVATE, SHARED or PUBLIC; on the owner's own Agents only")
    missing: List[str] = Field(
        default_factory=list,
        description="The workflow's people who can't use it yet; on the owner's own Agents only (PUBLIC: none)",
    )
    skills: List[str] = Field(
        default_factory=list,
        description="Owner-authored skills that sharing it also lets people use, by name",
    )


def missing_people(visibility: str, shares: Dict[str, str], people: Sequence[str]) -> List[str]:
    """Who in ``people`` can't use an Agent of this visibility with these share rows (email → permission)."""
    if visibility == "PUBLIC":
        return []
    if visibility == "PRIVATE":
        # Only an editor row reaches a PRIVATE Agent (get_assistant_with_access_check).
        return [email for email in people if shares.get(email) != "editor"]
    return [email for email in people if email not in shares]


def _uses(workflow: Workflow) -> Dict[str, List[str]]:
    """Each Agent id the workflow uses, with the Agent steps it is, in ``Workflow.agent_ids`` order."""
    uses: Dict[str, List[str]] = {agent_id: [] for agent_id in workflow.agent_ids}
    for step in workflow.steps:
        if not step.is_model_step and step.agent_id in uses:
            uses[step.agent_id].append(step.name)
    return uses


async def _share_rows(agent_id: str, owner_id: str) -> Dict[str, str]:
    return {row["email"]: row.get("permission", "viewer") for row in await list_assistant_shares(agent_id, owner_id)}


async def workflow_agent_shares(workflow: Workflow, owner: User, people: Sequence[str]) -> List[WorkflowAgentShare]:
    """Every Agent ``workflow`` uses, as its owner sees it, with who in ``people`` can't use each yet."""
    uses = _uses(workflow)

    async def one(agent_id: str) -> WorkflowAgentShare:
        base = {"agent_id": agent_id, "runs_in": agent_id == workflow.agent_id, "steps": uses[agent_id]}
        try:
            owned = await get_assistant(agent_id, owner.user_id)
            if owned is None:
                seen, _permission = await get_assistant_with_access_check(
                    assistant_id=agent_id, user_id=owner.user_id, user_email=owner.email
                )
                return WorkflowAgentShare(
                    **base,
                    name=(seen.name or None) if seen is not None else None,
                    emoji=getattr(seen, "emoji", None) if seen is not None else None,
                    can_share=False,
                    reason="not_yours" if seen is not None else "unavailable",
                )
            if is_hidden_agent(owned):
                return WorkflowAgentShare(
                    **base,
                    name=owned.name or None,
                    emoji=owned.emoji,
                    can_share=False,
                    reason="personal" if is_personal_assistant(owned) else "project",
                )
            shares, exposed = await asyncio.gather(
                _share_rows(agent_id, owner.user_id), skills_exposed_by_sharing(owned)
            )
            return WorkflowAgentShare(
                **base,
                name=owned.name or None,
                emoji=owned.emoji,
                can_share=True,
                visibility=owned.visibility,
                missing=missing_people(owned.visibility, shares, people),
                skills=sorted({skill.label for skill in exposed}),
            )
        except Exception:  # noqa: BLE001 - an Agent that can't be read is listed, not an error page
            logger.warning("Workflow share: Agent lookup failed", exc_info=True)
            return WorkflowAgentShare(**base, can_share=False, reason="unavailable")

    return list(await asyncio.gather(*(one(agent_id) for agent_id in uses)))


class AgentShareRefused(ValueError):
    """An Agent id the request can't share: not the workflow's, or not the owner's. Routes answer 422."""


async def share_workflow_agents(
    workflow: Workflow, owner: User, agent_ids: Sequence[str], people: Sequence[str]
) -> int:
    """Share each of ``agent_ids`` at Can use with whoever in ``people`` can't use it yet.

    Every id must be one the workflow uses and the owner owns (not a project's harness), or nothing
    is written. Returns how many Agents gained someone.
    """
    wanted = list(dict.fromkeys(agent_ids))
    uses = set(workflow.agent_ids)
    stray = [agent_id for agent_id in wanted if agent_id not in uses]
    if stray:
        raise AgentShareRefused("This workflow doesn't use that Agent")
    owned = await asyncio.gather(*(get_assistant(agent_id, owner.user_id) for agent_id in wanted))
    if any(agent is None or is_hidden_agent(agent) for agent in owned):
        raise AgentShareRefused("You can share only Agents you own")

    async def one(agent) -> bool:
        shares = await _share_rows(agent.assistant_id, owner.user_id)
        missing = missing_people(agent.visibility, shares, people)
        if not missing:
            return False
        if agent.visibility == "PRIVATE":
            # A viewer row grants nothing on a PRIVATE Agent; the Agent's own dialog widens it too.
            await update_assistant(assistant_id=agent.assistant_id, owner_id=owner.user_id, visibility="SHARED")
        new_rows = [email for email in missing if email not in shares]
        if new_rows and not await share_assistant(agent.assistant_id, owner.user_id, new_rows, "viewer"):
            raise RuntimeError("Agent share write failed")
        return True

    changed = sum(await asyncio.gather(*(one(agent) for agent in owned)))
    logger.info(
        "Shared a workflow's Agents",
        extra={"event": "workflow_agents_shared", "agents": len(wanted), "changed": changed, "people": len(people)},
    )
    return changed


__all__ = [
    "AgentShareRefused",
    "WorkflowAgentShare",
    "missing_people",
    "share_workflow_agents",
    "workflow_agent_shares",
]
