import * as cdk from 'aws-cdk-lib';

export interface CognitoConfig {
  domainPrefix?: string;       // Custom Cognito domain prefix (defaults to projectPrefix)
  callbackUrls?: string[];     // Additional callback URLs beyond auto-derived
  logoutUrls?: string[];       // Additional logout URLs beyond auto-derived
  // Extra federated IdPs the BFF client should accept beyond the built-in
  // Cognito user directory. Names match the `ProviderName` from
  // `cognito-idp create-identity-provider` (e.g. `ms-entra-id`).
  // COGNITO is always included; entries here are added on top.
  supportedIdentityProviders?: string[];
  passwordMinLength?: number;  // Override default 8
  // Whether anyone on the internet can self-register a native Cognito account
  // through the Hosted UI's "Sign up" link.
  //
  // Defaults to FALSE — closed. Nothing in this stack needs it open:
  //  - Federated sign-in is unaffected. This gates the `SignUp` API only; users
  //    arriving through Entra/Okta are still provisioned just-in-time. Per AWS:
  //    with self-registration off, "new users must be created by administrative
  //    API actions using IAM API credentials or by sign-in with federated
  //    providers."
  //  - First-boot is unaffected. `CognitoService.create_admin_user` uses
  //    `AdminCreateUser` + `AdminSetUserPassword`, which ignore this setting, so
  //    a fresh fork still bootstraps its first admin through /auth/first-boot.
  //
  // Set `CDK_COGNITO_SELF_SIGNUP_ENABLED=true` to run an open-registration
  // environment. Defaulting closed rather than open is deliberate: an operator
  // who forgets to set the variable gets the safe posture, not a public signup
  // page. This intentionally departs from the repo's "flags default ON" rule,
  // which is about feature rollout, not access control.
  //
  // This MUST live here rather than being toggled in the console: CDK always
  // renders `AdminCreateUserConfig.allowAdminCreateUserOnly` into the template,
  // so the next deploy that touches the user pool for any reason overwrites an
  // out-of-band console change without saying so.
  selfSignUpEnabled?: boolean;
}

export interface AppConfig {
  projectPrefix: string;
  awsAccount: string;
  awsRegion: string;
  production: boolean; // Production environment flag (default: true)
  retainDataOnDelete: boolean;
  vpcCidr: string;
  corsOrigins: string; // Top-level shared CORS origins (comma-separated), used as default for all sections
  domainName?: string; // Primary domain name for the application (used for frontend, CORS, etc.)
  infrastructureHostedZoneDomain?: string;
  // Whether CDK should create the Route53 ALIAS/A records for the SPA, ALB,
  // artifacts, and mcp-sandbox origins. Defaults to `true`. Set to `false`
  // when the hosted zone for `domainName` lives in a different AWS account
  // (or is otherwise managed out-of-band): the stack still attaches the
  // custom domain + ACM cert to every origin, but skips the in-account
  // `HostedZone.fromLookup` + record creation that would fail cross-account.
  // In that mode the deploy emits CfnOutputs with the record name + alias
  // target for each origin so an operator can create the records by hand.
  manageDnsRecords: boolean;
  albSubdomain?: string; // Subdomain for ALB (e.g., 'api' for api.yourdomain.com)
  // Restrict ALB ingress to CloudFront's origin-facing IP ranges (the AWS
  // managed prefix list `com.amazonaws.global.cloudfront.origin-facing`).
  // Defaults to `true`: every browser and API-key request already arrives
  // through the SPA distribution's `/api/*` behavior, so a directly
  // reachable ALB only serves callers who skip CloudFront. Set to `false`
  // only if something outside AWS must call the ALB hostname directly.
  albRestrictToCloudFront: boolean;
  certificateArn?: string; // ACM certificate ARN for HTTPS on the ALB (MUST be in the stack's own region)
  // Shared ACM certificate ARN for ALL CloudFront origins (SPA / artifacts /
  // mcp-sandbox). MUST be in us-east-1 (CloudFront requirement) and SHOULD be
  // a wildcard that covers both the apex/SPA domain and its subdomain origins,
  // i.e. SANs `{domainName}` AND `*.{domainName}`. When set, each CloudFront
  // section falls back to this value if its own section-specific ARN is unset.
  // A section-specific ARN (frontend/artifacts/mcpSandbox.certificateArn) always
  // wins, so an operator can override a single origin while sharing the rest.
  // The ALB cert (`certificateArn` above) is intentionally NOT covered here —
  // it lives in the stack's deploy region, not us-east-1.
  cloudfrontCertificateArn?: string;
  cognito: CognitoConfig;
  frontend: FrontendConfig;
  appApi: AppApiConfig;
  inferenceApi: InferenceApiConfig;
  ragIngestion: RagIngestionConfig;
  kbSync: KbSyncConfig;
  managedKb: ManagedKbConfig;
  scheduledRuns: ScheduledRunsConfig;
  proactiveRuns: ProactiveRunsConfig;
  platformCosts: PlatformCostsConfig;
  evalWorld: EvalWorldConfig;
  memorySpaces: MemorySpacesConfig;
  projects: ProjectsConfig;
  userGrants: UserGrantsConfig;
  sessionPrewarm: SessionPrewarmConfig;
  handoffs: HandoffsConfig;
  workflowRuns: WorkflowRunsConfig;
  workflows: WorkflowsConfig;
  agentVersionPinning: AgentVersionPinningConfig;
  sessionRewind: SessionRewindConfig;
  sessionFork: SessionForkConfig;
  quotaRequests: QuotaRequestsConfig;
  compactionSettings: CompactionSettingsConfig;
  apiKeyGateway: ApiKeyGatewayConfig;
  awsLimits: AwsLimitsConfig;
  personalAssistants: PersonalAssistantsConfig;
  pushNotifications: PushNotificationsConfig;
  organizeLists: OrganizeListsConfig;
  clientTurnTiming: ClientTurnTimingConfig;
  legacySsmParameters: LegacySsmParametersConfig;
  ttftProbe: TtftProbeConfig;
  memoryLint: MemoryLintConfig;
  conversationIndex: ConversationIndexConfig;
  conversationSearch: ConversationSearchConfig;
  platformSelfService: PlatformSelfServiceConfig;
  feedbackEvalSampling: FeedbackEvalSamplingConfig;
  skills: SkillsConfig;
  skillAuthoring: SkillAuthoringConfig;
  wordTrackedChanges: WordTrackedChangesConfig;
  connectorToolAutoenable: ConnectorToolAutoenableConfig;
  assistantKbFullContext: AssistantKbFullContextConfig;
  agentKnowledgeFiles: AgentKnowledgeFilesConfig;
  meetingTasks: MeetingTasksConfig;
  largeDocumentAttachments: LargeDocumentAttachmentsConfig;
  attachmentKb: AttachmentKbConfig;
  folderAttachments: FolderAttachmentsConfig;
  folderSync: FolderSyncConfig;
  sourceProvenance: SourceProvenanceConfig;
  attachmentPlan: AttachmentPlanConfig;
  mcpElicitation: McpElicitationConfig;
  releaseLedger: ReleaseLedgerConfig;
  documentExtract: DocumentExtractConfig;
  fieldSetAuthoring: FieldSetAuthoringConfig;
  skillBundleImport: SkillBundleImportConfig;
  skillVersionHistory: SkillVersionHistoryConfig;
  webSearchDefaultMaxResults: WebSearchDefaultMaxResultsConfig;
  concurrentToolExecution: ConcurrentToolExecutionConfig;
  idleReturnTrim: IdleReturnTrimConfig;
  wordSkillScripts: WordSkillScriptsConfig;
  codeSandbox: CodeSandboxConfig;
  codeSandboxOffice: CodeSandboxOfficeConfig;
  converseDocumentsAsText: ConverseDocumentsAsTextConfig;
  projectFileReadiness: ProjectFileReadinessConfig;
  agents: AgentsConfig;
  agentMarketplace: AgentMarketplaceConfig;
  dictation: DictationConfig;
  fineTuning: FineTuningConfig;
  artifacts: ArtifactsConfig;
  mcpSandbox: McpSandboxConfig;
  browser: BrowserConfig;
  mcpIdentity: McpIdentityConfig;
  gateway: GatewayConfig;
  /**
   * Optional. Absent for any deployment without an external token service, which
   * is the default. Kept optional rather than defaulted so a fork constructing
   * AppConfig by hand does not have to know this feature exists.
   */
  tokenExchange?: TokenExchangeConfig;
  observability: ObservabilityConfig;
  /**
   * How many days a conversation's content is kept after each turn, wherever
   * it is stored (docs/specs/conversation-search.md §3). One number for every
   * copy so the clocks cannot drift: today it sets AgentCore Memory's
   * `eventExpiryDuration` (clamped to Memory's 365-day maximum); the
   * conversation archive's lifecycle rule (`ConversationArchiveConstruct`)
   * takes the raw value, and the search index follows the archive. Long-term
   * memory records (facts, preferences) are unaffected.
   *
   * Integer >= 3. Values above 365 are accepted here because the archive can
   * honour them; Memory still stops at 365.
   */
  conversationRetentionDays: number;
  /**
   * Whether `conversationRetentionDays` also removes session rows
   * (CONVERSATION_RETENTION_PRUNES_SESSIONS, from
   * CDK_CONVERSATION_RETENTION_PRUNES_SESSIONS). Default **true**, `false`
   * opts out: a feature switch, permanent (docs/specs/conversation-search.md
   * §3). On does not delete by itself; see `conversationRetentionPruneArmed`.
   */
  conversationRetentionPrunesSessions: boolean;
  /**
   * Whether the daily retention pruner may delete session rows rather than
   * only report them (CONVERSATION_RETENTION_PRUNE_ARMED, from
   * CDK_CONVERSATION_RETENTION_PRUNE_ARMED). Default **false**, the same
   * inverted convention as `managedKb.reconcilerArmed`: the task is deployed
   * and runs from day one, report-only, until an environment arms it. Even
   * armed, the first run in an environment is a dry run (the pruner keeps the
   * record in SSM).
   */
  conversationRetentionPruneArmed: boolean;
  appVersion: string;
  tags: { [key: string]: string };
}

/**
 * MCP Apps host renderer — sandbox-proxy origin (PR #1 of the
 * docs/kaizen/scoping/mcp-apps-host-renderer.md sequence).
 *
 * Provisions a dedicated cross-origin shell (mcp-sandbox.{domainName}) that
 * the SPA's <mcp-app-frame> is pointed at. The inference-api stack
 * consumes this stack's SSM origin export into
 * `AGENTCORE_MCP_APPS_SANDBOX_ORIGIN`. The host renderer is gated by
 * MCP_APPS_HOST_ENABLED, flipped on in PR #7.
 */
export interface McpSandboxConfig {
  // ACM certificate ARN for the proxy origin (mcp-sandbox.{domainName}).
  // MUST be in us-east-1 — CloudFront requires its viewer certs there.
  // Without it the stack still synthesizes on the CloudFront default
  // domain so unit/synth tests and domain-less local stacks work.
  certificateArn?: string;
  // Extra origins (beyond https://{domainName}) allowed to embed the proxy
  // iframe via CSP frame-ancestors — e.g. http://localhost:4200 for a local
  // SPA pointed at this deployment. Empty on prod.
  extraFrameAncestors: string[];
}

/**
 * AgentCore Browser policy (docs/specs/authenticated-web-assessment.md D6).
 */
export interface BrowserConfig {
  /**
   * Hosts the browser must refuse to navigate to, as Chromium
   * `URLBlocklist` entries.
   *
   * This is a **security control**, not a preference. A browser takeover hands
   * a human a fully interactive Chromium, so the only thing that stops them
   * navigating to the LMS and having an agent act as them is Chromium itself
   * refusing — no check in our own code can, because it only ever sees the
   * page the takeover started on.
   *
   * A blocklist rather than an allowlist because the list has to be
   * maintainable: an allowlist of vendors under assessment would churn with
   * every VPAT review, while institutional systems change about yearly.
   *
   * Lives here rather than as an S3 object edited in place, so a change to it
   * is a reviewed deploy. Match the origin actually navigated to — a vanity
   * CNAME that redirects is not what Chromium sees.
   */
  urlBlocklist: string[];
}

export interface ArtifactsConfig {
  // ACM certificate ARN for the artifact iframe origin (artifacts.{domainName}).
  // MUST be in us-east-1 — CloudFront requires its certs there. Validation
  // surfaces a clear error if the arn is in another region.
  certificateArn?: string;
  // Soft-delete retention window for objects tagged `lifecycle-class=deleted`.
  retentionDays: number;
  // Extra origins (beyond https://{domainName}) allowed to embed artifact
  // iframes via CSP frame-ancestors — e.g. http://localhost:4200 for a
  // local SPA pointed at this deployment. Empty on prod.
  extraFrameAncestors: string[];
  // Whether recipients can *discover* artifacts shared with them (the
  // library's "Shared with you" tab, backed by GET /shared-artifacts).
  // Default ON with a kill switch, like the other flags in this file.
  // Gates the read only — the fan-out rows behind it are written
  // unconditionally, so toggling this never needs a backfill.
  shareInboxEnabled: boolean;
}

export interface FrontendConfig {
  certificateArn?: string;
  bucketName?: string;
  cloudFrontPriceClass: string;
  /**
   * CloudFront standard access logging for the SPA distribution. Default ON
   * with a kill switch; `undefined` is treated as on so a hand-built config
   * cannot silently turn it off by omission.
   */
  accessLogsEnabled?: boolean;
}

export interface AppApiConfig {
  cpu: number;
  memory: number;
  desiredCount: number;
  maxCapacity: number;
  additionalCorsOrigins?: string; // Extra CORS origins to append (comma-separated)
  /**
   * How many `POST /chat/api-converse` Bedrock calls one app-api task runs at
   * once (API_CONVERSE_MAX_IN_FLIGHT, from CDK_APP_API_CONVERSE_MAX_IN_FLIGHT).
   * The route runs boto3 on a worker pool of exactly this many threads; a call
   * past the cap is refused at once with HTTP 429 + `Retry-After` rather than
   * queued against the ALB's 60s idle timeout. The 60/min per-key rate limit
   * measures rate; this measures concurrency, which is what exhausted the
   * task in the 2026-10 batch-job bursts. Integer >= 1, default 16. Raise it
   * with the task's CPU: each in-flight call holds a thread for the life of
   * the model call (tens of seconds for a long completion).
   */
  apiConverseMaxInFlight: number;
  /**
   * Redirect URIs a native app may end its sign-in on
   * (NATIVE_AUTH_REDIRECT_URIS, from CDK_NATIVE_AUTH_REDIRECT_URIS,
   * comma-separated). Empty by default, and the empty list is the switch:
   * `GET /auth/login?client=native` and `POST /auth/native/exchange` answer
   * 404 until a deployment names its own app's URI, e.g.
   * `edu.example.agentcore://auth/callback` (docs/specs/native-app-auth.md D7).
   * The backend compares exact strings, so each entry must be what the app
   * sends, character for character.
   */
  nativeAuthRedirectUris: string[];
}

/**
 * Inference API config.
 *
 * The inference API runs in Bedrock AgentCore Runtime, which manages
 * its own compute. None of the typical Fargate-style knobs (cpu, memory,
 * desiredCount, maxCapacity) apply here, so they're intentionally absent.
 */
export interface InferenceApiConfig {
  additionalCorsOrigins?: string; // Extra CORS origins to append (comma-separated)
  /**
   * AgentCore Runtime platform version (`PlatformVersion` on the Runtime,
   * from CDK_AGENTCORE_RUNTIME_PLATFORM_VERSION). `V1` (the default) or `V2`,
   * the Runtime that reclaims idle memory mid-session and restores sessions
   * from a snapshot. Always written explicitly, never omitted, so switching
   * back to V1 is an in-place update CloudFormation is told about rather than
   * a property removal whose effect is up to the service. See
   * docs/specs/agentcore-runtime-v2.md.
   */
  runtimePlatformVersion: string;
  /**
   * Runtime generation (CDK_AGENTCORE_RUNTIME_GENERATION), unset by default.
   * When set, it is appended to the Runtime's name (`{prefix}_agentcore_runtime_{generation}`).
   * A new name makes CloudFormation create a new Runtime, repoint everything
   * that references it, then delete the old one. That is the only way to get
   * a Runtime with no versions, because AWS cannot delete a single version
   * and a Runtime stops accepting updates at the account's "Versions per
   * Agent" quota (1,000 by default). Unset keeps the original name, so the
   * template is unchanged. Use 1-8 lowercase letters or digits, for example
   * `g2`. Runbook: docs/specs/agentcore-runtime-v2.md §11.
   */
  runtimeGeneration?: string;
  /**
   * Runtime V2 build warmup hook (CDK_AGENTCORE_RUNTIME_WARMUP_HOOK_ENABLED),
   * in development: off unless the variable is the literal `true`. On a V2
   * Runtime it sets `HooksConfiguration.Build.Warmup` so AgentCore calls
   * `POST /warmup` on the container twice while it prepares each Runtime
   * version (`memory` before the snapshot, `disk` after it). Ignored on V1
   * with a synth warning, because the service rejects hooks there. Nothing is
   * written to the Runtime's environment. See
   * docs/specs/agentcore-runtime-v2.md §5b.
   */
  runtimeWarmupHookEnabled?: boolean;
}

export interface RagIngestionConfig {
  additionalCorsOrigins?: string; // Extra CORS origins to append (comma-separated)
  lambdaMemorySize: number;      // Lambda memory in MB (default: 3008)
  lambdaTimeout: number;         // Lambda timeout in seconds (default: 900)
  embeddingModel: string;        // Bedrock model ID (default: "amazon.titan-embed-text-v2")
  vectorDimension: number;       // Embedding dimension (default: 1024)
  vectorDistanceMetric: string;  // Distance metric (default: "cosine")
}

/**
 * KB sync — scheduled re-index of assistant knowledge-base sources
 * (docs/specs/assistant-kb-sync.md).
 *
 * `enabled` gates the whole feature: it sets the EventBridge rule's
 * enabled state AND the KB_SYNC_ENABLED env var on both kb-sync
 * Lambdas. Default ON with a kill switch — the feature runs unless it's
 * explicitly turned off with CDK_KB_SYNC_ENABLED=false (or a
 * `kbSync.enabled: false` cdk.json context).
 */
export interface KbSyncConfig {
  enabled: boolean;
}

/**
 * Managed knowledge bases — Amazon Bedrock Managed KB as a second
 * retrieval backend (.kiro/specs/managed-kb-migration, Requirement 19).
 *
 * Four INDEPENDENT booleans, all treating an empty string as unset.
 * `newDefault` defaults to **true**; the other three default to
 * **false**, inverting the repo's usual "default ON with a kill switch"
 * idiom on purpose: they migrate existing corpora or delete things, so
 * each has to be a deliberate, reviewable opt-in rather than something
 * a fork inherits by cloning.
 *
 * The empty-string rule is not pedantry (Requirement 19.8). An unset
 * GitHub Actions variable renders as an EMPTY STRING, not as absent, so
 * a naive truthiness check on the forwarded value is fine but a naive
 * `!== 'false'` check — the shape used by the default-ON flags above —
 * would resolve an unset variable to **true** and silently arm the
 * feature on every fork. `parseBooleanEnv` returns `undefined` for both
 * unset and empty, so the `??` chain falls through to context and then
 * to each flag's own default literal.
 *
 * - `newDefault` (MANAGED_KB_NEW_DEFAULT) — newly created knowledge
 *   bases are provisioned managed instead of legacy. **Default on**
 *   since it ran in production from 2026-10-06: no deployment should
 *   keep creating knowledge bases on the S3 Vectors pipeline, which is
 *   deprecated and goes away in 2.0.0 (`classicKbDeprecationWarning`). Managed storage bills at $5.00/GB-month against
 *   ~$0.15/GB-month legacy, bounded by the byte caps below.
 *   `CDK_MANAGED_KB_NEW_DEFAULT=false` is the kill switch. **The default
 *   is off in a region that has no Bedrock Managed Knowledge Bases**
 *   (`MANAGED_KB_REGIONS`): a knowledge base declared managed there could
 *   never be built, so its documents would never become searchable. An
 *   explicit value always wins, so a deployment can turn it on the day
 *   AWS adds its region. A **rollout
 *   switch**: it retires with the legacy pipeline, when there is no
 *   legacy engine left to create a knowledge base on. Every service
 *   that reads it is always written an explicit `'true'`/`'false'`
 *   (`app-api-environment.ts`, `kb-migration-construct.ts`, pinned by
 *   `test_kb_migration_env_contract.py`), so the Python readers keep
 *   their allow-list and no image reads an absent variable as off.
 * - `migrationEnabled` (MANAGED_KB_MIGRATION_ENABLED) — whether the
 *   background Migration_Worker runs at all. Off ⇒ the dispatcher's
 *   EventBridge rule is created DISABLED and the dispatcher itself
 *   no-ops (Requirement 19.6), so migration work is inert two ways
 *   over.
 * - `reconcilerArmed` (MANAGED_KB_RECONCILER_ARMED) — whether the daily
 *   Reconciler DELETES orphans or merely logs what it would have
 *   deleted. This is the inverted-convention flag: the Reconciler is
 *   *deployed and running* from day one but *disarmed*, so its
 *   judgement can be reviewed against weeks of real data before it is
 *   allowed to delete anything (Requirements 14.7, 19.7). Note the
 *   consequence for the schedule: the Reconciler's rule is ENABLED even
 *   with every flag off, because report-only is the point. Report-only
 *   is read-only, so it changes nothing.
 *
 * Byte caps (Requirement 12.2) are expressed in BYTES rather than MB so
 * nothing downstream has to guess at a unit, and they resolve by role
 * tier. The standard tier sits deliberately **below** the platform's
 * existing 1 GB user-files precedent: at 30,000 users the 1 GB
 * precedent would permit 30 TB, i.e. ~$150,000/month. These figures
 * still require product sign-off before enforcement is switched on.
 *
 * `storageAlarmGb` / `dailyCostAlarmUsd` are the fleet-level guards
 * (Requirement 12.13). Per-owner caps bound one user; only these bound
 * the account, and the gap between ~$169/month expected and ~$15,000
 * permitted is why they are not optional.
 */
export interface ManagedKbConfig {
  /**
   * New knowledge bases are created managed. Default true where the region
   * supports it (`isManagedKbRegion`), false elsewhere; an explicit value wins.
   */
  newDefault: boolean;
  /** The background Migration_Worker runs at all. Default false. */
  migrationEnabled: boolean;
  /** The Reconciler deletes rather than only reporting. Default false. */
  reconcilerArmed: boolean;
  /**
   * The dead-letter document reconciler CORRECTS stranded DOC# rows —
   * marking retrievable-but-stranded documents complete and re-ingesting
   * missing ones — rather than only reporting them. Same inverted
   * convention as `reconcilerArmed`: deployed and running from day one but
   * disarmed, so its judgement is auditable before it writes. Default false.
   */
  docReconcilerArmed: boolean;
  /** Per-owner Byte_Cap, standard role tier. Default 100 MB. */
  perOwnerDefaultBytes: number;
  /** Per-owner Byte_Cap, elevated (admin-granted) role tier. Default 1 GB. */
  perOwnerElevatedBytes: number;
  /** Per-knowledge-base ceiling, bounding a single runaway corpus. Default 500 MB. */
  perKnowledgeBaseCeilingBytes: number;
  /**
   * Largest single file a knowledge base accepts, in bytes
   * (`KB_UPLOAD_MAX_FILE_BYTES`, from `CDK_KB_UPLOAD_MAX_FILE_BYTES`). Default
   * 50 MiB, at most 50 MiB (Bedrock Knowledge Bases' own non-adjustable
   * per-document limit). The classic engine stays at its 20 MiB processing
   * limit; a value below that lowers both.
   */
  uploadMaxFileBytes: number;
  /** Rollback window during `retain`, in days. At least 30 (Requirement 15.11). */
  retentionWindowDays: number;
  /** Fleet-wide managed-storage alarm threshold, in GB. */
  storageAlarmGb: number;
  /** Daily Knowledge-Base usagetype cost alarm threshold, in USD. */
  dailyCostAlarmUsd: number;
}

/**
 * Regions where Amazon Bedrock Managed Knowledge Bases are sold: the ones with a
 * `Knowledge-Base:Consumption-based:Storage` SKU in the Price List API
 * (`--service-code AmazonBedrockAgentCore`), checked 2026-12-22. AWS adds
 * regions, so this list only picks a *default*; it never overrides an explicit
 * `CDK_MANAGED_KB_*` value. Re-check with:
 *
 *   aws pricing get-products --region us-east-1 \
 *     --service-code AmazonBedrockAgentCore \
 *     --filters Type=TERM_MATCH,Field=regionCode,Value=<region> \
 *     --query PriceList --output text | grep -c 'Knowledge-Base:Consumption-based:Storage'
 */
export const MANAGED_KB_REGIONS: readonly string[] = [
  'us-east-1',
  'us-west-2',
  'eu-central-1',
  'eu-west-1',
  'eu-west-2',
  'ap-northeast-1',
  'ap-southeast-2',
];

/** Whether Bedrock Managed Knowledge Bases are known to exist in this region. */
export function isManagedKbRegion(region: string): boolean {
  return MANAGED_KB_REGIONS.includes(region);
}

/**
 * What to tell an operator whose region has no Managed Knowledge Bases.
 * Undefined where there is nothing to say. Printed at synth, never thrown: the
 * list can lag AWS, and classic knowledge bases still work in every region.
 */
