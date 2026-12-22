"""OAuth provider models.

Providers are registered and administered through AWS Bedrock AgentCore
Identity — AgentCore owns `clientId`, `clientSecret`, endpoint config, and
the callback URL. Our DynamoDB record keeps the display metadata, scopes,
role gates, and cached pointers (ARN + callback URL) for convenience.
"""

import base64
import hashlib
import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from apis.shared.timestamps import utc_now_iso

logger = logging.getLogger(__name__)

# Inline-icon data URLs are persisted directly in the provider record so we
# don't have to stand up an S3 bucket / CDN just for connector icons. The
# 100KB cap (after base64 decode) keeps the DynamoDB item well under its
# 400KB limit and is generous for an icon — a tuned 64x64 PNG is < 10KB.
ICON_DATA_MAX_BYTES = 100 * 1024
_ICON_DATA_URL_RE = re.compile(
    r"^data:image/(png|jpeg|jpg|gif|webp|svg\+xml);base64,([A-Za-z0-9+/=]+)$"
)


def validate_icon_data(value: Optional[str]) -> Optional[str]:
    """Validate an inline icon data URL.

    Returns the value unchanged when valid, raises `ValueError` otherwise.
    `None` is allowed (no icon set). Empty string is preserved by the caller
    as a "clear the icon" signal — handled at the repository layer.
    """
    if value is None or value == "":
        return value
    match = _ICON_DATA_URL_RE.match(value)
    if not match:
        raise ValueError(
            "icon_data must be a base64 data URL of the form "
            "data:image/<png|jpeg|gif|webp|svg+xml>;base64,<...>"
        )
    try:
        decoded = base64.b64decode(match.group(2), validate=True)
    except Exception as err:
        raise ValueError(f"icon_data base64 payload is invalid: {err}")
    if len(decoded) > ICON_DATA_MAX_BYTES:
        raise ValueError(
            f"icon_data exceeds {ICON_DATA_MAX_BYTES // 1024}KB "
            f"(got {len(decoded) // 1024}KB)"
        )
    return value


# A Microsoft Entra tenant is named by its directory GUID or by one of its
# verified domains (`contoso.onmicrosoft.com`). AgentCore places the value in
# the authority URL, so anything else would only fail later, at consent time.
_TENANT_ID_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,126}[A-Za-z0-9])?$")


def normalize_tenant_id(value: Optional[str]) -> Optional[str]:
    """Strip and validate a Microsoft Entra tenant id.

    Surrounding whitespace is removed because a pasted value with a stray
    space names a different (nonexistent) tenant. `None` stays `None`; an
    empty or blank string becomes `""`, which callers treat as "unset" on
    create and "clear it" on update. Raises `ValueError` on anything that
    is not a GUID or domain-shaped name.
    """
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return ""
    if not _TENANT_ID_RE.match(cleaned):
        raise ValueError(
            "tenant_id must be a Microsoft Entra directory (tenant) ID or a "
            "verified domain such as contoso.onmicrosoft.com"
        )
    return cleaned


# How a custom provider's token endpoint wants the client credentials: in a
# Basic header (AgentCore's default) or in the request body. AgentCore picks
# this itself for its built-in vendors. `""` means unset.
ClientAuthenticationMethod = Literal["CLIENT_SECRET_BASIC", "CLIENT_SECRET_POST", ""]


class OAuthProviderType(str, Enum):
    """Supported OAuth provider types.

    `CANVAS` routes through AgentCore's `CustomOauth2` vendor but is kept
    as a distinct type so the admin UI can surface Canvas-specific guidance
    if/when we add a preset. Today the admin form treats it as Custom.

    Every other member except `CANVAS` and `CUSTOM` is a first-class
    AgentCore Identity vendor (per
    https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/identity-idps.html)
    — endpoints and provider-specific defaults are pre-configured by
    AgentCore, so admins only need to supply client credentials and scopes.

    The tenant-hosted identity providers (`OKTA`, `AUTH0`, `COGNITO`,
    `CYBERARK`, `FUSIONAUTH`, `ONELOGIN`, `PING`) are the exception: the
    vendor is built in but the tenant is yours, so AgentCore also needs the
    tenant's issuer and authorization/token endpoints. They travel in
    `authorization_server_metadata` (see `TENANT_PROVIDER_TYPES`).
    """

    GOOGLE = "google"
    MICROSOFT = "microsoft"
    GITHUB = "github"
    SLACK = "slack"
    SALESFORCE = "salesforce"
    ZOOM = "zoom"
    ATLASSIAN = "atlassian"
    LINKEDIN = "linkedin"
    X = "x"
    FACEBOOK = "facebook"
    YANDEX = "yandex"
    REDDIT = "reddit"
    TWITCH = "twitch"
    SPOTIFY = "spotify"
    DROPBOX = "dropbox"
    NOTION = "notion"
    HUBSPOT = "hubspot"
    OKTA = "okta"
    AUTH0 = "auth0"
    COGNITO = "cognito"
    CYBERARK = "cyberark"
    FUSIONAUTH = "fusionauth"
    ONELOGIN = "onelogin"
    PING = "ping"
    CANVAS = "canvas"
    CUSTOM = "custom"


