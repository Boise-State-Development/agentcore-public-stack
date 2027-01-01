import * as cdk from 'aws-cdk-lib';
import * as ecr from 'aws-cdk-lib/aws-ecr';
import * as ecr_assets from 'aws-cdk-lib/aws-ecr-assets';
import * as ssm from 'aws-cdk-lib/aws-ssm';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as cloudwatch from 'aws-cdk-lib/aws-cloudwatch';
import * as cr from 'aws-cdk-lib/custom-resources';
import * as sns from 'aws-cdk-lib/aws-sns';
import * as xray from 'aws-cdk-lib/aws-xray';
import * as bedrock from 'aws-cdk-lib/aws-bedrockagentcore';
import * as path from 'path';
import { createHash } from 'crypto';
import { Construct } from 'constructs';
import { AGENTCORE_RUNTIME_WARMUP_HOOK_PATH, AppConfig, DEFAULT_ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS, getAgentRuntimeName, getResourceName, getTruncatedResourceName, applyStandardTags, buildCorsOrigins, checklistStepsOn, promptStepsOn, agentVersionPinningOn, watchTriageOn } from '../../config';
import { AlarmFactory } from '../observability/alarm-factory';
import { PlatformComputeRefs } from '../platform-compute-refs';
import {
  RUNTIME_MEMORY_ACTIONS,
  createRuntimeExecutionRole,
} from './inference-api-iam-roles';
import { RuntimeLogRetentionSweepConstruct } from './runtime-log-retention-sweep-construct';
import { RuntimeEnvironmentPayloadGuard } from './runtime-environment-payload-guard';
import { publishResourceName } from '../data/resource-names';

export interface InferenceAgentCoreConstructProps {
  config: AppConfig;
  /**
   * Typed bundle of every PlatformStack resource ref this construct
   * needs at synth time. Replaces the in-construct
   * `valueForStringParameter` calls — same-stack SSM reads cause a
   * CFN parameter-resolution deadlock on first deploy.
   */
  refs: PlatformComputeRefs;
  /**
   * AgentCore Memory ARN. Sourced from PlatformStack as a typed
   * typed construct ref. Memory itself was hoisted to PlatformStack —
   * see `AgentCoreMemoryConstruct` — because it has no code, takes
   * 5-15 minutes to create, and shouldn't be touched on every
   * Backend deploy.
   */
  memoryArn: string;
  /** AgentCore Memory ID — same provenance as memoryArn. */
  memoryId: string;
  /**
   * AgentCore Code Interpreter ARN. Sourced from PlatformStack as
   * a typed typed construct ref (CodeInterpreter hoisted to Platform).
   */
  codeInterpreterArn: string;
  /** AgentCore Code Interpreter ID — same provenance as codeInterpreterArn. */
  codeInterpreterId: string;
  /**
   * ARN of the SSM parameter holding the interpreter id skill scripts use (the
   * same interpreter as codeInterpreterArn). The Runtime reads it rather than
   * an environment variable, which costs V2 budget bytes.
   */
  skillScriptInterpreterIdParameterArn: string;
  /**
   * ARN of the SSM parameter naming the code sandbox's LibreOffice mount
   * (file system and read-only access point). Present only while
   * `codeSandboxOffice` is on.
   */
  officeMountParameterArn?: string;
  /**
   * AgentCore Browser ARN. Sourced from PlatformStack as a typed
   * typed construct ref (Browser hoisted to Platform).
   */
  browserArn: string;
  /** AgentCore Browser ID — same provenance as browserArn. */
  browserId: string;
  /** S3 bucket holding the Chromium MANAGED policy (spec D6). */
  browserPolicyBucketName: string;
  /** Object key of that policy file. */
  browserPolicyKey: string;
  alarmTopic?: sns.ITopic;
}

/**
 * InferenceAgentCoreConstruct — AgentCore Runtime.
 *
 * owns just the Runtime + its execution role + Runtime observability.
 * Memory, Code Interpreter, and Browser were hoisted to PlatformStack
 * (each with its own construct under `agentcore/`); this construct
 * receives them as typed props.
 *
 * IAM roles are created via inference-api-iam-roles.ts (extracted).
 */
/** Where the Runtime reads the deployment's sensitive patterns (apis/shared/memory/lint.py `PATTERNS_SSM_SUFFIX`). */
export const MEMORY_SENSITIVE_PATTERNS_SSM_SUFFIX = 'memory/sensitive-patterns';

/**
 * The Runtime's packed content-lint setting (Shared Projects 2.7): the mode, and when the
 * deployment has sensitive patterns, `ssm:` plus a hash of them. The patterns themselves are in
 * SSM, because this environment is near both of its caps (50 variables; 2,560 bytes on V2). The
 * hash makes a pattern change a change to the Runtime, so its containers pick the new ones up.
 */
export function memoryLintRuntimeValue(config: AppConfig): string {
  const { mode, sensitivePatterns } = config.memoryLint;
  if (!sensitivePatterns) return JSON.stringify({ mode });
  const hash = createHash('sha256').update(sensitivePatterns).digest('hex').slice(0, 12);
  return JSON.stringify({ mode, patterns: `ssm:${hash}` });
}

export class InferenceAgentCoreConstruct extends Construct {
  public readonly runtime: bedrock.CfnRuntime;
  /**
   * Full Bedrock AgentCore Runtime endpoint URL. Exposed so other
   * compute constructs (notably the App API) can wire it via
   * direct construct refs instead of round-tripping through SSM,
   * which would chicken-and-egg on a same-stack first deploy.
   */
  public readonly runtimeEndpointUrl: string;
  /**
   * The log group the runtime actually writes to.
   *
   * Bedrock AgentCore creates this itself, named after the runtime *id*
   * (which carries an AWS-assigned suffix) plus the endpoint qualifier —
   * NOT after our project prefix. Exposed so dashboards elsewhere in the
   * stack query the group that has data in it.
   */
  public readonly runtimeLogGroupName: string;
  /** The `Name` dimension on every runtime metric: `{runtimeName}::DEFAULT`.
   *  Shared with the dashboard so both bind identically. */
  public readonly runtimeMetricName: string;