export function managedKbRegionWarning(
  region: string,
  managedKb: Pick<ManagedKbConfig, 'newDefault' | 'migrationEnabled'>,
): string | undefined {
  if (isManagedKbRegion(region)) {
    return undefined;
  }
  const unknown = `${region} is not a known Bedrock Managed Knowledge Bases region`;
  const upgrades = managedKb.migrationEnabled
    ? ' CDK_MANAGED_KB_MIGRATION_ENABLED is on too: unless AWS has added the region, every upgrade '
      + 'will fail and stay classic.'
    : '';
  if (managedKb.newDefault) {
    return `${unknown}, but CDK_MANAGED_KB_NEW_DEFAULT is on. Unless AWS has added the region, `
      + `documents added to a new knowledge base will never become searchable.${upgrades}`;
  }
  return `${unknown}, so new knowledge bases use the classic (S3 Vectors) pipeline and project files `
    + 'are refused. The classic pipeline is deprecated and will be removed in 2.0.0: stay on 1.x until '
    + `AWS adds the region, then set CDK_MANAGED_KB_NEW_DEFAULT=true.${upgrades}`;
}

/**
 * What to tell an operator who chose the classic pipeline where managed is
 * available. It is deprecated, and every knowledge base added to it is one more
 * to move before 2.0.0 removes it. Undefined where there is nothing to say; a
 * region without managed gets `managedKbRegionWarning` instead. Synth can't see
 * the knowledge bases themselves, so it says nothing about existing ones:
 * `backend/scripts/migrate_classic_knowledge_bases.py` reports those.
 */
export function classicKbDeprecationWarning(
  region: string,
  managedKb: Pick<ManagedKbConfig, 'newDefault'>,
): string | undefined {
  if (!isManagedKbRegion(region) || managedKb.newDefault) {
    return undefined;
  }
  return 'CDK_MANAGED_KB_NEW_DEFAULT is off, so new knowledge bases use the classic (S3 Vectors) '
    + 'pipeline, which is deprecated and will be removed in 2.0.0. Remove the setting to create '
    + 'managed ones, and move the existing ones with backend/scripts/migrate_classic_knowledge_bases.py.';
}

/** Per-owner Byte_Cap defaults by role tier (Requirement 12.2). */
export const MANAGED_KB_DEFAULT_PER_OWNER_BYTES = 100 * 1024 * 1024; // 100 MB
export const MANAGED_KB_ELEVATED_PER_OWNER_BYTES = 1024 * 1024 * 1024; // 1 GB
export const MANAGED_KB_PER_KB_CEILING_BYTES = 500 * 1024 * 1024; // 500 MB
/** Per-file knowledge-base upload limit, and Bedrock's own ceiling for it. */
export const KB_UPLOAD_MAX_FILE_BYTES = 50 * 1024 * 1024; // 50 MiB
/** Minimum legacy-data rollback window (Requirement 15.11). */
export const MANAGED_KB_RETENTION_WINDOW_DAYS = 30;

/**
 * Scheduled runs — headless agent runs as a user (the Harness primitive,
 * docs/specs/scheduled-agent-runs.md).
 *
 * `enabled` is the global kill switch: it sets the SCHEDULED_RUNS_ENABLED
 * env var on app-api (gating the "Run now" + headless-grant routes), and
 * will gate the Phase-B EventBridge dispatcher rule when the scheduler
 * lands. Default ON with a kill switch — the feature runs unless it's
 * explicitly turned off with CDK_SCHEDULED_RUNS_ENABLED=false (or a
 * `scheduledRuns.enabled: false` cdk.json context). *Who* can use the
 * surface is governed separately by the `scheduled-runs` RBAC capability.
 */
export interface ScheduledRunsConfig {
  enabled: boolean;
}

/**
 * Quiet watcher (docs/specs/quiet-watcher.md). **Opt-in while in
 * development**: off unless CDK_PROACTIVE_RUNS_ENABLED=true (or a
 * `proactiveRuns.enabled: true` cdk.json context). Sets PROACTIVE_RUNS_ENABLED
 * on app-api (a schedule's `mode` and `modelId`, and the
 * `/schedules/{id}/runs` and `/schedules/{id}/state` routes) and on both
 * scheduled-runs Lambdas (the worker's per-run `SCHEDRUN#` history rows and
 * watch runs), and on the AgentCore Runtime only while on (the `report` tool
 * of a headless watch run). A feature switch once finished.
 */
export interface ProactiveRunsConfig {
  enabled: boolean;
  /**
   * The quiet watcher's triage stage (docs/specs/quiet-watcher-triage.md §8).
   * **Opt-in while in development**: off unless CDK_WATCH_TRIAGE_ENABLED=true
   * (or a `proactiveRuns.watchTriageEnabled: true` cdk.json context), and
   * true only while `enabled` is (`watchTriageOn`). Sets WATCH_TRIAGE_ENABLED
   * on the scheduled-runs worker, and on the AgentCore Runtime only while on.
   * PR T.1: a full watch run leaves a probe; outcomes don't change. A feature
   * switch once finished.
   */
  watchTriageEnabled: boolean;
  /**
   * Standing threads (docs/specs/chief-of-staff-thread.md): a watch schedule
   * that sets `postToThread` posts into one ongoing conversation per user and
   * scope. **Opt-in while in development**: off unless
   * CDK_STANDING_THREADS_ENABLED=true (or a `proactiveRuns.standingThreadsEnabled:
   * true` cdk.json context), and true only while `enabled` is
   * (`standingThreadsOn`). Sets STANDING_THREADS_ENABLED on app-api and the
   * scheduled-runs worker. No Runtime copy: the Runtime acts only on rows the
   * flagged writers create. A feature switch once finished.
   */
  standingThreadsEnabled: boolean;
  /**
   * The daily budget, in USD, a schedule under 60 minutes gets when its request
   * names none (docs/specs/proactive-trust.md §4.3). **Configuration, not a
   * flag:** a positive number as a string, from CDK_SCHEDULE_DEFAULT_MAX_COST_PER_DAY
   * (or a `proactiveRuns.scheduleDefaultMaxCostPerDay` cdk.json context), default
   * `'0.50'`. Written to app-api as SCHEDULE_DEFAULT_MAX_COST_PER_DAY, whatever
   * the flag says; app-api reads it only while PROACTIVE_RUNS_ENABLED is on.
   * Optional so a test config can leave it out; unset means the default.
   */
  scheduleDefaultMaxCostPerDay?: string;
}

/** The budget a schedule under 60 minutes gets by default (proactive-trust §12 Q1). */
export const DEFAULT_SCHEDULE_MAX_COST_PER_DAY = '0.50';

/**
 * A default daily budget from the workflow variable or context: blank is the
 * default, anything that isn't a positive number fails synth rather than
 * shipping a budget app-api would silently replace.
 */
export function parseScheduleDefaultMaxCostPerDay(raw: unknown): string {
  const text = typeof raw === 'string' ? raw.trim() : raw === undefined || raw === null ? '' : String(raw);
  if (!text) return DEFAULT_SCHEDULE_MAX_COST_PER_DAY;
  const value = Number(text);
  if (!/^\d+(\.\d+)?$/.test(text) || !Number.isFinite(value) || value <= 0) {
    throw new Error(`CDK_SCHEDULE_DEFAULT_MAX_COST_PER_DAY must be a positive number of dollars, got ${JSON.stringify(text)}`);
  }
  return text;
}

/**
 * Platform cost sync (AWS Cost Explorer -> admin cost dashboard).
 *
 * OPT-IN, deliberately against this repo's usual default-on-with-a-kill-switch
 * posture. Every other flag gates a feature built entirely from resources we
 * own; this one calls Cost Explorer, which (a) bills $0.01 per request,
 * (b) needs `ce:GetCostAndUsage` that an SCP may deny, and (c) may not even be
 * enabled in the account. Reading the account's billing data is a scoping
 * decision per environment, so it follows `feedbackEvalSampling`: only the
 * literal "true" enables, and a workflow forwarding an unset variable (which
 * arrives as an EMPTY STRING) must never be what turns it on.
 *
 * When off, the construct produces zero resources and the dashboard shows
 * inference cost only, exactly as it did before.
 */
export interface PlatformCostsConfig {
  enabled: boolean;
}

/**
 * Eval world (docs/specs/personal-assistants.md §14, PA.8): a synthetic mail, task and
 * calendar MCP server that simulated users and the `personal_assistant` eval family read.
 * Test infrastructure, so **default OFF**: only the literal "true" enables
 * (CDK_EVAL_WORLD_ENABLED, or an `evalWorld.enabled: true` cdk.json context), and an unset
 * workflow variable (an empty string) never does. On, it adds a table, a Lambda and its
 * function URL (`EvalWorldConstruct`); off, nothing. No product code reads it, so no service
 * gets a variable.
 */
export interface EvalWorldConfig {
  enabled: boolean;
}

/**
 * Memory Spaces feature flag. Default ON with a kill switch — the feature is
 * complete and ships enabled for every deployer (opt-out), disabled per
 * environment with CDK_MEMORY_SPACES_ENABLED=false (or a
 * `memorySpaces.enabled: false` cdk.json context). Sets the
 * MEMORY_SPACES_ENABLED env var on app-api and inference-api. The table + bucket
 * are provisioned unconditionally, so this only gates route mounting at runtime.
 */
export interface MemorySpacesConfig {
  enabled: boolean;
}

/**
 * Shared Projects feature flag (docs/specs/shared-projects.md). **Default ON with a
 * kill switch**: on unless CDK_PROJECTS_ENABLED=false (or a `projects.enabled: false`
 * cdk.json context). A feature switch, see CLAUDE.md "Feature flags". Sets the
 * PROJECTS_ENABLED env var on app-api and inference-api. The projects table is provisioned
 * unconditionally, so this only gates route mounting and the project harness on
 * the invocation path at runtime.
 */
export interface ProjectsConfig {
  enabled: boolean;
}

/**
 * Direct user grants (tools, models and skills granted to one user beside their
 * roles). **Default ON with a kill switch**: on unless CDK_USER_GRANTS_ENABLED=false
 * (or a `userGrants.enabled: false` cdk.json context). A feature switch, see
 * CLAUDE.md "Feature flags". Sets USER_GRANTS_ENABLED on **app-api only**: it
 * gates the admin write surface (`/admin/user-grants`), and permission resolution
 * reads an existing grant row wherever it runs without a switch — the AgentCore
 * Runtime is at its environment-variable cap, and an absent row is the off state
 * (see `user_grants_enabled` in `apis/shared/feature_flags.py`).
 */
export interface UserGrantsConfig {
  enabled: boolean;
}

/**
 * Session prewarm (docs/specs/agentcore-runtime-v2.md §5a). **Opt-in while the
 * feature is in development**: off unless CDK_SESSION_PREWARM_ENABLED=true (or a
 * `sessionPrewarm.enabled: true` cdk.json context). Sets SESSION_PREWARM_ENABLED
 * on **app-api only**, which serves `POST /chat/prewarm`: it forwards a no-op
 * `warm` invocation so a conversation's Runtime microVM starts before its first
 * send. The Runtime needs no copy (the warm action is a no-op behind the route),
 * so it spends none of the Runtime's environment-variable budget. It spends
 * Runtime session time on conversations nobody sends, so it is cheap on V2,
 * which reclaims idle memory, and billed at peak memory on V1.
 */
export interface SessionPrewarmConfig {
  enabled: boolean;
  /**
   * Prewarm prepare (docs/specs/turn-path-ttft.md). **Opt-in while in development**:
   * off unless CDK_SESSION_PREWARM_PREPARE_ENABLED=true (or a
   * `sessionPrewarm.prepareEnabled: true` cdk.json context), and it needs `enabled`
   * (see `sessionPrewarmPrepareOn`). Sets SESSION_PREWARM_PREPARE_ENABLED on
   * **app-api only**: a prewarm request may then carry the selection the next send
   * would use, and the Runtime builds and caches that agent ahead of the send. The
   * request field is the trigger and app-api the gate, so the Runtime gets no copy.
   * A rollout switch once finished (retirement condition in CLAUDE.md).
   */
  prepareEnabled: boolean;
  /**
   * Experiment knob for the prepare A/B readout (not a feature flag, no SPA flag;
   * removed with the rollout switch). Sets SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT
   * on **app-api only**: that share of conversations (by a hash of the id) get a
   * plain warm instead of a prepare. Whole number 0..100 from
   * CDK_SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT; default 0 (every prepare runs);
   * anything else fails synth.
   */
  prepareHoldoutPercent: number;
}

/**
 * Compaction settings (docs/specs/compaction-threshold-settings.md): an admin
 * sets the default compaction level and users pick their own.
 * **Opt-in while the feature is in development**: off unless
 * CDK_COMPACTION_SETTINGS_ENABLED=true (or a `compactionSettings.enabled: true`
 * cdk.json context). Sets COMPACTION_SETTINGS_ENABLED on app-api, and on the
 * AgentCore Runtime only while on (V2 environment budget). No new resources: the
 * admin's settings are one item in the existing managed-models table.
 */
export interface CompactionSettingsConfig {
  enabled: boolean;
}

/**
 * Quota requests and extensions (docs/specs/quota-requests-and-extensions.md).
 * **Opt-in while the feature is in development**: off unless
 * CDK_QUOTA_REQUESTS_ENABLED=true (or a `quotaRequests.enabled: true` cdk.json
 * context). Sets QUOTA_REQUESTS_ENABLED on **app-api only**, which serves the
 * `/quota/*` request routes and `/admin/quota-requests` + `/admin/quota-extensions`.
 * The Runtime needs no copy: quota resolution reads extensions wherever it runs,
 * so turning this off stops new grants without revoking existing ones, and it
 * spends none of the Runtime's environment-variable budget. No new resources:
 * requests, extensions and the policy live in the existing user-quotas table.
 */
export interface QuotaRequestsConfig {
  enabled: boolean;
}

/**
 * Coding-tool gateway (docs/specs/api-key-coding-tool-gateway.md): Anthropic-
 * and OpenAI-compatible `/v1` routes on app-api, authenticated by the
 * platform API key, so Claude Code and similar tools can use Bedrock through
 * the platform's quotas and cost rows. **Opt-in while the feature is in
 * development**: off unless CDK_API_KEY_GATEWAY_ENABLED=true (or an
 * `apiKeyGateway.enabled: true` cdk.json context). Sets API_KEY_GATEWAY_ENABLED
 * on **app-api only**. No new resources and no IAM change: Bedrock's
 * `/anthropic` route authorizes as bedrock:InvokeModel, which the task role
 * already holds (spike F2).
 */
export interface ApiKeyGatewayConfig {
  enabled: boolean;
}

/**
 * AWS Limits admin page (GitHub issue #12): the account's Service Quotas for
 * the services this stack uses, with usage and increase requests.
 * **Opt-in while the feature is in development**: off unless
 * CDK_AWS_LIMITS_ENABLED=true (or an `awsLimits.enabled: true` cdk.json
 * context). Sets AWS_LIMITS_ENABLED on **app-api only**, which serves
 * `/admin/aws-limits`, and only while on grants the App API task role the
 * Service Quotas reads, cloudwatch:GetMetricData and ListMetrics, the AgentCore
 * memory/gateway/target lists, RequestServiceQuotaIncrease
 * (conditioned to the monitored services) and creation of the Service Quotas
 * service-linked role. The Runtime needs no copy. No new resources: increase
 * submissions are audited in the existing audit-log table.
 */
export interface AwsLimitsConfig {
  enabled: boolean;
}

/**
 * Personal assistants (docs/specs/personal-assistants.md §11): admin blueprints
 * and, from PA.2, each user's copy. **Opt-in while in development**: off unless
 * CDK_PERSONAL_ASSISTANTS_ENABLED=true (or a `personalAssistants.enabled: true`
 * cdk.json context), and true only while standing threads are
 * (`personalAssistantsOn`). Sets PERSONAL_ASSISTANTS_ENABLED on app-api
 * (`/admin/personal-assistants`, `/assistant`) and, from PA.2, the scheduled-runs
 * worker, which adopts a copy's latest blueprint version before its run and gets
 * GetItem/UpdateItem on the assistants and agent-templates tables only while on.
 * No Runtime copy: the Runtime branches on the Agent record the flagged writer
 * creates. No new resources: blueprints live in the agent-templates table,
 * assignments on the app-roles table, and copies and their pointers in the
 * assistants table.
 */
export interface PersonalAssistantsConfig {
  enabled: boolean;
}

/**
 * Push notifications (docs/specs/push-notifications.md, proactive-agent-gaps
 * slice 3). **Opt-in while the feature is in development**: off unless
 * CDK_PUSH_NOTIFICATIONS_ENABLED=true (or a `pushNotifications.enabled: true`
 * cdk.json context). Sets PUSH_NOTIFICATIONS_ENABLED on app-api, which serves
 * `/auth/devices/current/push`, and on the push-sender Lambda. No Runtime copy.
 *
 * While on it synthesizes the projects table's stream, the push-sender Lambda
 * (with its log group, event source mapping and error alarm) and the APNs
 * signing-key secret `{prefix}-apns-signing-key`, which the deployer fills with
 * `aws secretsmanager put-secret-value` (CDK seeds a placeholder that signs
 * nothing). While off, none of them exist. `push-sender.test.ts` pins both.
 *
 * The three APNs ids are deployment configuration, never in the tree: from
 * CDK_APNS_TEAM_ID, CDK_APNS_KEY_ID and CDK_APNS_BUNDLE_ID (GitHub
 * environment variables). Any one empty means no iOS push, the way an empty
 * `nativeAuthRedirectUris` means no native sign-in.
 */
export interface PushNotificationsConfig {
  enabled: boolean;
  apnsTeamId: string;
  apnsKeyId: string;
  apnsBundleId: string;
}

/**
 * Organizing the Agents and Projects pages
 * (docs/specs/agent-project-organization.md): a member hides items and sets a
 * custom order, a view preference that never changes access.
 * **Opt-in while the feature is in development**: off unless
 * CDK_ORGANIZE_LISTS_ENABLED=true (or an `organizeLists.enabled: true` cdk.json
 * context). Sets ORGANIZE_LISTS_ENABLED on **app-api only**, which serves
 * `/users/me/arrangements/{surface}`. No new resources: arrangements are items
 * in the existing user-settings table.
 */
export interface OrganizeListsConfig {
  enabled: boolean;
}

/**
 * Workflow runs, step 1 (docs/specs/workflow-runs.md §13): several Agents handed
 * work from one review sheet, approved once. **Opt-in while the feature is in
 * development**: off unless CDK_WORKFLOW_RUNS_ENABLED=true (or a
 * `workflowRuns.enabled: true` cdk.json context), and it needs `handoffs.enabled`
 * too. Sets WORKFLOW_RUNS_ENABLED on **app-api only**, which serves
 * `/sessions/{id}/workflow-runs`; a step is an ordinary handoff turn, so the
 * Runtime needs no copy. No new resources: `WFRUN#` rows live in
 * sessions-metadata on the existing SessionLookupIndex.
 */
export interface WorkflowRunsConfig {
  enabled: boolean;
}

/**
 * Saved workflows (docs/specs/workflow-designer.md §13): a run's shape, kept in a
 * skill as `references/workflow.<name>.md` and edited through `/workflows`.
 * **Opt-in while the feature is in development**: off unless
 * CDK_WORKFLOWS_ENABLED=true (or a `workflows.enabled: true` cdk.json context),
 * and it needs `workflowRuns.enabled` (and so `handoffs.enabled`) too. Sets
 * WORKFLOWS_ENABLED on **app-api only**; the Runtime needs no copy. No new
 * resources: a workflow is a skill reference file.
 */
export interface WorkflowsConfig {
  enabled: boolean;
  /**
   * Prompt steps (docs/specs/workflow-designer.md §21): a workflow step that is one
   * model call over the run's files, with no Agent and no conversation, run as a
   * side call on its own Runtime invocation. **Opt-in while in development**: off
   * unless CDK_PROMPT_STEPS_ENABLED=true (or a `workflows.promptStepsEnabled: true`
   * cdk.json context), and it needs `enabled` (and so `workflowRuns.enabled` and
   * `handoffs.enabled`) too. Sets PROMPT_STEPS_ENABLED on **app-api** and on the
   * **AgentCore Runtime**, each only while the whole chain is on; the Runtime copy is
   * written only while on, so the default spends none of the V2 environment budget.
   * The Runtime has no copy of the workflow flags it depends on, so its copy alone
   * carries the chain. No new resources.
   */
  promptStepsEnabled: boolean;
  /**
   * Checklist steps (docs/specs/workflow-designer.md §22): a workflow step that runs
   * named field sets over the run's files, one model call per set, on prompt steps'
   * Runtime invocation. **Opt-in while in development**: off unless
   * CDK_CHECKLIST_STEPS_ENABLED=true (or a `workflows.checklistStepsEnabled: true`
   * cdk.json context), and it needs `promptStepsEnabled` (and its whole chain) too.
   * Sets CHECKLIST_STEPS_ENABLED on **app-api** and on the **AgentCore Runtime**,
   * each only while the whole chain is on (`checklistStepsOn`); the Runtime copy is
   * written only while on, so the default spends none of the V2 environment budget.
   * No new resources (`WFCHK#` rows in sessions-metadata).
   */
  checklistStepsEnabled: boolean;
}

/**
 * Agent version pinning for saved workflows (docs/specs/workflow-designer.md §23):
 * an Agent step runs the version its file records (`@ <n>`), for everyone who
 * starts it, the Agent's owner included, while that version may still run.
 * **Opt-in while in development**: off unless CDK_AGENT_VERSION_PINNING_ENABLED=true
 * (or an `agentVersionPinning.enabled: true` cdk.json context), and it needs saved
 * workflows (and so workflow runs and handoffs) too. Sets
 * AGENT_VERSION_PINNING_ENABLED on **app-api** always, and on the **AgentCore
 * Runtime** only while the whole chain is on (`agentVersionPinningOn`), so the
 * default spends none of the V2 environment budget. No new resources.
 */
export interface AgentVersionPinningConfig {
  enabled: boolean;
}

/**
 * Handoffs (docs/specs/agent-handoffs-and-consults.md, Phase 0). **Opt-in while
 * the feature is in development**: off unless CDK_HANDOFFS_ENABLED=true (or a
 * `handoffs.enabled: true` cdk.json context). Sets HANDOFFS_ENABLED on **app-api**,
 * which serves `/sessions/{id}/handoffs`, and on the **AgentCore Runtime** (only
 * while on, so the default spends none of the V2 environment budget), which
 * accepts `handoff_context` on a target's first turn and keeps the source's row
 * current. No new resources: `HANDOFF#` rows live in sessions-metadata on the
 * existing SessionLookupIndex.
 */
export interface HandoffsConfig {
  enabled: boolean;
  /**
   * The model-written brief for a handoff's context card (spec §4.5.1). **Opt-in
   * while in development**: off unless CDK_HANDOFF_BRIEF_ENABLED=true (or a
   * `handoffs.briefEnabled: true` cdk.json context). Sets HANDOFF_BRIEF_ENABLED on
   * the **AgentCore Runtime** only, and only while both it and `enabled` are on,
   * so the default spends none of the V2 environment budget. No new resources.
   */
  briefEnabled: boolean;
  /**
   * Suggested handoffs: the model may offer a chip with `suggest_handoff` (spec §4.4).
   * **Opt-in while in development**: off unless CDK_HANDOFF_SUGGESTIONS_ENABLED=true (or a
   * `handoffs.suggestionsEnabled: true` cdk.json context). Sets HANDOFF_SUGGESTIONS_ENABLED on
   * the **AgentCore Runtime** only, and only while both it and `enabled` are on, so the default
   * spends none of the V2 environment budget. No new resources. Nobody gets the tool until a
   * role grants the `suggest_handoff` catalog row (seeded `enabledByDefault: false`).
   */
  suggestionsEnabled: boolean;
}

/**
 * Conversation rewind (docs/specs/conversation-rewind-and-fork.md §4). **Default ON
 * with a kill switch** (a feature switch): on unless CDK_SESSION_REWIND_ENABLED=false
 * (or a `sessionRewind.enabled: false` cdk.json context). Sets SESSION_REWIND_ENABLED
 * on **app-api**, which serves `POST /sessions/{id}/rewind` and filters rewound
 * messages out of `GET /messages`, and on the **AgentCore Runtime** (only while
 * off, so the default spends none of the V2 environment budget), which filters
 * them at restore and cuts a warm agent's history in place. No new resources: the
 * state is one attribute on the existing session metadata row.
 */
export interface SessionRewindConfig {
  enabled: boolean;
}

/**
 * Conversation fork (docs/specs/conversation-rewind-and-fork.md §7). **Default ON
 * with a kill switch** (a feature switch): on unless CDK_SESSION_FORK_ENABLED=false
 * (or a `sessionFork.enabled: false` cdk.json context). Sets SESSION_FORK_ENABLED
 * on **app-api**, which serves `POST /sessions/{id}/fork` and lets a fork's turns
 * pin to their root conversation's microVM, and on the **AgentCore Runtime**
 * (only while off), which starts a fork's first turn from its parent's live
 * history so the shared prefix reads from the prompt cache. No new resources.
 */
export interface SessionForkConfig {
  enabled: boolean;
}

/**
 * Client-measured time to first token (docs/specs/turn-path-ttft.md §6).
 * **Default ON with a kill switch**: on unless CDK_CLIENT_TURN_TIMING_ENABLED=false
 * (or a `clientTurnTiming.enabled: false` cdk.json context). A feature switch. Sets
 * CLIENT_TURN_TIMING_ENABLED on **app-api only**, which serves
 * `POST /telemetry/turn-timing`: the SPA reports each turn's
 * send-to-first-token, and app-api records it as EMF in AgentCoreStack/TurnLatency.
 * It is the only metric covering the browser, the app-api hop, Runtime routing
 * and session start. Spends none of the Runtime's environment budget.
 */
export interface ClientTurnTimingConfig {
  enabled: boolean;
}

/**
 * Whether each resource name also keeps the SSM parameter of its own that it had
 * before the two JSON manifests (docs/specs/platform-stack-resource-budget.md §3).
 * **Rollout switch, default ON**: CDK_LEGACY_SSM_PARAMETERS=false (or a
 * `legacySsmParameters.enabled: false` cdk.json context) drops 53
 * CloudFormation resources now, for a deployment whose own scripts read none of
 * the old paths. The release after the one that ships the manifests turns the
 * default off, and the switch is deleted the release after that. No runtime
 * reads it.
 */
