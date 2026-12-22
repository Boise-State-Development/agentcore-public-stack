/**
 * Tool category enum
 */
export type ToolCategory =
  | 'search'
  | 'data'
  | 'visualization'
  | 'document'
  | 'code'
  | 'browser'
  | 'utility'
  | 'research'
  | 'finance'
  | 'gateway'
  | 'custom';

/**
 * Tool protocol enum
 */
export type ToolProtocol = 'local' | 'aws_sdk' | 'mcp' | 'mcp_external' | 'a2a';

/**
 * MCP transport type
 */
export type MCPTransport = 'streamable-http' | 'sse' | 'stdio';

/**
 * MCP authentication type
 */
export type MCPAuthType = 'none' | 'aws-iam' | 'api-key' | 'bearer-token' | 'oauth2';

/**
 * A2A authentication type
 */
export type A2AAuthType = 'none' | 'aws-iam' | 'agentcore' | 'api-key';

/**
 * AgentCore Gateway target listing mode. DYNAMIC disables OAuth, semantic
 * search and per-tool flags.
 */
export type GatewayListingMode = 'default' | 'dynamic';

/**
 * How the Gateway authenticates outbound to a target's MCP endpoint.
 */
export type GatewayCredentialType = 'none' | 'gateway_iam_role' | 'oauth' | 'api_key';

/**
 * OAuth grant on an OAUTH-credentialed Gateway target. Only
 * `client_credentials` can be saved; the others only appear on rows saved
 * before #454.
 */
export type GatewayOAuthGrantType =
  | 'authorization_code'
  | 'client_credentials'
  | 'token_exchange';

/**
 * Tool status enum
 */
export type ToolStatus = 'active' | 'deprecated' | 'disabled' | 'coming_soon';

/**
 * A single tool exposed by an MCP server, with per-tool flags.
 */
export interface MCPToolEntry {
  name: string;
  needsApproval: boolean;
  /** Pinned into every turn for users whose roles grant this server (§2.3). */
  alwaysOn?: boolean;
  /** An admin vouches it only reads (personal-assistants §6.4); a loop check must be. */
  readOnly?: boolean;
  /** It changes something outside the conversation (proactive-trust §7.1). Never both. */
  writes?: boolean;
  description?: string | null;
}

/**
 * MCP server configuration for external MCP tools.
 */
export interface MCPServerConfig {
  serverUrl: string;
  transport: MCPTransport;
  authType: MCPAuthType;
  awsRegion?: string | null;
  apiKeyHeader?: string | null;
  secretArn?: string | null;
  /**
   * Static headers sent on every request to the server, e.g.
   * `{ 'X-MCP-Toolsets': 'issues,context' }`. Stored and shown in plain text,
   * so never secrets (those go in `secretArn`). The backend refuses names the
   * transport or its auth owns (Authorization, Cookie, Host, Mcp-Session-Id…).
   */
  customHeaders?: Record<string, string>;
  tools: MCPToolEntry[];
  healthCheckEnabled: boolean;
  healthCheckIntervalSeconds: number;
  /**
   * MCP form elicitation (docs/specs/mcp-elicitation.md §6): tell this server
   * the client can show a form partway through a tool call. Only takes effect
   * while the backend's MCP_ELICITATION_ENABLED is on, and only on 2026-07-28
   * connections. Absent on rows saved before it existed; reads as `false`.
   */
  elicitationEnabled?: boolean;
}

/** Mirrors `MAX_CUSTOM_HEADERS` in `apis/shared/tools/models.py`. */
export const MAX_CUSTOM_HEADERS = 10;

/** RFC 9110 field-name token — the same pattern the backend validates. */
export const HEADER_NAME_PATTERN = /^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$/;

/**
 * Header names the backend refuses as custom headers, because the MCP
 * transport or its auth already sets them. Mirrors
 * `RESERVED_CUSTOM_HEADER_NAMES` / `_PREFIXES`; the backend is the gate, this
 * only flags the row before save.
 */
