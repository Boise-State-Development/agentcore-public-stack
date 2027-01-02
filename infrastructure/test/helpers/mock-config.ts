/**
 * Shared mock configuration factory for CDK stack tests.
 *
 * Provides a complete, valid AppConfig and helpers to mock SSM
 * valueFromLookup context entries so stacks can be synthesized
 * without hitting AWS.
 *
 * ## Two ways a synth here differs from what a deployment gets
 *
 * Both were found by reading dev's live stack against a synth (2026-10-20),
 * and both make a test's numbers smaller than reality, so they matter to any
 * test that COUNTS something rather than asserting a shape:
 *
 * 1. **`Template.fromStack` never emits `AWS::CDK::Metadata`.** The CDK *CLI*
 *    adds it to every deployed template (version reporting, on unless
 *    `versionReporting: false`, which `cdk.json` does not set). So a resource
 *    count taken from a unit test is **one lower than the deploy's**, always.
 *    `platform-ceilings.test.ts` adds it back; anything else counting
 *    resources should too.
 * 2. **A config-gated block is absent until its value is present.** This
 *    factory is deliberately an all-off baseline, which is neither the shipped
 *    default (`loadConfig()`) nor anything a deployment runs, and a block that
 *    only synthesizes when a value is set simply will not be there.
 *    `tokenExchange` is the usual one: it is worth 3 env vars
 *    (`runtime-env-var-limit.test.ts`: "without it this test counts 44 while
 *    prod and dev deploy 47") and 1 resource (`platform-ceilings.test.ts`).
 *    This has now been missed twice, in both of those files, by authors who
 *    had read the other one's warning — so if your test measures against a
 *    ceiling, start from the config a deployment actually has and work out
 *    what is missing, rather than from this baseline and what you remember.
 *
 * A bare `new cdk.App()` also carries none of `cdk.json`'s CDK feature flags,
 * which change what is synthesized; pass them when fidelity matters.
 */
import * as cdk from 'aws-cdk-lib';
import { AppConfig,
  AGENTCORE_RUNTIME_PLATFORM_VERSION_DEFAULT,
  API_CONVERSE_MAX_IN_FLIGHT_DEFAULT,
  CONVERSATION_RETENTION_DAYS_DEFAULT,
  MANAGED_KB_DEFAULT_PER_OWNER_BYTES,
  MANAGED_KB_ELEVATED_PER_OWNER_BYTES,
  MANAGED_KB_PER_KB_CEILING_BYTES,
  KB_UPLOAD_MAX_FILE_BYTES,
  MANAGED_KB_RETENTION_WINDOW_DAYS,
  OBSERVABILITY_DEFAULT_AGENTCORE_ACTIVE_SESSION_THRESHOLD,
  OBSERVABILITY_DEFAULT_AGENTCORE_ERROR_THRESHOLD,
  OBSERVABILITY_DEFAULT_CHAT_STREAM_DROP_THRESHOLD,
  OBSERVABILITY_DEFAULT_ALB_TARGET_5XX_THRESHOLD,
  OBSERVABILITY_DEFAULT_BEDROCK_TPM_QUOTA_PERCENT,
  OBSERVABILITY_DEFAULT_DYNAMO_THROTTLE_THRESHOLD,
  OBSERVABILITY_DEFAULT_ECS_CPU_PERCENT,
  OBSERVABILITY_DEFAULT_ECS_MEMORY_PERCENT,
  OBSERVABILITY_DEFAULT_LAMBDA_DURATION_PERCENT_OF_TIMEOUT,
  OBSERVABILITY_DEFAULT_LAMBDA_ERROR_THRESHOLD,
  OBSERVABILITY_DEFAULT_LOG_RETENTION_DAYS,
  OBSERVABILITY_DEFAULT_P99_LATENCY_MS,
  OBSERVABILITY_DEFAULT_PROMPT_CACHE_AVOIDABLE_MISS_THRESHOLD,
  OBSERVABILITY_DEFAULT_TURN_PRELUDE_MIN_TURNS,
  OBSERVABILITY_DEFAULT_TURN_PRELUDE_P50_MS,
  OBSERVABILITY_DEFAULT_PROMPT_CACHE_SESSION_WASTED_USD_THRESHOLD,
  OBSERVABILITY_DEFAULT_PROMPT_CACHE_WASTED_USD_THRESHOLD,
  OBSERVABILITY_DEFAULT_XRAY_SAMPLING_RATE,
  OBSERVABILITY_DEFAULT_XRAY_SAMPLING_RESERVOIR,
} from '../../lib/config';

