import * as cdk from 'aws-cdk-lib';
import * as cloudwatch from 'aws-cdk-lib/aws-cloudwatch';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as secretsmanager from 'aws-cdk-lib/aws-secretsmanager';
import * as sns from 'aws-cdk-lib/aws-sns';
import * as ssm from 'aws-cdk-lib/aws-ssm';
import * as path from 'path';
import { Construct } from 'constructs';

import { AppConfig, getRemovalPolicy, getResourceName } from '../../config';
import { AlarmFactory } from '../observability/alarm-factory';
import { logRetentionFor } from '../observability/log-retention';

/**
 * Event source mapping shape.
 *
 * - `BATCH_SIZE` 25 within a 1 s window: inbox writes are bursty (a project
 *   event notifies every member), and one invocation reuses its HTTP/2
 *   connection for the whole batch.
 * - `RETRY_ATTEMPTS` 2, bisecting: the handler never raises for one bad row,
 *   so a retry only follows a crash or a timeout. Repeats collapse on the
 *   device (`apns-collapse-id` is the notification id).
 */
export const PUSH_SENDER_ESM = {
  BATCH_SIZE: 25,
  MAX_BATCHING_WINDOW_SECONDS: 1,
  RETRY_ATTEMPTS: 2,
} as const;

/**
 * The attributes the sender may read from the user-settings table: the keys and
 * the `NOTIFY_PREFS` item's fields. Kept equal to `ATTRIBUTES` in
 * backend/src/apis/shared/notification_prefs/repository.py (a test pins both).
 */
export const NOTIFY_PREFS_ATTRIBUTES = [
  'PK',
  'SK',
  'timezone',
  'quietHours',
  'nowBreaksThrough',
  'channels',
  'dailyPushLimit',
  'version',
  'updatedAt',
];

export const PUSH_SENDER_TIMEOUT_SECONDS = 60;
export const PUSH_SENDER_MEMORY_MB = 256;

export interface PushSenderConstructProps {
  config: AppConfig;
  /** The projects table: the inbox's home. Must have a NEW_IMAGE stream. */
  projectsTable: dynamodb.ITable;
  /** The BFF sessions table: device pointers and the session rows behind them. */
  bffSessionsTable: dynamodb.ITable;
  /** The users table: the recipient's user id from their email (`EmailIndex`). */
  usersTable: dynamodb.ITable;
  /** The user-settings table: the recipient's `NOTIFY_PREFS` item (quiet hours and channels, P.3). */
  userSettingsTable: dynamodb.ITable;
  alarmTopic?: sns.ITopic;
}

/**
 * PushSenderConstruct: sends inbox rows to the recipient's phones through APNs
 * (docs/specs/push-notifications.md §3.4).
 *
 *   any inbox write ──▶ projects table stream ──filter: INSERT, PK INBOX#──▶ push sender
 *     ──▶ users (EmailIndex) ──▶ NOTIFY_PREFS ──▶ device pointers + session rows ──▶ APNs
 *
 * Composed into PlatformStack only while `pushNotifications.enabled`
 * (CDK_PUSH_NOTIFICATIONS_ENABLED), which also turns the projects table's
 * stream on, so a deployment that never opts in gets no stream, no Lambda and
 * no secret. The writers never change: every inbox row is a candidate, and
 * Lambda bills nothing for the records the filter drops.
 *
 * **The signing key is never in the tree, the template or a GitHub secret.**
 * CDK creates `{prefix}-apns-signing-key` with a generated placeholder, and the
 * deployer writes the `.p8` over it once:
 *
 *   aws secretsmanager put-secret-value \
 *     --secret-id <prefix>-apns-signing-key \
 *     --secret-string file://AuthKey_<keyid>.p8
 *
 * Stack updates do not regenerate it, so the written value survives later
 * deploys (the token-exchange secret's pattern). Until it is written the sender
 * sees a value that isn't a PEM key and sends nothing.
 *
 * Same platform-as-bootstrap pattern as large-document-prepare: `fromImageAsset`
 * points at the byte-stable `bootstrap-assets/push-sender/` stub, and the
 * backend workflow deploys the real image (backend/Dockerfile.push-sender)
 * out of band (`deploy-image-lambda-one.sh push-sender`).
 *
 * Resource budget (PlatformStack sits near CloudFormation's 500): `push-sender.test.ts`
 * pins the count while on, and none while off.
 *
 * SSM publication (consumed by the backend workflow's code-deploy step):
 *   /{prefix}/push-sender/function-name
 */