const RESERVED_HEADER_NAMES = new Set([
  'accept',
  'authorization',
  'connection',
  'content-length',
  'content-type',
  'cookie',
  'host',
  'mcp-protocol-version',
  'mcp-session-id',
  'proxy-authorization',
  'transfer-encoding',
]);

export function isReservedHeaderName(name: string): boolean {
  const lowered = name.trim().toLowerCase();
  return RESERVED_HEADER_NAMES.has(lowered) || lowered.startsWith('x-amz-');
}

/**
 * A2A agent configuration for agent-to-agent tools.
 */
export interface A2AAgentConfig {
  agentUrl: string;
  agentId?: string | null;
  authType: A2AAuthType;
  awsRegion?: string | null;
  secretArn?: string | null;
  capabilities: string[];
  timeoutSeconds: number;
  maxRetries: number;
}

/**
 * Gateway target configuration for protocol='mcp' tools. Mirrors the Python
 * MCPGatewayConfig. `targetId`/`gatewayArn` are AWS-assigned (present on
 * responses, omitted on create/update requests).
 */
export interface MCPGatewayConfig {
  targetName: string;
  /** Empty for a built-in connector target (`connectorId` set). */
  endpointUrl: string;
  /**
   * Built-in AgentCore connector registered instead of an external server
   * (e.g. 'web-search'). The backend fixes the credential (gateway role),
   * listing mode, pinned version and tool list for it.
   */
  connectorId?: string | null;
  /** Pinned connector version; the backend fills its default when omitted. */
  connectorVersion?: string | null;
  /** Target-level domain allow list (web-search), hidden from the agent. */
  domainInclude?: string[];
  /** Target-level domain block list (web-search), hidden from the agent. */
  domainExclude?: string[];
  listingMode: GatewayListingMode;
  credentialType: GatewayCredentialType;
  credentialProviderArn?: string | null;
  awsService?: string | null;
  awsRegion?: string | null;
  /**
   * Name (or ARN) of the Lambda backing a GATEWAY_IAM_ROLE Function-URL target.
   * Lets the platform grant the gateway role InvokeFunctionUrl on exactly this
   * function at registration (no infra change). Same-account only.
   */
  lambdaFunctionName?: string | null;
  oauthScopes: string[];
  grantType: GatewayOAuthGrantType;
  customParameters?: Record<string, string> | null;
  tools: MCPToolEntry[];
  targetId?: string | null;
  gatewayArn?: string | null;
}

/**
 * Admin tool definition with role assignments.
 */
export interface AdminTool {
  toolId: string;
  displayName: string;
  description: string;
  category: ToolCategory;
  protocol: ToolProtocol;
  status: ToolStatus;
  /**
   * Shown to users wherever a non-`active` tool is surfaced: what to use
   * instead, and the date it stops working. Optional on the wire so an older
   * backend reads `undefined` and the surfaces say only that it is going away.
   */
  retirementNote?: string | null;
  retiresOn?: string | null;
  requiresOauthProvider: string | null;
  forwardAuthToken: boolean;
  tokenExchangeAudience?: string | null;
  isPublic: boolean;
  allowedAppRoles: string[];
  enabledByDefault: boolean;
  /**
   * Pinned into every turn for users whose roles grant it; the user cannot turn
   * it off. Optional on the wire so an older backend (which omits it) reads
   * `undefined` -> falsy, i.e. today's behaviour — see
   * docs/specs/admin-always-on-tools.md §10.1.
   */
  alwaysOn?: boolean;
  /** #625: the tool runs in voice mode. Optional on the wire; absent ⇒ off. */
  voiceAvailable?: boolean;
  createdAt: string;
  updatedAt: string;
  createdBy: string | null;
  updatedBy: string | null;
  // External tool configurations
  mcpConfig?: MCPServerConfig | null;
  a2aConfig?: A2AAgentConfig | null;
  mcpGatewayConfig?: MCPGatewayConfig | null;
}

/**
 * Response for listing admin tools.
 */
export interface AdminToolListResponse {
  tools: AdminTool[];
  total: number;
}