export interface LegacySsmParametersConfig {
  enabled: boolean;
}

/**
 * Scheduled time-to-first-token probe (docs/specs/turn-path-ttft.md §6E). Not a
 * feature flag: operational configuration. Enabled when CDK_TTFT_PROBE_USER_ID
 * names a user (Cognito sub) with an active headless grant; the probe acts as
 * that user, hourly, and its turns count against their quota. Unset (the
 * default) leaves the schedule DISABLED and creates no alarm.
 * CDK_TTFT_PROBE_MODEL_ID pins the model; unset means the user's default, which
 * moves the baseline whenever the default changes.
 */
export interface TtftProbeConfig {
  userId: string;
  modelId: string;
}

/** What the project-memory content lint does with a finding. */
export type MemoryLintMode = 'off' | 'warn' | 'block';

/**
 * Content lint for project memory (Shared Projects 2.7, docs/specs/shared-projects.md
 * §9.3). A deterministic pattern check on text entering a project's memory; it
 * applies only inside Shared Projects, so PROJECTS_ENABLED is its gate and this is
 * configuration, not a feature flag.
 *
 * - `mode` (CDK_MEMORY_LINT_MODE): `warn` (default, decided 2026-09-22) saves and
 *   reports a finding, `block` refuses the save, `off` skips the check.
 * - `sensitivePatterns` (CDK_MEMORY_SENSITIVE_PATTERNS): the deployment's own
 *   patterns, Python regular expressions, as a JSON list of strings or
 *   `{"pattern", "label"}` objects, or one pattern per line. Empty = none.
 *   Forwarded verbatim; the backend skips (and logs) a pattern it can't compile.
 *
 * app-api and the maintenance worker get MEMORY_LINT_MODE and
 * MEMORY_SENSITIVE_PATTERNS. The AgentCore Runtime's environment is near both of
 * its caps (50 variables; 2,560 bytes on V2), so it gets one small MEMORY_LINT
 * value (the mode, and a hash of the patterns) and reads the patterns from the
 * SSM parameter `/{prefix}/memory/sensitive-patterns`, created only when there are
 * some (inference-agentcore-construct.ts).
 */
export interface MemoryLintConfig {
  mode: MemoryLintMode;
  sensitivePatterns: string;
}

/**
 * Bounded so the patterns fit a Lambda's 4 KB environment beside the worker's
 * other variables, and a standard-tier SSM parameter (4 KB).
 */
export const MEMORY_SENSITIVE_PATTERNS_MAX_CHARS = 3000;

const MEMORY_LINT_MODES: readonly MemoryLintMode[] = ['off', 'warn', 'block'];

/** Parse and check the lint settings at synth, so a typo fails the deploy rather than every save. */
export function parseMemoryLintConfig(rawMode: string | undefined, rawPatterns: unknown): MemoryLintConfig {
  const modeText = (rawMode ?? '').trim().toLowerCase();
  const mode = (modeText || 'warn') as MemoryLintMode;
  if (!MEMORY_LINT_MODES.includes(mode)) {
    throw new Error(`CDK_MEMORY_LINT_MODE must be off, warn or block (got "${rawMode}").`);
  }
  // A cdk.json context may give the list as JSON rather than as a string.
  const sensitivePatterns = (
    Array.isArray(rawPatterns) ? JSON.stringify(rawPatterns) : typeof rawPatterns === 'string' ? rawPatterns : ''
  ).trim();
  if (sensitivePatterns.length > MEMORY_SENSITIVE_PATTERNS_MAX_CHARS) {
    throw new Error(
      `CDK_MEMORY_SENSITIVE_PATTERNS is ${sensitivePatterns.length} characters; the limit is ` +
        `${MEMORY_SENSITIVE_PATTERNS_MAX_CHARS}, so it fits a Lambda environment.`,
    );
  }
  if (sensitivePatterns.startsWith('[')) {
    let parsed: unknown;
    try {
      parsed = JSON.parse(sensitivePatterns);
    } catch {
      throw new Error('CDK_MEMORY_SENSITIVE_PATTERNS starts with "[" but is not valid JSON.');
    }
    const ok =
      Array.isArray(parsed) &&
      parsed.every(
        (entry) =>
          (typeof entry === 'string' && entry.trim() !== '') ||
          (typeof entry === 'object' &&
            entry !== null &&
            typeof (entry as { pattern?: unknown }).pattern === 'string' &&
            ((entry as { label?: unknown }).label === undefined ||
              typeof (entry as { label?: unknown }).label === 'string')),
      );
    if (!ok) {
      throw new Error(
        'CDK_MEMORY_SENSITIVE_PATTERNS must be a JSON list of pattern strings or {"pattern", "label"} objects.',
      );
    }
  }
  return { mode, sensitivePatterns };
}

/**
 * Conversation index write path (docs/specs/conversation-search.md §4).
 * **Opt-in while in development**: off unless CDK_CONVERSATION_INDEX_ENABLED=true
 * (or a `conversationIndex.enabled: true` cdk.json context). Sets
 * CONVERSATION_INDEX_ENABLED on app-api and the AgentCore Runtime, which gates
 * every write to the conversation archive (the runtime's after-`done` put and
 * app-api's fork copy). The archive bucket is provisioned unconditionally, and
 * deleting a session's archive objects does not wait on this flag: a deployment
 * that turns indexing off must still be able to remove what it already wrote.
 */
export interface ConversationIndexConfig {
  enabled: boolean;
}

/**
 * Conversation search read path (docs/specs/conversation-search.md §5).
 * **Default ON with a kill switch**: only CDK_CONVERSATION_SEARCH_ENABLED=false
 * (or a `conversationSearch.enabled: false` cdk.json context) turns it off. Sets
 * CONVERSATION_SEARCH_ENABLED on app-api, which serves `GET /sessions/search`
 * only while it is on. Nothing on the AgentCore Runtime reads it, so it spends
 * none of the Runtime's environment-variable budget. Separate from
 * `conversationIndex`, which stays opt-in: with the index off, search matches
 * titles and opening prompts only and makes no knowledge-base calls.
 */
export interface ConversationSearchConfig {
  enabled: boolean;
}

/**
 * Platform self-service feature flag (docs/specs/platform-self-service). **Opt-in
 * while in development**: off unless CDK_PLATFORM_SELF_SERVICE_ENABLED=true (or a
 * `platformSelfService.enabled: true` cdk.json context), so a deployment turns it
 * on by choice. See CLAUDE.md "Feature flags". Sets the
 * PLATFORM_SELF_SERVICE_ENABLED env var on inference-api ONLY — the flag is read
 * solely by the AgentCore Runtime (inference_api/chat/routes.py); app-api never
 * reads it, so wiring it there would only burn readability. With the flag off the
 * runtime builds no account tools and injects nothing, so it is dark per
 * environment until deliberately enabled. The tool catalog rows must also be
 * seeded in that environment's DynamoDB before the tools appear.
 */
export interface PlatformSelfServiceConfig {
  enabled: boolean;
}

/**
 * Feedback eval sampling (response-feedback spec §11 PR-4): lets an admin
 * send down-thumbed conversations to AgentCore Evaluations. **Opt-in** —
 * the managed evaluator reads the conversation's spans (system prompt and
 * user messages), so each environment turns it on deliberately.
 */
export interface FeedbackEvalSamplingConfig {
  enabled: boolean;
}

/**
 * Skills feature flag (Skills v2). Default ON with a kill switch — the epic is
 * complete and dogfooded, so it ships enabled for every deployer (opt-out),
 * disabled per environment with CDK_SKILLS_ENABLED=false (or a
 * `skills.enabled: false` cdk.json context). Sets the SKILLS_ENABLED env var on
 * app-api and inference-api; the skills data lives in the shared app-roles
 * table, so this only gates route mounting and skill resolution at runtime.
 *
 * This gates *feature existence* per environment, and is now the only gate on
 * the user-facing surfaces: the `skills` RBAC capability that used to keep them
 * admin-only was removed (it could not be granted from the admin roles UI). Who
 * can reach *which* skills is a role's `grantedSkills`, edited in that UI.
 */
export interface SkillsConfig {
  enabled: boolean;
}

/**
 * Skill authoring tools (docs/specs/skill-creator.md D12): the seven `my_skill_*`
 * agent tools that create and edit the invoking user's own skills. **Default ON
 * with a kill switch**: on unless CDK_SKILL_AUTHORING_ENABLED=false (or a
 * `skillAuthoring.enabled: false` cdk.json context). A feature switch. Sets
 * SKILL_AUTHORING_ENABLED=false on the AgentCore Runtime only, and only while off,
 * so an environment on the default spends none of the Runtime's environment budget.
 * No app-api or SPA switch: the tools run in the Runtime and reuse the existing
 * approval card. ANDs with `skills.enabled` and the `my_skill_create` tool grant,
 * which no role holds until an admin grants it.
 */
export interface SkillAuthoringConfig {
  enabled: boolean;
}

/**
 * Word tracked changes (docs/specs/word-tracked-changes.md): a .docx's tracked
 * changes reach the model written out as `[deleted: …]` / `[inserted: …]`, and
 * the Word tools gain `redline_word_document`. **Default ON with a kill switch**:
 * on unless CDK_WORD_TRACKED_CHANGES_ENABLED=false (or a
 * `wordTrackedChanges.enabled: false` cdk.json context). A feature switch. Sets
 * WORD_TRACKED_CHANGES_ENABLED on app-api, which builds the upload digest whose
 * paragraph numbers must match `document_read`'s, and on the AgentCore Runtime
 * only while off, so an environment on the default spends none of the Runtime's
 * environment budget. No SPA switch.
 */
export interface WordTrackedChangesConfig {
  enabled: boolean;
}

/**
 * Connecting a connector turns on its tools: `POST /connectors/complete-consent`
 * turns on the tools whose required OAuth provider is that connector, when
 * none of them are on. **Default ON with a kill switch**: on unless
 * CDK_CONNECTOR_TOOL_AUTOENABLE_ENABLED=false (or a
 * `connectorToolAutoenable.enabled: false` cdk.json context). A rollout switch
 * for a fix, not a feature. Sets CONNECTOR_TOOL_AUTOENABLE_ENABLED on app-api
 * only, the one service that answers complete-consent. No SPA switch.
 */
export interface ConnectorToolAutoenableConfig {
  enabled: boolean;
}

/**
 * Assistant knowledge base full-context mode
 * (backend/src/apis/shared/assistants/kb_full_context.py): when an assistant's
 * whole knowledge base fits the token budget (50,000 by default, the Runtime's
 * `ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS`), the full text of its documents goes
 * at the end of the system prompt instead of retrieved chunks in the user
 * message. **Opt-in while in development**: off unless
 * CDK_ASSISTANT_KB_FULL_CONTEXT_ENABLED=true (or an
 * `assistantKbFullContext.enabled: true` cdk.json context). While on, sets
 * ASSISTANT_KB_FULL_CONTEXT_ENABLED on the AgentCore Runtime; while off, the
 * variable is absent. The text comes from the documents bucket, which the
 * Runtime can always read (`AssistantDocumentsRead`). No SPA switch.
 *
 * `maxTokens` is the budget (CDK_ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS, or an
 * `assistantKbFullContext.maxTokens` context; 0 switches full context off with
 * the flag on). Written as ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS only when it
 * differs from the code's default, 50,000, so the default spends none of the V2
 * payload budget. app-api carries both values too: its
 * `GET /assistants/{id}/knowledge-base/mode` tells an Agent's author which mode
 * the knowledge base runs in, and must answer as the Runtime decides.
 */
export interface AssistantKbFullContextConfig {
  enabled: boolean;
  maxTokens: number;
}

/** The code's own default (`DEFAULT_FULL_CONTEXT_MAX_TOKENS` in kb_full_context.py). */
export const DEFAULT_ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS = 50_000;

/**
 * `knowledge_files` for ordinary Agents
 * (backend/src/agents/builtin_tools/project_files_tool.py): an Agent turn that
 * is not a project harness's gets one tool that lists its Knowledge documents
 * and reads one by name, and the retrieved-excerpts preamble names it.
 * **Opt-in while in development**: off unless
 * CDK_AGENT_KNOWLEDGE_FILES_ENABLED=true (or an
 * `agentKnowledgeFiles.enabled: true` context). Sets
 * AGENT_KNOWLEDGE_FILES_ENABLED on the AgentCore Runtime only, and **only while
 * on**, so the default spends none of the V2 payload budget. No resources and no
 * IAM: the Runtime already reads the assistants table and the documents bucket
 * for full-context mode. No SPA switch.
 */
export interface AgentKnowledgeFilesConfig {
  enabled: boolean;
}

/**
 * Meeting transcripts → GitHub issues
 * (backend/src/agents/local_tools/meeting_tasks.py,
 * docs/specs/meeting-transcripts-to-github-issues.md): the Google Calendar,
 * Zoom and GitHub tool families, built per request for users whose roles are
 * granted the `google_calendar_meetings` / `zoom_meeting_transcripts` /
 * `github_issues_local` catalog tools, each calling the vendor API with the user's
 * own OAuth token from the connector an admin bound to the row. **Opt-in while
 * in development**: off unless CDK_MEETING_TASKS_ENABLED=true (or a
 * `meetingTasks.enabled: true` cdk.json context). While on, sets
 * MEETING_TASKS_ENABLED on the AgentCore Runtime; while off, the variable is
 * absent. No IAM: the tokens come from the AgentCore Identity vault the Runtime
 * already reads for OAuth-gated MCP tools. No SPA switch.
 */
export interface MeetingTasksConfig {
  enabled: boolean;
}

/**
 * Large document attachments (docs/specs/large-document-attachments.md): a
 * pdf, docx, txt, md or html attachment over the 4 MB inline limit is attached
 * by reference and read through `document_read` from sidecars a preparation
 * Lambda builds. **Default ON with a kill switch**: on unless
 * CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED=false (or a
 * `largeDocumentAttachments.enabled: false` cdk.json context). A feature switch:
 * while on, the `LargeDocumentPrepareConstruct` (prepare queue, its dead-letter
 * queue, the Lambda) adds about 11 resources; while off it is not synthesized
 * at all. Sets LARGE_DOCUMENT_ATTACHMENTS_ENABLED
 * and, while on, the prepare queue's URL on **app-api only**: the Runtime reads
 * a prepared file by its row, never by a switch, so it spends none of its
 * environment budget.
 */
export interface LargeDocumentAttachmentsConfig {
  enabled: boolean;
}

/**
 * The shared `attachments` managed knowledge base for large documents
 * (docs/specs/large-document-attachments.md §4E, Tier 2). **Opt-in while in
 * development**: off unless CDK_ATTACHMENT_KB_ENABLED=true (or an
 * `attachmentKb.enabled: true` cdk.json context), and refused without
 * `largeDocumentAttachments.enabled`, because it rides the large-document
 * pipeline: the prepare Lambda also ingests, removes and evicts documents.
 * While on it adds two resources (an S3 Object Deleted rule and a daily
 * schedule, both targeting the prepare queue), turns on the user-files bucket's
 * EventBridge delivery, and grants on existing roles. Sets
 * ATTACHMENT_KB_ENABLED on the prepare Lambda and app-api. The knowledge base
 * itself is created on first ingest, never by CloudFormation.
 */
export interface AttachmentKbConfig {
  enabled: boolean;
}

/**
 * Folder attachments (docs/specs/drive-folder-attachments.md): a conversation
 * can attach a Google Drive folder, whose readable files app-api imports as
 * session files delivered by reference whatever their size. **Default ON with a
 * kill switch**, following `largeDocumentAttachments.enabled` when
 * CDK_FOLDER_ATTACHMENTS_ENABLED (and the `folderAttachments.enabled` cdk.json
 * context) is unset, and refused on without it, because a folder file is read
 * through the prepare Lambda's sidecars: without that pipeline there is nothing
 * to read a small file through. A feature switch. Sets FOLDER_ATTACHMENTS_ENABLED
 * on app-api (the routes and the expansion task) and, only while off, on the
 * AgentCore Runtime (a turn's folder manifests). No resources.
 */
export interface FolderAttachmentsConfig {
  enabled: boolean;
}

/**
 * Folder sync (docs/specs/assistant-kb-sync.md §11): a `drive_folder` KB sync
 * policy keeps a knowledge base (a project saved from a Drive folder) in step
 * with that folder on the existing kb-sync dispatcher and worker. **Default ON
 * with a kill switch**: on unless CDK_FOLDER_SYNC_ENABLED=false (or a
 * `folderSync.enabled: false` cdk.json context). A feature switch. Sets
 * FOLDER_SYNC_ENABLED on app-api (creating a folder policy) and on both kb-sync
 * Lambdas (running one).
 * No resources: the worker already holds every grant a folder run uses.
 */
export interface FolderSyncConfig {
  enabled: boolean;
}

/**
 * Source provenance verification (docs/specs/source-provenance-verification.md):
 * a session with a readable document also gets `verify_sources`, which answers
 * two separate questions about a cited passage — is it in the document, and does
 * the asserted value actually appear in it — and collapses them into one of four
 * states. **Default ON with a kill switch** (promoted after running in
 * production from 1.36.0, #1798): on unless CDK_SOURCE_PROVENANCE_ENABLED=false
 * (or a `sourceProvenance.enabled: false` cdk.json context). A feature switch, and therefore permanent: it adds a tool
 * to toolConfig and changes what the product asserts about a user's document.
 * Sets SOURCE_PROVENANCE_ENABLED on the AgentCore Runtime (which builds the
 * tool, verifies and emits the event) and on app-api (which replays the stored
 * verdicts on GET /messages). Written to the Runtime's environment **only while
 * off**, so the default spends none of the V2 payload budget. No resources: the
 * verdicts are `SRCV#` rows on the existing sessions-metadata table and its
 * SessionLookupIndex GSI.
 */
export interface SourceProvenanceConfig {
  enabled: boolean;
}

/**
 * Attachment planner, `token` profile (docs/specs/unified-attachment-delivery.md
 * phase 3): each turn's attachments are decided in tokens against a per-model
 * document budget of half the compaction ceiling. A PDF goes native within the
 * model's page limit and the budget, other documents as text, and anything over
 * it on demand (a digest plus `document_read`). **Opt-in while in development**:
 * off unless CDK_ATTACHMENT_PLAN_ENABLED=true (or an `attachmentPlan.enabled:
 * true` cdk.json context). A rollout switch, retired in the spec's phase 6.
 * Sets ATTACHMENT_PLAN_ENABLED on the AgentCore Runtime (which plans the turn),
 * written there **only while on**, and on app-api (`GET /files/limits` reports
 * the active profile). No resources.
 */
export interface AttachmentPlanConfig {
  enabled: boolean;
}

/**
 * MCP form elicitation (docs/specs/mcp-elicitation.md): an external MCP server
 * whose catalog row sets `elicitationEnabled` may ask the user for structured
 * input partway through a tool call. The turn pauses on an interrupt, the SPA
 * shows the server's form, and the call is replayed with the answer. Form mode
 * on 2026-07-28 connections only. **Opt-in while in development**: off unless
 * CDK_MCP_ELICITATION_ENABLED=true (or a `mcpElicitation.enabled: true` cdk.json
 * context). A feature switch, and therefore permanent: it widens what users can
 * do, since a server can expose tools gated on elicitation. Sets
 * MCP_ELICITATION_ENABLED on the AgentCore Runtime (which advertises the
 * capability, pauses and replays) and on app-api (admin discovery). Written to
 * the Runtime's environment **only while on**, so the default spends none of the
 * V2 payload budget. No resources.
 */
export interface McpElicitationConfig {
  enabled: boolean;
}

/**
 * Release ledger writes (docs/specs/release-ledger.md §5.2, D8): each model
 * call's cost row also `ADD`s itself into version-keyed `LEDGER#VERSION` /
 * `#MODEL` / `#TOOL` / `#AGENT` / `#PROJECT` rollups in the existing
 * system-cost-rollup table, after the stream and beside the `ROLLUP#` bumps.
 * **Opt-in while in development**: off unless CDK_RELEASE_LEDGER_ENABLED=true
 * (or a `releaseLedger.enabled: true` cdk.json context). A feature switch once
 * finished: the writes are a per-call cost a deployment may decline. Sets
 * RELEASE_LEDGER_ENABLED on app-api (api-converse rows) and on the AgentCore
 * Runtime (every chat, voice, brief and extraction row), the Runtime copy
 * **only while on**, so the default spends none of the V2 payload budget. No
 * resources and no IAM: both roles already hold UpdateItem on the table.
 */
export interface ReleaseLedgerConfig {
  enabled: boolean;
}

/**
 * Concurrent tool execution (backend/src/agents/main_agent/core/tool_concurrency.py).
 * On, the chat agent runs a model's tool batch with Strands'
 * ConcurrentToolExecutor: calls to tools known to be read-only overlap, and
 * every other call stays serialized behind one lock per agent, so a batch of
 * independent reads takes about the longest call instead of the sum. Nothing
 * reaches the prompt or toolConfig, and results reach history in the order the
 * model asked for them. **Opt-in while in development**: off unless
 * CDK_CONCURRENT_TOOL_EXECUTION_ENABLED=true (or a
 * `concurrentToolExecution.enabled: true` cdk.json context). A rollout switch
 * once promoted. Sets CONCURRENT_TOOL_EXECUTION_ENABLED on the AgentCore
 * Runtime only, and **only while on**, so the default spends none of the V2
 * payload budget. No resources.
 */
export interface ConcurrentToolExecutionConfig {
  enabled: boolean;
}

/**
 * Idle-return trim (docs/specs/idle-return-trim.md). On, a conversation summary
 * names a stored copy of the turns it replaced, which the model can search.
 * The copies go in the user-files bucket under `compaction-offload/`, which the
 * Runtime already writes and a 90-day rule already expires. **Opt-in while in
 * development**: off unless CDK_IDLE_RETURN_TRIM_ENABLED=true (or an
 * `idleReturnTrim.enabled: true` cdk.json context). A feature switch once
 * finished. Sets IDLE_RETURN_TRIM_ENABLED on the AgentCore Runtime only, and
 * **only while on**, so the default spends none of the V2 payload budget. No
 * resources.
 */
export interface IdleReturnTrimConfig {
  enabled: boolean;
}

/**
 * AgentCore Web Search result default
 * (docs/specs/web-search-default-comparison-findings.md). On, a Web Search call
 * (`<target>___WebSearch`) whose input names no `maxResults` asks for 5 results
 * instead of the connector's 10, which halves the ~5.3k tokens an unqualified
 * search puts into the conversation. A count the model chose passes through.
 * **Opt-in while in development**: off unless
 * CDK_WEB_SEARCH_DEFAULT_MAX_RESULTS_ENABLED=true (or a
 * `webSearchDefaultMaxResults.enabled: true` cdk.json context). A feature
 * switch, and therefore permanent: results per search is a product choice
 * between context spent and breadth. Sets WEB_SEARCH_DEFAULT_MAX_RESULTS_ENABLED
 * on the AgentCore Runtime only, and **only while on**, so the default spends
 * none of the V2 payload budget. No resources, and nothing reaches the prompt.
 */
export interface WebSearchDefaultMaxResultsConfig {
  enabled: boolean;
}

/**
 * Word skill scripts. On, create_word_document and modify_word_document also
 * take `skill_name` / `path` / `params` and run a `scripts/*.py` file from a
 * skill bound to the turn inside the Code Interpreter sandbox, instead of the
 * model retyping it into `python_code`. The script never runs on the Runtime
 * host. **Opt-in while in development**: off unless
 * CDK_WORD_SKILL_SCRIPTS_ENABLED=true (or a `wordSkillScripts.enabled: true`
 * cdk.json context). Sets WORD_SKILL_SCRIPTS_ENABLED on the AgentCore Runtime
 * only, and **only while on**, so the default spends none of the V2 payload
 * budget. No resources and no IAM: the Runtime already reads skill resources
 * and already runs Code Interpreter sessions.
 */
export interface WordSkillScriptsConfig {
  enabled: boolean;
}

/**
 * Code sandbox (`run_code`). On, a turn whose tools include the `run_code`
 * catalog row (seeded `enabledByDefault: false`) can run a bound skill's
 * `scripts/*.py` or Python the model writes in the stack's isolated Code
 * Interpreter (docs/specs/skill-code-sandbox.md). The tool refuses to run
 * unless that interpreter is in `VPC` network mode. **Opt-in while in
 * development**: off unless CDK_CODE_SANDBOX_ENABLED=true (or a
 * `codeSandbox.enabled: true` cdk.json context). Sets CODE_SANDBOX_ENABLED on
 * the AgentCore Runtime only, and **only while on**, so the default spends none
 * of the V2 payload budget. No IAM: the Runtime already runs sessions on the
 * interpreter and reads skill resources and user files. Adds a DNS Firewall
 * (4 resources) on the sandbox VPC that answers no name while DNS is off and
 * only the office file system's name once `codeSandboxOffice` turns it on, so
 * it is in place before DNS ever is.
 */
export interface CodeSandboxConfig {
  enabled: boolean;
}

/**
 * LibreOffice for the code sandbox. On, `run_code`'s sessions mount a
 * read-only EFS access point holding a LibreOffice build at `/mnt/office`, so
 * a skill's own checks (the xlsx skill's `recalc.py`, docx/pptx → PDF) run as
 * written (docs/specs/skill-code-sandbox.md D9). AgentCore mounts EFS by its
 * DNS name, so this turns the sandbox VPC's DNS support and hostnames on,
 * behind the DNS Firewall the code sandbox always carries, which answers only
 * the file system's own name. **Opt-in while in development**: off unless
 * CDK_CODE_SANDBOX_OFFICE_ENABLED=true (or a `codeSandboxOffice.enabled: true`
 * cdk.json context), and it requires CDK_CODE_SANDBOX_ENABLED. **Turn it on in
 * a deploy after the one that turned the code sandbox on**: CloudFormation
 * updates the VPC before it creates the firewall's association, so turning
 * both on at once leaves the sandbox with public DNS for about a minute.
 * Adds ~14 resources (file system, 2 mount targets, 2 access points, a
 * mount-target security group and its 2 rules, the seeding interpreter, its
 * role and policy, the mount parameter, the firewall's allow list), and
 * CODE_SANDBOX_OFFICE_ENABLED on the AgentCore Runtime only while on.
 */
