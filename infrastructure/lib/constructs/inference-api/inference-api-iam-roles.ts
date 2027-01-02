/**
 * IAM execution role for the AgentCore Runtime construct.
 *
 * Originally housed Memory / Code Interpreter / Browser roles too,
 * but those were hoisted to `constructs/agentcore/*-construct.ts`
 * refactor. Only the Runtime execution role remains here.
 */

import * as iam from 'aws-cdk-lib/aws-iam';
import { Construct } from 'constructs';

import { AppConfig, getResourceName } from '../../config';
import { PlatformComputeRefs } from '../platform-compute-refs';
import { grantManagedKbRetrieval } from '../managed-kb/managed-kb-role-construct';
import {
  otherDeploymentsTablesDeny,
  TABLE_READ_WRITE_ACTIONS,
} from '../data/deployment-table-grants';

/**
 * Create the AgentCore Runtime execution role with all required
 * policy statements.
 */
/**
 * AgentCore Memory actions the Runtime role needs. Both memory statements on
 * that role (`AgentCoreMemoryAccess` here, account-wide `memory/*`, and
 * `MemoryAccess` in the Runtime construct, scoped to this deployment's memory)
 * use this one list, so they cannot drift apart again. They did: the scoped
 * statement once omitted GetMemory on the belief that it was not a real IAM
 * action, and retrieval worked only because the wildcard statement carried it.
 *
 * Names mirror the AgentCore Data Plane API. GetMemory is required for
 * long-term memory RETRIEVAL. At session creation the agent calls
 * _discover_strategy_ids() -> MemoryClient.get_memory_strategies(), which
 * invokes GetMemory to resolve the SEMANTIC / USER_PREFERENCE / SUMMARIZATION
 * strategy ids used to build the retrieval namespaces. Without it that call
 * AccessDenies, the retrieval config is left empty, and the agent silently runs
 * with "long-term memory retrieval disabled": it keeps writing events
 * (CreateEvent) but never recalls stored memories. Verified against the AWS
 * Service Authorization Reference: GetMemory is a Read action on the `memory`
 * resource type.
 */
export const RUNTIME_MEMORY_ACTIONS: readonly string[] = [
  'bedrock-agentcore:GetMemory',
  'bedrock-agentcore:CreateEvent',
  'bedrock-agentcore:GetEvent',
  'bedrock-agentcore:ListEvents',
  'bedrock-agentcore:DeleteEvent',
  'bedrock-agentcore:ListActors',
  'bedrock-agentcore:ListSessions',
  'bedrock-agentcore:RetrieveMemoryRecords',
  'bedrock-agentcore:GetMemoryRecord',
  'bedrock-agentcore:ListMemoryRecords',
  'bedrock-agentcore:BatchCreateMemoryRecords',
  'bedrock-agentcore:BatchUpdateMemoryRecords',
  'bedrock-agentcore:BatchDeleteMemoryRecords',
  'bedrock-agentcore:DeleteMemoryRecord',
];

/**
 * The attributes a `STATS#{slug}` update may touch (Shared Projects 2.6b): the
 * key, plus what `MemorySpaceRepository.record_retrieval` sets.
 */
export const MEMORY_STATS_ATTRIBUTES: readonly string[] = [
  'PK',
  'SK',
  'slug',
  'retrievalCount',
  'lastRetrievedAt',
];

