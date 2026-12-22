import * as cdk from 'aws-cdk-lib';
import * as cognito from 'aws-cdk-lib/aws-cognito';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as events from 'aws-cdk-lib/aws-events';
import * as targets from 'aws-cdk-lib/aws-events-targets';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as path from 'path';
import { Construct } from 'constructs';

import { AppConfig, getResourceName } from '../../config';
import { logRetentionFor } from '../observability/log-retention';

export const EVAL_WORLD_TIMEOUT_SECONDS = 15;
export const EVAL_WORLD_MEMORY_MB = 256;
/** A tick signs in twice and may stream one thread turn per persona. */
export const EVAL_SIM_TIMEOUT_SECONDS = 300;
/**
 * 08:30, 13:30 and 18:30 in America/Boise while it keeps standard time (UTC-7), as one rule:
 * a person checking their phone morning, midday and evening. A rule's cron is UTC, so from
 * March these land an hour later; PA.8's week is in December.
 */
export const EVAL_SIM_SCHEDULE = { minute: '30', hour: '1,15,20' };

export interface EvalWorldConstructProps {
  config: AppConfig;
  /** The pool whose access tokens the world accepts (signature, issuer, `token_use`). */
  userPool: cognito.IUserPool;
  /** The BFF app client: every token a turn forwards, attended or headless, is minted for it. */
  bffAppClient: cognito.IUserPoolClient;
}

/**
 * EvalWorldConstruct: a synthetic mail, task and calendar MCP server for simulated users and
 * evals (docs/specs/personal-assistants.md §14, PA.8).
 *
 *   turn / headless run ──forwardAuthToken──▶ function URL ──▶ eval-world Lambda ──▶ world table
 *                                                         (RS256 check)          (WORLD#{sub})
 *
 * A personal assistant's brief checks each open loop against the item it came from, so
 * measuring it needs sources whose truth is known: when a message arrived, when the user
 * answered it, when a task was done. A real connector can't say, and a simulated user can't
 * sign in to one. This server serves a seeded, synthetic world per Cognito user, where every
 * item carries those times, and becomes visible only once its time has passed.
 *
 * **Test infrastructure, off by default.** Composed into PlatformStack only while
 * `evalWorld.enabled` (CDK_EVAL_WORLD_ENABLED, only the literal "true" enables), so a
 * deployment that never opts in gets no resources. Nothing in the product reads the table or
 * calls the function: it is reached only through an external MCP catalog row an operator
 * creates on a test environment (`backend/scripts/eval_world.py register`).
 *
 * **The URL is public (`authType: NONE`); the handler is the gate.** An external MCP server is
 * called with the user's forwarded Cognito access token, never SigV4, so IAM auth can't apply.
 * The handler verifies the token's RS256 signature against the pool's JWKS, its issuer, expiry,
 * `token_use: access` and app client, and answers 401 otherwise; a caller only ever reaches the
 * world under its own `sub`. The data is synthetic either way.
 *
 * CODE SHIPPING: real code via `lambda.Code.fromAsset` on the normal CDK path (stdlib + the
 * runtime's boto3), like `platform-cost-sync`; it changes rarely and no backend image carries it.
 *
 * **The simulator** (§14.3, PA.8b-2) is a second Lambda on a three-times-a-day rule: it signs in
 * as each simulated user listed in the table (`SIM` / `PERSONA#…`, written by
 * `backend/scripts/pa8_personas.py simulate`) and acts on their assistant's posts through
 * app-api, with no model calls. Without such a row it does one Query and stops. Its only
 * grants are this table and the simulated users' own credential parameters.
 *
 * Resource budget (PlatformStack sits near CloudFormation's 500): `eval-world.test.ts` pins the
 * count while on, and none while off.
 */
export class EvalWorldConstruct extends Construct {
  public readonly table: dynamodb.Table;
  public readonly worldFunction: lambda.Function;
  public readonly functionUrl: lambda.FunctionUrl;
  public readonly simulatorFunction: lambda.Function;
  public readonly simulatorRule: events.Rule;