export interface CodeSandboxOfficeConfig {
  enabled: boolean;
}

/**
 * Documents as text on Converse. On, the per-call document projection the
 * Runtime installs on every Bedrock Converse model sends each non-PDF
 * attachment (docx, txt, md, csv, html) as text the deployment rendered,
 * instead of a Bedrock `document` block; PDFs stay native. There is then no
 * five-document limit to reach. The stored conversation is unchanged.
 * **Opt-in while in development**: off unless
 * CDK_CONVERSE_DOCUMENTS_AS_TEXT_ENABLED=true (or a
 * `converseDocumentsAsText.enabled: true` cdk.json context). A feature switch
 * once finished. Sets CONVERSE_DOCUMENTS_AS_TEXT_ENABLED on the AgentCore
 * Runtime only, and **only while on**, so the default spends none of the V2
 * payload budget. No resources.
 */
export interface ConverseDocumentsAsTextConfig {
  enabled: boolean;
}

/**
 * Project file readiness. On, a Shared Project turn whose files include any that
 * are still being prepared or that failed gets a short `<project_files_status>`
 * note in the user message naming them, so the model says it cannot use them
 * instead of answering as though they did not exist; a turn whose files are all
 * ready is unchanged. The SPA half (`features.projectFileReadiness`) shows their
 * progress above the project chat's composer. **Opt-in while in development**:
 * off unless CDK_PROJECT_FILE_READINESS_ENABLED=true (or a
 * `projectFileReadiness.enabled: true` cdk.json context). A feature switch once
 * finished. Sets PROJECT_FILE_READINESS_ENABLED on the AgentCore Runtime only,
 * and **only while on**, so the default spends none of the V2 payload budget. No
 * resources, and nothing reaches the system prompt or `toolConfig`.
 */
export interface ProjectFileReadinessConfig {
  enabled: boolean;
}

/**
 * Typed structured extraction (docs/specs/structured-extraction.md). On, a turn
 * whose active skills declare a field set also gets `document_extract`: a named,
 * typed field set is run over one document and comes back as rows, each value
 * carrying a source-provenance state rather than a bare answer. **Default ON
 * with a kill switch** (promoted after running in production from 1.36.0,
 * #1798): on unless CDK_DOCUMENT_EXTRACT_ENABLED=false (or a
 * `documentExtract.enabled: false` cdk.json context). Still inert for a turn
 * whose skills declare no field set. A feature switch, and
 * therefore permanent: each run spends a model call whose input scales with the
 * document, and it has the product assert typed values about a user's document.
 *
 * Sets DOCUMENT_EXTRACT_ENABLED on the AgentCore Runtime (which mounts the tool,
 * extracts, verifies and emits `document_extraction`) and on app-api (which
 * replays the stored `EXTR#` rows on GET /messages). The Runtime gets
 * `DOCUMENT_EXTRACT_ENABLED=false` only while off; while on (the default) it
 * gets `DOCUMENT_EXTRACT_MODEL_ID` instead (about 70 bytes of the V2 payload
 * budget), since the backend has no default model id by design. No resources: the rows sit on the existing sessions-metadata table and
 * its SessionLookupIndex GSI, and the artifact and workbook use existing paths.
 *
 * `modelId` is the Bedrock-native Converse model the constrained call runs on —
 * deliberately not the turn's model, because strict tool use is a Converse
 * feature a Mantle-hosted model never receives. It **must** have a catalog row:
 * without one the call prices to null, costs $0, counts against no quota and
 * fires UnmeteredModelCall. Regional (`us.*`) on dev, Global (`global.*`) in
 * production, matching how the stack already distinguishes them.
 */
export interface DocumentExtractConfig {
  enabled: boolean;
  modelId: string;
  /**
   * Concurrent extraction calls when one `document_extract` call carries
   * several documents (structured-extraction.md §17.4). Optional, and written
   * to the Runtime only when set, so the default spends none of the V2
   * environment budget. The backend's own default is 4 — deliberately
   * conservative, because each call is a constrained Converse request carrying
   * a whole document and this account has a Bedrock throttle alarm that an
   * over-eager default would trip on the first real batch. Raise it on the
   * DocumentExtract EMF records plus an absence of throttling, not on
   * impatience; the backend clamps to 1..16.
   */
  concurrency?: number;
}

/**
 * Field-set authoring (docs/specs/field-set-authoring.md §7). On, app-api serves
 * `/skills/mine/{skill_id}/field-sets`: list, read, write and validate one
 * field set on a skill the caller owns, with the backend parsing and writing
 * the file in both directions. **Default ON with a kill switch** (promoted after
 * running in production from 1.36.0, #1798): on unless
 * CDK_FIELD_SET_AUTHORING_ENABLED=false (or a `fieldSetAuthoring.enabled: false`
 * cdk.json context). A feature switch, and therefore permanent.
 *
 * Sets FIELD_SET_AUTHORING_ENABLED on **app-api only**: the Runtime resolves a
 * field set the same way with this on or off, so it gets no variable and the
 * V2 environment budget is untouched. No resources: a field set is a file in
 * the skill's existing bundle. Separate from `documentExtract` because running
 * extractions and letting users write their own schemas are separate decisions.
 */
export interface FieldSetAuthoringConfig {
  enabled: boolean;
}

/**
 * Skill bundle import (docs/specs/skill-bundle-import.md): a user imports a whole
 * agentskills.io bundle into My Skills from a `.zip` or a public GitHub path,
 * and refreshes it later. **Opt-in while in development**: off unless
 * CDK_SKILL_BUNDLE_IMPORT_ENABLED=true (or a `skillBundleImport.enabled: true`
 * cdk.json context). A feature switch, and therefore permanent: app-api fetches
 * from codeload.github.com on a user's behalf, which a deployment may not want.
 *
 * Sets SKILL_BUNDLE_IMPORT_ENABLED on **app-api only**: an imported skill is
 * stored like a hand-built one, so the Runtime gets no variable. No resources.
 */
export interface SkillBundleImportConfig {
  enabled: boolean;
}

/**
 * Skill version history (docs/specs/skill-version-history.md): every content
 * write to a skill is kept as a version, and owners and admins can list and
 * restore them. **Opt-in while in development**: off unless
 * CDK_SKILL_VERSION_HISTORY_ENABLED=true (or a `skillVersionHistory.enabled:
 * true` cdk.json context). A feature switch once finished: restore widens what
 * users can do.
 *
 * Sets SKILL_VERSION_HISTORY_ENABLED on app-api (the REST writes) and on the
 * AgentCore Runtime (the `my_skill_*` authoring tools write skills there).
 * Written to the Runtime's environment **only while on**, so the default spends
 * none of the V2 payload budget. No resources: versions are rows in the existing
 * skill catalog table and frozen files in the existing skill-resources bucket.
 */
export interface SkillVersionHistoryConfig {
  enabled: boolean;
}

/**
 * Agent Designer feature flag. Default ON with a kill switch — the governed
 * `/agents/*` surface ships everywhere now that the Designer is complete; only
 * CDK_AGENTS_API_ENABLED=false (or an `agents.enabled: false` cdk.json context)
 * turns it off. Sets the AGENTS_API_ENABLED env var on app-api + inference-api.
 * `/assistants/*` is unaffected, and the SPA nav stays preview-gated until
 * Assistants are deprecated.
 */
export interface AgentsConfig {
  enabled: boolean;
}

/**
 * Agent Marketplace (docs/specs/agent-marketplace.md).
 *
 * Default ON with a kill switch: CDK_AGENT_MARKETPLACE_ENABLED=false (or an
 * `agentMarketplace.enabled: false` cdk.json context) turns it off. Sets the
 * AGENT_MARKETPLACE_ENABLED env var on **app-api only** — publication is a catalog
 * concern and the marketplace adds no inference-api routes.
 */
export interface AgentMarketplaceConfig {
  enabled: boolean;
}

/**
 * Composer dictation — speech-to-text into the message box via Amazon
 * Transcribe Streaming, proxied by app-api (`/dictation/*`).
 *
 * Default ON with a kill switch: CDK_DICTATION_ENABLED=false (or a
 * `dictation.enabled: false` cdk.json context) makes the routes 404, and the
 * SPA hides the Dictate button on the first 404. Sets DICTATION_ENABLED and
 * DICTATION_LANGUAGES on **app-api only**.
 */
export interface DictationConfig {
  enabled: boolean;
  /**
   * Comma-separated Transcribe language codes. One code (the default,
   * `en-US`) pins the language; two or more switch on automatic language
   * identification with the first as the preferred language. At most one
   * dialect per language (`en-US,en-GB` is rejected by the service).
   */
  languages: string;
}

export interface FineTuningConfig {
  additionalCorsOrigins?: string; // Extra CORS origins to append (comma-separated)
  /**
   * Mounts the `/fine-tuning` and `/admin/fine-tuning` routers in app-api.
   *
   * Distinct from the long-deleted `CDK_FINE_TUNING_ENABLED`, which gated
   * whether the SageMaker *stack* deployed and went away with the single-stack
   * migration (#396). The tables, bucket and SageMaker role are provisioned
   * unconditionally; this only decides whether the routes are reachable.
   */
  enabled: boolean;
  /**
   * Monthly GPU-hour quota granted to any authenticated user on first use.
   * `0` keeps the original whitelist-only behaviour, where an admin has to
   * grant each user explicitly.
   */
  defaultQuotaHours: number;
}

/**
 * MCP user-identity forwarding (docs/specs/MCP_USER_IDENTITY_FORWARDING_SPEC.md).
 *
 * Personalized MCP tools need to know *who* the logged-in user is. The only
 * token forwarded end-to-end to MCP servers is the Cognito **access token**,
 * which carries `sub` but no richer identity claims. This config gates an
 * optional Cognito Pre-Token-Generation **v2** Lambda that copies configured
 * user-pool attributes into named claims on the access token, so the existing
 * SPA -> app-api -> inference-api -> MCP forwarding path works unchanged.
 *
 * Off by default (opt-in). A fork that doesn't need personalized MCP tools
 * configures nothing: no Lambda and no pool trigger are created, and the
 * access token (with `sub`) is forwarded exactly as it is today. This inverts
 * the repo's usual "default ON with a kill switch" idiom precisely because the
 * feature has a pool-wide blast radius and an external (Cognito feature-plan)
 * dependency — it must be a deliberate opt-in.
 */
export interface McpIdentityConfig {
  // Optional Pre-Token-Generation (v2) enrichment of the access token.
  // No Lambda/trigger is created when disabled or omitted.
  // Requires the Cognito Essentials/Plus feature plan (access-token
  // customization) — the TokenEnrichmentConstruct sets the pool's
  // featurePlan to ESSENTIALS to guarantee support on fresh forks.
  tokenEnrichment?: {
    enabled: boolean;
    // {claimName: sourceCognitoAttribute}. Each present attribute is copied to
    // the named claim on the access token; missing attributes are skipped
    // (native users, or forks without that attribute). No IdP is assumed.
    // Claim names SHOULD be namespaced (full reverse-DNS form, e.g.
    // "https://example.com/employee_number") to avoid colliding with Cognito's
    // reserved access-token claims.
    accessTokenClaims?: { [claimName: string]: string };
  };
}

/**
 * AgentCore Gateway configuration.
 *
 * `inboundAuth` selects the Gateway's single inbound authorizer. AgentCore
 * allows exactly one authorizer type per Gateway (`authorizerType` is a scalar:
 * CUSTOM_JWT | AWS_IAM | NONE | AUTHENTICATE_ONLY) — there is no "accept either
 * SigV4 or JWT" mode. Outbound credentials remain per-target, so a single
 * Gateway still serves both IAM-invoked Lambda targets and OAuth/token-exchange
 * targets.
 *
 * ## The authorizer is immutable after creation
 *
 * Changing this value on an **existing** Gateway does not work. The AgentCore
 * control plane rejects it:
 *
 * ```
 * Authorizer type cannot be updated for an existing gateway
 * (Service: BedrockAgentCoreControl, Status Code: 400)
 * ```
 *
 * This is *not* visible from CloudFormation: the resource schema documents both
 * `AuthorizerType` and `AuthorizerConfiguration` as "Update requires: No
 * interruption", and `cdk diff` — even via a real change set — reports an
 * in-place `[~]` modify. Both reflect CFN's model, not the service's validation.
 * The failure only surfaces at deploy time, mid-update.
 *
 * So `inboundAuth` effectively sets the authorizer **at Gateway creation**.
 * Moving an existing deployment from AWS_IAM to CUSTOM_JWT requires a *new*
 * Gateway plus target re-registration and a cutover — not a config flip. See
 * docs/specs/AGENTCORE_GATEWAY_TOKEN_EXCHANGE_PLAN.md.
 *
 * Defaults to `iam`, matching every Gateway already deployed. Do not change the
 * default to `jwt`: it would make `PlatformStack` fail on every existing
 * deployment (this repo's included) and — because the agent reads the same
 * value — point the agent at an auth mode its Gateway does not accept.
 */
export interface GatewayConfig {
  inboundAuth: 'jwt' | 'iam';
}

/**
 * RFC 8693 token exchange against an external token service.
 *
 * Lets the agent trade the signed-in user's Cognito access token for a token
 * issued by a token service the organisation already runs, so downstream APIs
 * that trust that service can serve agent requests as the user without being
 * modified. Useful anywhere internal APIs already accept a JWT from an existing
 * identity or token service — the pattern is not specific to any one kind of
 * organisation.
 *
 * Deliberately not done by AgentCore Gateway: its outbound OAuth credential
 * provider supports only CLIENT_CREDENTIALS and AUTHORIZATION_CODE
 * (`OAuthGrantType` in the bedrock-agentcore-control API model has exactly those
 * two values), so a token-exchange grant cannot be expressed there. A Gateway
 * with AWS_IAM inbound auth also never sees the user's token, so it would have
 * nothing to exchange. The runtime performs the exchange instead.
 *
 * Entirely optional and additive. Leave it unset and no resources, permissions,
 * or environment variables are created — a deployment that only ever uses SigV4
 * for MCP traffic is unaffected.
 */
export interface TokenExchangeConfig {
  /** Exchange endpoint, e.g. https://tokens.example.org/v2/oauth/token */
  url: string;
  /** client_id this deployment authenticates as. */
  clientId: string;
}

/**
 * Default for `conversationRetentionDays` (CDK_CONVERSATION_RETENTION_DAYS).
 * A year, because that is the most AgentCore Memory can hold and the first
 * setting should be one every copy of a conversation can honour.
 */
export const CONVERSATION_RETENTION_DAYS_DEFAULT = 365;

/**
 * Default for `inferenceApi.runtimePlatformVersion`
 * (CDK_AGENTCORE_RUNTIME_PLATFORM_VERSION). V1 is what every Runtime created
 * before V2 reports, so the default changes nothing on an existing stack.
 */
export const AGENTCORE_RUNTIME_PLATFORM_VERSION_DEFAULT = 'V1';

/**
 * The Runtime V2 build warmup hook's route on the inference-api container.
 * Must equal `WARMUP_HOOK_PATH` in
 * `backend/src/apis/inference_api/warmup_hook.py`; a CDK test reads both. No
 * port is configured, so AgentCore calls the Runtime's serving port.
 */
export const AGENTCORE_RUNTIME_WARMUP_HOOK_PATH = '/warmup';

/**
 * Platform versions the AgentCore Runtime accepts. The CloudFormation schema
 * takes any non-blank string, so the list is ours: a typo like `v2` or `2`
 * fails synth instead of reaching the service. Add a version here when AWS
 * ships one.
 */
export const AGENTCORE_RUNTIME_PLATFORM_VERSIONS = ['V1', 'V2'] as const;

/**
 * What `inferenceApi.runtimeGeneration` may be: legal in a Runtime name
 * (`[a-zA-Z][a-zA-Z0-9_]{0,47}`) and short enough that the longest name fits.
 * A project prefix is at most 21 characters, so 21 + `_agentcore_runtime` (18)
 * + `_` + 8 is exactly AgentCore's 48.
 */
export const AGENTCORE_RUNTIME_GENERATION_PATTERN = /^[a-z0-9]{1,8}$/;

/**
 * The AgentCore Runtime's name: `{prefix}_agentcore_runtime`, plus
 * `_{generation}` when `inferenceApi.runtimeGeneration` is set. Runtime names
 * cannot contain `-`, hence the replace. Everything that keys on the name
 * (the CloudWatch `Name` dimension, the log-retention sweep's prefix) reads it
 * from here, so it follows a new generation.
 */
export function getAgentRuntimeName(config: AppConfig): string {
  const base = getResourceName(config, 'agentcore_runtime').replace(/-/g, '_');
  const generation = config.inferenceApi.runtimeGeneration;
  return generation ? `${base}_${generation}` : base;
}

/**
 * Default for `appApi.apiConverseMaxInFlight` (CDK_APP_API_CONVERSE_MAX_IN_FLIGHT).
 * Mirrors `DEFAULT_MAX_IN_FLIGHT` in backend/src/apis/app_api/chat/bedrock_offload.py,
 * which is what a task falls back to when the variable is absent; keep the two
 * in step so a CDK deploy and a bare container behave the same.
 */
export const API_CONVERSE_MAX_IN_FLIGHT_DEFAULT = 16;

/**
 * AgentCore Memory's `EventExpiryDuration` range, in days, per the
 * `AWS::BedrockAgentCore::Memory` CloudFormation reference.
 */
export const AGENTCORE_MEMORY_EVENT_EXPIRY_MIN_DAYS = 3;
export const AGENTCORE_MEMORY_EVENT_EXPIRY_MAX_DAYS = 365;

// Observability defaults. Tuned for cost: these are what a fork inherits when it
// configures nothing. See .kiro/steering/observability.md.

/** Retention for every log group in the stack. */
export const OBSERVABILITY_DEFAULT_LOG_RETENTION_DAYS = 30;

/** X-Ray sampling rate, 0.0-1.0. Billed per trace recorded, so keep it low. */
export const OBSERVABILITY_DEFAULT_XRAY_SAMPLING_RATE = 0.01;

/** Traces per second recorded before the sampling rate applies. */
export const OBSERVABILITY_DEFAULT_XRAY_SAMPLING_RESERVOIR = 1;

/** ALB target 5xx per 5-minute period. */
export const OBSERVABILITY_DEFAULT_ALB_TARGET_5XX_THRESHOLD = 10;

/** p99 latency floor (ms). High because the chat path is SSE: a healthy turn
 *  runs for seconds and peaks around 25s, so a tight threshold only makes noise. */
export const OBSERVABILITY_DEFAULT_P99_LATENCY_MS = 120_000;

/** AgentCore Runtime errors per 5-minute period. */
export const OBSERVABILITY_DEFAULT_AGENTCORE_ERROR_THRESHOLD = 10;

/**
 * Chat turns per hour whose Runtime stream broke under app-api mid-turn
 * (`ChatStreamUpstreamDropped`), above which to alarm. Not zero: production
 * ran about 3 a day (47 in 14 days to 2026-11-06, at most 10 in a day), mostly
 * the Runtime closing the connection. Above that baseline, a burst means
 * something new is cutting streams, such as an idle limit on a silent turn.
 */
export const OBSERVABILITY_DEFAULT_CHAT_STREAM_DROP_THRESHOLD = 5;

/**
 * Concurrent AgentCore Runtime sessions (`ActiveSessionCount`, Maximum) above
 * which to alarm.
 *
 * This is a **cost** alarm, not a quota alarm. The us-west-2 default runtime
 * quota is 5,000 concurrent sessions, so 75 is 1.5% of it — `agentcore-throttles`
 * is still the signal for actual quota exhaustion. What this watches is session
 * *accumulation*, because Runtime bills memory for a session's whole lifetime,
 * not for compute time, and AWS offers no API to list or force-terminate an
 * active runtime session (aws/bedrock-agentcore-starter-toolkit#498).
 *
 * Calibrated against this repo's own incident. While the `/ping` reaper bug of
 * #338 was live, July 2026 burned 71,954 microVM-hours — an average of ~99
 * concurrent sessions sustained across the whole month, weekends and nights
 * included. After #827 restored idle reaping, mean microVM life went from
 * 488-496 min back to 21.5-33.6 min.
 *
 * **Magnitude alone cannot separate a regression from a load test, so the real
 * discriminator is DURATION — see `evaluationPeriods` at the alarm site.**
 * Measured against 7 days of real prod `ActiveSessionCount` (2026-09-04..11),
 * a week that contained three nightly load tests peaking at 241, 608 and 1404:
 *
 * | threshold | window | firings |
 * |-----------|--------|---------|
 * | 200       | 15 min | 3 (every load test) |
 * | 75        | 30 min | 2 |
 * | **75**    | **60 min** | **0** |
 *
 * Raising the threshold does not help: load tests still fire it at 500, and it
 * only goes quiet near 1500 — which is *above* the ~99 regime this alarm exists
 * to catch, so it would then never fire on the real thing. The longest
 * continuous run above 75 that week was 45 min, so a 60-minute window clears
 * every observed load test with 15 min of margin, while a sustained 99 still
 * alarms one hour after onset.
 *
 * Ordinary prod traffic outside those bursts was max 8-16, mean 2.4-6.8; dev
 * peaks at 5. 75 clears both by a wide margin.
 */
export const OBSERVABILITY_DEFAULT_AGENTCORE_ACTIVE_SESSION_THRESHOLD = 75;

/** Lambda errors per 5-minute period. */
export const OBSERVABILITY_DEFAULT_LAMBDA_ERROR_THRESHOLD = 5;

/** Lambda duration alarm as a percentage of the function's own timeout. */
export const OBSERVABILITY_DEFAULT_LAMBDA_DURATION_PERCENT_OF_TIMEOUT = 80;

/** DynamoDB throttle events per 5-minute period. */
export const OBSERVABILITY_DEFAULT_DYNAMO_THROTTLE_THRESHOLD = 10;

/** ECS service CPU / memory utilisation alarm thresholds (percent). */
export const OBSERVABILITY_DEFAULT_ECS_CPU_PERCENT = 80;
export const OBSERVABILITY_DEFAULT_ECS_MEMORY_PERCENT = 85;

/** Avoidable prompt-cache misses per 5-minute period. */
export const OBSERVABILITY_DEFAULT_PROMPT_CACHE_AVOIDABLE_MISS_THRESHOLD = 10;

/** Dollars of fleet prompt-cache waste per 5-minute period. */
export const OBSERVABILITY_DEFAULT_PROMPT_CACHE_WASTED_USD_THRESHOLD = 1;

/**
 * Harness time before the first token (`PreludeTotalMs`, handler entry to the
 * model call, model excluded): the 6-hour p50, in ms, above which the
 * `turn-prelude-p50` alarm fires. `0` creates no alarm.
 *
 * A gross-regression detector, not a fine one; the release readout's per-build
 * prelude table is the fine one (docs/specs/turn-path-ttft.md §6E). Tuned
 * against 14 days of 6-hour periods with at least 200 turns (2026-11-09 →
 * 11-22): dev 955–1,088 ms, prod 510–1,366 ms, prod's swing being traffic mix
 * (Agent turns run retrieval). 1,500 clears prod's worst healthy period by
 * ~10% and is ~50% over dev's median, so it fires on a regression of roughly
 * half a second on dev and never on a mix swing seen so far. A deployment
 * whose prelude sits lower can tighten it.
 */
export const OBSERVABILITY_DEFAULT_TURN_PRELUDE_P50_MS = 1500;

/**
 * Turns a 6-hour period must hold before its `PreludeTotalMs` p50 counts
 * toward the alarm. Below it the period reads as healthy: a quiet period's p50
 * is its cold starts (a dev day of 11 turns read 7.4 s), not the harness.
 */
export const OBSERVABILITY_DEFAULT_TURN_PRELUDE_MIN_TURNS = 200;

/** Cumulative partial-miss waste for one session, in dollars. A fleet sum
 *  cannot see a single conversation re-writing its prefix every turn. */
export const OBSERVABILITY_DEFAULT_PROMPT_CACHE_SESSION_WASTED_USD_THRESHOLD = 5;

/**
 * Percent of a model's tokens-per-minute quota at which to alarm.
 *
 * Below 100 on purpose: a Bedrock quota increase takes lead time, so the alarm
 * is only useful if it fires while there is still time to request one.
 */
export const OBSERVABILITY_DEFAULT_BEDROCK_TPM_QUOTA_PERCENT = 75;

/**
 * Per-model tokens-per-minute quotas, keyed by the `ModelId` dimension value
 * Bedrock publishes on `EstimatedTPMQuotaUsage`.
 *
 * Empty by default, and that is the only honest default. TPM quotas are per
 * model *and* per account, most are adjustable, and they differ by two orders
 * of magnitude between models in the same account — 40,000,000 for one
 * inference profile next to 200,000 for another. Any shipped number would be
 * wrong for every fork and would go stale silently the first time somebody
 * requested an increase.
 *
 * With no entries, no quota alarm is created at all. That is deliberate: the
 * backstop is `bedrock-invocation-throttles`, which fires on real refusals and
 * needs no quota configured. Populating this buys the *leading* indicator.
 *
 * Read the values actually applied to an account with:
 *   aws service-quotas list-service-quotas --service-code bedrock \
 *     --query "Quotas[?contains(QuotaName,'tokens per minute')]"
 */
export const OBSERVABILITY_DEFAULT_BEDROCK_TPM_QUOTAS: { [modelId: string]: number } = {};

/**
 * Observability configuration.
 *
 * Precedence per field: CDK_OBSERVABILITY_* env var, then the flat dotted
 * context key, then a nested `observability` object, then the default constant.
 */