/** Default mock account and region used across all tests. */
export const MOCK_ACCOUNT = '123456789012';
export const MOCK_REGION = 'us-east-1';
export const MOCK_PREFIX = 'test-project';

/**
 * Build a complete AppConfig suitable for test synthesis.
 * Pass partial overrides to customise individual fields.
 */
export function createMockConfig(overrides: Partial<AppConfig> = {}): AppConfig {
  const base: AppConfig = {
    projectPrefix: MOCK_PREFIX,
    awsAccount: MOCK_ACCOUNT,
    awsRegion: MOCK_REGION,
    production: false,
    retainDataOnDelete: false,
    manageDnsRecords: true,
    albRestrictToCloudFront: true,
    vpcCidr: '10.0.0.0/16',
    corsOrigins: 'http://localhost:4200',
    appVersion: '1.0.0-test',
    conversationRetentionDays: CONVERSATION_RETENTION_DAYS_DEFAULT,
    conversationRetentionPrunesSessions: true,
    conversationRetentionPruneArmed: false,
    frontend: {
      cloudFrontPriceClass: 'PriceClass_100',
    },
    appApi: {
      cpu: 256,
      memory: 512,
      desiredCount: 1,
      maxCapacity: 2,
      apiConverseMaxInFlight: API_CONVERSE_MAX_IN_FLIGHT_DEFAULT,
      nativeAuthRedirectUris: [],
    },
    inferenceApi: { runtimePlatformVersion: AGENTCORE_RUNTIME_PLATFORM_VERSION_DEFAULT },
    // Observability mirrors the shipped OSS defaults rather than hardcoded
    // literals, so a change to a default is exercised by every existing test
    // instead of silently diverging from what a fork actually deploys.
    // alarmTopicEnabled is ON here because routing is the point of the feature:
    // the "every alarm has an action" guard must run against the default shape.
    observability: {
      alarmTopicEnabled: true,
      logRetentionDays: OBSERVABILITY_DEFAULT_LOG_RETENTION_DAYS,
      albTarget5xxThreshold: OBSERVABILITY_DEFAULT_ALB_TARGET_5XX_THRESHOLD,
      albP99LatencyMs: OBSERVABILITY_DEFAULT_P99_LATENCY_MS,
      agentCoreLatencyMs: OBSERVABILITY_DEFAULT_P99_LATENCY_MS,
      agentCoreErrorThreshold: OBSERVABILITY_DEFAULT_AGENTCORE_ERROR_THRESHOLD,
      chatStreamDropThreshold: OBSERVABILITY_DEFAULT_CHAT_STREAM_DROP_THRESHOLD,
      agentCoreActiveSessionThreshold:
        OBSERVABILITY_DEFAULT_AGENTCORE_ACTIVE_SESSION_THRESHOLD,
      lambdaErrorThreshold: OBSERVABILITY_DEFAULT_LAMBDA_ERROR_THRESHOLD,
      lambdaDurationPercentOfTimeout:
        OBSERVABILITY_DEFAULT_LAMBDA_DURATION_PERCENT_OF_TIMEOUT,
      dynamoThrottleThreshold: OBSERVABILITY_DEFAULT_DYNAMO_THROTTLE_THRESHOLD,
      ecsCpuPercent: OBSERVABILITY_DEFAULT_ECS_CPU_PERCENT,
      ecsMemoryPercent: OBSERVABILITY_DEFAULT_ECS_MEMORY_PERCENT,
      promptCacheAvoidableMissThreshold:
        OBSERVABILITY_DEFAULT_PROMPT_CACHE_AVOIDABLE_MISS_THRESHOLD,
      promptCacheWastedUsdThreshold:
        OBSERVABILITY_DEFAULT_PROMPT_CACHE_WASTED_USD_THRESHOLD,
      promptCacheSessionWastedUsdThreshold:
        OBSERVABILITY_DEFAULT_PROMPT_CACHE_SESSION_WASTED_USD_THRESHOLD,
      turnPreludeP50Ms: OBSERVABILITY_DEFAULT_TURN_PRELUDE_P50_MS,
      turnPreludeMinTurns: OBSERVABILITY_DEFAULT_TURN_PRELUDE_MIN_TURNS,
      bedrockTpmQuotaPercent: OBSERVABILITY_DEFAULT_BEDROCK_TPM_QUOTA_PERCENT,
      // Deliberately NOT the empty default: two entries with deliberately
      // different orders of magnitude, so the per-model alarms exist in test
      // stacks and the routing guard covers them. The real default is empty and
      // is asserted separately in config.test.ts. Illustrative values — quotas
      // are per-account, so these are not canonical for any deployment.
      bedrockTpmQuotas: {
        'global.anthropic.claude-sonnet-5': 40_000_000,
        'us.anthropic.claude-sonnet-4-20250514-v1:0': 200_000,
      },
      xraySamplingRate: OBSERVABILITY_DEFAULT_XRAY_SAMPLING_RATE,
      xraySamplingReservoir: OBSERVABILITY_DEFAULT_XRAY_SAMPLING_RESERVOIR,
      xrayInsightsNotifications: false,
      agentCoreApplicationLogsEnabled: false,
      runtimeLogRetentionSweepEnabled: true,
    },
    ragIngestion: {
      lambdaMemorySize: 3008,
      lambdaTimeout: 900,
      embeddingModel: 'amazon.titan-embed-text-v2',
      vectorDimension: 1024,
      vectorDistanceMetric: 'cosine',
    },
    kbSync: {
      enabled: false,
    },
    // Managed_KB ships with all three flags OFF and the byte caps /
    // alarm thresholds at their production defaults. Tests that need a
    // flag on opt in explicitly via
    // createMockConfig({ managedKb: { ...base.managedKb, migrationEnabled: true } }),
    // which keeps "off" the thing a test has to work to escape rather
    // than the thing it has to remember to assert.
    managedKb: {
      newDefault: false,
      migrationEnabled: false,
      reconcilerArmed: false,
      docReconcilerArmed: false,
      perOwnerDefaultBytes: MANAGED_KB_DEFAULT_PER_OWNER_BYTES,
      perOwnerElevatedBytes: MANAGED_KB_ELEVATED_PER_OWNER_BYTES,
      perKnowledgeBaseCeilingBytes: MANAGED_KB_PER_KB_CEILING_BYTES,
      uploadMaxFileBytes: KB_UPLOAD_MAX_FILE_BYTES,
      retentionWindowDays: MANAGED_KB_RETENTION_WINDOW_DAYS,
      storageAlarmGb: 500,
      dailyCostAlarmUsd: 100,
    },
    scheduledRuns: {
      enabled: false,
    },
    proactiveRuns: {
      enabled: false,
      watchTriageEnabled: false,
      standingThreadsEnabled: false,
    },
    platformCosts: {
      enabled: false,
    },
    evalWorld: {
      enabled: false,
    },
    memorySpaces: {
      enabled: false,
    },
    projects: {
      enabled: false,
    },
    userGrants: {
      enabled: false,
    },
    sessionPrewarm: {
      enabled: false,
      prepareEnabled: false,
      prepareHoldoutPercent: 0,
    },
    quotaRequests: {
      enabled: false,
    },
    compactionSettings: {
      enabled: false,
    },
    apiKeyGateway: {
      enabled: false,
    },
    awsLimits: {
      enabled: false,
    },
    personalAssistants: {
      enabled: false,
    },
    pushNotifications: {
      enabled: false,
      apnsTeamId: '',
      apnsKeyId: '',
      apnsBundleId: '',
    },
    organizeLists: {
      enabled: false,
    },
    handoffs: {
      enabled: false,
      briefEnabled: false,
      suggestionsEnabled: false,
    },
    workflowRuns: {
      enabled: false,
    },
    workflows: {
      enabled: false,
      promptStepsEnabled: false,
      checklistStepsEnabled: false,
    },
    agentVersionPinning: {
      enabled: false,
    },
    sessionRewind: {
      enabled: false,
    },
    sessionFork: {
      enabled: false,
    },
    clientTurnTiming: {
      enabled: false,
    },
    legacySsmParameters: {
      enabled: true,
    },
    ttftProbe: {
      userId: '',
      modelId: '',
    },
    memoryLint: {
      mode: 'warn',
      sensitivePatterns: '',
    },
    conversationIndex: {
      enabled: false,
    },
    conversationSearch: {
      enabled: true,
    },
    platformSelfService: {
      enabled: false,
    },
    feedbackEvalSampling: { enabled: false },
    skills: {
      enabled: false,
    },
    skillAuthoring: {
      enabled: false,
    },
    wordTrackedChanges: {
      enabled: false,
    },
    connectorToolAutoenable: {
      enabled: true,
    },
    assistantKbFullContext: {
      enabled: false,
      maxTokens: 50_000,
    },
    agentKnowledgeFiles: {
      enabled: false,
    },
    meetingTasks: {
      enabled: false,
    },
    largeDocumentAttachments: {
      enabled: false,
    },
    attachmentKb: {
      enabled: false,
    },
    folderAttachments: {
      enabled: false,
    },
    folderSync: {
      enabled: false,
    },
    sourceProvenance: {
      enabled: false,
    },
    attachmentPlan: {
      enabled: false,
    },
    mcpElicitation: {
      enabled: false,
    },
    releaseLedger: {
      enabled: false,
    },
    webSearchDefaultMaxResults: {
      enabled: false,
    },
    concurrentToolExecution: {
      enabled: false,
    },
    idleReturnTrim: {
      enabled: false,
    },
    wordSkillScripts: {
      enabled: false,
    },
    codeSandbox: {
      enabled: false,
    },
    codeSandboxOffice: {
      enabled: false,
    },
    converseDocumentsAsText: {
      enabled: false,
    },
    projectFileReadiness: {
      enabled: false,
    },
    documentExtract: {
      enabled: false,
      modelId: 'us.anthropic.claude-haiku-4-5-20251001-v1:0',
    },
    fieldSetAuthoring: {
      enabled: false,
    },
    skillBundleImport: {
      enabled: false,
    },
    skillVersionHistory: {
      enabled: false,
    },
    agents: {
      enabled: false,
    },
    agentMarketplace: {
      enabled: false,
    },
    dictation: {
      enabled: true,
      languages: 'en-US',
    },
    fineTuning: {
      enabled: true,
      defaultQuotaHours: 0,
    },
    artifacts: {
      shareInboxEnabled: false,
      retentionDays: 90,
      extraFrameAncestors: [],
    },
    mcpSandbox: {
      extraFrameAncestors: [],
    },
    browser: {
      urlBlocklist: ['blocked.example.com'],
    },
    mcpIdentity: {
      tokenEnrichment: {
        enabled: false,
        accessTokenClaims: {},
      },
    },
    gateway: {
      // Mirror the production default. JWT tests opt in explicitly via
      // createMockConfig({ gateway: { inboundAuth: 'jwt' } }).
      inboundAuth: 'iam',
    },
    cognito: {
      domainPrefix: MOCK_PREFIX,
      passwordMinLength: 8,
    },
    tags: { ManagedBy: 'CDK', Environment: 'test' },
  };

  return { ...base, ...overrides };
}