/**
 * Role assignment for a tool.
 */
export interface ToolRoleAssignment {
  roleId: string;
  displayName: string;
  grantType: 'direct' | 'inherited';
  inheritedFrom: string | null;
  enabled: boolean;
}

/**
 * Response for getting tool roles.
 */
export interface ToolRolesResponse {
  toolId: string;
  roles: ToolRoleAssignment[];
}

/**
 * Request for creating a new tool.
 */
export interface ToolCreateRequest {
  toolId: string;
  displayName: string;
  description: string;
  category?: ToolCategory;
  protocol?: ToolProtocol;
  status?: ToolStatus;
  retirementNote?: string | null;
  retiresOn?: string | null;
  requiresOauthProvider?: string | null;
  forwardAuthToken?: boolean;
  tokenExchangeAudience?: string | null;
  isPublic?: boolean;
  enabledByDefault?: boolean;
  alwaysOn?: boolean;
  voiceAvailable?: boolean;
  mcpConfig?: MCPServerConfig;
  a2aConfig?: A2AAgentConfig;
  mcpGatewayConfig?: MCPGatewayConfig;
}

/**
 * How a tool's enablement is presented in admin. The stored shape is still two
 * booleans (`enabledByDefault` + `alwaysOn`) for backward compatibility; this
 * is the derived three-way the form binds to, which is what makes the invalid
 * pair (`enabledByDefault: false` + `alwaysOn: true`) unreachable from the UI.
 * See docs/specs/admin-always-on-tools.md §2.2 — the enum becomes the stored
 * shape when §10.3's migration lands.
 */
export type ToolEnablement = 'user_choice' | 'default_on' | 'always_on';

/** Derive the form's three-way from the two stored booleans. */
export function toolEnablementOf(tool: {
  enabledByDefault?: boolean;
  alwaysOn?: boolean;
}): ToolEnablement {
  if (tool.alwaysOn) return 'always_on';
  return tool.enabledByDefault ? 'default_on' : 'user_choice';
}

/** Project the form's three-way back onto the two stored booleans. */
export function toolEnablementFlags(value: ToolEnablement): {
  enabledByDefault: boolean;
  alwaysOn: boolean;
} {
  return {
    enabledByDefault: value !== 'user_choice',
    alwaysOn: value === 'always_on',
  };
}

/**
 * Request for updating a tool.
 */
export interface ToolUpdateRequest {
  displayName?: string;
  description?: string;
  category?: ToolCategory;
  protocol?: ToolProtocol;
  status?: ToolStatus;
  retirementNote?: string | null;
  retiresOn?: string | null;
  requiresOauthProvider?: string | null;
  forwardAuthToken?: boolean;
  tokenExchangeAudience?: string | null;
  isPublic?: boolean;
  enabledByDefault?: boolean;
  alwaysOn?: boolean;
  voiceAvailable?: boolean;
  mcpConfig?: MCPServerConfig | null;
  a2aConfig?: A2AAgentConfig | null;
  mcpGatewayConfig?: MCPGatewayConfig | null;
}

/**
 * Request for setting tool roles.
 */
export interface SetToolRolesRequest {
  appRoleIds: string[];
}

/**
 * Request body for POST /api/admin/tools/discover.
 */