export interface ObservabilityConfig {
  /** Create the SNS alarm topic and route every alarm to it. */
  alarmTopicEnabled: boolean;
  logRetentionDays: number;
  albTarget5xxThreshold: number;
  /** ALB p99 TargetResponseTime floor, in ms. */
  albP99LatencyMs: number;
  /** AgentCore Runtime p99 Latency floor, in ms. */
  agentCoreLatencyMs: number;
  agentCoreErrorThreshold: number;
  /** Chat Runtime streams dropped mid-turn per hour above which to alarm. */
  chatStreamDropThreshold: number;
  /**
   * Concurrent AgentCore Runtime sessions above which to alarm. A cost signal
   * (Runtime bills memory for session lifetime), not a quota one.
   */
  agentCoreActiveSessionThreshold: number;
  lambdaErrorThreshold: number;
  lambdaDurationPercentOfTimeout: number;
  dynamoThrottleThreshold: number;
  ecsCpuPercent: number;
  ecsMemoryPercent: number;

  promptCacheAvoidableMissThreshold: number;
  promptCacheWastedUsdThreshold: number;
  promptCacheSessionWastedUsdThreshold: number;

  /** 6-hour `PreludeTotalMs` p50 (ms) that fires `turn-prelude-p50`; `0` creates no alarm. */
  turnPreludeP50Ms: number;
  /** Turns a 6-hour period needs before its p50 counts toward that alarm. */
  turnPreludeMinTurns: number;

  /** Percent of a model's TPM quota at which its usage alarm fires. */
  bedrockTpmQuotaPercent: number;
  /**
   * Per-model TPM quotas keyed by `ModelId`. Empty creates no quota alarms at
   * all; see OBSERVABILITY_DEFAULT_BEDROCK_TPM_QUOTAS for why there is no
   * shippable default.
   */
  bedrockTpmQuotas: { [modelId: string]: number };

  xraySamplingRate: number;
  xraySamplingReservoir: number;
  xrayInsightsNotifications: boolean;
  /** AgentCore APPLICATION_LOGS vended delivery. Off by default: the records
   *  carry full prompts and responses, so it is both high-volume and PII. */
  agentCoreApplicationLogsEnabled: boolean;
  /**
   * Daily sweep that applies `logRetentionDays` to every generation of this
   * deployment's AgentCore Runtime log groups, including ones left behind by
   * a replaced Runtime. On by default; `false` for an account whose
   * governance requires longer retention.
   */
  runtimeLogRetentionSweepEnabled: boolean;
}

/**
 * Load and validate configuration from CDK context
 * @param scope The CDK construct scope
 * @returns Validated AppConfig object
 */