/**
 * Map of every SSM parameter that each stack reads via valueFromLookup
 * or valueForStringParameter, keyed by a human-friendly stack label.
 *
 * Keep this in sync with the actual stack source.  The stack-dependencies
 * test will verify correctness by scanning source files.
 */
const SSM_READS_BY_STACK: Record<string, string[]> = {
  InfrastructureStack: [],
  FrontendStack: [
    'network/alb-url',
  ],
  RagIngestionStack: [
    'network/vpc-id',
    'network/vpc-cidr',
    'network/private-subnet-ids',
    'network/availability-zones',
    'rag-ingestion/image-tag',
  ],
  GatewayStack: [],
  SageMakerFineTuningStack: [
    'network/vpc-id',
    'network/vpc-cidr',
    'network/private-subnet-ids',
    'network/availability-zones',
  ],
  ArtifactsStack: [
    'artifacts/render-token-key-arn',
  ],
  McpSandboxStack: [],
  InferenceApiStack: [
    'inference-api/image-tag',
    'oauth/client-secrets-arn',
    'users/users-table-arn',
    'rbac/app-roles-table-arn',
    'oauth/providers-table-arn',
    'oauth/user-tokens-table-arn',
    'oauth/token-encryption-key-arn',
    'auth/api-keys-table-arn',
    'rag/assistants-table-arn',
    'rag/vector-bucket-name',
    'quota/user-quotas-table-arn',
    'quota/quota-events-table-arn',
    'cost-tracking/sessions-metadata-table-arn',
    'cost-tracking/user-cost-summary-table-arn',
    'cost-tracking/system-cost-rollup-table-arn',
    'admin/managed-models-table-arn',
    'auth/auth-providers-table-arn',
    'auth/auth-provider-secrets-arn',
    'user-file-uploads/table-arn',
    'user-file-uploads/bucket-arn',
    'auth/cognito/user-pool-id',
    'auth/cognito/bff-app-client-id',
  ],
  AppApiStack: [
    'network/vpc-id',
    'network/vpc-cidr',
    'network/private-subnet-ids',
    'network/availability-zones',
    'app-api/image-tag',
    'network/alb-security-group-id',
    'network/alb-arn',
    'network/alb-listener-arn',
    'network/ecs-cluster-name',
    'network/ecs-cluster-arn',
    'auth/oidc-state-table-name',
    'auth/oidc-state-table-arn',
    'users/users-table-name',
    'users/users-table-arn',
    'rbac/app-roles-table-name',
    'rbac/app-roles-table-arn',
    'auth/api-keys-table-name',
    'auth/api-keys-table-arn',
    'oauth/providers-table-name',
    'oauth/providers-table-arn',
    'oauth/user-tokens-table-name',
    'oauth/user-tokens-table-arn',
    'oauth/token-encryption-key-arn',
    'oauth/client-secrets-arn',
    'quota/user-quotas-table-name',
    'quota/user-quotas-table-arn',
    'quota/quota-events-table-name',
    'quota/quota-events-table-arn',
    'cost-tracking/sessions-metadata-table-name',
    'cost-tracking/sessions-metadata-table-arn',
    'cost-tracking/user-cost-summary-table-name',
    'cost-tracking/user-cost-summary-table-arn',
    'cost-tracking/system-cost-rollup-table-name',
    'cost-tracking/system-cost-rollup-table-arn',
    'admin/managed-models-table-name',
    'admin/managed-models-table-arn',
    'auth/auth-providers-table-name',
    'auth/auth-providers-table-arn',
    'auth/auth-provider-secrets-arn',
    'auth/cognito/user-pool-arn',
    'auth/cognito/user-pool-id',
    'auth/cognito/bff-app-client-id',
    'auth/cognito/issuer-url',
    'auth/cognito/domain-url',
    'rag/documents-bucket-name',
    'rag/assistants-table-name',
    'rag/vector-bucket-name',
    'rag/vector-index-name',
    'inference-api/memory-id',
    'rag/documents-bucket-arn',
    'rag/assistants-table-arn',
    'inference-api/memory-arn',
    'fine-tuning/jobs-table-name',
    'fine-tuning/jobs-table-arn',
    'fine-tuning/access-table-name',
    'fine-tuning/access-table-arn',
    'fine-tuning/data-bucket-name',
    'fine-tuning/data-bucket-arn',
    'fine-tuning/sagemaker-execution-role-arn',
    'fine-tuning/sagemaker-security-group-id',
    'fine-tuning/private-subnet-ids',
    'user-file-uploads/bucket-name',
    'user-file-uploads/bucket-arn',
    'user-file-uploads/table-name',
    'user-file-uploads/table-arn',
  ],
};

