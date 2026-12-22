"""Where a native app's connector consent returns (docs/specs/native-app-auth.md D9).

AgentCore Identity refuses an app's own URL scheme as a consent's return
URL: a reverse-DNS scheme such as ``edu.example.agentcore`` fails its
``\\w+:(\\/?\\/?)[^\\s]+`` pattern, and a dot-free one is answered "Invalid
CallbackUrl". It accepts an ``https`` URL on the deployment's own origin, so
the app sends one of these:

    https://<web origin><prefix>/connectors/native-callback/<scheme>

and app-api forwards AgentCore's redirect from there to
``<scheme>://oauth-complete?<the same query>``, which the app's
``ASWebAuthenticationSession`` catches.

Only a scheme of a custom-scheme entry in ``NATIVE_AUTH_REDIRECT_URIS`` is
ever forwarded to, so the forward can't be pointed at another app or site,
and a deployment that doesn't let its app sign in forwards nothing. What
the query carries is AgentCore's ``session_id`` (and ``error`` on a declined
consent), never the provider's authorization code, and the ``session_id`` is
redeemed only by ``POST /connectors/complete-consent`` for the user who
started the flow.
"""

import os
from urllib.parse import urlparse

#: The forward's path under app-api, with the scheme as its last segment.
NATIVE_CALLBACK_PATH = "/connectors/native-callback"

#: The host of the app URL the forward lands on.
APP_CALLBACK_HOST = "oauth-complete"


def allowed_native_callback_schemes() -> frozenset[str]:
    """Custom URL schemes a native app may finish a connector's consent on.

    Derived from ``NATIVE_AUTH_REDIRECT_URIS``, the deployment's allowlist of
    native sign-in redirects, so a deployment that allows its app to sign in
    also allows it to finish a consent, and one that doesn't allows neither.
    Only custom schemes count: an ``http(s)`` entry (the local loopback
    readout's) names no app. Read at call time so tests can monkeypatch it.
    """
    raw = os.environ.get("NATIVE_AUTH_REDIRECT_URIS", "")
    schemes = set()
    for entry in raw.split(","):
        try:
            scheme = urlparse(entry.strip()).scheme.lower()
        except ValueError:
            continue
        if scheme and scheme not in ("http", "https"):
            schemes.add(scheme)
    return frozenset(schemes)


def native_callback_scheme(path: str, prefix: str = "") -> str | None:
    """The allowlisted scheme ``path`` forwards to, or ``None``.

    ``path`` must be exactly ``<prefix>/connectors/native-callback/<scheme>``,
    where ``prefix`` is what the proxy in front of app-api strips (``/api``
    behind CloudFront, empty on a bare ALB or locally).
    """
    expected = f"{prefix}{NATIVE_CALLBACK_PATH}/"
    if not path.startswith(expected):
        return None
    scheme = path[len(expected) :]
    if scheme not in allowed_native_callback_schemes():
        return None
    return scheme


def app_callback_url(scheme: str, query: str) -> str:
    """The app URL a forward lands on, carrying AgentCore's query unchanged."""
    url = f"{scheme}://{APP_CALLBACK_HOST}"
    return f"{url}?{query}" if query else url