# Built-in vendors whose endpoints belong to the customer's own tenant. Their
# `includedOauth2ProviderConfig` needs the keys below on top of the client
# credentials, carried in `authorization_server_metadata`.
TENANT_PROVIDER_TYPES = frozenset(
    {
        OAuthProviderType.OKTA,
        OAuthProviderType.AUTH0,
        OAuthProviderType.COGNITO,
        OAuthProviderType.CYBERARK,
        OAuthProviderType.FUSIONAUTH,
        OAuthProviderType.ONELOGIN,
        OAuthProviderType.PING,
    }
)
TENANT_METADATA_KEYS = ("issuer", "authorizationEndpoint", "tokenEndpoint")


def missing_tenant_metadata_keys(metadata: Optional[Dict[str, Any]]) -> List[str]:
    """Return the tenant endpoint keys absent (or blank) in `metadata`."""
    metadata = metadata or {}
    return [
        key
        for key in TENANT_METADATA_KEYS
        if not (isinstance(metadata.get(key), str) and metadata[key].strip())
    ]


def compute_scopes_hash(scopes: List[str]) -> str:
    """Return a short, order-independent hash of `scopes` for change detection."""
    sorted_scopes = sorted(scopes)
    scopes_str = ",".join(sorted_scopes)
    return hashlib.sha256(scopes_str.encode()).hexdigest()[:16]