  constructor(scope: Construct, id: string, props: InferenceAgentCoreConstructProps) {
    super(scope, id);

    const { config } = props;

    applyStandardTags(cdk.Stack.of(this), config);

    // ── Bootstrap container image + SSM-resolved live image ──
    // The Runtime's containerUri is read from an SSM parameter at
    // CFN deploy time, NOT baked into the synthesized template.
    // When CFN updates the Runtime (any property change — env var,
    // authorizer config, network config, etc.), it resolves the
    // SSM parameter and uses whatever URI is currently there, which
    // is the latest image the build pipeline pushed. The bootstrap
    // stub is never reverted onto a live Runtime.
    //
    // Bootstrap responsibility:
    //   - First-deploy seed lives in scripts/stack-bootstrap/
    //     seed-image-tags.sh, which runs before `cdk deploy` in
    //     scripts/platform/deploy.sh. It pushes the bootstrap image
    //     below to the cdk-assets ECR repo (via cdk-assets publish)
    //     and writes its URI to SSM if the parameter doesn't exist.
    //   - Subsequent runs: the build pipeline (backend.yml's
    //     deploy-inference-api-code → deploy-runtime-image-one.sh)
    //     overwrites the SSM tag with the per-service ECR URI on
    //     every push.
    //
    // The DockerImageAsset is kept (not directly referenced by the
    // Runtime resource anymore) so cdk-assets continues to publish
    // it for the seed step. The CfnOutput exposes its assetHash so
    // the seed script can construct the cdk-assets URI without
    // needing to parse Fn::Sub from the template.
    const bootstrapImage = new ecr_assets.DockerImageAsset(this, 'AgentCoreRuntimeBootstrap', {
      directory: path.resolve(
        __dirname, '..', '..', '..', 'bootstrap-assets', 'inference-api',
      ),
      platform: ecr_assets.Platform.LINUX_ARM64,
    });
    new cdk.CfnOutput(this, 'InferenceApiBootstrapImageHash', {
      description: 'cdk-assets image tag for the inference-api bootstrap container. Consumed by scripts/stack-bootstrap/seed-image-tags.sh on first deploy.',
      value: bootstrapImage.assetHash,
    });

    // A `{{resolve:ssm:…}}` dynamic reference, NOT valueForStringParameter.
    // Both resolve the live URI whenever CloudFormation updates the Runtime.
    // They differ on a stack update where nothing else about the Runtime
    // changed. An `AWS::SSM::Parameter::Value<String>` template parameter is
    // re-read on every stack update, and backend.yml rewrites it on every
    // image push, so CloudFormation saw a "changed" ContainerUri on almost
    // every platform.yml run and sent UpdateAgentRuntime with the image the
    // Runtime was already running. Each such call is a new immutable Runtime
    // version: 17 of dev's 129 versions between 2026-11-10 and 2026-11-21, and
    // a Runtime stops accepting updates at its 1,000-version quota. A dynamic
    // reference leaves the template text unchanged, so CloudFormation updates
    // the Runtime only when one of its own properties changes, and then
    // resolves the URI the pipeline wrote last. The app-api task definition
    // keeps its template parameter: task definition revisions have no such
    // quota.
    const inferenceApiImageTagSsmPath = `/${config.projectPrefix}/inference-api/image-tag`;
    const inferenceApiImageUri = new cdk.CfnDynamicReference(
      cdk.CfnDynamicReferenceService.SSM, inferenceApiImageTagSsmPath,
    ).toString();

    // The project's ECR repo (where the workflow ships real images
    // to). Imported for IAM grants only — CDK doesn't reference any
    // image tag in this repo at synth time anymore.
    const ecrRepository = ecr.Repository.fromRepositoryName(
      this, 'InferenceApiRepository', getResourceName(config, 'inference-api'));

    // ── IAM roles (extracted into inference-api-iam-roles.ts) ──
    const runtimeExecutionRole = createRuntimeExecutionRole(this, config, props.refs);
    // Memory / Code Interpreter / Browser execution roles were hoisted
    // to PlatformStack alongside their resources (Phase 1 of the
    //   - constructs/agentcore/memory-construct.ts
    //   - constructs/agentcore/code-interpreter-construct.ts
    //   - constructs/agentcore/browser-construct.ts

    // Grant the Runtime execution role pull rights on the project's
    // inference-api ECR repo so `update-agent-runtime` can switch the
    // Runtime over to a real image. The bootstrap image's pull
    // rights on cdk-assets are auto-granted by DockerImageAsset.
    bootstrapImage.repository.grantPull(runtimeExecutionRole);
    ecrRepository.grantPull(runtimeExecutionRole);

    // ── Additional SSM reads needed by the runtime container env ──
    const authProviderSecretsArn = props.refs.authProviderSecretsSecret.secretArn;

    // Memory + Code Interpreter + Browser are owned by PlatformStack
    // IDs flow in via typed props (`props.memoryArn`, etc.). We grant
    // the Runtime role permission against those ARNs below.

    // ============================================================
    // AgentCore Runtime
    // ============================================================

    // Grant Runtime permission to access Memory, scoped to this deployment's
    // memory. Same action list as the role's account-wide statement
    // (RUNTIME_MEMORY_ACTIONS), so the two cannot disagree.
    runtimeExecutionRole.addToPolicy(new iam.PolicyStatement({
      sid: 'MemoryAccess',
      effect: iam.Effect.ALLOW,
      actions: [...RUNTIME_MEMORY_ACTIONS],
      resources: [props.memoryArn],
    }));

    // Grant Runtime permission to use the Custom Code Interpreter.
    // Action list matches AWS's documented policy for Code Interpreter access
    // (see docs.aws.amazon.com/bedrock-agentcore/latest/devguide/
    // code-interpreter-getting-started.html). Scoped to this stack's Custom
    // Code Interpreter only — we don't need account-wide discovery perms.
    runtimeExecutionRole.addToPolicy(new iam.PolicyStatement({
      sid: 'CodeInterpreterAccess',
      effect: iam.Effect.ALLOW,
      actions: [
        'bedrock-agentcore:StartCodeInterpreterSession',
        'bedrock-agentcore:InvokeCodeInterpreter',
        'bedrock-agentcore:StopCodeInterpreterSession',
        'bedrock-agentcore:GetCodeInterpreter',
        'bedrock-agentcore:GetCodeInterpreterSession',
        'bedrock-agentcore:ListCodeInterpreterSessions',
      ],
      resources: [props.codeInterpreterArn],
    }));

    // Skill scripts name the same interpreter through an SSM parameter, so its
    // id never enters the Runtime's environment.
    runtimeExecutionRole.addToPolicy(new iam.PolicyStatement({
      sid: 'SkillScriptInterpreterIdRead',
      effect: iam.Effect.ALLOW,
      actions: ['ssm:GetParameter'],
      resources: [
        props.skillScriptInterpreterIdParameterArn,
        // run_code's read-only LibreOffice mount, only while it exists.
        ...(props.officeMountParameterArn ? [props.officeMountParameterArn] : []),
      ],
    }));

    // Grant Runtime permission to use Browser.
    // Real browser actions per the Service Authorization Reference:
    //   StartBrowserSession, GetBrowserSession, ListBrowserSessions,
    //   StopBrowserSession, ConnectBrowserAutomationStream,
    //   ConnectBrowserLiveViewStream, UpdateBrowserStream,
    //   SaveBrowserSessionProfile.
    // 'InvokeBrowser' is NOT a real action and was a silent no-op.
    runtimeExecutionRole.addToPolicy(new iam.PolicyStatement({
      sid: 'BrowserAccess',
      effect: iam.Effect.ALLOW,
      actions: [
        'bedrock-agentcore:StartBrowserSession',
        'bedrock-agentcore:GetBrowserSession',
        'bedrock-agentcore:ListBrowserSessions',
        'bedrock-agentcore:StopBrowserSession',
        'bedrock-agentcore:ConnectBrowserAutomationStream',
        'bedrock-agentcore:ConnectBrowserLiveViewStream',
        'bedrock-agentcore:UpdateBrowserStream',
      ],
      resources: [props.browserArn],
    }));

    // The Chromium URL policy is passed on every StartBrowserSession, and the
    // service reads the S3 object as **the caller** — this role — not as the
    // browser's execution role. Granting only the browser role (which the
    // service's own prerequisites document) produced:
    //
    //   ValidationException ... Access denied to S3 object - bucket: ...,
    //   key: policies/managed-policies.json. Verify that the caller has
    //   permission to access this bucket and is the bucket owner.
    //
    // and that failure takes down EVERY browser session, not just the policy.
    // Scoped to the one object rather than the prefix: this role only ever
    // needs to read the policy it is passing.
    runtimeExecutionRole.addToPolicy(new iam.PolicyStatement({
      sid: 'BrowserPolicyObjectRead',
      effect: iam.Effect.ALLOW,
      actions: ['s3:GetObject', 's3:GetObjectVersion'],
      resources: [
        `arn:aws:s3:::${props.browserPolicyBucketName}/${props.browserPolicyKey}`,
      ],
    }));

    // ============================================================
    // Import Cognito SSM Parameters for JWT Authorizer
    // ============================================================

    const cognitoUserPoolId = props.refs.userPool.userPoolId;
    // Phase 7 retired the public PKCE SPA client; the BFF confidential
    // client is the only one left. The runtime authorizer's allowed-clients
    // list now points at it so tokens minted via the BFF flow are accepted
    // when the chat proxy on app-api forwards them to /invocations.
    const cognitoAppClientId = props.refs.bffAppClient.userPoolClientId;

    // Construct Cognito OIDC discovery URL
    const cognitoDiscoveryUrl = `https://cognito-idp.${config.awsRegion}.amazonaws.com/${cognitoUserPoolId}/.well-known/openid-configuration`;

    // ============================================================
    // Runtime environment
    // ============================================================
    // Table, bucket, vector-index and workload-identity names are NOT sent:
    // the inference-api derives them from PROJECT_PREFIX (+ AWS_ACCOUNT_ID)
    // at startup, from backend/src/apis/shared/config/derived_environment.json.
    // test/runtime-derived-environment-manifest.test.ts holds that manifest to
    // the names CDK gives the resources here.

    // Frontend CORS origins — single source: buildCorsOrigins (from CDK_DOMAIN_NAME)
    const corsOrigins = buildCorsOrigins(config, config.inferenceApi.additionalCorsOrigins).join(',');

    // ============================================================
    // Single CDK-Managed AgentCore Runtime with Cognito JWT Authorizer
    // ============================================================

    // Also the basis of the CloudWatch `Name` dimension on every runtime
    // metric and of the log-retention sweep's prefix, so all of them derive
    // from one expression. `inferenceApi.runtimeGeneration` suffixes it, which
    // replaces the Runtime (create new, repoint, delete old); unset, the name
    // and the template are unchanged.
    const agentRuntimeName = getAgentRuntimeName(config);

    this.runtime = new bedrock.CfnRuntime(this, 'AgentCoreRuntime', {
      agentRuntimeName,
      agentRuntimeArtifact: {
        containerConfiguration: {
          containerUri: inferenceApiImageUri,
        },
      },
      authorizerConfiguration: {
        customJwtAuthorizer: {
          discoveryUrl: cognitoDiscoveryUrl,
          allowedClients: [cognitoAppClientId],
        },
      },
      roleArn: runtimeExecutionRole.roleArn,
      networkConfiguration: {
        networkMode: 'PUBLIC',
      },
      // HTTP protocol supports both REST (/invocations) and WebSocket (/ws) endpoints
      protocolConfiguration: 'HTTP',
      requestHeaderConfiguration: {
        requestHeaderAllowlist: ['Authorization'],
      },
      environmentVariables: {
        // ⚠️ THIS IS A BYTE BUDGET, not just a count. The V2 AgentCore Runtime
        // rejects an environment over 2,560 bytes, and CloudFormation only
        // finds out at UpdateAgentRuntime; its rollback then fails the same way
        // and leaves the stack UPDATE_ROLLBACK_FAILED (dev, 2026-10-09).
        // RuntimeEnvironmentPayloadGuard fails synth for V2 over the limit, and
        // test/runtime-environment-payload-guard.test.ts fails CI for the
        // worst-case config over the 2,000-byte budget. Separately, CloudFormation
        // caps the count at 50 (test/runtime-env-var-limit.test.ts).
        //
        // Before adding a variable here:
        //   - a `{prefix}-{suffix}` resource name belongs in
        //     backend/src/apis/shared/config/derived_environment.json, not here;
        //   - a flag that defaults ON in code needs no entry at all;
        //   - otherwise, spend the bytes deliberately.
        // Spec: docs/specs/agentcore-runtime-v2.md §7.

        // Basic configuration. PROJECT_PREFIX and AWS_ACCOUNT_ID are what the
        // derived names are built from; without them the Runtime has no tables.
        LOG_LEVEL: 'INFO',
        PROJECT_PREFIX: config.projectPrefix,
        AWS_DEFAULT_REGION: config.awsRegion,
        AWS_ACCOUNT_ID: config.awsAccount,

        // Auth providers. An ARN, not derivable as a bare name without
        // checking the IAM statement and GetSecretValue call (spec §7.1).
        AUTH_PROVIDER_SECRETS_ARN: authProviderSecretsArn,

        // AgentCore resources: physical ids with a service-generated suffix,
        // so they cannot be derived. MEMORY_ARN was retired in Shared Projects
        // 2.7 (only a startup log read it).
        AGENTCORE_MEMORY_ID: props.memoryId,
        AGENTCORE_CODE_INTERPRETER_ID: props.codeInterpreterId,
        BROWSER_ID: props.browserId,
        // The Chromium MANAGED policy passed on every StartBrowserSession.
        // This is the control that stops a human in a takeover navigating to
        // the LMS — no check in our code can, because it only ever sees the
        // page the takeover started on. Spec D6. One variable, not a
        // bucket/key pair, to save bytes.
        BROWSER_POLICY_S3: `s3://${props.browserPolicyBucketName}/${props.browserPolicyKey}`,

        // Gateway inbound auth mode. Sourced from the SAME config value that
        // builds the Gateway's authorizer, so the agent's data-plane auth and
        // the deployed authorizerType cannot drift: 'jwt' → the agent sends the
        // user's Cognito access token as a Bearer token; 'iam' → SigV4.
        AGENTCORE_GATEWAY_INBOUND_AUTH: config.gateway.inboundAuth,

        // RFC 8693 token exchange. Spread in only when configured, so a
        // deployment that does not use it gets no extra environment variables at
        // all — no diff to its runtime definition. The exchange runs here rather
        // than in the Gateway because AgentCore's outbound OAuth credential
        // provider has no token-exchange grant.
        ...(config.tokenExchange
          ? {
              TOKEN_EXCHANGE_URL: config.tokenExchange.url,
              TOKEN_EXCHANGE_CLIENT_ID: config.tokenExchange.clientId,
              TOKEN_EXCHANGE_SECRET_ID:
                props.refs.tokenExchangeSecret?.secretName ?? '',
            }
          : {}),

        // Feature switches the runtime reads. Each mirrors the app-api flag.
        MEMORY_SPACES_ENABLED: config.memorySpaces.enabled ? 'true' : 'false',
        PROJECTS_ENABLED: config.projects.enabled ? 'true' : 'false',
        // Project-memory content lint (2.7) for memory_save / memory_propose. One
        // small packed value, not app-api's MEMORY_LINT_MODE + MEMORY_SENSITIVE_PATTERNS.
        // The patterns live in SSM; their hash here rolls the Runtime when they change.
        MEMORY_LINT: memoryLintRuntimeValue(config),
        // Conversation index write path (in development, default off): gates
        // the fire-and-forget archive put after `done`. The archive bucket name
        // is resolved from SSM under PROJECT_PREFIX, as the artifacts tools do.
        CONVERSATION_INDEX_ENABLED: config.conversationIndex.enabled ? 'true' : 'false',
        // Skills v2 (default ON with a kill switch). Must stay in step with
        // app-api: design-time refuses to bind a skill while the flag is off
        // there, so a mismatch would let an Agent be built with skills the
        // runtime then blocks.
        SKILLS_ENABLED: config.skills.enabled ? 'true' : 'false',
        // Skill authoring tools (default on; skill-creator spec D12). Spread in
        // only while OFF: the code reads unset as on, so an environment on the
        // default spends no bytes on it.
        ...(config.skillAuthoring.enabled ? {} : { SKILL_AUTHORING_ENABLED: 'false' }),
        // Word tracked changes (default on). Spread in only while off, like
        // skill authoring; must match app-api's copy.
        ...(config.wordTrackedChanges.enabled ? {} : { WORD_TRACKED_CHANGES_ENABLED: 'false' }),
        // Assistant KB full-context mode (in development, default off). Spread in
        // only while on: the code reads unset as off. Runtime only.
        ...(config.assistantKbFullContext.enabled ? { ASSISTANT_KB_FULL_CONTEXT_ENABLED: 'true' } : {}),
        // Its token budget, only while the flag is on and the budget is not the
        // code's own default: either way the default spends no V2 env bytes.
        ...(config.assistantKbFullContext.enabled &&
        config.assistantKbFullContext.maxTokens !== DEFAULT_ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS
          ? { ASSISTANT_KB_FULL_CONTEXT_MAX_TOKENS: String(config.assistantKbFullContext.maxTokens) }
          : {}),
        // knowledge_files for ordinary Agents (in development, default off).
        // Written only while ON, so the default costs nothing against the V2
        // payload budget.
        ...(config.agentKnowledgeFiles.enabled ? { AGENT_KNOWLEDGE_FILES_ENABLED: 'true' } : {}),
        // Meeting transcripts → GitHub issues tool families (in development,
        // default off). Spread in only while on: the code reads unset as off.
        // Runtime only; the tools are built on the invocation path.
        ...(config.meetingTasks.enabled ? { MEETING_TASKS_ENABLED: 'true' } : {}),
        // Folder attachments (default on): a turn's folder_attachment_ids are
        // resolved and rendered as manifests. Spread in only while off, like
        // skill authoring; app-api carries its own copy.
        ...(config.folderAttachments.enabled ? {} : { FOLDER_ATTACHMENTS_ENABLED: 'false' }),
        // Attachments KB (in development, default off; large-document spec §4F).
        // Adds document_read's `query` argument: a tool-spec change once per
        // deployment, never per session. Spread in only while on, like
        // full-context mode; must match app-api's and the prepare Lambda's copies.
        ...(config.attachmentKb.enabled ? { ATTACHMENT_KB_ENABLED: 'true' } : {}),
        // Source provenance verification (default on): the Runtime builds
        // `verify_sources`, runs the check and emits `source_provenance`. Spread
        // in only while OFF: the code reads unset as on, so the default costs
        // nothing against the V2 payload budget. Must match app-api's copy.
        ...(config.sourceProvenance.enabled ? {} : { SOURCE_PROVENANCE_ENABLED: 'false' }),
        // Skill version history: the `my_skill_*` authoring tools write skills
        // here, and each write is kept as a version. Written only while ON, so
        // the default costs nothing against the V2 payload budget.
        ...(config.skillVersionHistory.enabled ? { SKILL_VERSION_HISTORY_ENABLED: 'true' } : {}),
        // Attachment planner's token profile: the Runtime plans each turn's
        // attachments against a per-model document budget. Written only while
        // ON, so the default costs nothing against the V2 payload budget.
        ...(config.attachmentPlan.enabled ? { ATTACHMENT_PLAN_ENABLED: 'true' } : {}),
        // MCP form elicitation: the Runtime advertises form elicitation to
        // opted-in servers, pauses the turn on a server's form and replays the
        // call with the answer. Written only while ON, so the default costs
        // nothing against the V2 payload budget.
        ...(config.mcpElicitation.enabled ? { MCP_ELICITATION_ENABLED: 'true' } : {}),
        // Compaction settings (in development): a turn's compaction thresholds
        // follow the admin's default level and the user's own. Written only while
        // ON, so the default costs nothing against the V2 payload budget.
        ...(config.compactionSettings.enabled ? { COMPACTION_SETTINGS_ENABLED: 'true' } : {}),
        // Release ledger writes: every cost row the Runtime stores also bumps
        // the version-keyed LEDGER# rollups, after the stream. Written only
        // while ON, so the default costs nothing against the V2 payload budget.
        ...(config.releaseLedger.enabled ? { RELEASE_LEDGER_ENABLED: 'true' } : {}),
        // Web Search result default: a `___WebSearch` call that names no
        // maxResults asks for 5. Written only while ON, so the default costs
        // nothing against the V2 payload budget.
        ...(config.webSearchDefaultMaxResults.enabled
          ? { WEB_SEARCH_DEFAULT_MAX_RESULTS_ENABLED: 'true' }
          : {}),
        // Concurrent tool execution: read-only calls in a tool batch overlap,
        // everything else stays serialized. Written only while ON, so the
        // default costs nothing against the V2 payload budget.
        ...(config.concurrentToolExecution.enabled
          ? { CONCURRENT_TOOL_EXECUTION_ENABLED: 'true' }
          : {}),
        // Idle-return trim: a summary names a searchable copy of the turns it
        // replaced. Written only while ON, so the default costs nothing against
        // the V2 payload budget.
        ...(config.idleReturnTrim.enabled ? { IDLE_RETURN_TRIM_ENABLED: 'true' } : {}),
        // Word skill scripts: create/modify_word_document can run a bound
        // skill's scripts/*.py in Code Interpreter. Written only while ON, so
        // the default costs nothing against the V2 payload budget.
        ...(config.wordSkillScripts.enabled ? { WORD_SKILL_SCRIPTS_ENABLED: 'true' } : {}),
        ...(config.codeSandbox.enabled ? { CODE_SANDBOX_ENABLED: 'true' } : {}),
        // run_code mounts LibreOffice read-only. Written only while ON.
        ...(config.codeSandboxOffice.enabled ? { CODE_SANDBOX_OFFICE_ENABLED: 'true' } : {}),
        // Documents as text: non-PDF attachments reach a Converse model as
        // rendered text, not document blocks. Written only while ON, so the
        // default costs nothing against the V2 payload budget.
        ...(config.converseDocumentsAsText.enabled ? { CONVERSE_DOCUMENTS_AS_TEXT_ENABLED: 'true' } : {}),
        // Project file readiness: a project turn names the files the model cannot
        // see yet. Written only while ON, so the default costs nothing against
        // the V2 payload budget.
        ...(config.projectFileReadiness.enabled ? { PROJECT_FILE_READINESS_ENABLED: 'true' } : {}),
        // Handoffs (in development): the Runtime accepts `handoff_context` on a
        // target's first turn and keeps the source's HANDOFF# row current. Written
        // only while ON, so the default costs nothing against the V2 payload budget.
        ...(config.handoffs.enabled ? { HANDOFFS_ENABLED: 'true' } : {}),
        // The handoff brief (in development): the source's own model writes the
        // context card from its prompt cache. Meaningless without handoffs, so
        // written only while both are ON; the default costs nothing.
        ...(config.handoffs.enabled && config.handoffs.briefEnabled ? { HANDOFF_BRIEF_ENABLED: 'true' } : {}),
        ...(config.handoffs.enabled && config.handoffs.suggestionsEnabled ? { HANDOFF_SUGGESTIONS_ENABLED: 'true' } : {}),
        // Prompt steps (in development): the Runtime answers a `workflow_prompt`
        // invocation. The first workflow flag on the Runtime, which has no copy of
        // the flags it needs, so it is written only while the whole chain is ON
        // (`promptStepsOn`) and the default costs nothing against the V2 budget.
        ...(promptStepsOn(config) ? { PROMPT_STEPS_ENABLED: 'true' } : {}),
        // Checklist steps (in development): the same invocation runs a run's
        // checklist steps. Written only while it and prompt steps' whole chain are
        // ON (`checklistStepsOn`), so the default costs nothing against the V2 budget.
        ...(checklistStepsOn(config) ? { CHECKLIST_STEPS_ENABLED: 'true' } : {}),
        // Agent version pinning (in development): a workflow step's turns run the
        // Agent version its file records. Written only while it and the whole
        // workflow chain are ON (`agentVersionPinningOn`), so the default costs
        // nothing against the V2 budget.
        ...(agentVersionPinningOn(config) ? { AGENT_VERSION_PINNING_ENABLED: 'true' } : {}),
        // Quiet watcher (in development): a headless `run_mode: "watch"` turn
        // gets the `report` tool. Written only while ON, so the default costs
        // nothing against the V2 payload budget.
        ...(config.proactiveRuns.enabled ? { PROACTIVE_RUNS_ENABLED: 'true' } : {}),
        // Quiet watcher triage (in development): a headless watch run records
        // its probe and streams `watch_probe`. Written only while it and the
        // watcher are both ON (`watchTriageOn`), so the default costs nothing
        // against the V2 payload budget.
        ...(watchTriageOn(config) ? { WATCH_TRIAGE_ENABLED: 'true' } : {}),
        // Conversation rewind (default on): the Runtime filters rewound
        // messages at restore and cuts a warm agent's list in place. Spread in
        // only while OFF: the code reads unset as on, so the default costs
        // nothing against the V2 payload budget. Must match app-api's copy.
        ...(config.sessionRewind.enabled ? {} : { SESSION_REWIND_ENABLED: 'false' }),
        // Conversation fork (default on): a fork's first turn starts from its
        // parent's live history. Spread in only while OFF (V2 payload budget).
        ...(config.sessionFork.enabled ? {} : { SESSION_FORK_ENABLED: 'false' }),
        // Typed structured extraction: the Runtime mounts `document_extract`,
        // makes the constrained side-channel call, verifies each value through
        // source_provenance and emits `document_extraction`. Default on: the
        // code reads unset as on, so the flag itself is spread in only while
        // OFF. The model id rides along only while on — it is read on the
        // extraction path and nowhere else, and the backend has no default.
        ...(config.documentExtract.enabled
          ? {
              DOCUMENT_EXTRACT_MODEL_ID: config.documentExtract.modelId,
              // Only when a deployment overrode it; the backend's default (4)
              // applies otherwise and costs the V2 payload budget nothing.
              ...(config.documentExtract.concurrency
                ? {
                    DOCUMENT_EXTRACT_CONCURRENCY: String(
                      config.documentExtract.concurrency,
                    ),
                  }
                : {}),
            }
          : { DOCUMENT_EXTRACT_ENABLED: 'false' }),
        // Agent Designer harness resolution: the runtime resolves an Agent's
        // bindings + modelConfig at invocation. Default off, mirrors app-api.
        AGENTS_API_ENABLED: config.agents.enabled ? 'true' : 'false',
        // Platform self-service (opt-in per env; default off). Read ONLY on the
        // invocation path — with it off, _build_account_tools returns [] so no
        // account tool schema or system text reaches the model.
        PLATFORM_SELF_SERVICE_ENABLED: config.platformSelfService.enabled ? 'true' : 'false',

        // ENABLE_QUOTA_ENFORCEMENT and QUOTA_RUNWAY_ENABLED are deliberately not
        // set: both default on in code, so an entry would only restate the
        // default. Setting such a flag off in one environment needs an entry here.

        // URLs
        FRONTEND_URL: config.domainName ? `https://${config.domainName}` : 'http://localhost:4200',
        CORS_ORIGINS: corsOrigins,

        // OAuth2 callback URL fallback for the agent loop's consent flow.
        // Frontends send `OAuth2CallbackUrl` on /invocations, but the
        // AgentCore Runtime gateway strips custom headers before they reach
        // the container, so `BedrockAgentCoreContext.get_oauth2_callback_url()`
        // is empty here. `_resolve_callback_url` falls back to this env var —
        // see apis/shared/oauth/agentcore_identity.py.
        AGENTCORE_LOCAL_OAUTH_CALLBACK_URL: config.domainName
          ? `https://${config.domainName}/oauth-complete`
          : 'http://localhost:4200/oauth-complete',

        // MCP Apps sandbox-proxy origin. The agent emits it on the
        // `ui_resource` SSE event as `sandboxOrigin` — the cross-origin shell
        // the SPA frames a hosted App in. Domain rules live in CDK, so it is
        // never derived.
        AGENTCORE_MCP_APPS_SANDBOX_ORIGIN: props.refs.mcpSandboxProxyOrigin,
      },
    });

    // Set on every synth, V1 included. Leaving it off for V1 would make a
    // V2 -> V1 rollback a property removal, and whether removing it reverts
    // the Runtime is the service's call; an explicit V1 is an in-place update
    // that keeps the runtime id. aws-cdk-lib 2.265.0 has no typed
    // `platformVersion` (2.272.0 adds one), hence the override.
    this.runtime.addPropertyOverride('PlatformVersion', config.inferenceApi.runtimePlatformVersion);

    // Runtime V2 build warmup hook (docs/specs/agentcore-runtime-v2.md §5b).
    // While AgentCore prepares a Runtime version it calls POST /warmup on the
    // container twice, `memory` before the snapshot and `disk` after it
    // (apis/inference_api/warmup_hook.py). V2 only: the service answers a V1
    // Runtime that carries hooks with a ValidationException, so on V1 the
    // switch is ignored with a warning rather than failing a V2 -> V1
    // rollback at synth. A property override like PlatformVersion above:
    // aws-cdk-lib 2.274.0 has no typed `hooksConfiguration`, and the
    // CloudFormation resource schema does. Off, the property is absent, and
    // an update without it removes the hook. Nothing reaches the Runtime's
    // environment.
    //
    // UpdateAgentRuntime replaces the whole hook configuration, so the
    // image-roll path must resend it on every update
    // (scripts/build/deploy-runtime-image-if-changed.sh carries it forward
    // and fails the job if it changed).
    if (config.inferenceApi.runtimeWarmupHookEnabled) {
      if (config.inferenceApi.runtimePlatformVersion === 'V2') {
        this.runtime.addPropertyOverride('HooksConfiguration', {
          Build: { Warmup: { Action: { HttpPost: { Path: AGENTCORE_RUNTIME_WARMUP_HOOK_PATH } } } },
        });
      } else {
        cdk.Annotations.of(this).addWarning(
          'CDK_AGENTCORE_RUNTIME_WARMUP_HOOK_ENABLED is true but the Runtime platform version is ' +
          `${config.inferenceApi.runtimePlatformVersion}. Build warmup hooks exist on V2 only, so none is configured.`,
        );
      }
    }

    // V2 caps the environment payload at 2,560 bytes and CloudFormation only
    // finds out from UpdateAgentRuntime, after which its rollback fails the
    // same way (spec §3 B4). The aspect turns that into a synth-time error
    // when V2 is selected, and a warning on V1 once the payload would block
    // a later switch. It runs at synth, so it adds nothing to the Runtime.
    cdk.Aspects.of(this).add(new RuntimeEnvironmentPayloadGuard(config.inferenceApi.runtimePlatformVersion));

    this.runtime.node.addDependency(runtimeExecutionRole);

    // ============================================================
    // Observability: CloudWatch Log Group for Runtime
    // ============================================================

    // The runtime's log group is created by the AgentCore service, not by us,
    // and is named after the runtime *id* + endpoint qualifier — e.g.
    // `/aws/bedrock-agentcore/runtimes/<prefix>_agentcore_runtime-Z6D3HsHKs6-DEFAULT`.
    //
    // We used to declare a LogGroup at `/aws/bedrock-agentcore/runtimes/<prefix>`
    // and point every Logs Insights widget at it. Nothing ever wrote there:
    // measured in dev, that group held **0 bytes** while the service's own group
    // held 229 MB, so all three widgets returned empty results and read as
    // "no errors" / "no traffic" rather than as a broken query. Removing it also
    // drops a retention policy that never applied to anything.
    //
    // ⚠️ Retention on the real group cannot be set with a CDK `LogGroup`
    // construct, because the group is created by the AgentCore service rather
    // than by CloudFormation — declaring one here would either collide on
    // create or manage a second, empty group. Left unmanaged, it grows forever:
    // dev alone carries several such groups in the hundreds of MB. Tracked as a
    // W5 follow-up in docs/one-pagers/cost-effectiveness-roadmap.md, closed by
    // the custom resource below.
    this.runtimeLogGroupName =
      `/aws/bedrock-agentcore/runtimes/${this.runtime.attrAgentRuntimeId}-DEFAULT`;
    this.runtimeMetricName = `${agentRuntimeName}::DEFAULT`;

    // PutRetentionPolicy is idempotent but does NOT create the group: on a
    // missing group it returns ResourceNotFoundException and creates nothing
    // (checked in dev). The Runtime's own execution role creates the group on
    // its first container start, which in practice lands well before this
    // call. If that start ever loses the race, a thrown error would fail the
    // custom resource and roll back the whole stack update, so a missing
    // group is tolerated instead and the daily RuntimeLogRetentionSweep below
    // sets retention within a day. An environment that has turned the sweep
    // off (`runtimeLogRetentionSweepEnabled`) has no such backstop: there the
    // group keeps no retention until CloudFormation re-runs this call, which
    // only happens when the retention value or the Runtime id changes, so an
    // operator must set it by hand.
    //
    // Deliberately no CreateLogGroup first: it would race the Runtime's own
    // create the other way round. No onDelete: dropping the policy on
    // teardown would revert the group to "keep forever".
    const runtimeLogRetention = new cr.AwsCustomResource(this, 'RuntimeLogRetention', {
      onCreate: {
        service: 'CloudWatchLogs',
        action: 'putRetentionPolicy',
        parameters: {
          logGroupName: this.runtimeLogGroupName,
          retentionInDays: config.observability.logRetentionDays,
        },
        // Embeds the value so CFN re-invokes when it changes.
        physicalResourceId: cr.PhysicalResourceId.of(
          `${this.runtimeLogGroupName}-retention-${config.observability.logRetentionDays}`,
        ),
        ignoreErrorCodesMatching: 'ResourceNotFoundException',
      },
      onUpdate: {
        service: 'CloudWatchLogs',
        action: 'putRetentionPolicy',
        parameters: {
          logGroupName: this.runtimeLogGroupName,
          retentionInDays: config.observability.logRetentionDays,
        },
        physicalResourceId: cr.PhysicalResourceId.of(
          `${this.runtimeLogGroupName}-retention-${config.observability.logRetentionDays}`,
        ),
        ignoreErrorCodesMatching: 'ResourceNotFoundException',
      },
      policy: cr.AwsCustomResourcePolicy.fromStatements([
        new iam.PolicyStatement({
          actions: ['logs:PutRetentionPolicy'],
          resources: [
            `arn:aws:logs:${config.awsRegion}:${config.awsAccount}:log-group:${this.runtimeLogGroupName}:*`,
          ],
        }),
      ]),
      installLatestAwsSdk: false,
    });
    runtimeLogRetention.node.addDependency(this.runtime);

    // The custom resource above covers the live group once per deploy. The
    // sweep covers the groups it cannot: those left behind by a replaced
    // Runtime, and any whose retention something else changed afterwards.
    if (config.observability.runtimeLogRetentionSweepEnabled) {
      new RuntimeLogRetentionSweepConstruct(this, 'RuntimeLogRetentionSweep', {
        config,
        agentRuntimeName,
      });
    }

    // NOTE: X-Ray TransactionSearchConfig is an account-level singleton.
    // It cannot be created via CloudFormation if it already exists.
    // See 2d in .github/docs/deploy/step-02-aws-setup.md for more information

    // ============================================================
    // Observability: Vended Log Deliveries for AgentCore Resources
    // ============================================================
    // Memory observability moved to PlatformStack.
    //
    // The vended log delivery for Memory APPLICATION_LOGS + TRACES
    // now lives in `AgentCoreMemoryConstruct` alongside the Memory
    // resource itself, since they're inseparable from the Memory's
    // lifecycle.
    // ============================================================

    // NOTE: Code Interpreter and Browser do NOT need vended log delivery right now.
    // Valid resource types are: code-interpreter, memory, workload-identity,
    // code-interpreter-custom, runtime, gateway.

    // ============================================================
    // Observability: X-Ray Sampling Rule for AgentCore
    // ============================================================

    new xray.CfnSamplingRule(this, 'AgentCoreSamplingRule', {
      samplingRule: {
        ruleName: getTruncatedResourceName(config, 32, 'ac-sampling'),
        priority: 100,
        // Single configured values, not a production ternary. The old
        // non-production branch was fixedRate 1.0 / reservoir 50 — a recorded
        // trace for EVERY agent invocation, at $5 per million traces, inherited
        // by any fork that never set `production`. Defaults are now 0.01 / 1.
        fixedRate: config.observability.xraySamplingRate,
        reservoirSize: config.observability.xraySamplingReservoir,
        serviceName: '*',
        serviceType: '*',
        host: '*',
        httpMethod: '*',
        urlPath: '/invocations',
        resourceArn: '*',
        version: 1,
      },
    });

    // ============================================================
    // Observability: X-Ray Group for AgentCore Traces
    // ============================================================

    new xray.CfnGroup(this, 'AgentCoreXRayGroup', {
      groupName: getTruncatedResourceName(config, 32, 'ac-traces'),
      filterExpression: 'annotation.gen_ai_system = "strands-agents" OR service(id(name: "bedrock-agentcore", type: "AWS::BedrockAgentCore"))',
      insightsConfiguration: {
        insightsEnabled: true,
        notificationsEnabled: config.observability.xrayInsightsNotifications,
      },
    });

    // ============================================================
    // Observability: CloudWatch Dashboard
    // ============================================================

    const dashboard = new cloudwatch.Dashboard(this, 'AgentCoreObservabilityDashboard', {
      dashboardName: getResourceName(config, 'agentcore-observability'),
      defaultInterval: cdk.Duration.hours(3),
    });

    // Namespace and metric names verified with `aws cloudwatch list-metrics`.
    // The lowercase `bedrock-agentcore` namespace exists but holds only the
    // OpenTelemetry/Strands application metrics, and the names this used before
    // (InvocationCount / InvocationErrors / InvocationLatency) exist nowhere —
    // so both alarms had sat in INSUFFICIENT_DATA since creation. Pinned by test.
    //
    // Every stream here is dimensioned; an undimensioned metric matches nothing.
    const agentCoreNamespace = 'AWS/Bedrock-AgentCore';

    // A four-dimension variant adding ComputeType=MicroVM also exists; not used,
    // since that is an implementation detail an alarm should not depend on.
    const runtimeDimensions = {
      Resource: this.runtime.attrAgentRuntimeArn,
      Operation: 'InvokeAgentRuntime',
      Name: this.runtimeMetricName,
    };

    // No `label`: it forces CDK to render the alarm as a Metrics[] array rather
    // than flat Namespace/MetricName properties.
    const runtimeMetric = (
      metricName: string,
      statistic: string,
    ) => new cloudwatch.Metric({
      namespace: agentCoreNamespace,
      metricName,
      dimensionsMap: runtimeDimensions,
      statistic,
      period: cdk.Duration.minutes(5),
    });

    const invocationsMetric = runtimeMetric('Invocations', 'Sum');
    const systemErrorsMetric = runtimeMetric('SystemErrors', 'Sum');
    const userErrorsMetric = runtimeMetric('UserErrors', 'Sum');
    const throttlesMetric = runtimeMetric('Throttles', 'Sum');
    const sessionsMetric = runtimeMetric('Sessions', 'Sum');
    const latencyP50Metric = runtimeMetric('Latency', 'p50');
    const latencyP90Metric = runtimeMetric('Latency', 'p90');
    const latencyP99Metric = runtimeMetric('Latency', 'p99');

    // `Sessions` is a cumulative creation counter; this is the live gauge.
    const activeSessionsMetric = new cloudwatch.Metric({
      namespace: agentCoreNamespace,
      metricName: 'ActiveSessionCount',
      dimensionsMap: { Service: 'AgentCore.Runtime' },
      statistic: 'Maximum',
      period: cdk.Duration.minutes(5),
    });

    dashboard.addWidgets(
      new cloudwatch.TextWidget({
        markdown: `# AgentCore Runtime Observability\n**Project:** ${config.projectPrefix} | **Region:** ${config.awsRegion} | **Namespace:** \`${agentCoreNamespace}\`\n\nLLM token usage and prompt-cache efficiency live on the **${getResourceName(config, 'prompt-cache-observability')}** dashboard — the token metrics in this namespace are Memory-strategy counters, not model tokens.`,
        width: 24,
        height: 2,
      }),
    );

    dashboard.addWidgets(
      new cloudwatch.GraphWidget({
        title: 'Invocations & Errors',
        left: [invocationsMetric],
        right: [systemErrorsMetric, userErrorsMetric, throttlesMetric],
        width: 12,
        height: 6,
      }),
      new cloudwatch.GraphWidget({
        title: 'Invocation Latency (p50 / p90 / p99) — SSE, so seconds are normal',
        left: [latencyP50Metric, latencyP90Metric, latencyP99Metric],
        width: 12,
        height: 6,
      }),
    );

    dashboard.addWidgets(
      new cloudwatch.GraphWidget({
        title: 'Sessions created vs currently active',
        left: [sessionsMetric],
        right: [activeSessionsMetric],
        width: 12,
        height: 6,
      }),
      new cloudwatch.LogQueryWidget({
        title: 'Recent Runtime Errors',
        logGroupNames: [this.runtimeLogGroupName],
        queryLines: [
          'fields @timestamp, @message',
          'filter @message like /(?i)error|exception|traceback/',
          'sort @timestamp desc',
          'limit 20',
        ],
        width: 12,
        height: 6,
      }),
    );

    // ============================================================
    // Observability: CloudWatch Alarms
    // ============================================================

    const alarms = new AlarmFactory(this, config, props.alarmTopic);

    // Split by blame: SystemErrors means escalate to AWS, UserErrors means our
    // request was wrong.
    alarms.alarm('AgentCoreSystemErrorAlarm', {
      name: 'agentcore-system-errors',
      alarmDescription:
        'AgentCore Runtime returned server-side errors — AWS-side fault, not application code',
      metric: systemErrorsMetric,
      threshold: config.observability.agentCoreErrorThreshold,
      evaluationPeriods: 3,
      comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD,
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });

    // Original logical id and name retained so CFN updates in place.
    alarms.alarm('AgentCoreHighErrorRateAlarm', {
      name: 'agentcore-high-error-rate',
      alarmDescription:
        'AgentCore Runtime returned client-side (user) errors above threshold — malformed requests, missing permissions, or rejected payloads',
      metric: userErrorsMetric,
      threshold: config.observability.agentCoreErrorThreshold,
      evaluationPeriods: 3,
      comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD,
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });

    // Threshold 0: a throttle is unambiguous and does not self-correct.
    alarms.alarm('AgentCoreThrottleAlarm', {
      name: 'agentcore-throttles',
      alarmDescription:
        'AgentCore Runtime is throttling invocations — the account is at its TPS or session quota, which needs a quota increase rather than a retry',
      metric: throttlesMetric,
      threshold: 0,
      evaluationPeriods: 2,
      comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD,
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });

    // Cost, not capacity. Runtime bills memory for a session's whole lifetime
    // rather than for compute time, and AWS still exposes no API to list or
    // force-terminate an active runtime session
    // (aws/bedrock-agentcore-starter-toolkit#498 reports one runaway session
    // burning $72.67 in 58 minutes) — the DynamoDB lease plus
    // `cancelRequestedFor` are the only kill switch there is. So the thing worth
    // watching is sessions *accumulating*, which is precisely what the #338
    // `/ping` reaper bug did, undetected, for three months at 73% of the
    // platform bill. This is the leading indicator that was missing then.
    //
    // Deliberately NOT thresholded as a fraction of the account quota (5,000
    // concurrent sessions in us-west-2): quota exhaustion already has a signal
    // in `agentcore-throttles`, and #1016 is the standing lesson about an
    // account-wide roll-up compared against a number that does not denominate it.
    //
    // Account-level gauge — only a `Service` dimension, so no `Resource` here,
    // matching `agentcore-code-interpreter-active-sessions`.
    alarms.alarm('AgentCoreActiveSessionAlarm', {
      name: 'agentcore-runtime-active-sessions',
      alarmDescription:
        'Concurrent AgentCore Runtime sessions have stayed high for a full hour. Runtime '
        + 'bills memory for the full session lifetime, so this is a cost signal before it '
        + 'is a capacity one, and there is no AWS API to terminate a session — check that '
        + 'idle reaping is still working (mean microVM life should be 20-50 min, not hours) '
        + 'before assuming it is real traffic. A load test is the most likely benign cause, '
        + 'but the one-hour window means a burst alone should not have reached you.',
      metric: activeSessionsMetric,
      threshold: config.observability.agentCoreActiveSessionThreshold,
      // Twelve 5-minute periods = one hour SUSTAINED above threshold, and that
      // window is the whole point: it is what separates this alarm's target from
      // a load test. Measured on 7 days of real prod ActiveSessionCount, a week
      // containing three nightly load tests that peaked at 241, 608 and 1404 —
      // the shipped 200/15-min config fired on all three, and no threshold fixes
      // that (still fires at 500; only quiet near 1500, which is above the ~99
      // regime of #338 this exists to catch). The longest continuous run above
      // 75 was 45 min, so an hour clears every observed burst with margin, while
      // the #338 regression — sustained for three months — trips it in one hour.
      //
      // All 12 datapoints must breach (no datapointsToAlarm), so a single
      // dip below threshold resets the count. That is deliberate: accumulation
      // that reaps itself is not the failure mode being watched.
      evaluationPeriods: 12,
      comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD,
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });

    alarms.alarm('AgentCoreHighLatencyAlarm', {
      name: 'agentcore-high-latency',
      alarmDescription: 'AgentCore Runtime p99 latency exceeded threshold',
      metric: latencyP99Metric,
      // Milliseconds here, unlike the ALB's TargetResponseTime which is seconds.
      // Measured turns average 3-4.5s and peak near 25s, so the previous 30s
      // threshold sat just above normal.
      threshold: config.observability.agentCoreLatencyMs,
      evaluationPeriods: 3,
      comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD,
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });

    // ============================================================
    // SSM Parameters for Cross-Stack References
    // ============================================================
    
    // Export runtime execution role ARN for Lambda-created runtimes


    publishResourceName(this, 'RuntimeIdParameter', config, {
      manifest: 'deploy',
      key: 'inference-api/runtime-id',
      value: this.runtime.attrAgentRuntimeId,
      description: 'AgentCore Runtime ID',
    });

    // The deployment's project-memory sensitive patterns (Shared Projects 2.7),
    // for the Runtime to read once per process (its role reads `/{prefix}/*`).
    // Only when there are some, so a deployment without patterns adds no resource.
    if (config.memoryLint.sensitivePatterns) {
      new ssm.StringParameter(this, 'MemorySensitivePatternsParameter', {
        parameterName: `/${config.projectPrefix}/${MEMORY_SENSITIVE_PATTERNS_SSM_SUFFIX}`,
        stringValue: config.memoryLint.sensitivePatterns,
        description: 'Project-memory content lint: the deployment sensitive patterns',
        tier: ssm.ParameterTier.STANDARD,
      });
    }

    // The runtime auto-creates its own service-linked workload identity, but
    // we don't surface it: it's only mintable from inside the runtime
    // container, so cross-service callers can't use it. Both APIs share the
    // platform workload identity defined in InfrastructureStack instead.

    // Construct the full runtime endpoint URL for frontend consumption
    const runtimeEndpointUrl = cdk.Fn.sub(
      'https://bedrock-agentcore.${AWS::Region}.amazonaws.com/runtimes/${RuntimeArn}',
      { RuntimeArn: this.runtime.attrAgentRuntimeArn }
    );
    this.runtimeEndpointUrl = runtimeEndpointUrl;

    
    // Memory / Code Interpreter / Browser SSM publications were
    // hoisted to PlatformStack alongside the resources themselves
    // (see constructs/agentcore/*.ts). The Runtime continues to
    // consume them via typed cross-stack props.

    // Export ECR repository URI for Lambda-created runtimes

    // Export observability log group name

    // ============================================================
    // CloudFormation Outputs
    // ============================================================

    // Memory / Code Interpreter / Browser outputs were hoisted to
    // PlatformStack alongside their resources; no need to re-emit
    // here. Runtime-specific outputs follow.

    new cdk.CfnOutput(this, 'AgentCoreRuntimeArn', {
      value: this.runtime.attrAgentRuntimeArn,
      description: 'AgentCore Runtime ARN',
      exportName: `${config.projectPrefix}-AgentCoreRuntimeArn`,
    });

    new cdk.CfnOutput(this, 'AgentCoreRuntimeId', {
      value: this.runtime.attrAgentRuntimeId,
      description: 'AgentCore Runtime ID',
      exportName: `${config.projectPrefix}-AgentCoreRuntimeId`,
    });

    new cdk.CfnOutput(this, 'EcrRepositoryUri', {
      value: ecrRepository.repositoryUri,
      description: 'Inference API ECR Repository URI',
      exportName: `${config.projectPrefix}-InferenceApiEcrRepositoryUri`,
    });

    new cdk.CfnOutput(this, 'ObservabilityDashboardName', {
      value: dashboard.dashboardName,
      description: 'CloudWatch Dashboard for AgentCore observability',
      exportName: `${config.projectPrefix}-AgentCoreObservabilityDashboard`,
    });

    new cdk.CfnOutput(this, 'RuntimeLogGroupName', {
      value: this.runtimeLogGroupName,
      description: 'CloudWatch Log Group for AgentCore Runtime',
      exportName: `${config.projectPrefix}-AgentCoreRuntimeLogGroup`,
    });
   }
}
