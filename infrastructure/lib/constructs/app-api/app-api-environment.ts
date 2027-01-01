/**
 * SSM parameter resolution + container environment builder for App API.
 *
 * Extracts the ~130 lines of ssm.StringParameter.valueForStringParameter
 * calls and the ~120 lines of container environment entries into two
 * focused functions. The main construct calls these and gets back typed
 * objects it can pass to the task definition and IAM grants module.
 */

import { AppConfig, DEFAULT_SCHEDULE_MAX_COST_PER_DAY, agentVersionPinningOn, buildCorsOrigins, checklistStepsOn, personalAssistantsOn, promptStepsOn, sessionPrewarmPrepareOn, standingThreadsOn } from '../../config';
import { managedKbMetricNamespace } from '../managed-kb/managed-kb-role-construct';
import { PlatformComputeRefs } from '../platform-compute-refs';

/** All SSM-resolved values the App API construct needs. */
export interface AppApiSsmParams {
  // Network
  vpcId: string;
  vpcCidr: string;
  privateSubnetIds: string;
  availabilityZones: string;
  albSecurityGroupId: string;
  albArn: string;
  albListenerArn: string;
  ecsClusterName: string;
  ecsClusterArn: string;
  // Tables (names + ARNs)
  oidcStateTableName: string;
  oidcStateTableArn: string;
  usersTableName: string;
  usersTableArn: string;
  appRolesTableName: string;
  appRolesTableArn: string;
  auditLogTableName: string;
  apiKeysTableName: string;
  apiKeysTableArn: string;
  oauthProvidersTableName: string;
  oauthProvidersTableArn: string;
  oauthUserTokensTableName: string;
  oauthUserTokensTableArn: string;
  userQuotasTableName: string;
  userQuotasTableArn: string;
  quotaEventsTableName: string;
  quotaEventsTableArn: string;
  sessionsMetadataTableName: string;
  sessionsMetadataTableArn: string;
  userCostSummaryTableName: string;
  userCostSummaryTableArn: string;
  systemCostRollupTableName: string;
  systemCostRollupTableArn: string;
  managedModelsTableName: string;
  managedModelsTableArn: string;
  userSettingsTableName: string;
  userSettingsTableArn: string;
  userMenuLinksTableName: string;
  userMenuLinksTableArn: string;
  announcementsTableName: string;
  announcementsTableArn: string;
  systemPromptsTableName: string;
  systemPromptsTableArn: string;
  agentTemplatesTableName: string;
  agentTemplatesTableArn: string;
  authProvidersTableName: string;
  authProvidersTableArn: string;
  authProviderSecretsArn: string;
  // Cognito
  cognitoUserPoolArn: string;
  cognitoUserPoolId: string;
  cognitoAppClientId: string;
  cognitoIssuerUrl: string;
  cognitoDomainUrl: string;
  // BFF
  bffSessionsTableName: string;
  bffSessionsTableArn: string;
  bffCookieSigningKeyArn: string;
  bffCookieDataKeySecretArn: string;
  cognitoBFFAppClientId: string;
  cognitoBFFAppClientSecretArn: string;
  // Voice
  voiceTicketReplayTableName: string;
  voiceTicketReplayTableArn: string;
  voiceTicketSigningSecretArn: string;
  // The browser sign-in viewer's own origin (never the mcp-sandbox origin).
  browserLiveViewOrigin: string;
  // Inference
  inferenceApiRuntimeEndpointUrl: string;
  /** AgentCore Runtime CloudWatch log group (spans + content log records) for eval sampling. */
  agentCoreRuntimeLogGroupName: string;
  // File uploads
  userFilesBucketName: string;
  userFilesBucketArn: string;
  userFilesTableName: string;
  userFilesTableArn: string;
  /** Large-document prepare queue URL; absent unless the feature is on. */
  largeDocumentPrepareQueueUrl?: string;
  // RAG
  ragDocumentsBucketName: string;
  ragAssistantsTableName: string;
  ragVectorBucketName: string;
  ragVectorIndexName: string;
  ragAssistantsTableArn: string;
  ragDocumentsBucketArn: string;
  sharedConversationsTableName: string;
  sharedConversationsTableArn: string;
  sharedConversationsBucketName: string;
  conversationArchiveBucketName: string;
  memoryId: string;
  // Memory Spaces
  memorySpacesTableName: string;
  projectsTableName: string;
  memorySpacesBucketName: string;
  // Workload identity
  workloadIdentityName: string;
}

/**
 * Same-stack values that App API needs from sibling PlatformStack
 * constructs. Passed in directly rather than read from SSM because
 * `valueForStringParameter` would deadlock on first deploy: CFN
 * resolves SSM template parameters before any of the stack's
 * resources are created, so reading a parameter that this same
 * stack publishes is unsatisfiable.
 */