@dataclass
class OAuthProvider:
    """OAuth provider record stored in DynamoDB.

    AgentCore-owned fields (`credential_provider_arn`, `callback_url`) are
    populated after a successful registration and kept in sync on update.
    They are cached for admin UX — the source of truth lives in AgentCore.
    """

    provider_id: str
    display_name: str
    provider_type: OAuthProviderType
    scopes: List[str]
    allowed_roles: List[str]  # AppRole IDs that can use this provider
    enabled: bool = True
    icon_name: str = "heroLink"
    # Optional admin-uploaded icon as a base64 data URL. When present,
    # frontends prefer this over `icon_name`. See `validate_icon_data`
    # for the accepted shape and size cap.
    icon_data: Optional[str] = None
    credential_provider_arn: Optional[str] = None
    callback_url: Optional[str] = None
    # Custom vendor only — mirrors AgentCore's Oauth2Discovery union.
    # Exactly one of these is populated when `provider_type` is CUSTOM or
    # CANVAS; both are None for Google/Microsoft/GitHub.
    oauth_discovery_url: Optional[str] = None
    authorization_server_metadata: Optional[Dict[str, Any]] = None
    # Microsoft vendor only — the Entra tenant AgentCore sends consent to.
    # Needed for a single-tenant app registration (the Entra default); None
    # leaves AgentCore's vendor default. Cached here because AgentCore's
    # update API needs the full config re-sent on every credential rotation.
    tenant_id: Optional[str] = None
    # Custom/Canvas only — AgentCore's `clientAuthenticationMethod`. None
    # leaves AgentCore's default (Basic). Cached for the same reason as
    # `tenant_id`: a rotation that omitted it would reset it to the default.
    client_authentication_method: Optional[str] = None
    # Vendor-specific OAuth parameters forwarded verbatim into AgentCore
    # Identity's `customParameters` at request time. The delivered vendors
    # don't add these on their own, so a Google connector must set
    # `access_type=offline` here (for Google to issue a refresh token) and
    # typically `prompt=consent` (so a refresh token is re-issued on
    # reconnect); other examples: `hd=mycorp.com` to restrict to a Workspace
    # domain. See the AgentCore Identity docs for each vendor's requirement.
    custom_parameters: Optional[Dict[str, str]] = None
    # Maps this connector to a file-source adapter (e.g. "google-drive"),
    # making it selectable as a file source in the assistant editor. The
    # value is an adapter key from the backend adapter registry; admins set
    # it via a dropdown. None means the connector is not a file source.
    # Adapter existence / provider-type compatibility is validated in the
    # admin route — `apis.shared` cannot import the app_api registry.
    file_source_adapter_id: Optional[str] = None
    # Maps this connector to an export-target adapter (e.g. "google-drive"),
    # making it a destination users can save conversations to. Mirrors
    # `file_source_adapter_id` but for the write direction; the value is an
    # adapter key from the export-target registry. None means the connector
    # is not an export target. A single connector may be both a file source
    # and an export target (e.g. a combined-scope Drive connector). Validated
    # in the admin route for the same reason as above.
    export_target_adapter_id: Optional[str] = None
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    @property
    def scopes_hash(self) -> str:
        return compute_scopes_hash(self.scopes)

    def to_dynamo_item(self) -> Dict[str, Any]:
        return {
            "PK": f"PROVIDER#{self.provider_id}",
            "SK": "CONFIG",
            "GSI1PK": f"ENABLED#{str(self.enabled).lower()}",
            "GSI1SK": f"PROVIDER#{self.provider_id}",
            "providerId": self.provider_id,
            "displayName": self.display_name,
            "providerType": self.provider_type.value,
            "scopes": self.scopes,
            "scopesHash": self.scopes_hash,
            "allowedRoles": self.allowed_roles,
            "enabled": self.enabled,
            "iconName": self.icon_name,
            "iconData": self.icon_data,
            "credentialProviderArn": self.credential_provider_arn,
            "callbackUrl": self.callback_url,
            "oauthDiscoveryUrl": self.oauth_discovery_url,
            "authorizationServerMetadata": self.authorization_server_metadata,
            "tenantId": self.tenant_id,
            "clientAuthenticationMethod": self.client_authentication_method,
            "customParameters": self.custom_parameters,
            "fileSourceAdapterId": self.file_source_adapter_id,
            "exportTargetAdapterId": self.export_target_adapter_id,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }

    @classmethod
    def from_dynamo_item(cls, item: Dict[str, Any]) -> "OAuthProvider":
        return cls(
            provider_id=item["providerId"],
            display_name=item["displayName"],
            provider_type=OAuthProviderType(item["providerType"]),
            scopes=item.get("scopes", []),
            allowed_roles=item.get("allowedRoles", []),
            enabled=item.get("enabled", True),
            icon_name=item.get("iconName", "heroLink"),
            icon_data=item.get("iconData"),
            credential_provider_arn=item.get("credentialProviderArn"),
            callback_url=item.get("callbackUrl"),
            oauth_discovery_url=item.get("oauthDiscoveryUrl"),
            authorization_server_metadata=item.get("authorizationServerMetadata"),
            tenant_id=item.get("tenantId"),
            client_authentication_method=item.get("clientAuthenticationMethod"),
            custom_parameters=item.get("customParameters"),
            file_source_adapter_id=item.get("fileSourceAdapterId"),
            export_target_adapter_id=item.get("exportTargetAdapterId"),
            created_at=item.get("createdAt", utc_now_iso()),
            updated_at=item.get("updatedAt", utc_now_iso()),
        )


# =============================================================================
# Pydantic request/response models
# =============================================================================


def _strip_credential(value: Any) -> Any:
    """Trim whitespace a paste picks up around a client ID or secret.

    Neither value ever legitimately starts or ends with whitespace. Stored as
    pasted, a trailing space or newline makes the provider reject AgentCore's
    token exchange, which surfaces only as an unexplained
    ``CompleteResourceTokenAuth`` ValidationException after the user has
    already authorized.
    """
    return value.strip() if isinstance(value, str) else value


CUSTOM_PROVIDER_TYPES = {OAuthProviderType.CUSTOM, OAuthProviderType.CANVAS}


