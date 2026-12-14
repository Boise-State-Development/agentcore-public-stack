"""The server's half of the data-handling notice: no turn runs on a
``provider_review`` model for a user who has not confirmed its current notice.

The SPA asks when a user chooses such a model in the picker or as their
default. That leaves every path where nobody opens the picker: an Agent or a
Shared Project bound to the model, an ``@``-mention, a scheduled run, the
terminal and iOS clients, and the API-key routes. Each of those reaches the
model through a turn or a call that resolves a catalog row, so this one check,
run where the row is already in hand, covers them all.

Cost: a standard model returns before any I/O, so no ordinary turn pays
anything. A ``provider_review`` turn pays one ``GetItem`` on the user's
``MODEL_NOTICES`` item before the first token. A read that fails is treated as
unconfirmed (the notice is asked again), because wrongly asking costs a click
and wrongly not asking costs the disclosure.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Dict, Optional

from apis.shared.models.data_handling import DataHandling

from .repository import ModelNoticeRepository, get_model_notice_repository

if TYPE_CHECKING:
    from apis.shared.models.models import ManagedModel

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelNoticeRequired:
    """The notice a user must confirm before this model runs for them."""

    model_id: str
    model_name: str
    notice_text: str
    notice_digest: Optional[str]

    def metadata(self) -> Dict[str, Any]:
        """The ``stream_error`` metadata the SPA opens its dialog from."""
        return {
            "error_kind": "model_notice_required",
            "model_id": self.model_id,
            "model_name": self.model_name,
            "notice_text": self.notice_text,
            "notice_digest": self.notice_digest,
        }


async def unconfirmed_model_notice(
    user_id: Optional[str],
    model: Optional["ManagedModel"],
    *,
    repository: Optional[ModelNoticeRepository] = None,
) -> Optional[ModelNoticeRequired]:
    """The notice ``user_id`` still has to confirm for ``model``, or ``None``.

    ``None`` for a standard model, an unknown one, and a server with no
    user-settings table (a local stack could never store the confirmation).
    """
    # Duck-typed: a row without the field reads as standard, like one written
    # before data handling existed.
    if getattr(model, "effective_data_handling", None) != DataHandling.PROVIDER_REVIEW:
        return None
    repo = repository or get_model_notice_repository()
    if not repo.enabled or not user_id:
        return None
    required = ModelNoticeRequired(
        model_id=model.model_id,
        model_name=model.model_name or model.model_id,
        notice_text=model.data_handling_notice_text or "",
        notice_digest=model.data_handling_notice_digest,
    )
    try:
        acknowledgements = await repo.get(user_id)
    except Exception:
        logger.warning("Model-notice confirmations unreadable; asking again", exc_info=True)
        return required
    entry = acknowledgements.get(model.model_id)
    if entry is not None and entry.notice_digest == required.notice_digest:
        return None
    return required


def model_notice_message(required: ModelNoticeRequired, *, via_agent: bool = False) -> str:
    """The conversational refusal, in the assistant's voice. The SPA shows the
    notice itself in a dialog from the event's metadata; this text has to stand
    on its own for the terminal and iOS clients, which only render the message."""
    lead = (
        f"This conversation runs on **{required.model_name}**"
        if via_agent
        else f"**{required.model_name}** handles conversations differently"
    )
    quoted = "\n".join(f"> {line}" if line.strip() else ">" for line in required.notice_text.splitlines())
    return (
        f"{lead}, and you haven't confirmed its data-handling notice yet"
        " (or the notice has changed since you did):\n\n"
        f"{quoted}\n\n"
        "Confirm the notice, then send your message again: in the web app, use **Review notice**"
        f" below, or choose **{required.model_name}** in the model picker."
        " Nothing was sent to the model."
    )