export function loadConfig(scope: cdk.App): AppConfig {
  // Load required configuration from environment variables or context
  const projectPrefix = process.env.CDK_PROJECT_PREFIX || scope.node.tryGetContext('projectPrefix');
  const tokenExchangeUrl =
    process.env.CDK_TOKEN_EXCHANGE_URL
    || scope.node.tryGetContext('tokenExchange')?.url
    || '';
  const tokenExchangeClientId =
    process.env.CDK_TOKEN_EXCHANGE_CLIENT_ID
    || scope.node.tryGetContext('tokenExchange')?.clientId
    || '';
  const awsRegion = process.env.CDK_AWS_REGION || scope.node.tryGetContext('awsRegion');
  
  // Validate required variables
  if (!projectPrefix) {
    throw new Error(
      'CDK_PROJECT_PREFIX is required. ' +
      'Set this environment variable to your desired resource name prefix ' +
      '(e.g., "mycompany-agentcore" or "mycompany-agentcore-prod")'
    );
  }
  
  if (!awsRegion) {
    throw new Error(
      'CDK_AWS_REGION is required. ' +
      'Set this environment variable to your target AWS region ' +
      '(e.g., "us-east-1", "us-west-2", "eu-west-1")'
    );
  }
  
  // AWS Account can come from environment variable or context
  const awsAccount = process.env.CDK_AWS_ACCOUNT ||
                     scope.node.tryGetContext('awsAccount') || 
                     process.env.CDK_DEFAULT_ACCOUNT ||
                     process.env.AWS_ACCOUNT_ID;
  
  if (!awsAccount) {
    throw new Error(
      'CDK_AWS_ACCOUNT is required. ' +
      'Set this environment variable to your AWS account ID ' +
      '(e.g., "123456789012")'
    );
  }

  // Validate AWS account and region
  validateAwsAccount(awsAccount);
  validateAwsRegion(awsRegion);

  // Large document attachments: default ON with a kill switch. Read once here
  // because folder attachments' default follows it.
  const largeDocumentAttachmentsEnabled: boolean = process.env.CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED
    ? process.env.CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED.trim().toLowerCase() !== 'false'
    : scope.node.tryGetContext('largeDocumentAttachments')?.enabled ?? true;

  // Top-level shared CORS origins — always includes https://{domainName} when set.
  // CDK_CORS_ORIGINS provides ADDITIONAL origins on top of the domain.
  const domainName = process.env.CDK_DOMAIN_NAME || scope.node.tryGetContext('domainName');
  const extraCorsOrigins = process.env.CDK_CORS_ORIGINS
    || scope.node.tryGetContext('corsOrigins')
    || '';
  // Build corsOrigins: domain-derived origin first, then any extras
  const corsOriginParts: string[] = [];
  if (domainName) {
    corsOriginParts.push(`https://${domainName}`);
  }
  if (extraCorsOrigins) {
    corsOriginParts.push(extraCorsOrigins);
  }
  const corsOrigins = corsOriginParts.join(',');

  // Load app version from environment variable or CDK context
  const appVersion = process.env.CDK_APP_VERSION || scope.node.tryGetContext('appVersion') || 'unknown';

  const config: AppConfig = {
    projectPrefix,
    appVersion,
    awsAccount,
    awsRegion,
    production: parseBooleanEnv(process.env.CDK_PRODUCTION) ?? scope.node.tryGetContext('production'),
    retainDataOnDelete: parseBooleanEnv(process.env.CDK_RETAIN_DATA_ON_DELETE) ?? scope.node.tryGetContext('retainDataOnDelete'),
    vpcCidr: scope.node.tryGetContext('vpcCidr'),
    corsOrigins,
    domainName,
    infrastructureHostedZoneDomain: process.env.CDK_HOSTED_ZONE_DOMAIN || scope.node.tryGetContext('infrastructureHostedZoneDomain'),
    manageDnsRecords: parseBooleanEnv(process.env.CDK_MANAGE_DNS_RECORDS)
      ?? scope.node.tryGetContext('manageDnsRecords')
      ?? true,
    albSubdomain: process.env.CDK_ALB_SUBDOMAIN || scope.node.tryGetContext('albSubdomain'),
    albRestrictToCloudFront: parseBooleanEnv(process.env.CDK_ALB_RESTRICT_TO_CLOUDFRONT)
      // Context may arrive as a boolean (cdk.context.json) or a string
      // (`--context albRestrictToCloudFront=false`); normalise to a string.
      ?? parseBooleanEnv(
        scope.node.tryGetContext('albRestrictToCloudFront') === undefined
          ? undefined
          : String(scope.node.tryGetContext('albRestrictToCloudFront')),
      )
      ?? true,
    certificateArn: process.env.CDK_CERTIFICATE_ARN || scope.node.tryGetContext('certificateArn'),
    cloudfrontCertificateArn: process.env.CDK_CLOUDFRONT_CERTIFICATE_ARN || scope.node.tryGetContext('cloudfrontCertificateArn'),
    cognito: {
      domainPrefix: process.env.CDK_COGNITO_DOMAIN_PREFIX
        || scope.node.tryGetContext('cognito')?.domainPrefix
        || projectPrefix,
      callbackUrls: process.env.CDK_COGNITO_CALLBACK_URLS?.split(',')
        .map((s) => s.trim()).filter(Boolean)
        || scope.node.tryGetContext('cognito')?.callbackUrls,
      logoutUrls: process.env.CDK_COGNITO_LOGOUT_URLS?.split(',')
        .map((s) => s.trim()).filter(Boolean)
        || scope.node.tryGetContext('cognito')?.logoutUrls,
      supportedIdentityProviders: process.env.CDK_COGNITO_SUPPORTED_IDPS?.split(',')
        .map((s) => s.trim()).filter(Boolean)
        || scope.node.tryGetContext('cognito')?.supportedIdentityProviders,
      passwordMinLength: parseIntEnv(process.env.CDK_COGNITO_PASSWORD_MIN_LENGTH)
        || scope.node.tryGetContext('cognito')?.passwordMinLength
        || 8,
      selfSignUpEnabled: parseBooleanEnv(process.env.CDK_COGNITO_SELF_SIGNUP_ENABLED)
        ?? scope.node.tryGetContext('cognito')?.selfSignUpEnabled
        ?? false,
    },
    frontend: {
      certificateArn: process.env.CDK_FRONTEND_CERTIFICATE_ARN || scope.node.tryGetContext('frontend').certificateArn,
      bucketName: process.env.CDK_FRONTEND_BUCKET_NAME || scope.node.tryGetContext('frontend')?.bucketName,
      cloudFrontPriceClass: process.env.CDK_FRONTEND_CLOUDFRONT_PRICE_CLASS || scope.node.tryGetContext('frontend')?.cloudFrontPriceClass,
      // Default ON with a kill switch, same empty-string-safe ternary as
      // `projects` below: the workflow forwards an EMPTY STRING when the
      // variable is unset, so treat empty/unset as the default (on) and only
      // the literal "false" as the kill switch.
      accessLogsEnabled: process.env.CDK_FRONTEND_ACCESS_LOGS_ENABLED
        ? process.env.CDK_FRONTEND_ACCESS_LOGS_ENABLED !== 'false'
        : scope.node.tryGetContext('frontend')?.accessLogsEnabled ?? true,
    },
    appApi: {
      // Precedence for every sizing knob: env var > FLAT dotted context >
      // nested context object.
      //
      // The flat form is not optional. `--context appApi.cpu=2048` — which is
      // exactly what scripts/common/load-env.sh emits — sets the flat key
      // context['appApi.cpu']; it does NOT build a nested { appApi: { cpu } }.
      // Reading only the nested form accepted the operator's flag and silently
      // ignored it, so every --context sizing override was dead. Same failure
      // mode as the observability tunables (see OBSERVABILITY_DEFAULT_* notes).
      //
      // `??` rather than `||` throughout: parseIntEnv already maps '' and
      // unparseable input to undefined, so `??` is safe, and it stops a
      // legitimate 0 (e.g. desiredCount: 0 to park an environment) from being
      // swallowed as falsy.
      cpu: parseIntEnv(process.env.CDK_APP_API_CPU)
        ?? parseIntEnv(scope.node.tryGetContext('appApi.cpu'))
        ?? scope.node.tryGetContext('appApi')?.cpu,
      memory: parseIntEnv(process.env.CDK_APP_API_MEMORY)
        ?? parseIntEnv(scope.node.tryGetContext('appApi.memory'))
        ?? scope.node.tryGetContext('appApi')?.memory,
      desiredCount: parseIntEnv(process.env.CDK_APP_API_DESIRED_COUNT)
        ?? parseIntEnv(scope.node.tryGetContext('appApi.desiredCount'))
        ?? scope.node.tryGetContext('appApi')?.desiredCount,
      maxCapacity: parseIntEnv(process.env.CDK_APP_API_MAX_CAPACITY)
        ?? parseIntEnv(scope.node.tryGetContext('appApi.maxCapacity'))
        ?? scope.node.tryGetContext('appApi')?.maxCapacity,
      // Same precedence as the sizing knobs, then the committed default.
      // requireWholeNumber first: parseIntEnv would turn "8.5" into 8 and
      // "abc" into the default, hiding a typo behind a silently different cap.
      apiConverseMaxInFlight:
        parseIntEnv(requireWholeNumber(
          'CDK_APP_API_CONVERSE_MAX_IN_FLIGHT', process.env.CDK_APP_API_CONVERSE_MAX_IN_FLIGHT))
        ?? parseIntEnv(requireWholeNumber(
          'context appApi.apiConverseMaxInFlight', scope.node.tryGetContext('appApi.apiConverseMaxInFlight')))
        ?? parseIntEnv(requireWholeNumber(
          'context appApi.apiConverseMaxInFlight', scope.node.tryGetContext('appApi')?.apiConverseMaxInFlight))
        ?? API_CONVERSE_MAX_IN_FLIGHT_DEFAULT,
      additionalCorsOrigins: process.env.CDK_APP_API_CORS_ORIGINS || scope.node.tryGetContext('appApi')?.additionalCorsOrigins,
      nativeAuthRedirectUris: parseNativeAuthRedirectUris(
        parseListEnv(process.env.CDK_NATIVE_AUTH_REDIRECT_URIS)
        ?? scope.node.tryGetContext('appApi')?.nativeAuthRedirectUris,
      ),
    },
    inferenceApi: {
      additionalCorsOrigins: process.env.CDK_INFERENCE_API_CORS_ORIGINS || scope.node.tryGetContext('inferenceApi')?.additionalCorsOrigins,
      // env var > flat context > nested context > default. `||`, not `??`:
      // an unset GitHub variable arrives as '' and must fall through.
      runtimePlatformVersion:
        process.env.CDK_AGENTCORE_RUNTIME_PLATFORM_VERSION?.trim()
        || scope.node.tryGetContext('inferenceApi.runtimePlatformVersion')
        || scope.node.tryGetContext('inferenceApi')?.runtimePlatformVersion
        || AGENTCORE_RUNTIME_PLATFORM_VERSION_DEFAULT,
      // Opt-in while in development (CLAUDE.md "Feature flags"): only the
      // literal "true" turns it on; an unset workflow variable arrives as ""
      // and is off. The construct applies it on V2 only.
      runtimeWarmupHookEnabled: process.env.CDK_AGENTCORE_RUNTIME_WARMUP_HOOK_ENABLED
        ? process.env.CDK_AGENTCORE_RUNTIME_WARMUP_HOOK_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('inferenceApi.runtimeWarmupHookEnabled')
          ?? scope.node.tryGetContext('inferenceApi')?.runtimeWarmupHookEnabled
          ?? false,
      // Same chain. Unset (or '', an unset GitHub variable) keeps the
      // original Runtime name, so the template is unchanged.
      runtimeGeneration:
        process.env.CDK_AGENTCORE_RUNTIME_GENERATION?.trim()
        || scope.node.tryGetContext('inferenceApi.runtimeGeneration')
        || scope.node.tryGetContext('inferenceApi')?.runtimeGeneration
        || undefined,
    },
    ragIngestion: {
      additionalCorsOrigins: process.env.CDK_RAG_CORS_ORIGINS || scope.node.tryGetContext('ragIngestion')?.additionalCorsOrigins,
      lambdaMemorySize: parseIntEnv(process.env.CDK_RAG_LAMBDA_MEMORY) || scope.node.tryGetContext('ragIngestion')?.lambdaMemorySize,
      lambdaTimeout: parseIntEnv(process.env.CDK_RAG_LAMBDA_TIMEOUT) || scope.node.tryGetContext('ragIngestion')?.lambdaTimeout,
      embeddingModel: process.env.CDK_RAG_EMBEDDING_MODEL || scope.node.tryGetContext('ragIngestion')?.embeddingModel,
      vectorDimension: parseIntEnv(process.env.CDK_RAG_VECTOR_DIMENSION) || scope.node.tryGetContext('ragIngestion')?.vectorDimension,
      vectorDistanceMetric: process.env.CDK_RAG_DISTANCE_METRIC || scope.node.tryGetContext('ragIngestion')?.vectorDistanceMetric,
    },
    kbSync: {
      // Default ON with a kill switch: enabled unless explicitly disabled.
      // The workflow forwards `${{ vars.CDK_KB_SYNC_ENABLED }}`, which is an
      // EMPTY STRING when the variable is unset — so treat empty/unset as
      // "use the default (on)" and only the literal "false" as the off
      // switch. A `kbSync.enabled` cdk.json context can also force it off.
      enabled: process.env.CDK_KB_SYNC_ENABLED
        ? process.env.CDK_KB_SYNC_ENABLED !== 'false'
        : scope.node.tryGetContext('kbSync')?.enabled ?? true,
    },
    // Managed knowledge bases (.kiro/specs/managed-kb-migration).
    //
    // `newDefault` is default ON (new knowledge bases are born managed;
    // `=false` opts out). The other three stay OPT-IN, inverting the
    // default-ON idiom used by the flags above and below, because they
    // migrate existing corpora or delete. An EMPTY STRING resolves to
    // each flag's default literal (Requirement 19.8): `parseBooleanEnv`
    // returns undefined for both unset and empty — which is exactly what
    // an unset GitHub Actions variable forwards — so the `??` chain falls
    // through to cdk.json context and then to the literal. Deliberately NOT
    // the `X ? X !== 'false' : default` shape used by kbSync /
    // scheduledRuns / skills: that shape reads an unset (empty-string)
    // variable as the default, which is correct when the default is ON
    // and catastrophic when it is OFF.
    //
    // Precedence, highest first:
    //   1. CDK_MANAGED_KB_* environment variable
    //   2. `--context managedKb.<flag>=...` from build_cdk_context_params
    //   3. a nested `managedKb: { ... }` object in cdk.context.json
    //   4. the default (for newDefault, whether the region has Managed
    //      Knowledge Bases; false for the rest)
    //
    // Step 2 reads the FLAT dotted key on purpose. `--context a.b=c` sets
    // context["a.b"], it does NOT build a nested object — verified
    // empirically: with `--context probe.flag=true`,
    // tryGetContext('probe.flag') is the string "true" while
    // tryGetContext('probe') is undefined. So a section that reads only
    // `tryGetContext('managedKb')?.flag` silently ignores its own
    // --context flag, which is the state the sibling dotted flags in
    // load-env.sh are in. Reading both keys is what makes the documented
    // GitHub-variable → workflow → load-env → synth/deploy → config
    // chain actually deliver a value. Do not "simplify" this away.
    managedKb: {
      newDefault:
        parseBooleanEnv(process.env.CDK_MANAGED_KB_NEW_DEFAULT)
        ?? parseBooleanEnv(scope.node.tryGetContext('managedKb.newDefault'))
        ?? scope.node.tryGetContext('managedKb')?.newDefault
        ?? isManagedKbRegion(awsRegion),
      migrationEnabled:
        parseBooleanEnv(process.env.CDK_MANAGED_KB_MIGRATION_ENABLED)
        ?? parseBooleanEnv(scope.node.tryGetContext('managedKb.migrationEnabled'))
        ?? scope.node.tryGetContext('managedKb')?.migrationEnabled
        ?? false,
      reconcilerArmed:
        parseBooleanEnv(process.env.CDK_MANAGED_KB_RECONCILER_ARMED)
        ?? parseBooleanEnv(scope.node.tryGetContext('managedKb.reconcilerArmed'))
        ?? scope.node.tryGetContext('managedKb')?.reconcilerArmed
        ?? false,
      docReconcilerArmed:
        parseBooleanEnv(process.env.CDK_MANAGED_KB_DOC_RECONCILER_ARMED)
        ?? parseBooleanEnv(scope.node.tryGetContext('managedKb.docReconcilerArmed'))
        ?? scope.node.tryGetContext('managedKb')?.docReconcilerArmed
        ?? false,
      // Byte caps in BYTES so no consumer has to guess a unit. The
      // standard tier is deliberately below the 1 GB user-files
      // precedent (Requirement 12.2).
      //
      // Same three-step precedence as the flags above, and for the same
      // reason: step 2 reads the FLAT dotted key that
      // `--context managedKb.perOwnerDefaultBytes=...` actually sets.
      // Without it, load-env.sh's --context flag for these tunables
      // would be accepted by the CLI and then silently ignored.
      perOwnerDefaultBytes:
        parseIntEnv(process.env.CDK_MANAGED_KB_PER_OWNER_BYTES)
        ?? parseIntEnv(scope.node.tryGetContext('managedKb.perOwnerDefaultBytes'))
        ?? scope.node.tryGetContext('managedKb')?.perOwnerDefaultBytes
        ?? MANAGED_KB_DEFAULT_PER_OWNER_BYTES,
      perOwnerElevatedBytes:
        parseIntEnv(process.env.CDK_MANAGED_KB_PER_OWNER_ELEVATED_BYTES)
        ?? parseIntEnv(scope.node.tryGetContext('managedKb.perOwnerElevatedBytes'))
        ?? scope.node.tryGetContext('managedKb')?.perOwnerElevatedBytes
        ?? MANAGED_KB_ELEVATED_PER_OWNER_BYTES,
      perKnowledgeBaseCeilingBytes:
        parseIntEnv(process.env.CDK_MANAGED_KB_PER_KB_CEILING_BYTES)
        ?? parseIntEnv(scope.node.tryGetContext('managedKb.perKnowledgeBaseCeilingBytes'))
        ?? scope.node.tryGetContext('managedKb')?.perKnowledgeBaseCeilingBytes
        ?? MANAGED_KB_PER_KB_CEILING_BYTES,
      // Not prefixed MANAGED_KB_: it also bounds a classic knowledge base's
      // uploads (downward only), and it is what the SPA shows in the dropzone.
      uploadMaxFileBytes:
        parseIntEnv(process.env.CDK_KB_UPLOAD_MAX_FILE_BYTES)
        ?? parseIntEnv(scope.node.tryGetContext('managedKb.uploadMaxFileBytes'))
        ?? scope.node.tryGetContext('managedKb')?.uploadMaxFileBytes
        ?? KB_UPLOAD_MAX_FILE_BYTES,
      retentionWindowDays:
        parseIntEnv(process.env.CDK_MANAGED_KB_RETENTION_WINDOW_DAYS)
        ?? parseIntEnv(scope.node.tryGetContext('managedKb.retentionWindowDays'))
        ?? scope.node.tryGetContext('managedKb')?.retentionWindowDays
        ?? MANAGED_KB_RETENTION_WINDOW_DAYS,
      // Fleet-level alarm thresholds (Requirement 12.13). Same three-step
      // precedence as everything above, INCLUDING the flat dotted read —
      // load-env.sh emits `--context managedKb.storageAlarmGb=...` and
      // `--context managedKb.dailyCostAlarmUsd=...`, which set the flat
      // keys `context['managedKb.storageAlarmGb']` /
      // `context['managedKb.dailyCostAlarmUsd']`. Omitting the dotted read
      // makes the CLI accept those flags and then silently ignore them, so
      // an operator who raises a threshold via context keeps the old one
      // and only finds out when an alarm fires at the wrong number.
      storageAlarmGb:
        parseIntEnv(process.env.CDK_MANAGED_KB_STORAGE_ALARM_GB)
        ?? parseIntEnv(scope.node.tryGetContext('managedKb.storageAlarmGb'))
        ?? scope.node.tryGetContext('managedKb')?.storageAlarmGb
        ?? 500,
      dailyCostAlarmUsd:
        parseIntEnv(process.env.CDK_MANAGED_KB_DAILY_COST_ALARM_USD)
        ?? parseIntEnv(scope.node.tryGetContext('managedKb.dailyCostAlarmUsd'))
        ?? scope.node.tryGetContext('managedKb')?.dailyCostAlarmUsd
        ?? 100,
    },
    scheduledRuns: {
      // Default ON with a kill switch: enabled unless explicitly disabled.
      // The workflow forwards `${{ vars.CDK_SCHEDULED_RUNS_ENABLED }}`,
      // which is an EMPTY STRING when the variable is unset — so treat
      // empty/unset as "use the default (on)" and only the literal "false"
      // as the off switch. A `scheduledRuns.enabled` cdk.json context can
      // also force it off. (Same ternary as kbSync above — keep in sync.)
      enabled: process.env.CDK_SCHEDULED_RUNS_ENABLED
        ? process.env.CDK_SCHEDULED_RUNS_ENABLED !== 'false'
        : scope.node.tryGetContext('scheduledRuns')?.enabled ?? true,
    },
    proactiveRuns: {
      // Opt-in while in development: the workflow forwards an EMPTY STRING
      // when the variable is unset, which falls through to the context and
      // then to off. Only "true" (any case) turns it on.
      enabled: process.env.CDK_PROACTIVE_RUNS_ENABLED
        ? process.env.CDK_PROACTIVE_RUNS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('proactiveRuns')?.enabled ?? false,
      // Same opt-in ternary. Read through `watchTriageOn`, which also needs
      // `enabled`, never on its own.
      watchTriageEnabled: process.env.CDK_WATCH_TRIAGE_ENABLED
        ? process.env.CDK_WATCH_TRIAGE_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('proactiveRuns')?.watchTriageEnabled ?? false,
      // Same opt-in ternary. Read through `standingThreadsOn`, never on its own.
      standingThreadsEnabled: process.env.CDK_STANDING_THREADS_ENABLED
        ? process.env.CDK_STANDING_THREADS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('proactiveRuns')?.standingThreadsEnabled ?? false,
      // Configuration: the workflow forwards '' when unset, which means the default.
      scheduleDefaultMaxCostPerDay: parseScheduleDefaultMaxCostPerDay(
        process.env.CDK_SCHEDULE_DEFAULT_MAX_COST_PER_DAY ||
          scope.node.tryGetContext('proactiveRuns')?.scheduleDefaultMaxCostPerDay,
      ),
    },
    platformCosts: {
      // Default OFF, opt-in — see PlatformCostsConfig for why this one does
      // not follow the default-on pattern above. Only the literal "true"
      // enables; an empty/unset workflow variable leaves it off. A
      // `platformCosts.enabled: true` cdk.json context also enables it.
      enabled: process.env.CDK_PLATFORM_COSTS_ENABLED
        ? process.env.CDK_PLATFORM_COSTS_ENABLED === 'true'
        : scope.node.tryGetContext('platformCosts')?.enabled ?? false,
    },
    evalWorld: {
      // Default OFF, opt-in test infrastructure (EvalWorldConfig). Only the literal "true"
      // enables; the workflow forwards '' when unset.
      enabled: process.env.CDK_EVAL_WORLD_ENABLED
        ? process.env.CDK_EVAL_WORLD_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('evalWorld')?.enabled === true,
    },
    feedbackEvalSampling: {
      // Default OFF, opt-in (the `fineTuning`-style deferred pattern inverted):
      // only the literal "true" enables. Sending real conversations to an
      // AWS-managed judge is the scoping decision the evaluations spike says to
      // make explicitly per environment — a workflow's empty/unset variable must
      // never make it. A `feedbackEvalSampling.enabled: true` cdk.json context
      // also enables it.
      enabled: process.env.CDK_FEEDBACK_EVAL_SAMPLING_ENABLED
        ? process.env.CDK_FEEDBACK_EVAL_SAMPLING_ENABLED === 'true'
        : scope.node.tryGetContext('feedbackEvalSampling')?.enabled ?? false,
    },
    memorySpaces: {
      // Default ON with a kill switch: Memory Spaces is a complete feature and
      // ships enabled for every deployer (opt-out, not opt-in — matches kbSync /
      // scheduledRuns). The table + bucket are provisioned unconditionally, so this
      // only toggles the runtime MEMORY_SPACES_ENABLED env var. The workflow forwards
      // an EMPTY STRING when the variable is unset, so treat empty/unset as the
      // default (on) and only the literal "false" as the kill switch. A
      // `memorySpaces.enabled: false` cdk.json context can also disable it.
      enabled: process.env.CDK_MEMORY_SPACES_ENABLED
        ? process.env.CDK_MEMORY_SPACES_ENABLED !== 'false'
        : scope.node.tryGetContext('memorySpaces')?.enabled ?? true,
    },
    projects: {
      // Default ON with a kill switch (CLAUDE.md "Feature flags"): only the literal
      // "false" turns it off. The workflow forwards an EMPTY STRING when the
      // variable is unset, which falls through to the context and then to on.
      enabled: process.env.CDK_PROJECTS_ENABLED
        ? process.env.CDK_PROJECTS_ENABLED.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('projects')?.enabled ?? true,
    },
    userGrants: {
      // Default ON with a kill switch, same parsing as projects above.
      enabled: process.env.CDK_USER_GRANTS_ENABLED
        ? process.env.CDK_USER_GRANTS_ENABLED.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('userGrants')?.enabled ?? true,
    },
    sessionPrewarm: {
      // Opt-in while in development (CLAUDE.md "Feature flags"): only the literal
      // "true" turns it on; an unset workflow variable arrives as "" and is off.
      enabled: process.env.CDK_SESSION_PREWARM_ENABLED
        ? process.env.CDK_SESSION_PREWARM_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('sessionPrewarm')?.enabled ?? false,
      // Opt-in while in development, same parsing as above; true only while
      // `enabled` is (see sessionPrewarmPrepareOn).
      prepareEnabled: process.env.CDK_SESSION_PREWARM_PREPARE_ENABLED
        ? process.env.CDK_SESSION_PREWARM_PREPARE_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('sessionPrewarm')?.prepareEnabled ?? false,
      // requireWholeNumber so a typo fails synth rather than running another
      // holdout than the operator meant; '' (unset GitHub variable) is the default.
      prepareHoldoutPercent:
        parseIntEnv(requireWholeNumber(
          'CDK_SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT', process.env.CDK_SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT))
        ?? parseIntEnv(requireWholeNumber(
          'context sessionPrewarm.prepareHoldoutPercent', scope.node.tryGetContext('sessionPrewarm')?.prepareHoldoutPercent))
        ?? 0,
    },
    handoffs: {
      // Opt-in while in development, same parsing as sessionPrewarm above.
      enabled: process.env.CDK_HANDOFFS_ENABLED
        ? process.env.CDK_HANDOFFS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('handoffs')?.enabled ?? false,
      briefEnabled: process.env.CDK_HANDOFF_BRIEF_ENABLED
        ? process.env.CDK_HANDOFF_BRIEF_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('handoffs')?.briefEnabled ?? false,
      suggestionsEnabled: process.env.CDK_HANDOFF_SUGGESTIONS_ENABLED
        ? process.env.CDK_HANDOFF_SUGGESTIONS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('handoffs')?.suggestionsEnabled ?? false,
    },
    workflowRuns: {
      // Opt-in while in development, same parsing as sessionPrewarm above.
      enabled: process.env.CDK_WORKFLOW_RUNS_ENABLED
        ? process.env.CDK_WORKFLOW_RUNS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('workflowRuns')?.enabled ?? false,
    },
    workflows: {
      // Opt-in while in development, same parsing as sessionPrewarm above.
      enabled: process.env.CDK_WORKFLOWS_ENABLED
        ? process.env.CDK_WORKFLOWS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('workflows')?.enabled ?? false,
      promptStepsEnabled: process.env.CDK_PROMPT_STEPS_ENABLED
        ? process.env.CDK_PROMPT_STEPS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('workflows')?.promptStepsEnabled ?? false,
      checklistStepsEnabled: process.env.CDK_CHECKLIST_STEPS_ENABLED
        ? process.env.CDK_CHECKLIST_STEPS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('workflows')?.checklistStepsEnabled ?? false,
    },
    agentVersionPinning: {
      // Opt-in while in development, same parsing as sessionPrewarm above.
      enabled: process.env.CDK_AGENT_VERSION_PINNING_ENABLED
        ? process.env.CDK_AGENT_VERSION_PINNING_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('agentVersionPinning')?.enabled ?? false,
    },
    sessionRewind: {
      // Default ON with a kill switch, same parsing as projects above.
      enabled: process.env.CDK_SESSION_REWIND_ENABLED
        ? process.env.CDK_SESSION_REWIND_ENABLED.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('sessionRewind')?.enabled ?? true,
    },
    sessionFork: {
      // Default ON with a kill switch, same parsing as projects above.
      enabled: process.env.CDK_SESSION_FORK_ENABLED
        ? process.env.CDK_SESSION_FORK_ENABLED.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('sessionFork')?.enabled ?? true,
    },
    quotaRequests: {
      // Opt-in while in development, same parsing as sessionPrewarm above.
      enabled: process.env.CDK_QUOTA_REQUESTS_ENABLED
        ? process.env.CDK_QUOTA_REQUESTS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('quotaRequests')?.enabled ?? false,
    },
    compactionSettings: {
      // Opt-in while in development, same parsing as quotaRequests above.
      enabled: process.env.CDK_COMPACTION_SETTINGS_ENABLED
        ? process.env.CDK_COMPACTION_SETTINGS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('compactionSettings')?.enabled ?? false,
    },
    apiKeyGateway: {
      // Opt-in while in development, same parsing as quotaRequests above.
      enabled: process.env.CDK_API_KEY_GATEWAY_ENABLED
        ? process.env.CDK_API_KEY_GATEWAY_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('apiKeyGateway')?.enabled ?? false,
    },
    awsLimits: {
      // Opt-in while in development, same parsing as quotaRequests above.
      enabled: process.env.CDK_AWS_LIMITS_ENABLED
        ? process.env.CDK_AWS_LIMITS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('awsLimits')?.enabled ?? false,
    },
    personalAssistants: {
      // Opt-in while in development, same parsing as quotaRequests above.
      // Read through `personalAssistantsOn`, never on its own.
      enabled: process.env.CDK_PERSONAL_ASSISTANTS_ENABLED
        ? process.env.CDK_PERSONAL_ASSISTANTS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('personalAssistants')?.enabled ?? false,
    },
    pushNotifications: {
      // Opt-in while in development, same parsing as quotaRequests above.
      enabled: process.env.CDK_PUSH_NOTIFICATIONS_ENABLED
        ? process.env.CDK_PUSH_NOTIFICATIONS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('pushNotifications')?.enabled ?? false,
      // Unset GitHub variables arrive as "", which means not configured.
      apnsTeamId: (process.env.CDK_APNS_TEAM_ID ?? scope.node.tryGetContext('pushNotifications')?.apnsTeamId ?? '').trim(),
      apnsKeyId: (process.env.CDK_APNS_KEY_ID ?? scope.node.tryGetContext('pushNotifications')?.apnsKeyId ?? '').trim(),
      apnsBundleId: (process.env.CDK_APNS_BUNDLE_ID ?? scope.node.tryGetContext('pushNotifications')?.apnsBundleId ?? '').trim(),
    },
    organizeLists: {
      // Opt-in while in development, same parsing as quotaRequests above.
      enabled: process.env.CDK_ORGANIZE_LISTS_ENABLED
        ? process.env.CDK_ORGANIZE_LISTS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('organizeLists')?.enabled ?? false,
    },
    clientTurnTiming: {
      // Default ON with a kill switch, same parsing as projects above.
      enabled: process.env.CDK_CLIENT_TURN_TIMING_ENABLED
        ? process.env.CDK_CLIENT_TURN_TIMING_ENABLED.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('clientTurnTiming')?.enabled ?? true,
    },
    legacySsmParameters: {
      // Default ON until the release after the manifests ship.
      enabled: process.env.CDK_LEGACY_SSM_PARAMETERS
        ? process.env.CDK_LEGACY_SSM_PARAMETERS.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('legacySsmParameters')?.enabled ?? true,
    },
    ttftProbe: {
      // Configuration, not a flag: unset workflow variables arrive as "".
      userId: (process.env.CDK_TTFT_PROBE_USER_ID || scope.node.tryGetContext('ttftProbe')?.userId || '').trim(),
      modelId: (process.env.CDK_TTFT_PROBE_MODEL_ID || scope.node.tryGetContext('ttftProbe')?.modelId || '').trim(),
    },
    // Project-memory content lint: configuration of Shared Projects, not a flag.
    // The workflow forwards an EMPTY STRING when a variable is unset, which falls
    // through to the context and then to the defaults (warn, no patterns).
    memoryLint: parseMemoryLintConfig(
      process.env.CDK_MEMORY_LINT_MODE || scope.node.tryGetContext('memoryLint')?.mode,
      process.env.CDK_MEMORY_SENSITIVE_PATTERNS || scope.node.tryGetContext('memoryLint')?.sensitivePatterns,
    ),
    conversationIndex: {
      // Opt-in while in development, same parsing as projects above.
      enabled: process.env.CDK_CONVERSATION_INDEX_ENABLED
        ? process.env.CDK_CONVERSATION_INDEX_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('conversationIndex')?.enabled ?? false,
    },
    conversationSearch: {
      // Default on: the workflow forwards an EMPTY STRING when the variable is
      // unset, which falls through to the context and then to on. Only the
      // literal "false" (any case) is the off switch.
      enabled: process.env.CDK_CONVERSATION_SEARCH_ENABLED
        ? process.env.CDK_CONVERSATION_SEARCH_ENABLED.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('conversationSearch')?.enabled ?? true,
    },
    platformSelfService: {
      // Opt-in while in development (CLAUDE.md "Feature flags"): only the literal
      // "true" turns it on. The workflow forwards an EMPTY STRING when the variable
      // is unset, which falls through to the context and then to off. Sets
      // PLATFORM_SELF_SERVICE_ENABLED on the inference-api runtime only.
      enabled: process.env.CDK_PLATFORM_SELF_SERVICE_ENABLED
        ? process.env.CDK_PLATFORM_SELF_SERVICE_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('platformSelfService')?.enabled ?? false,
    },
    skills: {
      // Default ON with a kill switch (house style, mirroring memorySpaces /
      // scheduledRuns): the workflow forwards an EMPTY STRING when the variable is
      // unset, so treat empty/unset as the default (on) and only the literal
      // "false" as the kill switch. A `skills.enabled: false` cdk.json context can
      // also force it off. Skills v2 is complete and dogfooded end to end, so it
      // ships on everywhere; the user-facing surfaces stay admin-only via the
      // separate `skills` RBAC capability until GA.
      enabled: process.env.CDK_SKILLS_ENABLED
        ? process.env.CDK_SKILLS_ENABLED !== 'false'
        : scope.node.tryGetContext('skills')?.enabled ?? true,
    },
    skillAuthoring: {
      // Default ON with a kill switch, same parsing as projects above: '' (an
      // unset workflow variable) and anything but "false" are on.
      enabled: process.env.CDK_SKILL_AUTHORING_ENABLED
        ? process.env.CDK_SKILL_AUTHORING_ENABLED.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('skillAuthoring')?.enabled ?? true,
    },
    wordTrackedChanges: {
      // Default ON with a kill switch, same parsing as skillAuthoring above.
      enabled: process.env.CDK_WORD_TRACKED_CHANGES_ENABLED
        ? process.env.CDK_WORD_TRACKED_CHANGES_ENABLED.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('wordTrackedChanges')?.enabled ?? true,
    },
    connectorToolAutoenable: {
      // Default ON with a kill switch, same parsing as skillAuthoring above.
      enabled: process.env.CDK_CONNECTOR_TOOL_AUTOENABLE_ENABLED
        ? process.env.CDK_CONNECTOR_TOOL_AUTOENABLE_ENABLED.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('connectorToolAutoenable')?.enabled ?? true,
    },
    assistantKbFullContext: {
      // Opt-in while in development: '' (an unset workflow variable) and
      // anything but "true" are off.
      enabled: process.env.CDK_ASSISTANT_KB_FULL_CONTEXT_ENABLED
        ? process.env.CDK_ASSISTANT_KB_FULL_CONTEXT_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('assistantKbFullContext')?.enabled ?? false,
      maxTokens: parseFullContextMaxTokens(
        process.env.CDK_ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS,
        scope.node.tryGetContext('assistantKbFullContext')?.maxTokens,
      ),
    },
    agentKnowledgeFiles: {
      // In development: only "true" enables, and an unset GitHub variable
      // arrives as "" rather than undefined.
      enabled: process.env.CDK_AGENT_KNOWLEDGE_FILES_ENABLED
        ? process.env.CDK_AGENT_KNOWLEDGE_FILES_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('agentKnowledgeFiles')?.enabled ?? false,
    },
    meetingTasks: {
      // Opt-in while in development, same parsing as assistantKbFullContext.
      enabled: process.env.CDK_MEETING_TASKS_ENABLED
        ? process.env.CDK_MEETING_TASKS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('meetingTasks')?.enabled ?? false,
    },
    largeDocumentAttachments: {
      // Default ON with a kill switch, same parsing as skillAuthoring above.
      enabled: largeDocumentAttachmentsEnabled,
    },
    attachmentKb: {
      // Opt-in while in development, same parsing as assistantKbFullContext.
      enabled: process.env.CDK_ATTACHMENT_KB_ENABLED
        ? process.env.CDK_ATTACHMENT_KB_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('attachmentKb')?.enabled ?? false,
    },
    folderAttachments: {
      // Default ON with a kill switch, same parsing as skillAuthoring, except that
      // unset follows large-document attachments: a deployment that turns those
      // off loses folder attachments with them instead of failing synth.
      enabled: process.env.CDK_FOLDER_ATTACHMENTS_ENABLED
        ? process.env.CDK_FOLDER_ATTACHMENTS_ENABLED.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('folderAttachments')?.enabled ?? largeDocumentAttachmentsEnabled,
    },
    folderSync: {
      // Default ON with a kill switch, same parsing as skillAuthoring above.
      enabled: process.env.CDK_FOLDER_SYNC_ENABLED
        ? process.env.CDK_FOLDER_SYNC_ENABLED.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('folderSync')?.enabled ?? true,
    },
    sourceProvenance: {
      // Default ON with a kill switch: only "false" turns it off, and an unset
      // GitHub variable arrives as "" (on).
      enabled: process.env.CDK_SOURCE_PROVENANCE_ENABLED
        ? process.env.CDK_SOURCE_PROVENANCE_ENABLED.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('sourceProvenance')?.enabled ?? true,
    },
    attachmentPlan: {
      // In development: only "true" enables, and an unset GitHub variable
      // arrives as "" rather than undefined.
      enabled: process.env.CDK_ATTACHMENT_PLAN_ENABLED
        ? process.env.CDK_ATTACHMENT_PLAN_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('attachmentPlan')?.enabled ?? false,
    },
    mcpElicitation: {
      // In development: only "true" enables, and an unset GitHub variable
      // arrives as "" rather than undefined.
      enabled: process.env.CDK_MCP_ELICITATION_ENABLED
        ? process.env.CDK_MCP_ELICITATION_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('mcpElicitation')?.enabled ?? false,
    },
    releaseLedger: {
      // In development: only "true" enables, and an unset GitHub variable
      // arrives as "" rather than undefined.
      enabled: process.env.CDK_RELEASE_LEDGER_ENABLED
        ? process.env.CDK_RELEASE_LEDGER_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('releaseLedger')?.enabled ?? false,
    },
    webSearchDefaultMaxResults: {
      // In development: only "true" enables, and an unset GitHub variable
      // arrives as "" rather than undefined.
      enabled: process.env.CDK_WEB_SEARCH_DEFAULT_MAX_RESULTS_ENABLED
        ? process.env.CDK_WEB_SEARCH_DEFAULT_MAX_RESULTS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('webSearchDefaultMaxResults')?.enabled ?? false,
    },
    concurrentToolExecution: {
      // In development: only "true" enables, and an unset GitHub variable
      // arrives as "" rather than undefined.
      enabled: process.env.CDK_CONCURRENT_TOOL_EXECUTION_ENABLED
        ? process.env.CDK_CONCURRENT_TOOL_EXECUTION_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('concurrentToolExecution')?.enabled ?? false,
    },
    idleReturnTrim: {
      // In development: only "true" enables, and an unset GitHub variable
      // arrives as "" rather than undefined.
      enabled: process.env.CDK_IDLE_RETURN_TRIM_ENABLED
        ? process.env.CDK_IDLE_RETURN_TRIM_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('idleReturnTrim')?.enabled ?? false,
    },
    wordSkillScripts: {
      // In development: only "true" enables, and an unset GitHub variable
      // arrives as "" rather than undefined.
      enabled: process.env.CDK_WORD_SKILL_SCRIPTS_ENABLED
        ? process.env.CDK_WORD_SKILL_SCRIPTS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('wordSkillScripts')?.enabled ?? false,
    },
    codeSandbox: {
      // In development: only "true" enables, and an unset GitHub variable
      // arrives as "" rather than undefined.
      enabled: process.env.CDK_CODE_SANDBOX_ENABLED
        ? process.env.CDK_CODE_SANDBOX_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('codeSandbox')?.enabled ?? false,
    },
    codeSandboxOffice: {
      // In development: only "true" enables, and an unset GitHub variable
      // arrives as "" rather than undefined.
      enabled: process.env.CDK_CODE_SANDBOX_OFFICE_ENABLED
        ? process.env.CDK_CODE_SANDBOX_OFFICE_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('codeSandboxOffice')?.enabled ?? false,
    },
    converseDocumentsAsText: {
      // In development: only "true" enables, and an unset GitHub variable
      // arrives as "" rather than undefined.
      enabled: process.env.CDK_CONVERSE_DOCUMENTS_AS_TEXT_ENABLED
        ? process.env.CDK_CONVERSE_DOCUMENTS_AS_TEXT_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('converseDocumentsAsText')?.enabled ?? false,
    },
    projectFileReadiness: {
      // In development: only "true" enables, and an unset GitHub variable
      // arrives as "" rather than undefined.
      enabled: process.env.CDK_PROJECT_FILE_READINESS_ENABLED
        ? process.env.CDK_PROJECT_FILE_READINESS_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('projectFileReadiness')?.enabled ?? false,
    },
    documentExtract: {
      // Default ON with a kill switch: only "false" turns it off, and an unset
      // GitHub variable arrives as "" (on).
      enabled: process.env.CDK_DOCUMENT_EXTRACT_ENABLED
        ? process.env.CDK_DOCUMENT_EXTRACT_ENABLED.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('documentExtract')?.enabled ?? true,
      // Haiku 4.5 carries structured outputs on bedrock-runtime, and the
      // Regional (`us.*`) profile is what dev runs. Production overrides this
      // with the Global id through the same variable. Pinned by a config test
      // because an id with no catalog row is an unmetered call, not an error.
      modelId:
        process.env.CDK_DOCUMENT_EXTRACT_MODEL_ID?.trim() ||
        scope.node.tryGetContext('documentExtract')?.modelId ||
        'us.anthropic.claude-haiku-4-5-20251001-v1:0',
      // Left undefined unless a deployment sets it, so the Runtime's
      // environment carries nothing for the default case. A non-numeric value
      // is dropped rather than forwarded: the backend would fall back anyway,
      // and a bad string in the Runtime's env is harder to spot than an absent
      // one.
      ...(() => {
        const raw = process.env.CDK_DOCUMENT_EXTRACT_CONCURRENCY?.trim();
        const fromContext = scope.node.tryGetContext('documentExtract')?.concurrency;
        const value = raw ? Number(raw) : fromContext;
        return Number.isInteger(value) && value > 0 ? { concurrency: value } : {};
      })(),
    },
    fieldSetAuthoring: {
      // Default ON with a kill switch: only "false" turns it off, and an unset
      // GitHub variable arrives as "" (on).
      enabled: process.env.CDK_FIELD_SET_AUTHORING_ENABLED
        ? process.env.CDK_FIELD_SET_AUTHORING_ENABLED.trim().toLowerCase() !== 'false'
        : scope.node.tryGetContext('fieldSetAuthoring')?.enabled ?? true,
    },
    skillBundleImport: {
      // In development: only "true" enables, and an unset GitHub variable
      // arrives as "" rather than undefined.
      enabled: process.env.CDK_SKILL_BUNDLE_IMPORT_ENABLED
        ? process.env.CDK_SKILL_BUNDLE_IMPORT_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('skillBundleImport')?.enabled ?? false,
    },
    skillVersionHistory: {
      // In development: only "true" enables, and an unset GitHub variable
      // arrives as "" rather than undefined.
      enabled: process.env.CDK_SKILL_VERSION_HISTORY_ENABLED
        ? process.env.CDK_SKILL_VERSION_HISTORY_ENABLED.trim().toLowerCase() === 'true'
        : scope.node.tryGetContext('skillVersionHistory')?.enabled ?? false,
    },
    agents: {
      // Default ON with a kill switch (house style, mirroring memorySpaces /
      // scheduledRuns): the workflow forwards an EMPTY STRING when unset, so treat
      // empty/unset as the default (on) and only the literal "false" as the off
      // switch. An `agents.enabled` cdk.json context can also force it off. The
      // Agent Designer is complete, so it ships on everywhere; the SPA nav stays
      // preview-gated (system-admin) until Assistants are deprecated.
      enabled: process.env.CDK_AGENTS_API_ENABLED
        ? process.env.CDK_AGENTS_API_ENABLED !== 'false'
        : scope.node.tryGetContext('agents')?.enabled ?? true,
    },
    agentMarketplace: {
      // Default ON with a kill switch, same empty-string-safe ternary as `agents`
      // above: the workflow forwards an EMPTY STRING when the variable is unset, so
      // treat empty/unset as the default (on) and only the literal "false" as off.
      // Phase 1 ships nothing user-visible — the author submit routes and the admin
      // Review queue / Listings pages — so it is safe on everywhere from the start.
      enabled: process.env.CDK_AGENT_MARKETPLACE_ENABLED
        ? process.env.CDK_AGENT_MARKETPLACE_ENABLED !== 'false'
        : scope.node.tryGetContext('agentMarketplace')?.enabled ?? true,
    },
    dictation: {
      // Default ON with a kill switch, same empty-string-safe ternary as
      // `agentMarketplace` above.
      enabled: process.env.CDK_DICTATION_ENABLED
        ? process.env.CDK_DICTATION_ENABLED !== 'false'
        : scope.node.tryGetContext('dictation')?.enabled ?? true,
      languages:
        process.env.CDK_DICTATION_LANGUAGES
        || scope.node.tryGetContext('dictation')?.languages
        || 'en-US',
    },
    fineTuning: {
      additionalCorsOrigins: process.env.CDK_FINE_TUNING_CORS_ORIGINS || scope.node.tryGetContext('fineTuning')?.additionalCorsOrigins,
      // Default ON with a kill switch, same empty-string-safe ternary as
      // `agentMarketplace` above: the workflow forwards an EMPTY STRING when the
      // variable is unset, so treat empty/unset as the default (on) and only the
      // literal "false" as off.
      enabled: process.env.CDK_FINE_TUNING_ENABLED
        ? process.env.CDK_FINE_TUNING_ENABLED !== 'false'
        : scope.node.tryGetContext('fineTuning')?.enabled ?? true,
      defaultQuotaHours:
        parseIntEnv(process.env.CDK_FINE_TUNING_DEFAULT_QUOTA_HOURS)
        ?? scope.node.tryGetContext('fineTuning')?.defaultQuotaHours
        ?? 0,
    },
    artifacts: {
      certificateArn: process.env.CDK_ARTIFACTS_CERTIFICATE_ARN || scope.node.tryGetContext('artifacts')?.certificateArn,
      retentionDays: parseIntEnv(process.env.CDK_ARTIFACTS_RETENTION_DAYS) ?? scope.node.tryGetContext('artifacts')?.retentionDays ?? 90,
      extraFrameAncestors: process.env.CDK_ARTIFACTS_EXTRA_FRAME_ANCESTORS?.split(',')
        .map((s) => s.trim()).filter(Boolean)
        || scope.node.tryGetContext('artifacts')?.extraFrameAncestors
        || [],
      // Default ON with a kill switch: the recipient inbox is a complete
      // feature and ships enabled for every deployer (opt-out, not opt-in).
      // It shipped opt-in in 1.18.0 because the surface landed ahead of the
      // product decision; that decision is made, so a fork should get the
      // finished feature without having to discover a variable.
      // The workflow forwards `${{ vars.CDK_ARTIFACT_SHARE_INBOX_ENABLED }}`,
      // which is an EMPTY STRING when the variable is unset — so treat
      // empty/unset as "use the default (on)" and only the literal "false"
      // as the off switch. (Same ternary as scheduledRuns above — keep in sync.)
      shareInboxEnabled: process.env.CDK_ARTIFACT_SHARE_INBOX_ENABLED
        ? process.env.CDK_ARTIFACT_SHARE_INBOX_ENABLED !== 'false'
        : scope.node.tryGetContext('artifacts')?.shareInboxEnabled ?? true,
    },
    browser: {
      // Hostnames Chromium refuses to navigate to during a browser session.
      // This is a security control: it is what stops a human in a browser
      // takeover navigating to a system the agent must not act inside.
      //
      // **Deliberately empty by default.** The contents are a per-deployment
      // policy decision, not a property of this stack — the hosts that matter
      // to one institution mean nothing to another — so this follows the
      // `domainName` / `corsOrigins` convention: fork-neutral in the repo,
      // supplied per environment by the `CDK_BROWSER_URL_BLOCKLIST` GitHub
      // Actions variable that `platform.yml` forwards. Deployments that
      // carried the old hardcoded seed MUST set that variable; a deploy whose
      // list comes out empty while the browser tool is grantable says so in
      // the deploy log (see the warning below).
      //
      // Comma-separated in the env var. Empty/unset falls through to context
      // and then to `[]` — the house empty-string rule, because an unset
      // GitHub Actions variable arrives as '' and must not be distinguishable
      // from "not configured". "Block nothing" is the default, so opting out
      // needs no sentinel; note it leaves the RBAC grant as the only control
      // (spec Security 3).
      //
      // ⚠️ Chromium's URLBlocklist matches on HOST, not on the service behind
      // it, so a site is only as blocked as its hostname list is complete.
      // When adding an entry, enumerate the service's aliases first — vendor
      // host, vanity CNAME, regional and mobile hostnames — and prefer the
      // registrable domain (`instructure.com`) over one instance, so `.test.`
      // and `.beta.` variants are covered rather than left as side doors.
      //
      // ⚠️ Blocking a vendor's *sign-in* host is usually wrong: an
      // institutional login page is exactly what an accessibility or VPAT
      // review needs to reach, which is the use case this feature exists for.
      // Block where it LEADS, not the doorway.
      urlBlocklist:
        parseListEnv(process.env.CDK_BROWSER_URL_BLOCKLIST)
        ?? scope.node.tryGetContext('browser')?.urlBlocklist
        ?? [],
    },
    mcpSandbox: {
      certificateArn: process.env.CDK_MCP_SANDBOX_CERTIFICATE_ARN || scope.node.tryGetContext('mcpSandbox')?.certificateArn,
      extraFrameAncestors: process.env.CDK_MCP_SANDBOX_EXTRA_FRAME_ANCESTORS?.split(',')
        .map((s) => s.trim()).filter(Boolean)
        || scope.node.tryGetContext('mcpSandbox')?.extraFrameAncestors
        || [],
    },
    mcpIdentity: {
      // Off by default (opt-in). Env wins over context; context wins over the
      // false default. `parseBooleanEnv` returns undefined for unset/empty
      // (including the empty string an unset GitHub Actions variable renders
      // to), so `??` falls through to context, then to `false`.
      tokenEnrichment: {
        enabled:
          parseBooleanEnv(process.env.CDK_MCP_TOKEN_ENRICHMENT_ENABLED)
          ?? scope.node.tryGetContext('mcpIdentity')?.tokenEnrichment?.enabled
          ?? false,
        // {claimName: sourceCognitoAttribute}. Settable as a JSON object via
        // the CDK_MCP_TOKEN_ENRICHMENT_CLAIMS env var (so a fork can enable the
        // feature entirely through GitHub Actions variables while the public
        // cdk.context.json stays inert), or via context. Env wins over context;
        // both default to an empty map (no claims copied).
        accessTokenClaims:
          parseJsonRecordEnv(process.env.CDK_MCP_TOKEN_ENRICHMENT_CLAIMS)
          ?? scope.node.tryGetContext('mcpIdentity')?.tokenEnrichment?.accessTokenClaims
          ?? {},
      },
    },
    gateway: {
      // Inbound authorizer selection. Defaults to 'iam' — the authorizer is
      // immutable after Gateway creation (the AgentCore control plane rejects
      // an authorizerType change), so every already-deployed Gateway is
      // AWS_IAM and the default must match that. 'jwt' applies to a *newly
      // created* Gateway. See GatewayConfig.
      inboundAuth:
        (process.env.CDK_GATEWAY_INBOUND_AUTH as 'jwt' | 'iam' | undefined)
        || scope.node.tryGetContext('gateway')?.inboundAuth
        || 'iam',
    },
    // Left undefined unless a URL is configured, so the feature and every
    // resource behind it stay absent for deployments that do not want it.
    tokenExchange: tokenExchangeUrl
      ? {
          url: tokenExchangeUrl,
          clientId: tokenExchangeClientId,
        }
      : undefined,
    // Env > context > default, as for the sizing knobs. parseIntEnv maps the
    // '' an unset GitHub variable arrives as to undefined, so `??` falls
    // through to 365. It also maps junk to undefined and truncates "30.5" to
    // 30, which would hide a typo behind a silently different retention, so
    // requireWholeNumber rejects anything that is not digits first.
    conversationRetentionDays:
      parseIntEnv(requireWholeNumber(
        'CDK_CONVERSATION_RETENTION_DAYS', process.env.CDK_CONVERSATION_RETENTION_DAYS))
      ?? parseIntEnv(requireWholeNumber(
        'context conversationRetentionDays', scope.node.tryGetContext('conversationRetentionDays')))
      ?? CONVERSATION_RETENTION_DAYS_DEFAULT,
    // Default ON with a kill switch: "false"/"0" turns it off, an unset GitHub
    // variable ('') falls through to the context and then to on, and any other
    // value fails the synth rather than guessing.
    conversationRetentionPrunesSessions:
      parseBooleanEnv(process.env.CDK_CONVERSATION_RETENTION_PRUNES_SESSIONS)
      ?? parseBooleanEnv(contextString(scope, 'conversationRetentionPrunesSessions'))
      ?? true,
    // Inverted, like managedKb.reconcilerArmed: unset or '' is disarmed.
    conversationRetentionPruneArmed:
      parseBooleanEnv(process.env.CDK_CONVERSATION_RETENTION_PRUNE_ARMED)
      ?? parseBooleanEnv(contextString(scope, 'conversationRetentionPruneArmed'))
      ?? false,
    // Same precedence as managedKb above. The flat dotted read at step 2 is
    // load-bearing: `--context observability.x=y` sets context['observability.x'],
    // it does NOT build a nested object.
    observability: {
      alarmTopicEnabled:
        parseBooleanEnv(process.env.CDK_OBSERVABILITY_ALARM_TOPIC_ENABLED)
        ?? parseBooleanEnv(scope.node.tryGetContext('observability.alarmTopicEnabled'))
        ?? scope.node.tryGetContext('observability')?.alarmTopicEnabled
        ?? true,
      logRetentionDays:
        parseIntEnv(process.env.CDK_OBSERVABILITY_LOG_RETENTION_DAYS)
        ?? parseIntEnv(scope.node.tryGetContext('observability.logRetentionDays'))
        ?? scope.node.tryGetContext('observability')?.logRetentionDays
        ?? OBSERVABILITY_DEFAULT_LOG_RETENTION_DAYS,
      albTarget5xxThreshold:
        parseIntEnv(process.env.CDK_OBSERVABILITY_ALB_TARGET_5XX_THRESHOLD)
        ?? parseIntEnv(scope.node.tryGetContext('observability.albTarget5xxThreshold'))
        ?? scope.node.tryGetContext('observability')?.albTarget5xxThreshold
        ?? OBSERVABILITY_DEFAULT_ALB_TARGET_5XX_THRESHOLD,
      albP99LatencyMs:
        parseIntEnv(process.env.CDK_OBSERVABILITY_ALB_P99_LATENCY_MS)
        ?? parseIntEnv(scope.node.tryGetContext('observability.albP99LatencyMs'))
        ?? scope.node.tryGetContext('observability')?.albP99LatencyMs
        ?? OBSERVABILITY_DEFAULT_P99_LATENCY_MS,
      agentCoreLatencyMs:
        parseIntEnv(process.env.CDK_OBSERVABILITY_AGENTCORE_LATENCY_MS)
        ?? parseIntEnv(scope.node.tryGetContext('observability.agentCoreLatencyMs'))
        ?? scope.node.tryGetContext('observability')?.agentCoreLatencyMs
        ?? OBSERVABILITY_DEFAULT_P99_LATENCY_MS,
      agentCoreErrorThreshold:
        parseIntEnv(process.env.CDK_OBSERVABILITY_AGENTCORE_ERROR_THRESHOLD)
        ?? parseIntEnv(scope.node.tryGetContext('observability.agentCoreErrorThreshold'))
        ?? scope.node.tryGetContext('observability')?.agentCoreErrorThreshold
        ?? OBSERVABILITY_DEFAULT_AGENTCORE_ERROR_THRESHOLD,
      chatStreamDropThreshold:
        parseIntEnv(process.env.CDK_OBSERVABILITY_CHAT_STREAM_DROP_THRESHOLD)
        ?? parseIntEnv(scope.node.tryGetContext('observability.chatStreamDropThreshold'))
        ?? scope.node.tryGetContext('observability')?.chatStreamDropThreshold
        ?? OBSERVABILITY_DEFAULT_CHAT_STREAM_DROP_THRESHOLD,
      agentCoreActiveSessionThreshold:
        parseIntEnv(process.env.CDK_OBSERVABILITY_AGENTCORE_ACTIVE_SESSION_THRESHOLD)
        ?? parseIntEnv(scope.node.tryGetContext('observability.agentCoreActiveSessionThreshold'))
        ?? scope.node.tryGetContext('observability')?.agentCoreActiveSessionThreshold
        ?? OBSERVABILITY_DEFAULT_AGENTCORE_ACTIVE_SESSION_THRESHOLD,
      lambdaErrorThreshold:
        parseIntEnv(process.env.CDK_OBSERVABILITY_LAMBDA_ERROR_THRESHOLD)
        ?? parseIntEnv(scope.node.tryGetContext('observability.lambdaErrorThreshold'))
        ?? scope.node.tryGetContext('observability')?.lambdaErrorThreshold
        ?? OBSERVABILITY_DEFAULT_LAMBDA_ERROR_THRESHOLD,
      lambdaDurationPercentOfTimeout:
        parseIntEnv(process.env.CDK_OBSERVABILITY_LAMBDA_DURATION_PERCENT_OF_TIMEOUT)
        ?? parseIntEnv(scope.node.tryGetContext('observability.lambdaDurationPercentOfTimeout'))
        ?? scope.node.tryGetContext('observability')?.lambdaDurationPercentOfTimeout
        ?? OBSERVABILITY_DEFAULT_LAMBDA_DURATION_PERCENT_OF_TIMEOUT,
      dynamoThrottleThreshold:
        parseIntEnv(process.env.CDK_OBSERVABILITY_DYNAMO_THROTTLE_THRESHOLD)
        ?? parseIntEnv(scope.node.tryGetContext('observability.dynamoThrottleThreshold'))
        ?? scope.node.tryGetContext('observability')?.dynamoThrottleThreshold
        ?? OBSERVABILITY_DEFAULT_DYNAMO_THROTTLE_THRESHOLD,
      ecsCpuPercent:
        parseIntEnv(process.env.CDK_OBSERVABILITY_ECS_CPU_PERCENT)
        ?? parseIntEnv(scope.node.tryGetContext('observability.ecsCpuPercent'))
        ?? scope.node.tryGetContext('observability')?.ecsCpuPercent
        ?? OBSERVABILITY_DEFAULT_ECS_CPU_PERCENT,
      ecsMemoryPercent:
        parseIntEnv(process.env.CDK_OBSERVABILITY_ECS_MEMORY_PERCENT)
        ?? parseIntEnv(scope.node.tryGetContext('observability.ecsMemoryPercent'))
        ?? scope.node.tryGetContext('observability')?.ecsMemoryPercent
        ?? OBSERVABILITY_DEFAULT_ECS_MEMORY_PERCENT,
      promptCacheAvoidableMissThreshold:
        parseIntEnv(process.env.CDK_OBSERVABILITY_PROMPT_CACHE_AVOIDABLE_MISS_THRESHOLD)
        ?? parseIntEnv(scope.node.tryGetContext('observability.promptCacheAvoidableMissThreshold'))
        ?? scope.node.tryGetContext('observability')?.promptCacheAvoidableMissThreshold
        ?? OBSERVABILITY_DEFAULT_PROMPT_CACHE_AVOIDABLE_MISS_THRESHOLD,
      promptCacheWastedUsdThreshold:
        parseFloatEnv(process.env.CDK_OBSERVABILITY_PROMPT_CACHE_WASTED_USD_THRESHOLD)
        ?? parseFloatEnv(scope.node.tryGetContext('observability.promptCacheWastedUsdThreshold'))
        ?? scope.node.tryGetContext('observability')?.promptCacheWastedUsdThreshold
        ?? OBSERVABILITY_DEFAULT_PROMPT_CACHE_WASTED_USD_THRESHOLD,
      promptCacheSessionWastedUsdThreshold:
        parseFloatEnv(process.env.CDK_OBSERVABILITY_PROMPT_CACHE_SESSION_WASTED_USD_THRESHOLD)
        ?? parseFloatEnv(scope.node.tryGetContext('observability.promptCacheSessionWastedUsdThreshold'))
        ?? scope.node.tryGetContext('observability')?.promptCacheSessionWastedUsdThreshold
        ?? OBSERVABILITY_DEFAULT_PROMPT_CACHE_SESSION_WASTED_USD_THRESHOLD,
      turnPreludeP50Ms:
        parseIntEnv(process.env.CDK_OBSERVABILITY_TURN_PRELUDE_P50_MS)
        ?? parseIntEnv(scope.node.tryGetContext('observability.turnPreludeP50Ms'))
        ?? scope.node.tryGetContext('observability')?.turnPreludeP50Ms
        ?? OBSERVABILITY_DEFAULT_TURN_PRELUDE_P50_MS,
      turnPreludeMinTurns:
        parseIntEnv(process.env.CDK_OBSERVABILITY_TURN_PRELUDE_MIN_TURNS)
        ?? parseIntEnv(scope.node.tryGetContext('observability.turnPreludeMinTurns'))
        ?? scope.node.tryGetContext('observability')?.turnPreludeMinTurns
        ?? OBSERVABILITY_DEFAULT_TURN_PRELUDE_MIN_TURNS,
      bedrockTpmQuotaPercent:
        parseIntEnv(process.env.CDK_OBSERVABILITY_BEDROCK_TPM_QUOTA_PERCENT)
        ?? parseIntEnv(scope.node.tryGetContext('observability.bedrockTpmQuotaPercent'))
        ?? scope.node.tryGetContext('observability')?.bedrockTpmQuotaPercent
        ?? OBSERVABILITY_DEFAULT_BEDROCK_TPM_QUOTA_PERCENT,
      // A map, not a scalar. Reaches us as an object from nested context, or as
      // a JSON / `k=v,k=v` string from the env var and flat context key.
      bedrockTpmQuotas:
        parseModelQuotaMapEnv(process.env.CDK_OBSERVABILITY_BEDROCK_TPM_QUOTAS)
        ?? parseModelQuotaMapEnv(scope.node.tryGetContext('observability.bedrockTpmQuotas'))
        ?? scope.node.tryGetContext('observability')?.bedrockTpmQuotas
        ?? OBSERVABILITY_DEFAULT_BEDROCK_TPM_QUOTAS,
      // parseFloatEnv: parseIntEnv turns 0.05 into 0, disabling sampling.
      xraySamplingRate:
        parseFloatEnv(process.env.CDK_OBSERVABILITY_XRAY_SAMPLING_RATE)
        ?? parseFloatEnv(scope.node.tryGetContext('observability.xraySamplingRate'))
        ?? scope.node.tryGetContext('observability')?.xraySamplingRate
        ?? OBSERVABILITY_DEFAULT_XRAY_SAMPLING_RATE,
      xraySamplingReservoir:
        parseIntEnv(process.env.CDK_OBSERVABILITY_XRAY_SAMPLING_RESERVOIR)
        ?? parseIntEnv(scope.node.tryGetContext('observability.xraySamplingReservoir'))
        ?? scope.node.tryGetContext('observability')?.xraySamplingReservoir
        ?? OBSERVABILITY_DEFAULT_XRAY_SAMPLING_RESERVOIR,
      xrayInsightsNotifications:
        parseBooleanEnv(process.env.CDK_OBSERVABILITY_XRAY_INSIGHTS_NOTIFICATIONS)
        ?? parseBooleanEnv(scope.node.tryGetContext('observability.xrayInsightsNotifications'))
        ?? scope.node.tryGetContext('observability')?.xrayInsightsNotifications
        ?? false,
      agentCoreApplicationLogsEnabled:
        parseBooleanEnv(process.env.CDK_OBSERVABILITY_AGENTCORE_APPLICATION_LOGS_ENABLED)
        ?? parseBooleanEnv(scope.node.tryGetContext('observability.agentCoreApplicationLogsEnabled'))
        ?? scope.node.tryGetContext('observability')?.agentCoreApplicationLogsEnabled
        ?? false,
      runtimeLogRetentionSweepEnabled:
        parseBooleanEnv(process.env.CDK_OBSERVABILITY_RUNTIME_LOG_RETENTION_SWEEP_ENABLED)
        ?? parseBooleanEnv(scope.node.tryGetContext('observability.runtimeLogRetentionSweepEnabled'))
        ?? scope.node.tryGetContext('observability')?.runtimeLogRetentionSweepEnabled
        ?? true,
    },
    tags: {
      ...(scope.node.tryGetContext('tags') || {}),
      // `--context tags.Environment=dev` sets the FLAT dotted key
      // `context['tags.Environment']`; it does NOT merge into the nested `tags`
      // object above, so a nested-only read silently ignores an operator's own
      // flag. That trap has already bitten this repo twice (the managed-KB byte
      // caps and then the alarm thresholds), and here it had a sharper edge: the
      // Environment tag is a *filter* for the reconciler and for teardown, so
      // ignoring it does not degrade cosmetically — it makes teardown match
      // nothing and report success.
      ...(scope.node.tryGetContext('tags.Environment')
        ? { Environment: String(scope.node.tryGetContext('tags.Environment')) }
        : {}),
    },
  };

  // Resolve the shared CloudFront certificate fallback. A single wildcard
  // cert in us-east-1 (SANs `{domainName}` + `*.{domainName}`) can terminate
  // TLS for all three CloudFront origins — the SPA (`{domainName}`), the
  // artifacts iframe (`artifacts.{domainName}`), and the MCP sandbox proxy
  // (`mcp-sandbox.{domainName}`). Operators that supply one
  // CDK_CLOUDFRONT_CERTIFICATE_ARN therefore satisfy every origin at once,
  // instead of having to mint and wire three separate ARNs (the first-deploy
  // footgun this collapses). A section-specific ARN still wins, so a single
  // origin can be overridden while the rest share the wildcard.
  if (config.cloudfrontCertificateArn) {
    config.frontend.certificateArn =
      config.frontend.certificateArn || config.cloudfrontCertificateArn;
    config.artifacts.certificateArn =
      config.artifacts.certificateArn || config.cloudfrontCertificateArn;
    config.mcpSandbox.certificateArn =
      config.mcpSandbox.certificateArn || config.cloudfrontCertificateArn;
  }

  // Log loaded configuration for debugging
  console.log('📋 Loaded CDK Configuration:');
  console.log(`   Project Prefix: ${config.projectPrefix}`);
  console.log(`   AWS Region: ${config.awsRegion}`);
  console.log(`   Production: ${config.production}`);
  console.log(`   Retain Data on Delete: ${config.retainDataOnDelete}`);
  console.log(`   Manage DNS Records: ${config.manageDnsRecords}`);
  console.log(`   ALB ingress: ${config.albRestrictToCloudFront ? 'CloudFront origin-facing only' : 'internet (0.0.0.0/0)'}`);
  console.log(`   App Version: ${config.appVersion}`);
  // Printed so a deploy log shows which values actually took effect.
  console.log(
    `   Observability: alarmTopic=${config.observability.alarmTopicEnabled}`
    + ` logRetentionDays=${config.observability.logRetentionDays}`
    + ` xraySamplingRate=${config.observability.xraySamplingRate}`
    + ` xrayReservoir=${config.observability.xraySamplingReservoir}`
    + ` agentCoreAppLogs=${config.observability.agentCoreApplicationLogsEnabled}`
    + ` runtimeLogRetentionSweep=${config.observability.runtimeLogRetentionSweepEnabled}`
  );

  console.log(
    `   Conversation retention: ${config.conversationRetentionDays} days`
    + ` (Memory events: ${Math.min(config.conversationRetentionDays, AGENTCORE_MEMORY_EVENT_EXPIRY_MAX_DAYS)})`
    + ` index writes=${config.conversationIndex.enabled}`
    + ` search=${config.conversationSearch.enabled}`
  );

  const managedKbWarning = managedKbRegionWarning(config.awsRegion, config.managedKb)
    ?? classicKbDeprecationWarning(config.awsRegion, config.managedKb);
  if (managedKbWarning) {
    console.warn(`   ⚠️  ${managedKbWarning}`);
  }

  // Printed because this list is a security control supplied entirely from
  // outside the repo: a deploy that ships an empty one has to say so, or a
  // forgotten `CDK_BROWSER_URL_BLOCKLIST` variable is indistinguishable in
  // the log from a deliberate "block nothing".
  if (config.browser.urlBlocklist.length > 0) {
    console.log(
      `   Browser URL blocklist (${config.browser.urlBlocklist.length}): `
      + config.browser.urlBlocklist.join(', ')
    );
  } else {
    console.warn(
      '   ⚠️  Browser URL blocklist is EMPTY — browser sessions can reach any'
      + ' host. Set the CDK_BROWSER_URL_BLOCKLIST variable if this environment'
      + ' is meant to block one. RBAC on browse_web / request_user_login is'
      + ' then the only control.'
    );
  }

  // Validate configuration
  validateConfig(config);

  return config;
}

