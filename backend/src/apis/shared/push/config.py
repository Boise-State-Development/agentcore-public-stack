"""The deployment's APNs settings (docs/specs/push-notifications.md §3.2).

All three are deployment configuration, never in the tree: CDK forwards the
GitHub environment variables ``CDK_APNS_TEAM_ID``, ``CDK_APNS_KEY_ID`` and
``CDK_APNS_BUNDLE_ID`` as ``APNS_*``. Any one empty means no iOS push, the
way an empty ``NATIVE_AUTH_REDIRECT_URIS`` means no native sign-in. The
signing key itself is a Secrets Manager secret only the sender reads
(``APNS_SIGNING_KEY_SECRET_ARN``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

from apis.shared.feature_flags import push_notifications_enabled


@dataclass(frozen=True)
class ApnsSettings:
    team_id: str
    key_id: str
    bundle_id: str


def apns_settings() -> Optional[ApnsSettings]:
    """The configured settings, or ``None`` when any of the three is empty."""
    team_id = os.environ.get("APNS_TEAM_ID", "").strip()
    key_id = os.environ.get("APNS_KEY_ID", "").strip()
    bundle_id = os.environ.get("APNS_BUNDLE_ID", "").strip()
    if not (team_id and key_id and bundle_id):
        return None
    return ApnsSettings(team_id=team_id, key_id=key_id, bundle_id=bundle_id)


def ios_push_available() -> bool:
    """What ``GET /auth/devices/current/push`` answers as ``available``."""
    return push_notifications_enabled() and apns_settings() is not None