/**
 * Mock SSM context entries for valueFromLookup calls.
 *
 * @param app   CDK App instance
 * @param config  AppConfig (uses projectPrefix, awsAccount, awsRegion)
 * @param stackNames  Which stacks' SSM reads to mock. Defaults to ALL stacks.
 */
export function mockSsmContext(
  app: cdk.App,
  config: AppConfig,
  stackNames?: string[],
): void {
  const stacks = stackNames ?? Object.keys(SSM_READS_BY_STACK);
  const seen = new Set<string>();

  for (const name of stacks) {
    const params = SSM_READS_BY_STACK[name];
    if (!params) {
      throw new Error(`Unknown stack name for SSM mocking: ${name}`);
    }
    for (const suffix of params) {
      if (seen.has(suffix)) continue;
      seen.add(suffix);

      const fullPath = `/${config.projectPrefix}/${suffix}`;
      const contextKey =
        `ssm:account=${config.awsAccount}:parameterName=${fullPath}:region=${config.awsRegion}`;

      // Provide realistic-looking dummy values based on the param suffix
      app.node.setContext(contextKey, getMockValueForParam(suffix));
    }
  }
}

/** Return a sensible dummy value given an SSM parameter path suffix. */
function getMockValueForParam(suffix: string): string {
  if (suffix.includes('vpc-id')) return 'vpc-12345';
  if (suffix.includes('vpc-cidr')) return '10.0.0.0/16';
  if (suffix.includes('subnet-ids')) return 'subnet-aaa,subnet-bbb';
  if (suffix.includes('availability-zones')) return 'us-east-1a,us-east-1b';
  if (suffix.includes('security-group-id')) return 'sg-12345';
  if (suffix.includes('alb-arn')) return 'arn:aws:elasticloadbalancing:us-east-1:123456789012:loadbalancer/app/test/1234';
  if (suffix.includes('listener-arn')) return 'arn:aws:elasticloadbalancing:us-east-1:123456789012:listener/app/test/1234/5678';
  if (suffix.includes('cluster-name')) return 'test-cluster';
  if (suffix.includes('cluster-arn')) return 'arn:aws:ecs:us-east-1:123456789012:cluster/test-cluster';
  if (suffix.includes('table-name')) return `mock-${suffix.replace(/\//g, '-')}-table`;
  if (suffix.includes('table-arn')) return `arn:aws:dynamodb:us-east-1:123456789012:table/mock-table`;
  if (suffix.includes('bucket-name')) return `mock-${suffix.replace(/\//g, '-')}-bucket`;
  if (suffix.includes('bucket-arn')) return `arn:aws:s3:::mock-bucket`;
  if (suffix.includes('secret') || suffix.includes('encryption-key')) return 'arn:aws:secretsmanager:us-east-1:123456789012:secret:mock-secret';
  if (suffix.includes('stream-arn')) return 'arn:aws:dynamodb:us-east-1:123456789012:table/mock/stream/2024';
  if (suffix.includes('role-arn')) return 'arn:aws:iam::123456789012:role/mock-role';
  if (suffix.includes('memory-id')) return 'mem-12345';
  if (suffix.includes('memory-arn')) return 'arn:aws:bedrock:us-east-1:123456789012:memory/mem-12345';
  if (suffix.includes('image-tag')) return 'latest';
  if (suffix.includes('index-name')) return 'mock-vector-index';
  if (suffix.includes('lambda') || suffix.includes('provisioner') || suffix.includes('updater')) return 'arn:aws:lambda:us-east-1:123456789012:function:mock-fn';
  if (suffix.includes('url')) return 'https://mock-api.example.com';
  if (suffix.includes('user-pool-arn')) return 'arn:aws:cognito-idp:us-east-1:123456789012:userpool/us-east-1_MockPool';
  if (suffix.includes('user-pool-id')) return 'us-east-1_MockPool';
  if (suffix.includes('app-client-id')) return 'mock-app-client-id';
  if (suffix.includes('cors')) return 'http://localhost:4200';
  return 'mock-value';
}

/** Convenience: create a CDK App with SSM context pre-mocked for a given stack. */
export function createMockApp(config: AppConfig, stackNames?: string[]): cdk.App {
  const app = new cdk.App();
  mockSsmContext(app, config, stackNames);
  return app;
}

/** Standard CDK env object for test stacks. */
export function mockEnv(config: AppConfig): cdk.Environment {
  return { account: config.awsAccount, region: config.awsRegion };
}