/**
 * Parse a comma-separated list environment variable.
 *
 * Returns undefined for a missing OR empty value so that nullish coalescing
 * (??) falls through to context defaults — the house empty-string rule. An
 * unset GitHub Actions variable is forwarded as '', and treating that as an
 * explicit "empty list" would let a forgotten variable silently override a
 * configured default.
 *
 * @param value The environment variable value to parse
 * @returns Trimmed, non-empty entries, or undefined if unset/empty
 */
/**
 * Validate the native sign-in redirect allowlist (CDK_NATIVE_AUTH_REDIRECT_URIS).
 *
 * Each entry is an absolute URI the backend matches exactly, so synth refuses
 * anything that could not be one: no wildcard (there is no pattern matching,
 * and a `*` would read as if there were), no fragment, no whitespace, and a
 * `scheme://` prefix. A comma inside an entry is impossible by construction.
 * Accepts the parsed env list or a `cdk.context.json` array; absent means [].
 */
export function parseNativeAuthRedirectUris(value: string[] | undefined): string[] {
  if (value === undefined) {
    return [];
  }
  if (!Array.isArray(value)) {
    throw new Error('appApi.nativeAuthRedirectUris must be an array of URIs');
  }
  const entries = value.map((entry) => String(entry).trim()).filter(Boolean);
  for (const entry of entries) {
    if (!/^[A-Za-z][A-Za-z0-9+.-]*:\/\/[^\s#*]+$/.test(entry)) {
      throw new Error(
        `CDK_NATIVE_AUTH_REDIRECT_URIS entry "${entry}" is not a redirect URI the native sign-in can match: `
        + 'use an absolute scheme://… URI with no wildcard, fragment or whitespace, '
        + 'e.g. edu.example.agentcore://auth/callback.',
      );
    }
  }
  return entries;
}

export function parseListEnv(value: string | undefined): string[] | undefined {
  if (value === undefined || value.trim() === '') {
    return undefined;
  }

  const entries = value.split(',').map((s) => s.trim()).filter(Boolean);
  return entries.length > 0 ? entries : undefined;
}

/**
 * Parse boolean environment variable with validation.
 * 
 * When called WITHOUT a defaultValue, returns undefined for missing/empty
 * env vars so that nullish coalescing (??) can fall through to context defaults.
 * When called WITH a defaultValue, returns that default for missing/empty env vars.
 * 
 * @param value The environment variable value to parse
 * @param defaultValue Optional default when env var is not set
 * @returns The parsed boolean, or undefined if unset and no default provided
 * @throws Error if the value is present but invalid
 */
/**
 * A context value as a string, for the env parsers: `cdk.json` may hold a
 * real boolean or number where `--context` always gives a string.
 */
function contextString(scope: cdk.App, key: string): string | undefined {
  const value = scope.node.tryGetContext(key);
  return value === undefined || value === null ? undefined : String(value);
}

export function parseBooleanEnv(value: string | undefined): boolean | undefined;
export function parseBooleanEnv(value: string | undefined, defaultValue: boolean): boolean;
export function parseBooleanEnv(value: string | undefined, defaultValue?: boolean): boolean | undefined {
  if (value === undefined || value === '') {
    return defaultValue;
  }

  const normalized = value.toLowerCase();
  if (normalized === 'true' || normalized === '1') {
    return true;
  }
  if (normalized === 'false' || normalized === '0') {
    return false;
  }

  throw new Error(
    `Invalid boolean value: "${value}". ` +
    `Expected "true", "false", "1", or "0".`
  );
}

/**
 * Parse integer environment variable
 * Returns undefined if the value is not set or invalid, allowing for fallback logic
 */
function parseIntEnv(value: string | undefined): number | undefined {
  if (value === undefined || value === '') {
    return undefined;
  }
  const parsed = parseInt(value, 10);
  return isNaN(parsed) ? undefined : parsed;
}

/**
 * Pass a whole-number setting through to parseIntEnv, or fail synth.
 *
 * parseIntEnv is deliberately lenient (junk becomes undefined, "30.5" becomes
 * 30) so a fallback can take over. For a setting where a typo would quietly
 * apply a different value than the operator meant, that leniency hides the
 * mistake, so this rejects anything other than plain digits. Unset and ''
 * still pass through as undefined.
 */
function requireWholeNumber(source: string, value: unknown): string | undefined {
  if (value === undefined || value === null || value === '') {
    return undefined;
  }
  const text = String(value).trim();
  if (!/^\d+$/.test(text)) {
    throw new Error(
      `Invalid ${source}: "${String(value)}". Expected a whole number.`
    );
  }
  return text;
}

/**
 * The full-context token budget: the variable, else the context, else the
 * code's default. A typo fails synth (requireWholeNumber) rather than quietly
 * running another budget than the operator meant; an unset GitHub variable
 * arrives as '' and takes the default.
 */
export function parseFullContextMaxTokens(rawEnv: string | undefined, rawContext: unknown): number {
  const text =
    requireWholeNumber('CDK_ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS', rawEnv) ??
    requireWholeNumber('assistantKbFullContext.maxTokens context', rawContext);
  return text === undefined ? DEFAULT_ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS : parseInt(text, 10);
}

/**
 * Parse a floating-point environment/context value.
 *
 * Separate from parseIntEnv because the fractional observability tunables
 * (notably the X-Ray sampling rate) round to 0 under parseInt — "0.05" would
 * become 0 and switch sampling off entirely rather than setting it to 5%.
 * Returns undefined for unset/empty/invalid input so nullish coalescing can
 * fall through to a context value or default.
 */
function parseFloatEnv(value: string | undefined): number | undefined {
  if (value === undefined || value === '') {
    return undefined;
  }
  const parsed = parseFloat(value);
  return isNaN(parsed) ? undefined : parsed;
}

/**
 * Parse a JSON object of string->string from an environment variable.
 *
 * Used for structured config that can't be expressed as a scalar `--context`
 * value (e.g. the MCP token-enrichment claim map). Returns undefined for
 * unset/empty/invalid input so nullish coalescing (??) can fall through to a
 * context value or default. Non-object JSON, or entries whose key/value aren't
 * both strings, are rejected/filtered — a malformed value must never crash the
 * synth, it simply falls through.
 */
export function parseJsonRecordEnv(
  value: string | undefined,
): { [key: string]: string } | undefined {
  if (value === undefined || value.trim() === '') {
    return undefined;
  }
  try {
    const parsed = JSON.parse(value);
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
      return undefined;
    }
    const result: { [key: string]: string } = {};
    for (const [k, v] of Object.entries(parsed)) {
      if (typeof k === 'string' && typeof v === 'string') {
        result[k] = v;
      }
    }
    return result;
  } catch {
    return undefined;
  }
}