export interface MCPDiscoverRequest {
  serverUrl: string;
  /**
   * The server's `elicitationEnabled` setting, so discovery advertises form
   * elicitation exactly as the agent loop will and lists the tools a server
   * offers only to clients that can elicit (docs/specs/mcp-elicitation.md §6).
   * Takes effect only while the backend's MCP_ELICITATION_ENABLED is on.
   */
  elicitationEnabled?: boolean;
  transport: MCPTransport;
  authType: MCPAuthType;
  awsRegion?: string | null;
  apiKeyHeader?: string | null;
  secretArn?: string | null;
  /** Same static headers as `MCPServerConfig.customHeaders`, so discovery sees what the agent will. */
  customHeaders?: Record<string, string>;
  /**
   * When true, discovery is signed with the admin's own OIDC token (matching
   * the catalog `forwardAuthToken` flag) instead of SigV4 — for same-team MCP
   * servers that validate a forwarded JWT (Lambda Function URL AuthType=NONE).
   */
  forwardAuthToken?: boolean;
  /**
   * OAuth (3LO) provider id gating this server. When set, discovery connects
   * using the admin's own vaulted token for that provider (matching the catalog
   * `requiresOauthProvider` flag), injected as a bearer. Lets OAuth-gated
   * servers (e.g. the GitHub MCP server) be discovered. Mutually exclusive with
   * `forwardAuthToken`. Requires the `OAuth2CallbackUrl` request header so the
   * backend can resolve the admin's token.
   */
  requiresOauthProvider?: string | null;
  /**
   * Token-service applicationId (RFC 8693 `audience`) to exchange the user's
   * token for at request time. When set, the runtime trades the signed-in user's
   * Cognito access token for a token the target API already trusts and sends
   * that as the bearer, so an existing API needs no changes to serve agent
   * requests as the user.
   *
   * Mutually exclusive with `forwardAuthToken` and `requiresOauthProvider` —
   * there is only one Authorization header. Requires MCP auth type `none`.
   *
   * Note: discovery does NOT exchange. The exchange client lives in the agent
   * runtime, which `app_api` may not import (enforced import boundary), so
   * registration discovers the tool list unauthenticated. Fine for servers that
   * do not gate `tools/list`; a server that does will need its tools entered
   * manually until an exchange client exists in the shared layer.
   */
  tokenExchangeAudience?: string | null;
}

/**
 * A tool returned by MCP server discovery.
 */
export interface DiscoveredMCPTool {
  name: string;
  description?: string | null;
}

/**
 * Response from POST /api/admin/tools/discover.
 */
export interface MCPDiscoverResponse {
  tools: DiscoveredMCPTool[];
}

/**
 * Live health of the AgentCore Gateway target backing a protocol='mcp' tool,
 * from GET /api/admin/tools/{toolId}/gateway-status. The gateway connects to
 * and lists the target's tools asynchronously after registration, so a tool
 * can be 'active' yet unusable because its target FAILED to sync. `status` is
 * the gateway target status (CREATING / READY / FAILED / UPDATE_UNSUCCESSFUL /
 * MISSING); `statusReasons` explains an unhealthy target.
 */
export interface GatewayTargetStatus {
  targetId: string;
  status: string;
  statusReasons: string[];
  healthy: boolean;
}

/**
 * Form data model for creating/editing a tool.
 */
export interface ToolFormData {
  toolId: string;
  displayName: string;
  description: string;
  category: ToolCategory;
  protocol: ToolProtocol;
  status: ToolStatus;
  requiresOauthProvider: string | null;
  forwardAuthToken: boolean;
  tokenExchangeAudience?: string | null;
  isPublic: boolean;
  enabledByDefault: boolean;
  alwaysOn: boolean;
  // MCP configuration (for mcp_external protocol)
  mcpServerUrl?: string;
  mcpTransport?: MCPTransport;
  mcpAuthType?: MCPAuthType;
  mcpAwsRegion?: string;
  mcpApiKeyHeader?: string;
  mcpSecretArn?: string;
  mcpTools?: string;  // Comma-separated list
  mcpHealthCheckEnabled?: boolean;
  // A2A configuration (for a2a protocol)
  a2aAgentUrl?: string;
  a2aAgentId?: string;
  a2aAuthType?: A2AAuthType;
  a2aAwsRegion?: string;
  a2aSecretArn?: string;
  a2aCapabilities?: string;  // Comma-separated list
  a2aTimeoutSeconds?: number;
  a2aMaxRetries?: number;
}

/**
 * Available tool categories for dropdowns.
 */