class OAuthProviderCreate(BaseModel):
    """Request model for creating an OAuth provider.

    `client_id` and `client_secret` are forwarded to AgentCore Identity and
    are never persisted in our DynamoDB table. For Custom/Canvas providers
    the caller must supply exactly one of `oauth_discovery_url` or
    `authorization_server_metadata`.
    """

    provider_id: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-z0-9-]+$")
    display_name: str = Field(..., min_length=1, max_length=128)
    provider_type: OAuthProviderType
    client_id: str = Field(..., min_length=1)
    client_secret: str = Field(..., min_length=1)
    scopes: List[str] = Field(default_factory=list)
    allowed_roles: List[str] = Field(default_factory=list)
    enabled: bool = True
    icon_name: str = "heroLink"
    icon_data: Optional[str] = None
    oauth_discovery_url: Optional[str] = None
    authorization_server_metadata: Optional[Dict[str, Any]] = None
    # Microsoft only: the Entra directory (tenant) ID or verified domain.
    tenant_id: Optional[str] = None
    # Custom/Canvas only; unset leaves AgentCore's default (Basic).
    client_authentication_method: Optional[ClientAuthenticationMethod] = None
    custom_parameters: Optional[Dict[str, str]] = None
    # Adapter key that makes this connector a file source. Validated against
    # the adapter registry in the admin route.
    file_source_adapter_id: Optional[str] = None
    # Adapter key that makes this connector an export target (a destination
    # users can save conversations to). Validated against the export-target
    # registry in the admin route.
    export_target_adapter_id: Optional[str] = None

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "provider_id": "google-workspace",
            "display_name": "Google Workspace",
            "provider_type": "google",
            "client_id": "your-client-id.apps.googleusercontent.com",
            "client_secret": "your-client-secret",
            "scopes": ["openid", "email", "profile"],
            "allowed_roles": ["admin", "user"],
            "enabled": True,
            "icon_name": "heroCloud",
        }
    })

    _strip_credentials = field_validator("client_id", "client_secret", mode="before")(
        _strip_credential
    )

    @model_validator(mode="after")
    def _validate_discovery(self) -> "OAuthProviderCreate":
        if self.provider_type in CUSTOM_PROVIDER_TYPES:
            if bool(self.oauth_discovery_url) == bool(self.authorization_server_metadata):
                raise ValueError(
                    "Custom providers require exactly one of "
                    "oauth_discovery_url or authorization_server_metadata"
                )
        elif self.provider_type in TENANT_PROVIDER_TYPES:
            if self.oauth_discovery_url:
                raise ValueError(
                    f"provider_type={self.provider_type.value} takes its tenant "
                    "endpoints in authorization_server_metadata, not a discovery URL"
                )
            missing = missing_tenant_metadata_keys(self.authorization_server_metadata)
            if missing:
                raise ValueError(
                    f"provider_type={self.provider_type.value} requires "
                    f"authorization_server_metadata with: {', '.join(missing)}"
                )
        elif self.oauth_discovery_url or self.authorization_server_metadata:
            raise ValueError(
                f"Discovery config is only valid for custom/canvas providers; "
                f"provider_type={self.provider_type.value} does not accept it"
            )
        self.tenant_id = normalize_tenant_id(self.tenant_id) or None
        if self.tenant_id and self.provider_type != OAuthProviderType.MICROSOFT:
            raise ValueError(
                f"tenant_id is only valid for microsoft providers; "
                f"provider_type={self.provider_type.value} does not accept it"
            )
        self.client_authentication_method = self.client_authentication_method or None
        if self.client_authentication_method and self.provider_type not in CUSTOM_PROVIDER_TYPES:
            raise ValueError(
                f"client_authentication_method is only valid for custom/canvas providers; "
                f"provider_type={self.provider_type.value} does not accept it"
            )
        self.icon_data = validate_icon_data(self.icon_data)
        return self


class OAuthProviderUpdate(BaseModel):
    """Request model for updating an OAuth provider.

    Credential rotation requires both `client_id` and `client_secret`
    because AgentCore's update API demands the full config and does not
    echo back the stored secret. Partial edits to metadata (display name,
    scopes, roles, icon, enabled) are allowed without touching credentials.
    """

    display_name: Optional[str] = Field(None, min_length=1, max_length=128)
    client_id: Optional[str] = None
    client_secret: Optional[str] = None
    scopes: Optional[List[str]] = None
    allowed_roles: Optional[List[str]] = None
    enabled: Optional[bool] = None
    icon_name: Optional[str] = None
    # `""` clears any uploaded icon (falls back to `icon_name`); `None`
    # leaves the existing value alone. Validated for shape and size cap.
    icon_data: Optional[str] = None
    oauth_discovery_url: Optional[str] = None
    authorization_server_metadata: Optional[Dict[str, Any]] = None
    # Microsoft only. `""` clears the tenant (back to AgentCore's vendor
    # default); `None` leaves it unchanged. Like discovery config, a real
    # change has to ride a credential rotation.
    tenant_id: Optional[str] = None
    # Custom/Canvas only. `""` goes back to AgentCore's default; `None` leaves
    # it unchanged. A real change has to ride a credential rotation.
    client_authentication_method: Optional[ClientAuthenticationMethod] = None
    custom_parameters: Optional[Dict[str, str]] = None
    # `""` clears the file-source mapping (the connector stops being a file
    # source); a populated adapter key sets it; `None` leaves it unchanged.
    file_source_adapter_id: Optional[str] = None
    # `""` clears the export-target mapping (the connector stops being an
    # export target); a populated adapter key sets it; `None` leaves it
    # unchanged.
    export_target_adapter_id: Optional[str] = None

    _strip_credentials = field_validator("client_id", "client_secret", mode="before")(
        _strip_credential
    )

    @model_validator(mode="after")
    def _validate_credential_pair(self) -> "OAuthProviderUpdate":
        if bool(self.client_id) != bool(self.client_secret):
            raise ValueError(
                "client_id and client_secret must be provided together for rotation"
            )
        if self.oauth_discovery_url and self.authorization_server_metadata:
            raise ValueError(
                "oauth_discovery_url and authorization_server_metadata are mutually exclusive"
            )
        self.tenant_id = normalize_tenant_id(self.tenant_id)
        if self.icon_data is not None:
            self.icon_data = validate_icon_data(self.icon_data)
        return self