export class PushSenderConstruct extends Construct {
  public readonly senderLambda: lambda.DockerImageFunction;
  public readonly signingKeySecret: secretsmanager.Secret;

  constructor(scope: Construct, id: string, props: PushSenderConstructProps) {
    super(scope, id);

    const { config, projectsTable, bffSessionsTable, usersTable, userSettingsTable } = props;
    const push = config.pushNotifications;

    const bootstrapDir = path.resolve(__dirname, '..', '..', '..', 'bootstrap-assets', 'push-sender');

    this.signingKeySecret = new secretsmanager.Secret(this, 'ApnsSigningKeySecret', {
      secretName: getResourceName(config, 'apns-signing-key'),
      description:
        "The deployment's APNs auth key (.p8, PEM). Populated out of band with " +
        'put-secret-value; CDK cannot generate a key Apple issued.',
      removalPolicy: getRemovalPolicy(config),
    });

    const logGroup = new logs.LogGroup(this, 'PushSenderLogGroup', {
      retention: logRetentionFor(config),
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });

    this.senderLambda = new lambda.DockerImageFunction(this, 'PushSenderLambda', {
      // No functionName: CDK generates one; the deploy script resolves it via SSM.
      code: lambda.DockerImageCode.fromImageAsset(bootstrapDir),
      architecture: lambda.Architecture.ARM_64,
      timeout: cdk.Duration.seconds(PUSH_SENDER_TIMEOUT_SECONDS),
      memorySize: PUSH_SENDER_MEMORY_MB,
      logGroup,
      environment: {
        PUSH_NOTIFICATIONS_ENABLED: 'true',
        DYNAMODB_PROJECTS_TABLE_NAME: projectsTable.tableName,
        BFF_SESSIONS_TABLE_NAME: bffSessionsTable.tableName,
        DYNAMODB_USERS_TABLE_NAME: usersTable.tableName,
        DYNAMODB_USER_SETTINGS_TABLE_NAME: userSettingsTable.tableName,
        APNS_TEAM_ID: push.apnsTeamId,
        APNS_KEY_ID: push.apnsKeyId,
        APNS_BUNDLE_ID: push.apnsBundleId,
        APNS_SIGNING_KEY_SECRET_ARN: this.signingKeySecret.secretArn,
      },
      description: 'Push sender - sends inbox rows to the recipient phones through APNs',
    });

    this.senderLambda.addEventSourceMapping('InboxStream', {
      eventSourceArn: projectsTable.tableStreamArn!,
      startingPosition: lambda.StartingPosition.LATEST,
      batchSize: PUSH_SENDER_ESM.BATCH_SIZE,
      maxBatchingWindow: cdk.Duration.seconds(PUSH_SENDER_ESM.MAX_BATCHING_WINDOW_SECONDS),
      retryAttempts: PUSH_SENDER_ESM.RETRY_ATTEMPTS,
      bisectBatchOnError: true,
      filters: [
        lambda.FilterCriteria.filter({
          eventName: lambda.FilterRule.isEqual('INSERT'),
          dynamodb: { NewImage: { PK: { S: lambda.FilterRule.beginsWith('INBOX#') } } },
        }),
      ],
    });

    // Stream records, and the badge's unread count (a Query on the inbox partition).
    projectsTable.grantStreamRead(this.senderLambda);
    projectsTable.grantReadData(this.senderLambda);
    // Users: the EmailIndex lookup only.
    usersTable.grantReadData(this.senderLambda);
    // Sessions. The session rows hold Cognito tokens, so this is narrower than a
    // table read: the user's pointers (Query and UpdateItem under DEVICES#, the
    // latter to remove a dead token and to count a day's limited pushes on
    // DEVICES#<user>/PUSHDAY#<day>), and whether each pointer's session row is
    // still there (BatchGetItem under SESSION#, projecting only the keys,
    // session_id and ttl, so the sender can never read a token).
    this.senderLambda.addToRolePolicy(
      new iam.PolicyStatement({
        sid: 'DevicePointers',
        effect: iam.Effect.ALLOW,
        actions: ['dynamodb:Query', 'dynamodb:UpdateItem'],
        resources: [bffSessionsTable.tableArn],
        conditions: { 'ForAllValues:StringLike': { 'dynamodb:LeadingKeys': ['DEVICES#*'] } },
      }),
    );
    this.senderLambda.addToRolePolicy(
      new iam.PolicyStatement({
        sid: 'SessionRowLiveness',
        effect: iam.Effect.ALLOW,
        actions: ['dynamodb:BatchGetItem'],
        resources: [bffSessionsTable.tableArn],
        conditions: {
          'ForAllValues:StringLike': { 'dynamodb:LeadingKeys': ['SESSION#*'] },
          'ForAllValues:StringEquals': { 'dynamodb:Attributes': ['PK', 'SK', 'session_id', 'ttl'] },
          StringEqualsIfExists: { 'dynamodb:Select': 'SPECIFIC_ATTRIBUTES' },
        },
      }),
    );
    // Notification preferences. The table also holds each user's SETTINGS item (personal
    // instructions), so this is narrower than a table read: GetItem under USER#, naming only
    // the NOTIFY_PREFS attributes (apis/shared/notification_prefs/repository.py ATTRIBUTES).
    this.senderLambda.addToRolePolicy(
      new iam.PolicyStatement({
        sid: 'NotificationPreferences',
        effect: iam.Effect.ALLOW,
        actions: ['dynamodb:GetItem'],
        resources: [userSettingsTable.tableArn],
        conditions: {
          'ForAllValues:StringLike': { 'dynamodb:LeadingKeys': ['USER#*'] },
          'ForAllValues:StringEquals': { 'dynamodb:Attributes': NOTIFY_PREFS_ATTRIBUTES },
          StringEqualsIfExists: { 'dynamodb:Select': 'SPECIFIC_ATTRIBUTES' },
        },
      }),
    );
    this.signingKeySecret.grantRead(this.senderLambda);

    // ECR pull on the project's push-sender repo so `update-function-code
    // --image-uri` can swap in the real image (same rationale as the other image
    // Lambdas; GetAuthorizationToken is unscopeable).
    this.senderLambda.addToRolePolicy(
      new iam.PolicyStatement({
        sid: 'EcrPullProjectImage',
        effect: iam.Effect.ALLOW,
        actions: [
          'ecr:GetAuthorizationToken',
          'ecr:BatchCheckLayerAvailability',
          'ecr:GetDownloadUrlForLayer',
          'ecr:BatchGetImage',
        ],
        resources: ['*'],
      }),
    );

    const alarms = new AlarmFactory(this, config, props.alarmTopic);
    alarms.alarm('PushSenderErrorAlarm', {
      name: 'push-sender-errors',
      metric: this.senderLambda.metricErrors({ period: cdk.Duration.minutes(5) }),
      threshold: 1,
      evaluationPeriods: 1,
      treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
    });

    new ssm.StringParameter(this, 'FunctionNameParameter', {
      parameterName: `/${config.projectPrefix}/push-sender/function-name`,
      stringValue: this.senderLambda.functionName,
      description: 'Push sender Lambda function name (consumed by backend workflow code-deploy step)',
      tier: ssm.ParameterTier.STANDARD,
    });
  }
}