/**
 * Parse a per-model quota map: `ModelId` -> tokens-per-minute quota.
 *
 * Accepts three input shapes, because this value reaches config by three routes
 * and only one of them can carry double quotes safely:
 *
 *   1. a real object — from a nested `observability` block in cdk.context.json
 *   2. a JSON string — `{"global.anthropic.claude-sonnet-5":40000000}`
 *   3. a compact `k=v,k=v` string — `global.anthropic.claude-sonnet-5=40000000`
 *
 * Form 3 exists because `deploy.sh` runs `eval npx cdk synth ${CDK_CONTEXT_PARAMS}`.
 * Under eval the shell removes quote characters, so a JSON value passed through a
 * `--context` flag arrives as `{model:40000000}` — no longer valid JSON. Form 3
 * contains no quotes at all and therefore survives eval unchanged, which makes it
 * the form to use for CI variables. load-env.sh single-quotes the value as well,
 * so form 2 also survives, but form 3 needs nothing to go right.
 *
 * Malformed input returns undefined so nullish coalescing falls through to the
 * default; individual bad entries are filtered rather than throwing. Non-finite
 * values are rejected — a NaN threshold is accepted by CloudFormation and can
 * never be crossed by any metric, which is a silent dead alarm.
 */
export function parseModelQuotaMapEnv(
  value: unknown,
): { [modelId: string]: number } | undefined {
  let parsed: unknown = value;

  if (typeof value === 'string') {
    const trimmed = value.trim();
    if (trimmed === '') {
      return undefined;
    }
    try {
      parsed = JSON.parse(trimmed);
    } catch {
      // Not JSON — try the eval-safe `k=v,k=v` form before giving up.
      const pairs: { [modelId: string]: number } = {};
      let sawOne = false;
      for (const part of trimmed.split(',')) {
        const eq = part.lastIndexOf('=');
        if (eq <= 0) continue;
        const key = part.slice(0, eq).trim();
        const num = Number(part.slice(eq + 1).trim());
        if (key !== '' && Number.isFinite(num)) {
          pairs[key] = num;
          sawOne = true;
        }
      }
      return sawOne ? pairs : undefined;
    }
  } else if (value === undefined || value === null) {
    return undefined;
  }

  if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
    return undefined;
  }

  const result: { [modelId: string]: number } = {};
  for (const [k, v] of Object.entries(parsed)) {
    if (typeof k === 'string' && typeof v === 'number' && Number.isFinite(v)) {
      result[k] = v;
    }
  }
  return result;
}

/**
 * Validate AWS account ID format
 * @param account The AWS account ID to validate
 * @throws Error if the account ID is invalid
 */
export function validateAwsAccount(account: string): void {
  if (!/^\d{12}$/.test(account)) {
    throw new Error(
      `Invalid AWS account ID: "${account}". ` +
      `Expected a 12-digit number.`
    );
  }
}

/**
 * Validate AWS region code
 * @param region The AWS region to validate
 * @throws Error if the region is invalid
 */
export function validateAwsRegion(region: string): void {
  const validRegions = [
    'us-east-1', 'us-east-2', 'us-west-1', 'us-west-2',
    'ca-central-1',
    'eu-west-1', 'eu-west-2', 'eu-west-3', 'eu-central-1', 'eu-north-1',
    'ap-northeast-1', 'ap-northeast-2', 'ap-northeast-3',
    'ap-southeast-1', 'ap-southeast-2', 'ap-southeast-3',
    'ap-south-1', 'ap-east-1',
    'sa-east-1',
    'me-south-1',
    'af-south-1',
  ];
  
  if (!validRegions.includes(region)) {
    throw new Error(
      `Invalid AWS region: "${region}". ` +
      `Expected one of: ${validRegions.join(', ')}`
    );
  }
}

/**
 * Validate configuration values
 */
function validateConfig(config: AppConfig): void {
  // The office mount turns the sandbox VPC's DNS on, which is safe only behind
  // the DNS Firewall the code sandbox carries.
  if (config.codeSandboxOffice.enabled && !config.codeSandbox.enabled) {
    throw new Error(
      'CDK_CODE_SANDBOX_OFFICE_ENABLED=true requires CDK_CODE_SANDBOX_ENABLED=true: '
      + 'LibreOffice is mounted for run_code, and the DNS Firewall that keeps the sandbox closed '
      + 'once its DNS is on exists only while the code sandbox does.',
    );
  }
  // The attachments KB rides the large-document pipeline (its queue and Lambda).
  if (config.attachmentKb.enabled && !config.largeDocumentAttachments.enabled) {
    throw new Error(
      'CDK_ATTACHMENT_KB_ENABLED=true requires CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED (on by default): '
      + 'the attachments knowledge base is fed by the large-document preparation pipeline.',
    );
  }
  // A folder's files are read through the prepare Lambda's sidecars.
  if (config.folderAttachments.enabled && !config.largeDocumentAttachments.enabled) {
    throw new Error(
      'CDK_FOLDER_ATTACHMENTS_ENABLED=true requires CDK_LARGE_DOCUMENT_ATTACHMENTS_ENABLED (on by default): '
      + 'a folder\'s files are delivered by reference and read from the sidecars the large-document pipeline prepares.',
    );
  }

  const holdout = config.sessionPrewarm.prepareHoldoutPercent;
  if (!Number.isInteger(holdout) || holdout < 0 || holdout > 100) {
    throw new Error(
      `CDK_SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT must be a whole number from 0 to 100. Got: ${holdout}`,
    );
  }

  // The per-file knowledge-base limit is bounded by Bedrock's own, which is not
  // adjustable: a larger value would admit files Bedrock then refuses after
  // their bytes are stored and reserved.
  const uploadMax = config.managedKb.uploadMaxFileBytes;
  if (!Number.isInteger(uploadMax) || uploadMax < 1 || uploadMax > KB_UPLOAD_MAX_FILE_BYTES) {
    throw new Error(
      `CDK_KB_UPLOAD_MAX_FILE_BYTES must be a whole number of bytes from 1 to ${KB_UPLOAD_MAX_FILE_BYTES} `
      + `(50 MiB, Amazon Bedrock Knowledge Bases' per-file limit). Got: ${uploadMax}`,
    );
  }

  // Validate project prefix
  if (!/^[a-z][a-z0-9-]{1,20}$/.test(config.projectPrefix)) {
    throw new Error(
      'projectPrefix must start with a lowercase letter, contain only lowercase letters, numbers, and hyphens, and be 2-21 characters long.'
    );
  }

  // Validate AWS Region
  const validRegions = [
    'us-east-1', 'us-east-2', 'us-west-1', 'us-west-2',
    'eu-west-1', 'eu-west-2', 'eu-central-1',
    'ap-northeast-1', 'ap-southeast-1', 'ap-southeast-2',
  ];
  if (!validRegions.includes(config.awsRegion)) {
    console.warn(`Warning: ${config.awsRegion} is not in the common regions list. Proceeding anyway.`);
  }

  // Validate VPC CIDR
  const cidrPattern = /^(\d{1,3}\.){3}\d{1,3}\/\d{1,2}$/;
  if (!cidrPattern.test(config.vpcCidr)) {
    throw new Error(`Invalid VPC CIDR format: ${config.vpcCidr}`);
  }

  // Validate Gateway inbound auth selection. A typo here would otherwise
  // silently fall through to an unintended authorizer and 401 every Gateway
  // call, so fail fast at synth instead.
  if (!['jwt', 'iam'].includes(config.gateway.inboundAuth)) {
    throw new Error(
      `gateway.inboundAuth must be 'jwt' or 'iam'. Got: ${config.gateway.inboundAuth}`
    );
  }

  // Validate RAG Ingestion configuration (always provisioned).
  // Validate Lambda memory size (128 MB to 10240 MB)
  if (config.ragIngestion.lambdaMemorySize < 128 || config.ragIngestion.lambdaMemorySize > 10240) {
    throw new Error(
      `RAG Lambda memory size must be between 128 and 10240 MB. Got: ${config.ragIngestion.lambdaMemorySize}`
    );
  }

  // Validate Lambda timeout (1 to 900 seconds)
  if (config.ragIngestion.lambdaTimeout < 1 || config.ragIngestion.lambdaTimeout > 900) {
    throw new Error(
      `RAG Lambda timeout must be between 1 and 900 seconds. Got: ${config.ragIngestion.lambdaTimeout}`
    );
  }

  // Validate vector dimension (must be positive)
  if (config.ragIngestion.vectorDimension <= 0) {
    throw new Error(
      `RAG vector dimension must be positive. Got: ${config.ragIngestion.vectorDimension}`
    );
  }

  // Validate distance metric
  const validMetrics = ['cosine', 'euclidean', 'dot_product'];
  if (!validMetrics.includes(config.ragIngestion.vectorDistanceMetric)) {
    throw new Error(
      `RAG vector distance metric must be one of: ${validMetrics.join(', ')}. Got: ${config.ragIngestion.vectorDistanceMetric}`
    );
  }

  // Validate embedding model (basic check for non-empty string)
  if (!config.ragIngestion.embeddingModel || config.ragIngestion.embeddingModel.trim() === '') {
    throw new Error('RAG embedding model must be a non-empty string');
  }

  // Validate CORS origins if provided
  if (config.corsOrigins) {
    const origins = config.corsOrigins.split(',').map(o => o.trim());
    origins.forEach(origin => {
      if (origin && !origin.startsWith('http://') && !origin.startsWith('https://') && origin !== '*') {
        console.warn(`Warning: CORS origin '${origin}' should start with http:// or https:// or be '*'`);
      }
    });
  }

  // Validate top-level CORS origins. Without at least one origin the uploads
  // bucket (`FileUploadConstruct`) is created with NO CORS rule, and every
  // browser upload fails at S3 with no server-side signal. A production-mirror
  // load test shipped exactly that (docs/specs/load-test-assessment-2026-09.md
  // §1 fix 4) because this used to be a console.warn lost in synth output.
  // Fail synth instead; a deployment that genuinely has no browser front-end
  // opts out explicitly.
  //
  // Gate on `buildCorsOrigins` -- the same filtered list FileUploadConstruct
  // consumes -- not on the raw string. A value that is truthy but filters to
  // nothing (`","` from a templated list's trailing comma, `" "` from a YAML
  // value that quotes to a space, `"${UNSET_VAR},"` in CI) would otherwise
  // pass the guard and still produce a bucket with no CORS rule. Pass no
  // `additionalOrigins` here, for the same reason: the construct does not.
  if (buildCorsOrigins(config).length === 0 && parseBooleanEnv(process.env.CDK_ALLOW_NO_CORS_ORIGINS) !== true) {
    throw new Error(
      'No CORS origins configured: the uploads bucket would be created without a CORS rule ' +
      'and every browser upload would fail. Set CDK_DOMAIN_NAME (or CDK_CORS_ORIGINS), ' +
      'or set CDK_ALLOW_NO_CORS_ORIGINS=true for a deployment with no browser front-end.'
    );
  }

  // Validate required App API Fargate sizing (always provisioned).
  if (!config.appApi.cpu) {
    throw new Error('App API stack requires "cpu" to be set.');
  }
  if (!config.appApi.memory) {
    throw new Error('App API stack requires "memory" to be set.');
  }
  if (!config.appApi.desiredCount && config.appApi.desiredCount !== 0) {
    throw new Error('App API stack requires "desiredCount" to be set.');
  }
  if (!(AGENTCORE_RUNTIME_PLATFORM_VERSIONS as readonly string[]).includes(config.inferenceApi.runtimePlatformVersion)) {
    throw new Error(
      `Invalid inferenceApi.runtimePlatformVersion: "${String(config.inferenceApi.runtimePlatformVersion)}". ` +
      `Expected one of ${AGENTCORE_RUNTIME_PLATFORM_VERSIONS.join(', ')} (CDK_AGENTCORE_RUNTIME_PLATFORM_VERSION).`
    );
  }
  const runtimeGeneration = config.inferenceApi.runtimeGeneration;
  if (runtimeGeneration !== undefined && !AGENTCORE_RUNTIME_GENERATION_PATTERN.test(String(runtimeGeneration))) {
    throw new Error(
      `Invalid inferenceApi.runtimeGeneration: "${String(runtimeGeneration)}". ` +
      'Expected 1-8 lowercase letters or digits, for example "g2" (CDK_AGENTCORE_RUNTIME_GENERATION).'
    );
  }
  if (!config.appApi.maxCapacity) {
    throw new Error('App API stack requires "maxCapacity" to be set.');
  }
  // 0 would make every api-converse call a 429; the backend clamps to 1 but
  // a deploy that asks for 0 is a mistake worth failing loudly.
  if (!Number.isInteger(config.appApi.apiConverseMaxInFlight) || config.appApi.apiConverseMaxInFlight < 1) {
    throw new Error(
      `Invalid appApi.apiConverseMaxInFlight: ${String(config.appApi.apiConverseMaxInFlight)}. ` +
      'Expected a whole number >= 1 (CDK_APP_API_CONVERSE_MAX_IN_FLIGHT).'
    );
  }

  if (!config.frontend.cloudFrontPriceClass) {
    throw new Error('Frontend stack requires "cloudFrontPriceClass" to be set.');
  }

  // Artifacts and MCP Sandbox domain/cert validation is a deploy-time
  // concern — operators must set CDK_DOMAIN_NAME, CDK_HOSTED_ZONE_DOMAIN,
  // and the respective certificate ARNs for a real deployment. Synth and
  // tests proceed without them (constructs handle the undefined case by
  // falling back to CloudFront default domains).

  // ── Conversation retention ──
  // Checked on the final value as well as the raw string (requireWholeNumber),
  // because a config built by hand never passes through the reader. Below
  // Memory's minimum is an error; above its maximum is not, because the
  // archive can keep longer and Memory clamps (memory-construct.ts).
  const retention = config.conversationRetentionDays;
  if (!Number.isInteger(retention) || retention < AGENTCORE_MEMORY_EVENT_EXPIRY_MIN_DAYS) {
    throw new Error(
      `Invalid conversationRetentionDays: ${retention}. Expected a whole number of days, `
      + `at least ${AGENTCORE_MEMORY_EVENT_EXPIRY_MIN_DAYS} (AgentCore Memory's minimum event expiry). `
      + `Set CDK_CONVERSATION_RETENTION_DAYS, or leave it unset for ${CONVERSATION_RETENTION_DAYS_DEFAULT}.`
    );
  }

  // ── Observability ──
  // CloudWatch Logs accepts only a fixed set of retention values; an arbitrary
  // number is rejected at deploy time, long after CI has gone green.
  const validRetentionDays = [
    1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365, 400, 545, 731, 1096,
    1827, 2192, 2557, 2922, 3288, 3653,
  ];
  if (!validRetentionDays.includes(config.observability.logRetentionDays)) {
    throw new Error(
      `Invalid observability.logRetentionDays: ${config.observability.logRetentionDays}. ` +
      `CloudWatch Logs accepts only: ${validRetentionDays.join(', ')}. ` +
      `Set CDK_OBSERVABILITY_LOG_RETENTION_DAYS to one of those values.`
    );
  }

  // A rate, not a percentage: 5 instead of 0.05 is a 100x cost error.
  const rate = config.observability.xraySamplingRate;
  if (rate < 0 || rate > 1) {
    throw new Error(
      `Invalid observability.xraySamplingRate: ${rate}. ` +
      `Expected a rate between 0.0 and 1.0 (e.g. 0.05 for 5%), not a percentage. ` +
      `X-Ray bills per trace recorded, so a value above 1.0 is rejected rather ` +
      `than clamped.`
    );
  }

  const percentFields: Array<[string, number]> = [
    ['ecsCpuPercent', config.observability.ecsCpuPercent],
    ['ecsMemoryPercent', config.observability.ecsMemoryPercent],
    ['lambdaDurationPercentOfTimeout', config.observability.lambdaDurationPercentOfTimeout],
  ];
  for (const [name, value] of percentFields) {
    if (value <= 0 || value > 100) {
      throw new Error(
        `Invalid observability.${name}: ${value}. Expected a percentage between 1 and 100.`
      );
    }
  }
}

/**
 * Get the stack environment from configuration
 */
export function getStackEnv(config: AppConfig): cdk.Environment {
  return {
    account: config.awsAccount,
    region: config.awsRegion,
  };
}

/**
 * Generate a standardized resource name
 */
export function getResourceName(config: AppConfig, ...parts: string[]): string {
  const allParts = [config.projectPrefix, ...parts];
  return allParts.join('-');
}
/**
 * Generate a standardized resource name, truncated to a maximum length.
 * Truncates the prefix (left side) to fit within the limit while keeping
 * the suffix parts intact, since they carry the semantic meaning.
 *
 * @param maxLength Maximum allowed character length for the name
 */
export function getTruncatedResourceName(config: AppConfig, maxLength: number, ...parts: string[]): string {
  const fullName = getResourceName(config, ...parts);
  if (fullName.length <= maxLength) {
    return fullName;
  }
  // Keep suffix intact, truncate the prefix
  const suffix = parts.join('-');
  const available = maxLength - suffix.length - 1; // -1 for the joining hyphen
  if (available < 1) {
    // Suffix alone exceeds limit — just hard-truncate
    return fullName.slice(0, maxLength);
  }
  const truncatedPrefix = config.projectPrefix.slice(0, available);
  return `${truncatedPrefix}-${suffix}`;
}


/**
 * Get the removal policy based on retention configuration
 * @param config The application configuration
 * @returns RETAIN when retainDataOnDelete is true, DESTROY when false
 *
 * Buckets deliberately do not set `autoDeleteObjects` alongside DESTROY. That
 * option costs one `Custom::S3AutoDeleteObjects` per bucket plus a provider
 * Lambda and role (about 15 resources against PlatformStack's 500), so
 * `scripts/teardown/destroy.sh` empties the stack's DESTROY buckets before it
 * deletes the stack instead. A bare `cdk destroy` therefore stops on "bucket not
 * empty" (docs/specs/platform-stack-resource-budget.md §4).
 */
export function getRemovalPolicy(config: AppConfig): cdk.RemovalPolicy {
  return config.retainDataOnDelete 
    ? cdk.RemovalPolicy.RETAIN 
    : cdk.RemovalPolicy.DESTROY;
}

/**
 * The `Project` tag every resource in the stack carries: the project prefix,
 * unless the `tags` context sets `Project` itself. IAM conditions on
 * `aws:ResourceTag/Project` (the deployment-scoped DynamoDB grants) read this,
 * so they always compare against the value `applyStandardTags` actually wrote.
 */
export function getProjectTag(config: AppConfig): string {
  return config.tags?.Project ?? config.projectPrefix;
}

/**
 * Apply standard tags to a stack
 */
export function applyStandardTags(stack: cdk.Stack, config: AppConfig): void {
  // Inject Project tag dynamically from projectPrefix (can't interpolate in context)
  cdk.Tags.of(stack).add('Project', getProjectTag(config));
  // Add Version tag from appVersion (flows from VERSION file via CI/CD)
  cdk.Tags.of(stack).add('Version', config.appVersion);
  Object.entries(config.tags).forEach(([key, value]) => {
    if (key === 'Project') return;
    cdk.Tags.of(stack).add(key, value);
  });
}

/**
 * Build the canonical CORS origins list for a stack.
 *
 * Always includes:
 *   1. https://{CDK_DOMAIN_NAME}  (from config.corsOrigins)
 *
 * Optionally appends extra origins from:
 *   - CDK_CORS_ORIGINS (already merged into config.corsOrigins)
 *   - additionalOrigins parameter (section-specific CDK_*_CORS_ORIGINS)
 *
 * localhost is NOT auto-included. Add it via CDK_CORS_ORIGINS for local dev.
 *
 * Returns a de-duplicated array suitable for S3 CORS rules or
 * a comma-joined string for container env vars.
 *
 * @param config  The top-level AppConfig
 * @param additionalOrigins  Optional comma-separated extra origins to append
 */
/**
 * Whether prewarm prepare is on for this deployment: its own switch and session
 * prewarm, which it rides. Written to app-api only; the Runtime has no copy.
 */
export function sessionPrewarmPrepareOn(config: Pick<AppConfig, 'sessionPrewarm'>): boolean {
  return config.sessionPrewarm.enabled && config.sessionPrewarm.prepareEnabled;
}

/**
 * Whether prompt steps are on for this deployment: their own switch and every flag
 * they need (saved workflows, workflow runs, handoffs). The one answer both
 * services' environments are written from, so app-api and the Runtime never
 * disagree about it.
 */
export function promptStepsOn(config: Pick<AppConfig, 'handoffs' | 'workflowRuns' | 'workflows'>): boolean {
  return (
    config.handoffs.enabled &&
    config.workflowRuns.enabled &&
    config.workflows.enabled &&
    config.workflows.promptStepsEnabled
  );
}

/**
 * Whether the quiet watcher's triage stage is on: its own switch and the
 * watcher's (docs/specs/quiet-watcher-triage.md §8). The one answer the worker's
 * and the Runtime's environments are written from.
 */
export function watchTriageOn(config: Pick<AppConfig, 'proactiveRuns'>): boolean {
  return config.proactiveRuns.enabled && config.proactiveRuns.watchTriageEnabled;
}

/**
 * Whether standing threads are on: their own switch and the quiet watcher's
 * (docs/specs/chief-of-staff-thread.md §12). The one answer app-api's and the
 * scheduled-runs worker's environments are written from.
 */
export function standingThreadsOn(config: Pick<AppConfig, 'proactiveRuns'>): boolean {
  return config.proactiveRuns.enabled && config.proactiveRuns.standingThreadsEnabled;
}

/**
 * Whether personal assistants are on: their own switch and standing threads'
 * whole chain (docs/specs/personal-assistants.md §11), since the assistant's
 * surface is the thread. The one answer app-api's environment is written from.
 */
export function personalAssistantsOn(config: Pick<AppConfig, 'proactiveRuns' | 'personalAssistants'>): boolean {
  return standingThreadsOn(config) && config.personalAssistants.enabled;
}

/**
 * Whether checklist steps are on for this deployment: their own switch and prompt
 * steps' whole chain, since they run on prompt steps' invocation. The one answer
 * both services' environments are written from.
 */
export function checklistStepsOn(config: Pick<AppConfig, 'handoffs' | 'workflowRuns' | 'workflows'>): boolean {
  return promptStepsOn(config) && config.workflows.checklistStepsEnabled;
}

/**
 * Whether Agent version pinning is on for this deployment: its own switch and every
 * flag it needs (saved workflows, workflow runs, handoffs). The Runtime has no copy
 * of the workflow flags, so its copy of AGENT_VERSION_PINNING_ENABLED is written from
 * this alone; app-api gets the switch as set and checks WORKFLOWS_ENABLED itself.
 */
export function agentVersionPinningOn(
  config: Pick<AppConfig, 'handoffs' | 'workflowRuns' | 'workflows' | 'agentVersionPinning'>,
): boolean {
  return (
    config.handoffs.enabled &&
    config.workflowRuns.enabled &&
    config.workflows.enabled &&
    config.agentVersionPinning.enabled
  );
}

export function buildCorsOrigins(config: AppConfig, additionalOrigins?: string): string[] {
  const origins = new Set<string>();
  if (config.corsOrigins) {
    config.corsOrigins.split(',').map(o => o.trim()).filter(Boolean).forEach(o => origins.add(o));
  }
  if (additionalOrigins) {
    additionalOrigins.split(',').map(o => o.trim()).filter(Boolean).forEach(o => origins.add(o));
  }
  return Array.from(origins);
}