export function createRuntimeExecutionRole(
  scope: Construct,
  config: AppConfig,
  refs: PlatformComputeRefs,
): iam.Role {
  // IMPORTANT: keep an explicit, stable roleName. This role's ARN is the
  // AgentCore Runtime `roleArn`; renaming the role (auto-gen) replaces it
  // and risks churning the Runtime on already-deployed stacks. Orphaned-role
  // collisions on a fresh deploy are handled by deleting the orphans.
  const role = new iam.Role(scope, 'AgentCoreRuntimeExecutionRole', {
    roleName: getResourceName(config, 'agentcore-runtime-role'),
    assumedBy: new iam.ServicePrincipal('bedrock-agentcore.amazonaws.com', {
      conditions: {
        StringEquals: { 'aws:SourceAccount': config.awsAccount },
        ArnLike: {
          'aws:SourceArn': `arn:aws:bedrock-agentcore:${config.awsRegion}:${config.awsAccount}:*`,
        },
      },
    }),
    description: 'Execution role for AWS Bedrock AgentCore Runtime',
  });

  // ── CloudWatch Logs ──
  role.addToPolicy(new iam.PolicyStatement({
    effect: iam.Effect.ALLOW,
    actions: ['logs:DescribeLogStreams', 'logs:CreateLogGroup'],
    resources: [`arn:aws:logs:${config.awsRegion}:${config.awsAccount}:log-group:/aws/bedrock-agentcore/runtimes/*`],
  }));
  role.addToPolicy(new iam.PolicyStatement({
    effect: iam.Effect.ALLOW,
    actions: ['logs:DescribeLogGroups'],
    resources: [`arn:aws:logs:${config.awsRegion}:${config.awsAccount}:log-group:*`],
  }));
  role.addToPolicy(new iam.PolicyStatement({
    effect: iam.Effect.ALLOW,
    actions: ['logs:CreateLogStream', 'logs:PutLogEvents'],
    resources: [`arn:aws:logs:${config.awsRegion}:${config.awsAccount}:log-group:/aws/bedrock-agentcore/runtimes/*:log-stream:*`],
  }));

  // ── X-Ray ──
  role.addToPolicy(new iam.PolicyStatement({
    effect: iam.Effect.ALLOW,
    actions: ['xray:PutTraceSegments', 'xray:PutTelemetryRecords', 'xray:GetSamplingRules', 'xray:GetSamplingTargets'],
    resources: ['*'],
  }));

  // ── CloudWatch Metrics ──
  role.addToPolicy(new iam.PolicyStatement({
    effect: iam.Effect.ALLOW,
    actions: ['cloudwatch:PutMetricData'],
    resources: ['*'],
    conditions: { StringEquals: { 'cloudwatch:namespace': 'bedrock-agentcore' } },
  }));

  // ── Bedrock model invocation ──
  // CountTokens powers per-turn context attribution: Strands' native token
  // counting (use_native_token_count) calls Bedrock's CountTokens API, which
  // is the only way to decompose the otherwise-aggregate inputTokens into
  // system / tools / messages partitions. It acts on the foundation-model
  // resource, already covered below. Without this action a flipped native
  // flag AccessDenies and caches the model into the no-count skip list for
  // the process lifetime.
  //
  // ⚠️ The account-scoped resource below is LOAD-BEARING for two things
  // beyond the inference profile, so do not narrow it to
  // `inference-profile/*` without re-checking:
  //   - OpenAI models on the `bedrock-runtime` OpenAI-compatible endpoint
  //     (provider="bedrock-responses") additionally require
  //     `bedrock:InvokeModel` on the account's DEFAULT PROJECT,
  //     `arn:aws:bedrock:<region>:<account>:project/default`, which the
  //     `:*` suffix already matches. There is no separate statement for it.
  //   - CountTokens on the inference-profile ARN.
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'BedrockModelInvocation',
    effect: iam.Effect.ALLOW,
    actions: ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream', 'bedrock:CountTokens'],
    resources: [`arn:aws:bedrock:*::foundation-model/*`, `arn:aws:bedrock:${config.awsRegion}:${config.awsAccount}:*`],
  }));

  // ── Bedrock Mantle inference ──
  // Managed models with provider="mantle" run through Bedrock Mantle's
  // OpenAI-compatible endpoint. The agent factory presigns a short-term
  // bearer token with this role (apis/shared/bedrock/bearer_token.py).
  //
  // Mantle has its OWN IAM service namespace — `bedrock-mantle:*`, NOT
  // `bedrock:*`. These statements mirror the AWS managed policy
  // AmazonBedrockMantleInferenceAccess: chat completions need
  // bedrock-mantle:CreateInference (plus Get/List) on the project resource,
  // and the bearer-token transport is authorized separately on `*`.
  // NOTE: this only takes effect once Bedrock Mantle is ENABLED for the
  // account in the target region — IAM alone can't grant a disabled service.
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'BedrockMantleInference',
    effect: iam.Effect.ALLOW,
    actions: ['bedrock-mantle:CreateInference', 'bedrock-mantle:Get*', 'bedrock-mantle:List*'],
    resources: [`arn:aws:bedrock-mantle:*:${config.awsAccount}:project/*`],
  }));
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'BedrockMantleCallWithBearerToken',
    effect: iam.Effect.ALLOW,
    actions: ['bedrock-mantle:CallWithBearerToken'],
    resources: ['*'],
  }));

  // ── bedrock-runtime OpenAI bearer token ──
  // The OpenAI-compatible endpoint on `bedrock-runtime`
  // (provider="bedrock-responses") authenticates with the SAME short-term
  // bearer token construction as Mantle, but authorizes it under a DIFFERENT
  // IAM service namespace: `bedrock:CallWithBearerToken`, not
  // `bedrock-mantle:CallWithBearerToken`. Granting only the Mantle one gets:
  //
  //   401 ... is not authorized to perform: bedrock:CallWithBearerToken
  //   on resource: * because no identity-based policy allows the action
  //
  // Caught end-to-end in dev on 2026-09-05 — it does not show up in unit
  // tests, and it does not show up when a developer drives the transport with
  // their own SSO credentials, only under the runtime/task role.
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'BedrockRuntimeCallWithBearerToken',
    effect: iam.Effect.ALLOW,
    actions: ['bedrock:CallWithBearerToken'],
    resources: ['*'],
  }));

  // ── AWS Marketplace (model subscription validation) ──
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'MarketplaceModelAccess',
    effect: iam.Effect.ALLOW,
    actions: ['aws-marketplace:ViewSubscriptions', 'aws-marketplace:Subscribe'],
    resources: ['*'],
  }));

  // ── External MCP Lambda Function URL invocation ──
  // Both naming conventions: MCP servers deployed from their own repos are
  // named `mcp-<server>-<env>` (no project prefix), so a prefix-only scope
  // silently 403s every one of them the moment a tool is configured as a
  // direct external MCP server rather than a Gateway target. Mirrors the
  // resource scope app-api uses for the same fleet.
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'ExternalMCPLambdaAccess',
    effect: iam.Effect.ALLOW,
    actions: ['lambda:InvokeFunctionUrl', 'lambda:InvokeFunction'],
    resources: [
      `arn:aws:lambda:${config.awsRegion}:${config.awsAccount}:function:mcp-*`,
      `arn:aws:lambda:${config.awsRegion}:${config.awsAccount}:function:${config.projectPrefix}-mcp-*`,
    ],
  }));

  // ── AgentCore Gateway ──
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'AgentCoreGatewayAccess',
    effect: iam.Effect.ALLOW,
    actions: ['bedrock-agentcore:InvokeGateway', 'bedrock-agentcore:ListGatewayTargets'],
    resources: [`arn:aws:bedrock-agentcore:${config.awsRegion}:${config.awsAccount}:gateway/*`],
  }));

  // ── SSM Parameter Store ──
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'SSMParameterRead',
    effect: iam.Effect.ALLOW,
    actions: ['ssm:GetParameter', 'ssm:GetParameters', 'ssm:GetParametersByPath'],
    resources: [`arn:aws:ssm:${config.awsRegion}:${config.awsAccount}:parameter/${config.projectPrefix}/*`],
  }));

  // ── Secrets Manager (OAuth client secrets + auth provider secrets) ──
  const oauthClientSecretsArn = refs.oauthClientSecretsSecret.secretArn;
  const authProviderSecretsArn = refs.authProviderSecretsSecret.secretArn;
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'SecretsManagerRead',
    effect: iam.Effect.ALLOW,
    actions: ['secretsmanager:GetSecretValue'],
    // Trailing wildcard: AWS appends a random 6-char suffix to secret ARNs.
    // The exchange secret is only granted when the feature is configured,
    // so a deployment without it gets no extra permission.
    resources: [
      `${oauthClientSecretsArn}*`,
      `${authProviderSecretsArn}*`,
      ...(refs.tokenExchangeSecret
        ? [`${refs.tokenExchangeSecret.secretArn}*`]
        : []),
    ],
  }));

  // ── AgentCore Identity OAuth vault secrets ──
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'AgentCoreIdentityOAuthSecrets',
    effect: iam.Effect.ALLOW,
    actions: ['secretsmanager:GetSecretValue', 'secretsmanager:DescribeSecret'],
    resources: [`arn:aws:secretsmanager:${config.awsRegion}:${config.awsAccount}:secret:bedrock-agentcore-identity!default/oauth2/*`],
  }));

  // ── DynamoDB tables (Users, Roles, OAuth, Quotas, Costs, etc.) ──
  // Named table by table, unlike app-api's one `table/{prefix}-*` statement:
  // the Runtime reads only 20 of the stack's 29 tables, and the ones it never
  // touches include bff-sessions (a write there is a forged login) and
  // oidc-state; audit-log gets PutItem alone (below). Each table's entry is
  // `<tableArn>*`, which IAM matches against the table AND its `/index/*`, so one entry does what a table ARN
  // plus an index ARN did. The trailing `*` would also match a future table
  // whose name extends one of these (`{prefix}-users-archive`), so
  // dynamodb-table-grants.test.ts requires every such entry to match exactly
  // one synthesized table.
  const tableArns = [
    refs.usersTable.tableArn,
    refs.appRolesTable.tableArn,
    refs.oauthProvidersTable.tableArn,
    refs.oauthUserTokensTable.tableArn,
    refs.apiKeysTable.tableArn,
    refs.ragAssistantsTable.tableArn,
    refs.userQuotasTable.tableArn,
    refs.quotaEventsTable.tableArn,
    refs.sessionsMetadataTable.tableArn,
    refs.userCostSummaryTable.tableArn,
    refs.systemCostRollupTable.tableArn,
    refs.managedModelsTable.tableArn,
    refs.authProvidersTable.tableArn,
    refs.fileUploadTable.tableArn,
  ];
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'DynamoDBTableAccess',
    effect: iam.Effect.ALLOW,
    actions: [...TABLE_READ_WRITE_ACTIONS],
    resources: tableArns.map((arn) => `${arn}*`),
  }));
  // The `*` entries in this file can match another deployment's tables when
  // its prefix extends this one's; deployment-table-grants.ts explains the
  // collision and this Deny.
  role.addToPolicy(otherDeploymentsTablesDeny(config, 'OtherDeploymentsTablesDeny'));

  // ── Audit log (PutItem only) ──
  // Skill edits made by the `my_skill_*` tools and each skill script run are
  // audited from the Runtime (agentskills-conformance §6.5): a skill bound to a
  // shared Agent or project runs in other people's sessions, so "who changed
  // it, and what ran?" needs an answer there too. Append-only: no read, no
  // update, no delete, and no index, so the Runtime can add a record but never
  // read the trail or rewrite one. Its name is derived from the prefix
  // (derived_environment.json), so it spends none of the V2 environment budget.
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'AuditLogPutItem',
    effect: iam.Effect.ALLOW,
    actions: ['dynamodb:PutItem'],
    resources: [refs.auditLogTable.tableArn],
  }));

  // ── User settings table (read + write) ──
  // inference_api/chat/routes.py resolves the user's saved defaultModelId via
  // UserSettingsRepository.get_settings — a GetItem on PK=USER#<id>, SK=SETTINGS.
  // As of the platform self-service pilot the runtime ALSO writes this table:
  // the confirmation-gated `set_default_model` account tool calls
  // UserSettingsRepository.update_settings, which does a PutItem (read-modify-
  // write of the SETTINGS item) plus an UpdateItem when clearing a field. So
  // this grant covers GetItem + PutItem + UpdateItem, scoped to the one table
  // ARN (no GSIs), kept out of the broad DynamoDBTableAccess bulk grant above
  // so the runtime's settings access stays explicit and least-privilege.
  //
  // inference-agentcore-construct.ts injects DYNAMODB_USER_SETTINGS_TABLE_NAME,
  // which makes the repository report itself enabled — so without the read grant
  // the GetItem AccessDenied'd and get_settings swallowed it into
  // DEFAULT_SETTINGS; without the write grants update_settings' PutItem
  // AccessDenied'd and set_default_model surfaced only a generic error.
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'UserSettingsTableReadWriteAccess',
    effect: iam.Effect.ALLOW,
    actions: ['dynamodb:GetItem', 'dynamodb:PutItem', 'dynamodb:UpdateItem'],
    resources: [refs.userSettingsTable.tableArn],
  }));

  // ── System prompts table (read-only) ──
  // The inference path resolves the active prompt via system_prompt_resolver
  // and only ever needs GetItem. The table has no GSIs and the inference
  // path never lists or writes prompts — keeping this scope tight prevents
  // a compromised runtime from corrupting the admin-managed catalog.
  // Intentionally NOT folded into the DynamoDBTableAccess bulk grant above.
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'SystemPromptsTableReadAccess',
    effect: iam.Effect.ALLOW,
    actions: ['dynamodb:GetItem'],
    resources: [refs.systemPromptsTable.tableArn],
  }));

  // ── KMS (OAuth token encryption) ──
  const oauthTokenEncryptionKeyArn = refs.oauthTokenEncryptionKey.keyArn;
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'KmsOAuthTokenAccess',
    effect: iam.Effect.ALLOW,
    actions: ['kms:Decrypt', 'kms:Encrypt', 'kms:GenerateDataKey'],
    resources: [oauthTokenEncryptionKeyArn],
  }));

  // ── Cognito (user pool read for token validation) ──
  const cognitoUserPoolId = refs.userPool.userPoolId;
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'CognitoUserPoolRead',
    effect: iam.Effect.ALLOW,
    actions: ['cognito-idp:DescribeUserPool', 'cognito-idp:DescribeUserPoolClient'],
    resources: [`arn:aws:cognito-idp:${config.awsRegion}:${config.awsAccount}:userpool/${cognitoUserPoolId}`],
  }));

  // ── File uploads S3 ──
  const userFilesBucketArn = refs.fileUploadBucket.bucketArn;
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'UserFilesBucketAccess',
    effect: iam.Effect.ALLOW,
    actions: ['s3:GetObject', 's3:PutObject', 's3:DeleteObject', 's3:ListBucket'],
    resources: [userFilesBucketArn, `${userFilesBucketArn}/*`],
  }));

  // ── Artifacts (S3 write + DDB write) ──
  const artifactsBucketArn = refs.artifactsContentBucket.bucketArn;
  const artifactsTableArn = refs.artifactsTable.tableArn;
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'ArtifactsBucketWrite',
    effect: iam.Effect.ALLOW,
    actions: ['s3:PutObject', 's3:PutObjectTagging'],
    resources: [`${artifactsBucketArn}/*`],
  }));
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'ArtifactsTableWrite',
    effect: iam.Effect.ALLOW,
    actions: ['dynamodb:GetItem', 'dynamodb:PutItem', 'dynamodb:UpdateItem', 'dynamodb:Query'],
    resources: [`${artifactsTableArn}*`],
  }));

  // ── Skill reference files (S3, read-only) ──
  // The runtime reads a skill's reference files (`read_skill_file`, progressive
  // disclosure) and, since the skill authoring tools (docs/specs/skill-creator.md
  // D12), writes the invoking user's OWN skill bundles: `my_skill_create` /
  // `_update` project SKILL.md, `my_skill_write_file` puts a file and
  // `my_skill_delete_file` garbage-collects the orphaned object. Ownership is
  // enforced by UserSkillService, not here. Put and delete are scoped to the
  // live bundle layout under `skills/` (files and SKILL.md). A pinned version's
  // frozen copies live under `skill-versions/`, outside that grant, so nothing
  // the runtime does can alter what a pin runs. Whole-skill delete stays
  // app-api's: no runtime tool exposes it.
  const skillResourcesBucketArn = refs.skillResourcesBucket.bucketArn;
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'SkillResourcesBucketRead',
    effect: iam.Effect.ALLOW,
    actions: ['s3:GetObject', 's3:ListBucket'],
    resources: [skillResourcesBucketArn, `${skillResourcesBucketArn}/*`],
  }));
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'SkillResourcesBucketWrite',
    effect: iam.Effect.ALLOW,
    actions: ['s3:PutObject', 's3:DeleteObject'],
    resources: [`${skillResourcesBucketArn}/skills/*`],
  }));

  // ── Conversation archive (put, plus the read that guards a re-archive) ──
  // The after-`done` put of each turn's transcript (conversation search). A
  // resumed turn re-archives its paused copy, and reads that object first so
  // it never replaces a different turn's (`put_turn_guarded`). The listing
  // finds the session's last archived turn: once Memory's oldest events expire,
  // a new turn's computed number falls among the archived ones, and it has to
  // go after them instead. Deleting stays app-api's.
  const conversationArchiveBucketArn = refs.conversationArchiveBucket.bucketArn;
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'ConversationArchivePut',
    effect: iam.Effect.ALLOW,
    actions: ['s3:PutObject', 's3:GetObject'],
    resources: [`${conversationArchiveBucketArn}/conversations/*`],
  }));
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'ConversationArchiveTurnList',
    effect: iam.Effect.ALLOW,
    actions: ['s3:ListBucket'],
    resources: [conversationArchiveBucketArn],
    conditions: { StringLike: { 's3:prefix': ['conversations/*'] } },
  }));

  // ── Memory Spaces (S3 + DynamoDB, readwrite) ──
  // The runtime writes memory in a later PR; provisioned readwrite now so
  // that PR needs no infra change (apis/shared/memory/*).
  const memorySpacesBucketArn = refs.memorySpacesBucket.bucketArn;
  const memorySpacesTableArn = refs.memorySpacesTable.tableArn;
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'MemorySpacesBucketReadWrite',
    effect: iam.Effect.ALLOW,
    actions: ['s3:GetObject', 's3:PutObject', 's3:DeleteObject', 's3:ListBucket'],
    resources: [memorySpacesBucketArn, `${memorySpacesBucketArn}/*`],
  }));
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'MemorySpacesTableReadWrite',
    effect: iam.Effect.ALLOW,
    actions: ['dynamodb:GetItem', 'dynamodb:PutItem', 'dynamodb:DeleteItem',
              'dynamodb:Query', 'dynamodb:BatchWriteItem'],
    resources: [`${memorySpacesTableArn}*`],
  }));
  // A project harness's `memory_read` counts each file it returns in the
  // file's `STATS#{slug}` row (Shared Projects 2.6b): one UpdateItem that adds
  // to a counter, so no read-modify-write. `dynamodb:Attributes` pins it to
  // the stats row's own attributes (with the key), so it can't rewrite a
  // manifest or a file version; keep the list in step with
  // `MemorySpaceRepository.record_retrieval`. Its own managed policy rather than
  // another statement on the role: the role's statements already spill into
  // CDK overflow policies, packed by a size CDK estimates before ARNs resolve,
  // and the fullest of them runs close to IAM's 6,144-character limit. For the
  // current figure read `platform-ceilings.test.ts`'s `[policy headroom]`
  // output, which measures it on every test run, rather than a number written
  // here: this comment said "5,473" until 2026-10-20, when a live read put it
  // at 5,443, and a recorded size nobody re-measures is how the 2026-10-08
  // deploy failure got its surprise. The same packing rolled back the first
  // 2.6a deploy on app-api's role.
  //
  // `analyze_spreadsheet` downloads an assistant's knowledge-base spreadsheet
  // from its original upload in rag-documents (`assistants/{id}/documents/...`),
  // so the Runtime reads that prefix too; so does full-context mode
  // (`kb_full_context`), which sends a small knowledge base's uploads whole.
  // Read-only, no ListBucket: the key
  // comes from the assistant's DOC# row. It rides this policy for the same
  // overflow reason, and to add no resource to a stack near 500. Its
  // description stays as it is: changing it replaces the policy.
  new iam.ManagedPolicy(scope, 'RuntimeMemoryStatsPolicy', {
    roles: [role],
    description: 'AgentCore Runtime: count memory file reads in STATS# rows (Shared Projects 2.6b)',
    statements: [
      new iam.PolicyStatement({
        sid: 'AssistantDocumentsRead',
        effect: iam.Effect.ALLOW,
        actions: ['s3:GetObject'],
        resources: [`${refs.ragDocumentsBucket.bucketArn}/assistants/*`],
      }),
      new iam.PolicyStatement({
        sid: 'MemorySpacesStatsUpdate',
        effect: iam.Effect.ALLOW,
        actions: ['dynamodb:UpdateItem'],
        resources: [memorySpacesTableArn],
        conditions: {
          'ForAllValues:StringEquals': {
            'dynamodb:Attributes': [...MEMORY_STATS_ATTRIBUTES],
          },
          StringEqualsIfExists: { 'dynamodb:ReturnValues': 'NONE' },
        },
      }),
    ],
  });

  // ── Shared Projects (DynamoDB) ──
  // The invocation path resolves membership (META + MEMBER#), back-fills a
  // member's userId on first resolve, and bumps the COST# monthly rollup. It
  // never creates or deletes project rows — that is app-api's CRUD surface.
  const projectsTableArn = refs.projectsTable.tableArn;
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'ProjectsTableReadUpdate',
    effect: iam.Effect.ALLOW,
    actions: ['dynamodb:GetItem', 'dynamodb:BatchGetItem', 'dynamodb:Query',
              'dynamodb:UpdateItem'],
    resources: [`${projectsTableArn}*`],
  }));
  // A member's `memory_propose` tells the project's editors (Shared Projects
  // 2.5a). Notifications are `INBOX#{email}` rows on this table, so the
  // Runtime may put rows under that key prefix and no other.
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'ProjectsInboxWrite',
    effect: iam.Effect.ALLOW,
    actions: ['dynamodb:PutItem', 'dynamodb:BatchWriteItem'],
    resources: [projectsTableArn],
    conditions: {
      'ForAllValues:StringLike': { 'dynamodb:LeadingKeys': ['INBOX#*'] },
    },
  }));

  // ── Shared tasks, read-only (Shared Projects 2.5c) ──
  // A project harness's `shared_task_read` tool reads one project share by id:
  // a GetItem on its row and a GetObject on its snapshot body. The Runtime
  // never lists, writes or deletes shares; app-api owns that surface. Names are
  // derived from PROJECT_PREFIX in the container (apis/shared/shares/snapshots.py)
  // because the Runtime's environment has no room for two more variables.
  const sharedConversationsTableArn = refs.sharedConversationsTable.tableArn;
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'SharedConversationsTableRead',
    effect: iam.Effect.ALLOW,
    actions: ['dynamodb:GetItem'],
    resources: [sharedConversationsTableArn],
  }));
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'SharedConversationsBodyRead',
    effect: iam.Effect.ALLOW,
    actions: ['s3:GetObject'],
    resources: [`${refs.sharedConversationsBucket.bucketArn}/shares/*`],
  }));

  // ── S3 Vectors (RAG query) ──
  const vectorBucketName = refs.ragVectorBucketName;
  const vectorIndexName = refs.ragVectorIndexName;
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'S3VectorsQueryAccess',
    effect: iam.Effect.ALLOW,
    actions: ['s3vectors:GetVector', 's3vectors:GetVectors', 's3vectors:ListVectors',
              's3vectors:QueryVectors', 's3vectors:GetIndex', 's3vectors:ListIndexes'],
    resources: [
      `arn:aws:s3vectors:${config.awsRegion}:${config.awsAccount}:bucket/${vectorBucketName}`,
      `arn:aws:s3vectors:${config.awsRegion}:${config.awsAccount}:bucket/${vectorBucketName}/index/${vectorIndexName}`,
    ],
  }));

  // ── Managed knowledge bases (Bedrock Retrieve) ──
  // Query-only: the agent loop may retrieve from a Managed_KB but never
  // create or delete one (Requirement 20.6).
  grantManagedKbRetrieval(config, role);

  // ── AgentCore WorkloadIdentity + OAuth token minting ──
  // The agent loop's tool gating in shared/oauth/agentcore_identity.py
  // calls GetResourceOauth2Token to short-circuit to a vaulted token
  // before making an external MCP / connector call. Without it the
  // agent would 503 on any tool that requires a federated token.
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'AgentCoreWorkloadIdentityAccess',
    effect: iam.Effect.ALLOW,
    actions: [
      'bedrock-agentcore:GetWorkloadAccessTokenForUserId',
      'bedrock-agentcore:GetWorkloadIdentity',
      'bedrock-agentcore:GetResourceOauth2Token',
    ],
    resources: [
      `arn:aws:bedrock-agentcore:${config.awsRegion}:${config.awsAccount}:token-vault/*`,
      `arn:aws:bedrock-agentcore:${config.awsRegion}:${config.awsAccount}:token-vault/*/oauth2credentialprovider/*`,
      `arn:aws:bedrock-agentcore:${config.awsRegion}:${config.awsAccount}:workload-identity-directory/*`,
      `arn:aws:bedrock-agentcore:${config.awsRegion}:${config.awsAccount}:workload-identity-directory/*/workload-identity/*`,
    ],
  }));

  // ── AgentCore Memory ──
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'AgentCoreMemoryAccess',
    effect: iam.Effect.ALLOW,
    // See RUNTIME_MEMORY_ACTIONS. The Runtime construct grants the same list
    // again, scoped to this deployment's memory (`MemoryAccess`).
    actions: [...RUNTIME_MEMORY_ACTIONS],
    resources: [`arn:aws:bedrock-agentcore:${config.awsRegion}:${config.awsAccount}:memory/*`],
  }));

  // ── AgentCore Code Interpreter + Browser ──
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'AgentCoreToolsAccess',
    effect: iam.Effect.ALLOW,
    // Real action names per
    // https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazonbedrockagentcore.html
    // 'InvokeBrowser' was speculative and silently no-op.
    //
    // Resource ARNs use the *-custom resource types because the
    // platform creates CfnBrowserCustom + CfnCodeInterpreterCustom.
    // The non-custom ARNs (browser/*, code-interpreter/*) refer to
    // AWS-managed resources owned by account 'aws' and would never
    // match the platform's resources — another silent no-op
    // documented in:
    //   https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazonbedrockagentcore.html#amazonbedrockagentcore-resources-for-iam-policies
    actions: [
      'bedrock-agentcore:InvokeCodeInterpreter',
      'bedrock-agentcore:StartBrowserSession',
      'bedrock-agentcore:GetBrowserSession',
      'bedrock-agentcore:ListBrowserSessions',
      'bedrock-agentcore:StopBrowserSession',
      'bedrock-agentcore:ConnectBrowserAutomationStream',
      'bedrock-agentcore:ConnectBrowserLiveViewStream',
      'bedrock-agentcore:UpdateBrowserStream',
    ],
    resources: [
      `arn:aws:bedrock-agentcore:${config.awsRegion}:${config.awsAccount}:code-interpreter-custom/*`,
      `arn:aws:bedrock-agentcore:${config.awsRegion}:${config.awsAccount}:browser-custom/*`,
    ],
  }));

  // ── ECR pull (for runtime container image) ──
  role.addToPolicy(new iam.PolicyStatement({
    sid: 'ECRPullAccess',
    effect: iam.Effect.ALLOW,
    actions: [
      'ecr:GetDownloadUrlForLayer', 'ecr:BatchGetImage',
      'ecr:GetAuthorizationToken', 'ecr:BatchCheckLayerAvailability',
    ],
    resources: ['*'],
  }));

  return role;
}

/**
 * Create the AgentCore Memory execution role.
 *
 * MOVED to `constructs/agentcore/memory-construct.ts` in Phase 1 of
 * the construct alongside the Memory resource.
 */

/**
 * Create the Code Interpreter execution role.
 *
 * MOVED to `constructs/agentcore/code-interpreter-construct.ts` in
 */

/**
 * Create the Browser execution role.
 *
 * MOVED to `constructs/agentcore/browser-construct.ts` in Phase 1
 */
