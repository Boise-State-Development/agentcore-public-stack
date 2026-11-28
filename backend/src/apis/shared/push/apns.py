"""A small APNs client: token-based auth over HTTP/2 (docs/specs/push-notifications.md §3.4).

- **Provider token.** An ES256 JWT (``kid`` = key id, ``iss`` = team id, ``iat``)
  signed with the deployment's ``.p8`` key. APNs accepts one for an hour and
  refuses a new one more often than every 20 minutes, so it is reused for 50
  minutes, and re-signed early only when APNs says it expired.
- **One HTTP/2 connection per host** per warm container: ``httpx`` with ``h2``.
  A device token belongs to one host, sandbox or production, which the phone
  reported when it registered.
- **Never logs a device token**, and keeps no response body beyond its reason.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Callable, Dict, Optional

import httpx
import jwt

from apis.shared.sessions_bff.models import APNS_PRODUCTION, APNS_SANDBOX

from .config import ApnsSettings
from .rules import ApnsRequest

logger = logging.getLogger(__name__)

APNS_HOSTS: Dict[str, str] = {
    APNS_SANDBOX: "https://api.sandbox.push.apple.com",
    APNS_PRODUCTION: "https://api.push.apple.com",
}

#: Reuse a provider token this long (APNs: valid for 60 minutes, re-sign at most every 20).
PROVIDER_TOKEN_LIFETIME_SECONDS = 50 * 60

#: Reasons that mean the device token is dead for this app: drop it from its pointer.
_DEAD_TOKEN_REASONS = frozenset({"BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic"})

#: Reasons that mean our provider token is stale: re-sign once and try again.
_STALE_PROVIDER_REASONS = frozenset({"ExpiredProviderToken", "InvalidProviderToken"})

_RETRY_DELAY_SECONDS = 1.0
_TIMEOUT = httpx.Timeout(10.0, connect=5.0)


@dataclass(frozen=True)
class ApnsResult:
    status: int
    reason: Optional[str] = None

    @property
    def delivered(self) -> bool:
        return self.status == 200

    @property
    def token_dead(self) -> bool:
        return self.status == 410 or self.reason in _DEAD_TOKEN_REASONS

    @property
    def retryable(self) -> bool:
        return self.status == 429 or self.status >= 500


class ProviderToken:
    """The signed JWT APNs authenticates us with, cached for its useful life."""

    def __init__(self, settings: ApnsSettings, signing_key: str, *, clock: Callable[[], float] = time.time):
        self._settings = settings
        self._signing_key = signing_key
        self._clock = clock
        self._token: Optional[str] = None
        self._issued_at = 0.0

    def get(self) -> str:
        now = self._clock()
        if self._token is None or now - self._issued_at >= PROVIDER_TOKEN_LIFETIME_SECONDS:
            self._issued_at = now
            self._token = jwt.encode(
                {"iss": self._settings.team_id, "iat": int(now)},
                self._signing_key,
                algorithm="ES256",
                headers={"kid": self._settings.key_id},
            )
        return self._token

    def invalidate(self) -> None:
        self._token = None


class ApnsClient:
    """Sends one notification to one device token. Reuse it: it holds the connections."""

    def __init__(
        self,
        settings: ApnsSettings,
        signing_key: str,
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        clock: Callable[[], float] = time.time,
        retry_delay: float = _RETRY_DELAY_SECONDS,
    ):
        self._provider = ProviderToken(settings, signing_key, clock=clock)
        self._transport = transport
        self._retry_delay = retry_delay
        self._clients: Dict[str, httpx.AsyncClient] = {}

    def _client(self, environment: str) -> httpx.AsyncClient:
        client = self._clients.get(environment)
        if client is None:
            if self._transport is not None:
                client = httpx.AsyncClient(base_url=APNS_HOSTS[environment], transport=self._transport, timeout=_TIMEOUT)
            else:
                client = httpx.AsyncClient(base_url=APNS_HOSTS[environment], http2=True, timeout=_TIMEOUT)
            self._clients[environment] = client
        return client

    async def send(self, device_token: str, environment: str, request: ApnsRequest) -> ApnsResult:
        """POST the notification. Retries once on a throttle, a server error or a stale provider token."""
        if environment not in APNS_HOSTS:
            return ApnsResult(status=0, reason="UnknownEnvironment")
        result = await self._post(device_token, environment, request)
        if result.reason in _STALE_PROVIDER_REASONS:
            self._provider.invalidate()
            return await self._post(device_token, environment, request)
        if result.retryable:
            await asyncio.sleep(self._retry_delay)
            return await self._post(device_token, environment, request)
        return result

    async def _post(self, device_token: str, environment: str, request: ApnsRequest) -> ApnsResult:
        headers = {**request.headers, "authorization": f"bearer {self._provider.get()}"}
        try:
            response = await self._client(environment).post(
                f"/3/device/{device_token}", json=request.body, headers=headers
            )
        except httpx.HTTPError as exc:
            logger.warning("APNs request failed: %s", type(exc).__name__)
            return ApnsResult(status=503, reason=type(exc).__name__)
        if response.status_code == 200:
            return ApnsResult(status=200)
        reason: Optional[str] = None
        try:
            body = response.json()
            if isinstance(body, dict) and isinstance(body.get("reason"), str):
                reason = body["reason"]
        except ValueError:
            pass
        return ApnsResult(status=response.status_code, reason=reason)

    async def aclose(self) -> None:
        for client in self._clients.values():
            await client.aclose()
        self._clients.clear()