class OAuthProviderResponse(BaseModel):
    """Response model for an OAuth provider."""

    provider_id: str
    display_name: str
    provider_type: OAuthProviderType
    scopes: List[str]
    allowed_roles: List[str]
    enabled: bool
    icon_name: str
    icon_data: Optional[str] = None
    credential_provider_arn: Optional[str] = None
    callback_url: Optional[str] = None
    oauth_discovery_url: Optional[str] = None
    authorization_server_metadata: Optional[Dict[str, Any]] = None
    tenant_id: Optional[str] = None
    client_authentication_method: Optional[str] = None
    custom_parameters: Optional[Dict[str, str]] = None
    file_source_adapter_id: Optional[str] = None
    export_target_adapter_id: Optional[str] = None
    created_at: str
    updated_at: str

    @classmethod
    def from_provider(cls, provider: OAuthProvider) -> "OAuthProviderResponse":
        return cls(
            provider_id=provider.provider_id,
            display_name=provider.display_name,
            provider_type=provider.provider_type,
            scopes=provider.scopes,
            allowed_roles=provider.allowed_roles,
            enabled=provider.enabled,
            icon_name=provider.icon_name,
            icon_data=provider.icon_data,
            credential_provider_arn=provider.credential_provider_arn,
            callback_url=provider.callback_url,
            oauth_discovery_url=provider.oauth_discovery_url,
            authorization_server_metadata=provider.authorization_server_metadata,
            tenant_id=provider.tenant_id,
            client_authentication_method=provider.client_authentication_method,
            custom_parameters=provider.custom_parameters,
            file_source_adapter_id=provider.file_source_adapter_id,
            export_target_adapter_id=provider.export_target_adapter_id,
            created_at=provider.created_at,
            updated_at=provider.updated_at,
        )


class OAuthProviderListResponse(BaseModel):
    providers: List[OAuthProviderResponse]
    total: int


class OAuthRequiredEvent(BaseModel):
    """SSE event signalling that a tool needs user consent before it can run.

    Emitted mid-turn when `OAuthConsentHook` raises a Strands interrupt: the
    agent's tool call is paused (its in-flight state is held in
    `_interrupt_state`), the frontend receives this event, opens the
    consent popup at `authorizationUrl`, and on completion POSTs an
    interrupt response carrying `interruptId` back to `/invocations`. The
    backend resumes the same turn — no retype, no replay.

    `interruptId` is omitted for the *pre-flight* flavor, emitted when an
    OAuth-gated MCP server refused `tools/list` and the tool never made it
    into the registry (see `ExternalMCPIntegration._recover_oauth_preflight`).
    There is no paused turn to resume in that case — the turn ran to
    completion without the tool — so the frontend must show the Connect
    affordance without auto-resuming. Sending a synthetic id instead would
    be worse than omitting it: the resume guard in
    `inference_api/chat/routes.py` rejects unknown ids with a 400, so the
    user would complete consent and then be shown an error. The SPA already
    guards its resume call on `request.interruptId` being present, and
    dedupes concurrent prompts by `providerId`.
    """

    model_config = ConfigDict(populate_by_name=True)

    type: str = "oauth_required"
    provider_id: str = Field(..., alias="providerId")
    authorization_url: str = Field(..., alias="authorizationUrl")
    interrupt_id: Optional[str] = Field(None, alias="interruptId")

    def to_sse_format(self) -> str:
        import json
        return (
            f"event: oauth_required\n"
            f"data: {json.dumps(self.model_dump(by_alias=True, exclude_none=True))}\n\n"
        )
