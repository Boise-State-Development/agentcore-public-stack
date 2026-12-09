import * as cdk from 'aws-cdk-lib';
import * as cognito from 'aws-cdk-lib/aws-cognito';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as path from 'path';
import { Construct } from 'constructs';

import { AppConfig, getResourceName } from '../../config';
import { logRetentionFor } from '../observability/log-retention';

export const EVAL_WORLD_TIMEOUT_SECONDS = 15;
export const EVAL_WORLD_MEMORY_MB = 256;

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
 * Resource budget (PlatformStack sits near CloudFormation's 500): `eval-world.test.ts` pins the
 * count while on, and none while off.
 */
export class EvalWorldConstruct extends Construct {
  public readonly table: dynamodb.Table;
  public readonly worldFunction: lambda.Function;
  public readonly functionUrl: lambda.FunctionUrl;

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

    new cdk.CfnOutput(this, 'EvalWorldUrl', {
      value: this.functionUrl.url,
      description: 'Eval world MCP endpoint (register it with backend/scripts/eval_world.py register)',
    });
  }
}
