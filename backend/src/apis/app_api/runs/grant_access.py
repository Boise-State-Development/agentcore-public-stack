"""Turning scheduled runs on: finding or pinning the caller's headless grant.

Shared by ``/runs`` (Run now, *Enable scheduled runs*), the inbox respond and
task-card run routes, and personal-assistant setup (personal-assistants §4.4
step 5). No FastAPI here: a caller that has no grant to use gets
``GrantUnavailable``, which the routes answer as a 409 and setup answers by
saying scheduled runs aren't on yet.
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from apis.shared.auth.models import User
from apis.shared.harness import HeadlessGrant, HeadlessGrantService

NOT_ENABLED_FROM_THIS_CLIENT = (
    "Scheduled runs aren't turned on for your account. Turn them on in the web app's "
    "Schedules page, then try again here."
)

NO_GRANT_AND_NO_SESSION = (
    "No headless grant exists for this account and the current request carries no session to create one from."
)

_grant_service: Optional[HeadlessGrantService] = None


class GrantUnavailable(Exception):
    """The caller is authenticated but has no credential the platform may act headlessly with."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def get_headless_grant_service() -> HeadlessGrantService:
    """Lazy module singleton; tests monkeypatch this factory."""
    global _grant_service
    if _grant_service is None:
        _grant_service = HeadlessGrantService()
    return _grant_service


def get_grant_token_deps():
    """The BFF session repository and Cognito client a grant's token bookkeeping uses.

    The same singletons ``/auth/logout`` uses, so one process has one of each;
    tests monkeypatch this factory.
    """
    from apis.app_api.auth.bff.config import BFFAuthConfig
    from apis.app_api.auth.bff.routes import _get_cognito_client, _get_repository

    return _get_repository(BFFAuthConfig.from_env()), _get_cognito_client()


async def resolve_grant(request: Any, user: User) -> HeadlessGrant:
    """Create-on-enable: pin the live session's token, else use an existing grant.

    The BFF middleware attaches the caller's ``SessionRecord`` to
    ``request.state.bff_session``; when present, the grant is created or
    renewed from it (that session's ``created_at`` anchors the 30-day
    login-recency window — see ``apis.shared.harness.grants``). Without a
    session record (e.g. local SKIP_AUTH dev) an already-active grant still
    works; having neither raises ``GrantUnavailable``.

    Only a browser session ever becomes the grant's pin. The phone and the
    terminal (header-presented sessions, or a native row) use the active grant
    as it is, and get ``GrantUnavailable`` when there is none, so neither can
    enable unattended runs on its own token (``grant_tokens.may_pin``).
    """
    grants = get_headless_grant_service()
    from apis.app_api.auth.bff import grant_tokens

    session_record = getattr(request.state, "bff_session", None)
    from_header = bool(getattr(request.state, "bff_session_from_header", False))
    if session_record is not None and not grant_tokens.may_pin(session_record, from_header=from_header):
        # The phone or the terminal: use the grant as it is, never move it onto
        # this session (``grant_tokens.may_pin``). Only the web app turns
        # scheduled runs on, so with no active grant this refuses.
        grant = await grants.get_active_grant(user.user_id)
        if grant is None:
            raise GrantUnavailable(NOT_ENABLED_FROM_THIS_CLIENT)
        return grant
    if session_record is not None:
        # Re-pinning to this session also revokes the token the grant held
        # before, once no live session holds it (``grant_tokens``).
        from apis.shared.scheduled_prompts.grant_warning import grant_expiry_settled

        repository, cognito = get_grant_token_deps()
        grant = await grant_tokens.pin_grant(session_record, grants=grants, repository=repository, cognito=cognito)
        # A re-pin that clears the warning window settles "scheduled runs stop soon".
        await asyncio.to_thread(grant_expiry_settled, user.email, grant.ttl)
        return grant
    grant = await grants.get_active_grant(user.user_id)
    if grant is None:
        raise GrantUnavailable(NO_GRANT_AND_NO_SESSION)
    return grant


async def enable_grant_if_possible(request: Any, user: User) -> Optional[HeadlessGrant]:
    """``resolve_grant`` for a caller that carries on without a grant: ``None``, not an error.

    Setting up a personal assistant turns scheduled runs on the same way (its schedules
    are the point of it, personal-assistants §4.4 step 5): from a web session it pins or
    renews the grant; from the phone or the terminal it uses the active grant, and with
    none the setup still succeeds and says scheduled runs aren't on yet.
    """
    try:
        return await resolve_grant(request, user)
    except GrantUnavailable:
        return None