export const TOOL_CATEGORIES: { value: ToolCategory; label: string }[] = [
  { value: 'search', label: 'Search' },
  { value: 'data', label: 'Data' },
  { value: 'visualization', label: 'Visualization' },
  { value: 'document', label: 'Document' },
  { value: 'code', label: 'Code' },
  { value: 'browser', label: 'Browser' },
  { value: 'utility', label: 'Utility' },
  { value: 'research', label: 'Research' },
  { value: 'finance', label: 'Finance' },
  { value: 'gateway', label: 'Gateway' },
  { value: 'custom', label: 'Custom' },
];

/**
 * Available tool protocols for dropdowns.
 */
export const TOOL_PROTOCOLS: { value: ToolProtocol; label: string; description?: string }[] = [
  { value: 'local', label: 'Local (Direct Function)', description: 'Tool implemented as a local function in the codebase' },
  { value: 'aws_sdk', label: 'AWS SDK (Bedrock)', description: 'AWS Bedrock built-in tools (Code Interpreter, Browser)' },
  { value: 'mcp', label: 'MCP Gateway (AgentCore)', description: 'MCP tools via AgentCore Gateway' },
  { value: 'mcp_external', label: 'MCP External Server', description: 'Connect to an externally deployed MCP server' },
  { value: 'a2a', label: 'Agent-to-Agent', description: 'Delegate tasks to another AI agent' },
];

/**
 * Available MCP transport types for dropdowns.
 */
export const MCP_TRANSPORTS: { value: MCPTransport; label: string }[] = [
  { value: 'streamable-http', label: 'Streamable HTTP' },
  { value: 'sse', label: 'Server-Sent Events (SSE)' },
  { value: 'stdio', label: 'Standard I/O (Local Only)' },
];

/**
 * Available MCP authentication types for dropdowns.
 */
export const MCP_AUTH_TYPES: { value: MCPAuthType; label: string; description?: string }[] = [
  { value: 'none', label: 'None', description: 'No authentication required' },
  { value: 'aws-iam', label: 'AWS IAM (SigV4)', description: 'AWS IAM authentication with SigV4 signing' },
  { value: 'api-key', label: 'API Key', description: 'API key in request header' },
  { value: 'bearer-token', label: 'Bearer Token', description: 'Bearer token authentication' },
  { value: 'oauth2', label: 'OAuth 2.0', description: 'OAuth 2.0 client credentials flow' },
];

/**
 * Available A2A authentication types for dropdowns.
 */
export const A2A_AUTH_TYPES: { value: A2AAuthType; label: string; description?: string }[] = [
  { value: 'none', label: 'None', description: 'No authentication required' },
  { value: 'aws-iam', label: 'AWS IAM (SigV4)', description: 'AWS IAM authentication with SigV4 signing' },
  { value: 'agentcore', label: 'AgentCore Runtime', description: 'AgentCore Runtime authentication' },
  { value: 'api-key', label: 'API Key', description: 'API key in request header' },
];

/**
 * What a protocol='mcp' tool registers on the Gateway: an external MCP server,
 * or a built-in AgentCore connector (the value is the connector id).
 */
export type GatewayTargetKind = 'server' | 'web-search';

/**
 * Catalog defaults the form fills in (only into empty fields) when an admin
 * picks AgentCore Web Search, so registering it is a target name and Save.
 */
/**
 * The Web Search connector version the backend pins when none is given
 * (`apis/shared/tools/gateway_connectors.py`). Display only: the backend owns
 * the real default.
 */
export const WEB_SEARCH_DEFAULT_VERSION = '1.3.0';

export const WEB_SEARCH_CONNECTOR_PRESET = {
  targetName: 'web-search',
  toolId: 'agentcore_web_search',
  displayName: 'Web Search',
  description: 'Search the web for current information. Returns snippets with source links and publication dates.',
  category: 'search',
} as const;

/** Split a free-text domain list (newlines, commas or spaces) into entries. */
export function parseDomainList(text: string | null | undefined): string[] {
  return (text ?? '')
    .split(/[\s,]+/)
    .map(d => d.trim())
    .filter(d => d.length > 0);
}

/**
 * Available Gateway target listing modes for dropdowns.
 */