  constructor(scope: Construct, id: string, props: EvalWorldConstructProps) {
    super(scope, id);

    const { config, userPool, bffAppClient } = props;

    this.table = new dynamodb.Table(this, 'EvalWorldTable', {
      tableName: getResourceName(config, 'eval-world'),
      partitionKey: { name: 'PK', type: dynamodb.AttributeType.STRING },
      sortKey: { name: 'SK', type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      timeToLiveAttribute: 'ttl',
      // Synthetic fixture data, re-seeded from committed timelines: nothing to retain.
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });

    const logGroup = new logs.LogGroup(this, 'EvalWorldLogGroup', {
      retention: logRetentionFor(config),
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });

    this.worldFunction = new lambda.Function(this, 'EvalWorldFunction', {
      functionName: getResourceName(config, 'eval-world'),
      description: 'Eval world - a synthetic mail, task and calendar MCP server for simulated users and evals',
      runtime: lambda.Runtime.PYTHON_3_13,
      architecture: lambda.Architecture.ARM_64,
      handler: 'handler.handler',
      logGroup,
      code: lambda.Code.fromAsset(path.resolve(__dirname, '..', '..', '..', 'lambda-assets', 'eval-world'), {
        exclude: ['test_*.py', '*_test.py', '__pycache__', '.pytest_cache'],
      }),
      memorySize: EVAL_WORLD_MEMORY_MB,
      timeout: cdk.Duration.seconds(EVAL_WORLD_TIMEOUT_SECONDS),
      environment: {
        EVAL_WORLD_ENABLED: 'true',
        EVAL_WORLD_TABLE_NAME: this.table.tableName,
        EVAL_WORLD_TOKEN_ISSUER: `https://cognito-idp.${cdk.Stack.of(this).region}.amazonaws.com/${userPool.userPoolId}`,
        EVAL_WORLD_CLIENT_IDS: bffAppClient.userPoolClientId,
      },
    });

    this.table.grantReadWriteData(this.worldFunction);

    this.functionUrl = this.worldFunction.addFunctionUrl({
      authType: lambda.FunctionUrlAuthType.NONE,
      invokeMode: lambda.InvokeMode.BUFFERED,
    });

    const simLogGroup = new logs.LogGroup(this, 'EvalSimLogGroup', {
      retention: logRetentionFor(config),
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });

    // Where the simulated users sign in: the SPA's own origin and its `/api/*` behavior. A
    // deployment with no domain gets the function anyway (the count stays what the ceiling
    // guard measures), and it does nothing.
    const appUrl = config.domainName ? `https://${config.domainName}/api` : '';
    const parameterPrefix = `/${config.projectPrefix}/pa8-`;

    this.simulatorFunction = new lambda.Function(this, 'EvalSimFunction', {
      functionName: getResourceName(config, 'eval-world-sim'),
      description: "Eval world simulator - PA.8's simulated users acting on their assistant's posts, no model calls",
      runtime: lambda.Runtime.PYTHON_3_13,
      architecture: lambda.Architecture.ARM_64,
      handler: 'simulator.handler',
      logGroup: simLogGroup,
      code: lambda.Code.fromAsset(path.resolve(__dirname, '..', '..', '..', 'lambda-assets', 'eval-world-simulator'), {
        exclude: ['test_*.py', '*_test.py', '__pycache__', '.pytest_cache'],
      }),
      memorySize: EVAL_WORLD_MEMORY_MB,
      timeout: cdk.Duration.seconds(EVAL_SIM_TIMEOUT_SECONDS),
      environment: {
        EVAL_WORLD_TABLE_NAME: this.table.tableName,
        EVAL_SIM_APP_URL: appUrl,
        EVAL_SIM_PARAMETER_PREFIX: parameterPrefix,
      },
    });

    this.table.grantReadWriteData(this.simulatorFunction);
    this.simulatorFunction.addToRolePolicy(
      new iam.PolicyStatement({
        sid: 'ReadSimulatedUserCredentials',
        actions: ['ssm:GetParameter'],
        resources: [
          cdk.Stack.of(this).formatArn({
            service: 'ssm',
            resource: 'parameter',
            resourceName: `${config.projectPrefix}/pa8-*/credentials`,
          }),
        ],
      }),
    );

    this.simulatorRule = new events.Rule(this, 'EvalSimSchedule', {
      ruleName: getResourceName(config, 'eval-world-sim'),
      description: "PA.8's simulated users check their assistant's posts (08:30, 13:30, 18:30 MST)",
      schedule: events.Schedule.cron(EVAL_SIM_SCHEDULE),
      targets: [new targets.LambdaFunction(this.simulatorFunction, { retryAttempts: 0 })],
    });

    new cdk.CfnOutput(this, 'EvalWorldUrl', {
      value: this.functionUrl.url,
      description: 'Eval world MCP endpoint (register it with backend/scripts/eval_world.py register)',
    });
  }
}