export interface AppApiBackendOverrides {
  /** AgentCore Memory ID (from InferenceAgentCoreConstruct.memory.attrMemoryId). */
  memoryId: string;
  /** AgentCore Runtime endpoint URL (from InferenceAgentCoreConstruct.runtimeEndpointUrl). */
  inferenceApiRuntimeEndpointUrl: string;
  /** AgentCore Runtime log group name (from InferenceAgentCoreConstruct.runtimeLogGroupName). */
  agentCoreRuntimeLogGroupName: string;
}

/** Resolve every value the App API construct needs.
 *
 * Sourced from typed PlatformStack refs (see PlatformComputeRefs),
 * NOT from SSM. Reading SSM via `valueForStringParameter` from
 * within the same stack that publishes the parameter dead-locks
 * on first deploy — see the file-level docstring for the full
 * explanation.
 */
export function resolveAppApiParams(
  refs: PlatformComputeRefs,
  overrides: AppApiBackendOverrides,
): AppApiSsmParams {
  return {
    // Network
    vpcId: refs.vpc.vpcId,
    vpcCidr: refs.vpc.vpcCidrBlock,
    privateSubnetIds: refs.vpc.privateSubnets.map((s) => s.subnetId).join(','),
    availabilityZones: refs.vpc.availabilityZones.join(','),
    albSecurityGroupId: refs.albSecurityGroup.securityGroupId,
    albArn: refs.alb.loadBalancerArn,
    albListenerArn: refs.albListener.listenerArn,
    ecsClusterName: refs.ecsCluster.clusterName,
    ecsClusterArn: refs.ecsCluster.clusterArn,
    // Tables
    oidcStateTableName: refs.oidcStateTable.tableName,
    oidcStateTableArn: refs.oidcStateTable.tableArn,
    usersTableName: refs.usersTable.tableName,
    usersTableArn: refs.usersTable.tableArn,
    appRolesTableName: refs.appRolesTable.tableName,
    appRolesTableArn: refs.appRolesTable.tableArn,
    auditLogTableName: refs.auditLogTable.tableName,
    apiKeysTableName: refs.apiKeysTable.tableName,
    apiKeysTableArn: refs.apiKeysTable.tableArn,
    oauthProvidersTableName: refs.oauthProvidersTable.tableName,
    oauthProvidersTableArn: refs.oauthProvidersTable.tableArn,
    oauthUserTokensTableName: refs.oauthUserTokensTable.tableName,
    oauthUserTokensTableArn: refs.oauthUserTokensTable.tableArn,
    userQuotasTableName: refs.userQuotasTable.tableName,
    userQuotasTableArn: refs.userQuotasTable.tableArn,
    quotaEventsTableName: refs.quotaEventsTable.tableName,
    quotaEventsTableArn: refs.quotaEventsTable.tableArn,
    sessionsMetadataTableName: refs.sessionsMetadataTable.tableName,
    sessionsMetadataTableArn: refs.sessionsMetadataTable.tableArn,
    userCostSummaryTableName: refs.userCostSummaryTable.tableName,
    userCostSummaryTableArn: refs.userCostSummaryTable.tableArn,
    systemCostRollupTableName: refs.systemCostRollupTable.tableName,
    systemCostRollupTableArn: refs.systemCostRollupTable.tableArn,
    managedModelsTableName: refs.managedModelsTable.tableName,
    managedModelsTableArn: refs.managedModelsTable.tableArn,
    userSettingsTableName: refs.userSettingsTable.tableName,
    userSettingsTableArn: refs.userSettingsTable.tableArn,
    userMenuLinksTableName: refs.userMenuLinksTable.tableName,
    userMenuLinksTableArn: refs.userMenuLinksTable.tableArn,
    announcementsTableName: refs.announcementsTable.tableName,
    announcementsTableArn: refs.announcementsTable.tableArn,
    systemPromptsTableName: refs.systemPromptsTable.tableName,
    systemPromptsTableArn: refs.systemPromptsTable.tableArn,
    agentTemplatesTableName: refs.agentTemplatesTable.tableName,
    agentTemplatesTableArn: refs.agentTemplatesTable.tableArn,
    authProvidersTableName: refs.authProvidersTable.tableName,
    authProvidersTableArn: refs.authProvidersTable.tableArn,
    authProviderSecretsArn: refs.authProviderSecretsSecret.secretArn,
    // Cognito
    cognitoUserPoolArn: refs.userPool.userPoolArn,
    cognitoUserPoolId: refs.userPool.userPoolId,
    cognitoAppClientId: refs.bffAppClient.userPoolClientId,
    cognitoIssuerUrl: refs.cognitoIssuerUrl,
    cognitoDomainUrl: refs.cognitoDomainUrl,
    // BFF
    bffSessionsTableName: refs.bffSessionsTable.tableName,
    bffSessionsTableArn: refs.bffSessionsTable.tableArn,
    bffCookieSigningKeyArn: refs.bffCookieSigningKey.keyArn,
    bffCookieDataKeySecretArn: refs.bffCookieDataKeySecret.secretArn,
    cognitoBFFAppClientId: refs.bffAppClient.userPoolClientId,
    cognitoBFFAppClientSecretArn: refs.bffAppClientSecret.secretArn,
    // Voice
    voiceTicketReplayTableName: refs.voiceTicketReplayTable.tableName,
    voiceTicketReplayTableArn: refs.voiceTicketReplayTable.tableArn,
    voiceTicketSigningSecretArn: refs.voiceTicketSigningSecret.secretArn,
    browserLiveViewOrigin: refs.browserLiveViewOrigin,
    // Inference
    inferenceApiRuntimeEndpointUrl: overrides.inferenceApiRuntimeEndpointUrl,
    agentCoreRuntimeLogGroupName: overrides.agentCoreRuntimeLogGroupName,
    // File uploads
    userFilesBucketName: refs.fileUploadBucket.bucketName,
    userFilesBucketArn: refs.fileUploadBucket.bucketArn,
    userFilesTableName: refs.fileUploadTable.tableName,
    userFilesTableArn: refs.fileUploadTable.tableArn,
    largeDocumentPrepareQueueUrl: refs.largeDocumentPrepareQueue?.queueUrl,
    // RAG
    ragDocumentsBucketName: refs.ragDocumentsBucket.bucketName,
    ragAssistantsTableName: refs.ragAssistantsTable.tableName,
    ragVectorBucketName: refs.ragVectorBucketName,
    ragVectorIndexName: refs.ragVectorIndexName,
    ragAssistantsTableArn: refs.ragAssistantsTable.tableArn,
    ragDocumentsBucketArn: refs.ragDocumentsBucket.bucketArn,
    sharedConversationsTableName: refs.sharedConversationsTable.tableName,
    sharedConversationsTableArn: refs.sharedConversationsTable.tableArn,
    sharedConversationsBucketName: refs.sharedConversationsBucket.bucketName,
    conversationArchiveBucketName: refs.conversationArchiveBucket.bucketName,
    memoryId: overrides.memoryId,
    // Memory Spaces
    memorySpacesTableName: refs.memorySpacesTable.tableName,
    projectsTableName: refs.projectsTable.tableName,
    memorySpacesBucketName: refs.memorySpacesBucket.bucketName,
    // Workload identity
    workloadIdentityName: refs.platformWorkloadIdentity.name,
  };
}