export const GATEWAY_LISTING_MODES: { value: GatewayListingMode; label: string; description?: string }[] = [
  { value: 'default', label: 'Default', description: 'Static tool listing — required for OAuth and semantic search' },
  { value: 'dynamic', label: 'Dynamic', description: 'Resolve tools at call time — disables semantic search and per-tool flags' },
];

/**
 * Available Gateway outbound credential types for dropdowns.
 */
export const GATEWAY_CREDENTIAL_TYPES: { value: GatewayCredentialType; label: string; description?: string }[] = [
  { value: 'none', label: 'None (public endpoint)', description: 'No outbound credentials — the endpoint is publicly reachable' },
  { value: 'gateway_iam_role', label: 'Gateway IAM Role (SigV4)', description: 'The gateway signs with its execution role — requires the AWS service to sign for' },
  { value: 'oauth', label: 'OAuth (Client Credentials)', description: 'The Gateway authenticates as itself through an existing OAuth credential provider (by ARN)' },
  { value: 'api_key', label: 'API Key', description: 'Reference an existing API-key credential provider by ARN' },
];

/**
 * The only OAuth grant a Gateway target can be saved with (#454). Rows saved
 * earlier may still carry `authorization_code` or `token_exchange`; per-user
 * OAuth tools are registered as MCP External Servers instead.
 */
export const GATEWAY_SUPPORTED_OAUTH_GRANT_TYPE: GatewayOAuthGrantType = 'client_credentials';

/**
 * Available tool statuses for dropdowns.
 */
export const TOOL_STATUSES: { value: ToolStatus; label: string }[] = [
  { value: 'active', label: 'Active' },
  { value: 'deprecated', label: 'Deprecated' },
  { value: 'disabled', label: 'Disabled' },
  { value: 'coming_soon', label: 'Coming Soon' },
];

/**
 * Derive the AWS service name for SigV4 signing from a known AWS endpoint host.
 *
 * Mirrors the backend `detect_aws_service_from_url`, but returns `''` for an
 * unrecognised host (so the Gateway form leaves the field for the admin to
 * fill) rather than defaulting to `'lambda'` — the backend's last-resort
 * default is only appropriate at signing time.
 */
/**
 * Lowercased hostname of `url`, or `''` if it can't be parsed.
 *
 * AWS-endpoint detection must match the *host* only. Testing an unanchored
 * regex against the whole URL string (CodeQL js/regex/missing-regexp-anchor)
 * lets a marker in a path/query — e.g.
 * `https://evil.example/?x=.execute-api.us-east-1.amazonaws.com` — masquerade
 * as an AWS host, which at signing time would attach SigV4 IAM credentials to
 * a request bound for a non-AWS host. Parsing the host and anchoring the
 * suffix (`$`) prevents that.
 */
function awsHostname(url: string): string {
  for (const candidate of [url, `https://${url}`]) {
    try {
      return new URL(candidate).hostname.toLowerCase();
    } catch {
      // try the next candidate (handles scheme-less inputs)
    }
  }
  return '';
}

export function detectAwsServiceFromUrl(url: string): string {
  const host = awsHostname(url);
  if (/\.lambda-url\.[a-z0-9-]+\.on\.aws$/.test(host)) return 'lambda';
  if (/\.execute-api\.[a-z0-9-]+\.amazonaws\.com$/.test(host)) return 'execute-api';
  if (/\.bedrock-agentcore\.[a-z0-9-]+\.amazonaws\.com$/.test(host)) return 'bedrock-agentcore';
  return '';
}

/**
 * Extract the AWS region from a known AWS endpoint host, or `''` if the host
 * doesn't encode one. Mirrors the backend `extract_region_from_url`.
 */
export function extractAwsRegionFromUrl(url: string): string {
  const host = awsHostname(url);
  const match =
    host.match(/\.lambda-url\.([a-z0-9-]+)\.on\.aws$/) ??
    host.match(/\.execute-api\.([a-z0-9-]+)\.amazonaws\.com$/) ??
    host.match(/\.bedrock-agentcore\.([a-z0-9-]+)\.amazonaws\.com$/);
  return match ? match[1] : '';
}