/** Build the container environment map for the App API task. */
export function buildAppApiEnvironment(
  config: AppConfig,
  params: AppApiSsmParams,
): Record<string, string> {
  return {
    AWS_REGION: config.awsRegion,
    PROJECT_PREFIX: config.projectPrefix,
    // Managed knowledge base byte caps (.kiro/specs/managed-kb-migration,
    // Requirement 12.11). The cap must be enforced on EVERY byte-adding path, and
    // interactive upload runs here — the migration worker has its own copy of
    // these in kb-migration-construct.ts. Without them this service would fall
    // back to the module defaults in byte_cap.py and silently ignore an operator's
    // configured limits.
    MANAGED_KB_PER_OWNER_DEFAULT_BYTES: String(config.managedKb.perOwnerDefaultBytes),
    MANAGED_KB_PER_OWNER_ELEVATED_BYTES: String(config.managedKb.perOwnerElevatedBytes),
    MANAGED_KB_PER_KB_CEILING_BYTES: String(config.managedKb.perKnowledgeBaseCeilingBytes),
    // Per-file knowledge-base upload limit, enforced at presign and import and
    // returned to the SPA as `kbUsage.maxFileBytes`. The managed ingestion
    // consumer holds stored objects to the same value (kb-migration-construct.ts).
    KB_UPLOAD_MAX_FILE_BYTES: String(config.managedKb.uploadMaxFileBytes),
    // Gates the owner-facing upgrade offer (Requirement 23.1), which is served by
    // THIS task — `apis/app_api/kb_upgrade/service.py` reads this exact variable.
    //
    // It is deliberately the same flag the dispatcher reads rather than a second
    // one: offering an upgrade the worker cannot perform is a progress spinner
    // with no engine behind it. One flag means the offer and the capability
    // cannot disagree.
    //
    // Set explicitly to 'false' rather than omitted when off. The service reads
    // it through an allow-list of affirmative spellings, so absent and 'false'
    // behave identically — but an explicit value makes the shipped state visible
    // in the task definition instead of having to be inferred from silence.
    MANAGED_KB_MIGRATION_ENABLED: String(config.managedKb.migrationEnabled),
    // Born-managed: when true, a newly finalized agent's knowledge base is
    // provisioned on the managed backend from creation (skips the Upgrade step).
    // The app-api reads this to enrol new agents; it depends on the migration
    // worker running, so it only has effect alongside MANAGED_KB_MIGRATION_ENABLED.
    // Explicit 'false' (not omitted) for the same visibility reason as above.
    MANAGED_KB_NEW_DEFAULT: String(config.managedKb.newDefault),
    // Kept in step with the IAM condition by deriving both from one helper; a
    // mismatch would make every metric publish silently denied.
    MANAGED_KB_METRIC_NAMESPACE: managedKbMetricNamespace(config),
    FRONTEND_URL: config.domainName ? `https://${config.domainName}` : 'http://localhost:4200',
    CORS_ORIGINS: buildCorsOrigins(config, config.appApi.additionalCorsOrigins).join(','),
    AGENTCORE_LOCAL_OAUTH_CALLBACK_URL: config.domainName
      ? `https://${config.domainName}/oauth-complete`
      : 'http://localhost:4200/oauth-complete',
    DYNAMODB_QUOTA_TABLE: params.userQuotasTableName,
    DYNAMODB_QUOTA_EVENTS_TABLE: params.quotaEventsTableName,
    DYNAMODB_OIDC_STATE_TABLE_NAME: params.oidcStateTableName,
    DYNAMODB_MANAGED_MODELS_TABLE_NAME: params.managedModelsTableName,
    DYNAMODB_SESSIONS_METADATA_TABLE_NAME: params.sessionsMetadataTableName,
    DYNAMODB_COST_SUMMARY_TABLE_NAME: params.userCostSummaryTableName,
    DYNAMODB_SYSTEM_ROLLUP_TABLE_NAME: params.systemCostRollupTableName,
    DYNAMODB_USERS_TABLE_NAME: params.usersTableName,
    DYNAMODB_APP_ROLES_TABLE_NAME: params.appRolesTableName,
    DYNAMODB_AUDIT_LOG_TABLE_NAME: params.auditLogTableName,
    DYNAMODB_USER_FILES_TABLE_NAME: params.userFilesTableName,
    S3_USER_FILES_BUCKET_NAME: params.userFilesBucketName,
    FILE_UPLOAD_MAX_SIZE_BYTES: String(4194304),
    // Decks route to the PowerPoint tools instead of Bedrock document blocks,
    // so the inline-document ceiling that sets the 4MB general cap does not
    // bound them. Keep in sync with PPTX_MAX_FILE_SIZE_BYTES in the SPA's
    // file-upload.service.ts — the backend must never be the smaller of the two.
    FILE_UPLOAD_MAX_SIZE_BYTES_PRESENTATION: String(26214400), // 25MB
    FILE_UPLOAD_MAX_FILES_PER_MESSAGE: String(5),
    FILE_UPLOAD_USER_QUOTA_BYTES: String(1073741824),
    S3_ASSISTANTS_DOCUMENTS_BUCKET_NAME: params.ragDocumentsBucketName,
    DYNAMODB_ASSISTANTS_TABLE_NAME: params.ragAssistantsTableName,
    S3_ASSISTANTS_VECTOR_STORE_BUCKET_NAME: params.ragVectorBucketName,
    S3_ASSISTANTS_VECTOR_STORE_INDEX_NAME: params.ragVectorIndexName,
    AGENTCORE_MEMORY_TYPE: 'dynamodb',
    AGENTCORE_MEMORY_ID: params.memoryId,
    DYNAMODB_API_KEYS_TABLE_NAME: params.apiKeysTableName,
    DYNAMODB_OAUTH_PROVIDERS_TABLE_NAME: params.oauthProvidersTableName,
    DYNAMODB_OAUTH_USER_TOKENS_TABLE_NAME: params.oauthUserTokensTableName,
    AGENTCORE_RUNTIME_WORKLOAD_NAME: params.workloadIdentityName,
    DYNAMODB_AUTH_PROVIDERS_TABLE_NAME: params.authProvidersTableName,
    AUTH_PROVIDER_SECRETS_ARN: params.authProviderSecretsArn,
    DYNAMODB_USER_SETTINGS_TABLE_NAME: params.userSettingsTableName,
    DYNAMODB_USER_MENU_LINKS_TABLE_NAME: params.userMenuLinksTableName,
    DYNAMODB_ANNOUNCEMENTS_TABLE_NAME: params.announcementsTableName,
    DYNAMODB_SYSTEM_PROMPTS_TABLE_NAME: params.systemPromptsTableName,
    DYNAMODB_AGENT_TEMPLATES_TABLE_NAME: params.agentTemplatesTableName,
    COGNITO_USER_POOL_ID: params.cognitoUserPoolId,
    COGNITO_APP_CLIENT_ID: params.cognitoAppClientId,
    COGNITO_ISSUER_URL: params.cognitoIssuerUrl,
    COGNITO_DOMAIN_URL: params.cognitoDomainUrl,
    COGNITO_REGION: config.awsRegion,
    SHARED_CONVERSATIONS_TABLE_NAME: params.sharedConversationsTableName,
    SHARED_CONVERSATIONS_BUCKET_NAME: params.sharedConversationsBucketName,
    // Conversation archive (docs/specs/conversation-search.md §4). The bucket is
    // always wired so a session delete removes its archived turns even after a
    // deployment turns indexing off; CONVERSATION_INDEX_ENABLED gates writes
    // only (the fork copy path here, the after-`done` put on the runtime).
    CONVERSATION_ARCHIVE_BUCKET_NAME: params.conversationArchiveBucketName,
    CONVERSATION_INDEX_ENABLED: config.conversationIndex.enabled ? 'true' : 'false',
    // Quiet watcher (docs/specs/quiet-watcher.md): a schedule's mode and
    // modelId, and /schedules/{id}/runs and /schedules/{id}/state, only while on.
    PROACTIVE_RUNS_ENABLED: config.proactiveRuns.enabled ? 'true' : 'false',
    // Standing threads (docs/specs/chief-of-staff-thread.md): /threads, a
    // schedule's postToThread, and the sidebar skip of a run that posted to a
    // thread. True only while proactive runs is on.
    STANDING_THREADS_ENABLED: standingThreadsOn(config) ? 'true' : 'false',
    // The budget a schedule under 60 minutes gets when it names none
    // (docs/specs/proactive-trust.md §4.3). Configuration, read only while the
    // flag above is on.
    SCHEDULE_DEFAULT_MAX_COST_PER_DAY:
      config.proactiveRuns.scheduleDefaultMaxCostPerDay ?? DEFAULT_SCHEDULE_MAX_COST_PER_DAY,
    // Conversation search (§5): GET /sessions/search 404s while this is off. The
    // retention setting is the search's read-path belt (§3): a turn older than
    // this is dropped from results even before the reconciler deletes it.
    CONVERSATION_SEARCH_ENABLED: config.conversationSearch.enabled ? 'true' : 'false',
    CONVERSATION_RETENTION_DAYS: String(config.conversationRetentionDays),
    // Per-task cap on concurrent api-converse Bedrock calls. Read by
    // apis/app_api/chat/bedrock_offload.py, which sizes its worker pool from it.
    API_CONVERSE_MAX_IN_FLIGHT: String(config.appApi.apiConverseMaxInFlight),
    BFF_SESSIONS_TABLE_NAME: params.bffSessionsTableName,
    BFF_COOKIE_SIGNING_KEY_ARN: params.bffCookieSigningKeyArn,
    BFF_COOKIE_DATA_KEY_SECRET_ARN: params.bffCookieDataKeySecretArn,
    BFF_SESSION_TTL_SECONDS: '28800',
    BFF_SESSION_REFRESH_LEEWAY_SECONDS: '60',
    COGNITO_BFF_APP_CLIENT_ID: params.cognitoBFFAppClientId,
    COGNITO_BFF_APP_CLIENT_SECRET_ARN: params.cognitoBFFAppClientSecretArn,
    BFF_AUTH_CALLBACK_URL: config.domainName
      ? `https://${config.domainName}/api/auth/callback`
      : 'http://localhost:8000/auth/callback',
    BFF_POST_LOGIN_REDIRECT_URL: config.domainName
      ? `https://${config.domainName}/`
      : 'http://localhost:4200/',
    // Native-app sign-in redirect allowlist (docs/specs/native-app-auth.md D7).
    // Empty by default, which keeps the native login exit and
    // POST /auth/native/exchange at 404. Not a Cognito callback URL: Cognito
    // still returns to BFF_AUTH_CALLBACK_URL, and app-api redirects onward.
    NATIVE_AUTH_REDIRECT_URIS: config.appApi.nativeAuthRedirectUris.join(','),
    INFERENCE_API_URL: params.inferenceApiRuntimeEndpointUrl,
    // Kill switch for the headless "Run now" + headless-grant routes
    // (scheduled-runs PR-1). Cohort access is RBAC (`scheduled-runs`
    // capability); this only gates feature existence per environment.
    SCHEDULED_RUNS_ENABLED: config.scheduledRuns.enabled ? 'true' : 'false',
    // Memory Spaces feature (default ON with a kill switch per env).
    // The table/bucket names are always wired (the service reads them lazily);
    // only MEMORY_SPACES_ENABLED gates whether the routes are mounted. Without
    // these two, app-api falls back to the default "memory-spaces" name and
    // every read 502s (ResourceNotFoundException). inference-api already sets
    // the identical trio — app-api owns the CRUD surface, so it needs them too.
    MEMORY_SPACES_ENABLED: config.memorySpaces.enabled ? 'true' : 'false',
    // Feedback eval sampling (response-feedback spec §11 PR-4): OPT-IN per
    // environment — the admin batch sends down-thumbed conversations' spans to
    // an AWS-managed evaluator. The runtime log group is where those spans and
    // the content-bearing log records live (evaluations spike §1); it is wired
    // regardless so turning the flag on is a one-variable change.
    FEEDBACK_EVAL_SAMPLING_ENABLED: config.feedbackEvalSampling.enabled ? 'true' : 'false',
    AGENTCORE_RUNTIME_LOG_GROUP: params.agentCoreRuntimeLogGroupName,
    DYNAMODB_MEMORY_SPACES_TABLE_NAME: params.memorySpacesTableName,
    S3_MEMORY_SPACES_BUCKET_NAME: params.memorySpacesBucketName,
    // Shared Projects (default ON with a kill switch per env). The table name
    // is always wired; only PROJECTS_ENABLED gates whether the routes mount.
    PROJECTS_ENABLED: config.projects.enabled ? 'true' : 'false',
    DYNAMODB_PROJECTS_TABLE_NAME: params.projectsTableName,
    // Direct user grants (default on). app-api only: it gates
    // the admin write surface; resolution reads grant rows everywhere without a
    // switch, so the Runtime (at its env-var cap) deliberately gets no copy.
    USER_GRANTS_ENABLED: config.userGrants.enabled ? 'true' : 'false',
    // Session prewarm (opt-in while in development): gates POST /chat/prewarm.
    // app-api only; the Runtime's warm action is a no-op behind this route.
    SESSION_PREWARM_ENABLED: config.sessionPrewarm.enabled ? 'true' : 'false',
    // Prewarm prepare (opt-in while in development, needs session prewarm): a
    // prewarm request may carry the selection and the Runtime builds that agent
    // ahead of the send. app-api only; the request field triggers it, so the
    // Runtime's environment budget is untouched.
    SESSION_PREWARM_PREPARE_ENABLED: sessionPrewarmPrepareOn(config) ? 'true' : 'false',
    // A/B holdout for the prepare readout: always written (like the managed-KB
    // numerics), '0' while prepare is off.
    SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT: String(
      sessionPrewarmPrepareOn(config) ? config.sessionPrewarm.prepareHoldoutPercent : 0),
    // Quota requests (opt-in while in development): gates /quota/* and the
    // admin request queue. app-api only; extensions resolve everywhere.
    QUOTA_REQUESTS_ENABLED: config.quotaRequests.enabled ? 'true' : 'false',
    // Compaction settings (opt-in while in development): gates
    // /admin/compaction. The Runtime has its own copy, written only while on.
    COMPACTION_SETTINGS_ENABLED: config.compactionSettings.enabled ? 'true' : 'false',
    // Coding-tool gateway (opt-in while in development): gates /v1/messages
    // and /v1/models. app-api only; the gateway never reaches the Runtime.
    API_KEY_GATEWAY_ENABLED: config.apiKeyGateway.enabled ? 'true' : 'false',
    // AWS Limits (opt-in while in development): gates /admin/aws-limits.
    // app-api only; the Runtime never reads Service Quotas.
    AWS_LIMITS_ENABLED: config.awsLimits.enabled ? 'true' : 'false',
    // Personal assistants (opt-in while in development): gates
    // /admin/personal-assistants. True only while standing threads are on.
    // No Runtime copy (docs/specs/personal-assistants.md §11).
    PERSONAL_ASSISTANTS_ENABLED: personalAssistantsOn(config) ? 'true' : 'false',
    // Push notifications (opt-in while in development): gates
    // /auth/devices/current/push. The APNs ids are not secrets and empty means
    // no iOS push; app-api uses them only to answer `available`. The signing key
    // is read by the push sender alone.
    PUSH_NOTIFICATIONS_ENABLED: config.pushNotifications.enabled ? 'true' : 'false',
    APNS_TEAM_ID: config.pushNotifications.apnsTeamId,
    APNS_KEY_ID: config.pushNotifications.apnsKeyId,
    APNS_BUNDLE_ID: config.pushNotifications.apnsBundleId,
    // Organize lists (opt-in while in development): gates
    // /users/me/arrangements/*. app-api only; nothing on the turn path reads it.
    ORGANIZE_LISTS_ENABLED: config.organizeLists.enabled ? 'true' : 'false',
    // Handoffs (opt-in while in development): gates /sessions/{id}/handoffs.
    HANDOFFS_ENABLED: config.handoffs.enabled ? 'true' : 'false',
    // Workflow runs (opt-in while in development): gates
    // /sessions/{id}/workflow-runs, and only while handoffs are on too.
    // app-api only; a step is an ordinary handoff turn on the Runtime.
    WORKFLOW_RUNS_ENABLED: config.handoffs.enabled && config.workflowRuns.enabled ? 'true' : 'false',
    // Saved workflows (opt-in while in development): gates /workflows, and only
    // while workflow runs (and so handoffs) are on too. app-api only.
    WORKFLOWS_ENABLED:
      config.handoffs.enabled && config.workflowRuns.enabled && config.workflows.enabled ? 'true' : 'false',
    // Prompt steps (opt-in while in development): run create accepts a workflow's
    // prompt steps, and only while saved workflows (and so runs and handoffs) are
    // on too. The Runtime gets its own copy (inference-agentcore-construct.ts).
    PROMPT_STEPS_ENABLED: promptStepsOn(config) ? 'true' : 'false',
    // Checklist steps (opt-in while in development): run create accepts a
    // workflow's checklist steps, only while prompt steps (and their chain) are on.
    // The Runtime gets its own copy (inference-agentcore-construct.ts).
    CHECKLIST_STEPS_ENABLED: checklistStepsOn(config) ? 'true' : 'false',
    // Agent version pinning (opt-in while in development): a saved workflow's Agent
    // step runs the version its file records, and only while saved workflows (and
    // so runs and handoffs) are on too. The Runtime gets its own copy
    // (inference-agentcore-construct.ts).
    AGENT_VERSION_PINNING_ENABLED: agentVersionPinningOn(config) ? 'true' : 'false',
    // Conversation rewind (default on): gates
    // POST /sessions/{id}/rewind and GET /messages' hiding of rewound turns.
    SESSION_REWIND_ENABLED: config.sessionRewind.enabled ? 'true' : 'false',
    // Conversation fork (default on): gates
    // POST /sessions/{id}/fork and a fork's pinning to its root's microVM.
    SESSION_FORK_ENABLED: config.sessionFork.enabled ? 'true' : 'false',
    // Client-measured time to first token (default on): gates
    // POST /telemetry/turn-timing, which records the SPA's own measurement.
    CLIENT_TURN_TIMING_ENABLED: config.clientTurnTiming.enabled ? 'true' : 'false',
    // Word tracked changes (default on). The upload digest is
    // built here and numbers paragraphs the way the Runtime's document_read
    // does, so this must match the Runtime's copy.
    WORD_TRACKED_CHANGES_ENABLED: config.wordTrackedChanges.enabled ? 'true' : 'false',
    // Connecting a connector turns on its tools (default on). app-api only:
    // complete-consent is the one place it happens.
    CONNECTOR_TOOL_AUTOENABLE_ENABLED: config.connectorToolAutoenable.enabled ? 'true' : 'false',
    // Large document attachments (default on). app-api only:
    // complete_upload enqueues a reference-class upload for preparation. The
    // Runtime reads a prepared file by its row and needs no copy.
    LARGE_DOCUMENT_ATTACHMENTS_ENABLED: config.largeDocumentAttachments.enabled ? 'true' : 'false',
    // The attachments knowledge base (opt-in while in development): opening a
    // conversation re-queues its evicted large documents for indexing.
    ATTACHMENT_KB_ENABLED: config.attachmentKb.enabled ? 'true' : 'false',
    // Folder attachments (default on): the
    // /sessions/{id}/folders routes and the expansion task. app-api only.
    FOLDER_ATTACHMENTS_ENABLED: config.folderAttachments.enabled ? 'true' : 'false',
    // Folder sync (default on): app-api accepts a
    // `drive_folder` KB sync policy. The kb-sync Lambdas carry it too.
    FOLDER_SYNC_ENABLED: config.folderSync.enabled ? 'true' : 'false',

    // Source provenance verification (docs/specs/source-provenance-verification.md).
    // app-api's share is the read side: `GET /messages` replays the stored
    // `SRCV#` verdicts, which the SSE event does not re-stream. Default on; only
    // "false" turns it off.
    SOURCE_PROVENANCE_ENABLED: config.sourceProvenance.enabled ? 'true' : 'false',

    // Attachment planner's token profile (docs/specs/unified-attachment-delivery.md
    // phase 3). app-api's share is `GET /files/limits`, which reports the active
    // profile. In development, so only "true" enables.
    ATTACHMENT_PLAN_ENABLED: config.attachmentPlan.enabled ? 'true' : 'false',

    // MCP form elicitation (docs/specs/mcp-elicitation.md). app-api's share is
    // admin capability discovery, which advertises form elicitation to an
    // opted-in server so its elicitation-gated tools can be listed and allowed.
    // In development, so only "true" enables.
    MCP_ELICITATION_ENABLED: config.mcpElicitation.enabled ? 'true' : 'false',

    // Release ledger writes (docs/specs/release-ledger.md §5.2). app-api's share
    // is the api-converse cost rows it writes; the Runtime writes the rest. In
    // development, so only "true" enables.
    RELEASE_LEDGER_ENABLED: config.releaseLedger.enabled ? 'true' : 'false',

    // Typed structured extraction (docs/specs/structured-extraction.md).
    // app-api's share is the read side: `GET /messages` replays the stored
    // `EXTR#` rows, which the SSE event does not re-stream. Default on; only
    // "false" turns it off. app-api never makes the extraction call; it reads the
    // model id only to show the deployment's default on the admin Task models tab
    // (docs/specs/admin-model-assignments.md), so it rides along only while on,
    // exactly as the Runtime's copy does.
    DOCUMENT_EXTRACT_ENABLED: config.documentExtract.enabled ? 'true' : 'false',
    ...(config.documentExtract.enabled
      ? { DOCUMENT_EXTRACT_MODEL_ID: config.documentExtract.modelId }
      : {}),

    // Field-set authoring (docs/specs/field-set-authoring.md §7): the
    // `/skills/mine/{id}/field-sets` routes. app-api only; the Runtime resolves
    // field sets the same way either way. Default on; only "false" turns it off.
    FIELD_SET_AUTHORING_ENABLED: config.fieldSetAuthoring.enabled ? 'true' : 'false',
    // Skill bundle import: the `/skills/mine/import*` routes (a `.zip` or a
    // public GitHub path). app-api only. In development, so only "true" enables.
    SKILL_BUNDLE_IMPORT_ENABLED: config.skillBundleImport.enabled ? 'true' : 'false',
    SKILL_VERSION_HISTORY_ENABLED: config.skillVersionHistory.enabled ? 'true' : 'false',

    // Assistant KB full-context mode. app-api never sends a knowledge base to a
    // model; its share is `GET /assistants/{id}/knowledge-base/mode`, which tells
    // an Agent's author which mode the Runtime runs it in, and so must see the
    // Runtime's flag and budget. In development, so only "true" enables.
    ASSISTANT_KB_FULL_CONTEXT_ENABLED: config.assistantKbFullContext.enabled ? 'true' : 'false',
    ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS: String(config.assistantKbFullContext.maxTokens),
    ...(params.largeDocumentPrepareQueueUrl
      ? { LARGE_DOCUMENT_PREPARE_QUEUE_URL: params.largeDocumentPrepareQueueUrl }
      : {}),
    // Project-memory content lint (Shared Projects 2.7): the Memory page's saves,
    // proposals and restores, and the flags it shows on read.
    MEMORY_LINT_MODE: config.memoryLint.mode,
    ...(config.memoryLint.sensitivePatterns
      ? { MEMORY_SENSITIVE_PATTERNS: config.memoryLint.sensitivePatterns }
      : {}),
    // Skills v2 (default ON with a kill switch per env). Skills live in the
    // shared app-roles table, which is already wired, so this only gates route
    // mounting. Cohort access is the separate `skills` RBAC capability — this
    // flag only gates feature existence per environment.
    SKILLS_ENABLED: config.skills.enabled ? 'true' : 'false',
    // Kill switch for the Agent Designer /agents surface (default off per env).
    // Gates only whether the routes 404; the assistant store it reads is always
    // present, so no extra table/bucket wiring is needed here.
    AGENTS_API_ENABLED: config.agents.enabled ? 'true' : 'false',
    // Kill switch for the Agent Marketplace (listing lifecycle, publisher profiles,
    // admin Review queue + Listings). App-api only — the marketplace adds no
    // inference-api routes. It reads and writes the same assistants table the Agent
    // surface already uses, so there is no extra wiring beyond the flag.
    AGENT_MARKETPLACE_ENABLED: config.agentMarketplace.enabled ? 'true' : 'false',
    // Composer dictation (Transcribe Streaming via the `/dictation` WS proxy).
    // Rides the voice ticket signing secret + replay table wired below.
    DICTATION_ENABLED: config.dictation.enabled ? 'true' : 'false',
    DICTATION_LANGUAGES: config.dictation.languages,
    VOICE_TICKET_REPLAY_TABLE_NAME: params.voiceTicketReplayTableName,
    VOICE_TICKET_SIGNING_SECRET_ARN: params.voiceTicketSigningSecretArn,
    // The origin the SPA frames the browser sign-in viewer from, returned on
    // the live-view mint response beside the signed URL it is the only place
    // to send (docs/specs/authenticated-web-assessment.md D3). Its own
    // CloudFront distribution, so no MCP App ever shares an origin with the
    // page a user types a password into. app-api only: the Runtime never
    // frames anything, and its environment budget stays untouched.
    BROWSER_LIVE_VIEW_ORIGIN: params.browserLiveViewOrigin,
  };
}
