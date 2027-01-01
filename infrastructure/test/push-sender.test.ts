/**
 * Push notifications, P.1 (docs/specs/push-notifications.md §3.4, §7). Pinned:
 *   - CDK_PUSH_NOTIFICATIONS_ENABLED is opt-in ('' and junk are off), and the
 *     three APNs ids come from their own variables, empty when unset;
 *   - off, nothing is synthesized: no stream on the projects table, no Lambda,
 *     no secret;
 *   - on, it costs a pinned set of resources;
 *   - the sender sees only inserted INBOX# rows, can't read a session row's
 *     tokens, and can only update device pointers;
 *   - app-api gets the flag and the ids, never the key; the Runtime gets none.
 */
import * as cdk from 'aws-cdk-lib';
import { Template } from 'aws-cdk-lib/assertions';
import * as fs from 'fs';
import * as path from 'path';

import { AppConfig, loadConfig } from '../lib/config';
import { NOTIFY_PREFS_ATTRIBUTES, PUSH_SENDER_ESM } from '../lib/constructs/push/push-sender-construct';
import { PlatformStack } from '../lib/platform-stack';
import { createMockConfig, mockSsmContext, MOCK_ACCOUNT, MOCK_REGION } from './helpers/mock-config';
import { withPoliciesListed } from './helpers/role-policies';

const FLAG_ENV = 'CDK_PUSH_NOTIFICATIONS_ENABLED';
const ID_ENVS = ['CDK_APNS_TEAM_ID', 'CDK_APNS_KEY_ID', 'CDK_APNS_BUNDLE_ID'];
const BOOTSTRAP_DIR = path.resolve(__dirname, '..', 'bootstrap-assets', 'push-sender');

const BASE: Record<string, unknown> = {
  projectPrefix: 'test-project',
  awsRegion: 'us-west-2',
  awsAccount: '123456789012',
  vpcCidr: '10.0.0.0/16',
  corsOrigins: 'http://localhost:4200',
  production: false,
  retainDataOnDelete: false,
  frontend: { cloudFrontPriceClass: 'PriceClass_100' },
  appApi: { cpu: 1024, memory: 2048, desiredCount: 1, maxCapacity: 2 },
  inferenceApi: {},
  fineTuning: {},
  artifacts: { retentionDays: 90, extraFrameAncestors: [] },
  mcpSandbox: { extraFrameAncestors: [] },
  ragIngestion: {
    additionalCorsOrigins: '',
    lambdaMemorySize: 10240,
    lambdaTimeout: 900,
    embeddingModel: 'amazon.titan-embed-text-v2',
    vectorDimension: 1024,
    vectorDistanceMetric: 'cosine',
  },
};

const ON: Partial<AppConfig> = {
  pushNotifications: {
    enabled: true,
    apnsTeamId: 'TEAM123456',
    apnsKeyId: 'KEY1234567',
    apnsBundleId: 'edu.example.agentcore',
  },
};

function load(ctx: Record<string, unknown> = {}): AppConfig {
  const app = new cdk.App();
  for (const [k, v] of Object.entries({ ...BASE, ...ctx })) app.node.setContext(k, v);
  return loadConfig(app);
}

function synth(overrides: Partial<AppConfig> = {}): Template {
  const config = createMockConfig(overrides);
  const app = new cdk.App();
  mockSsmContext(app, config);
  const stack = new PlatformStack(app, 'TestPlatformStack', {
    config,
    env: { account: MOCK_ACCOUNT, region: MOCK_REGION },
  });
  stack.wireCompute();
  return withPoliciesListed(Template.fromStack(stack));
}

interface PolicyStatement {
  Sid?: string;
  Action?: string | string[];
  Resource?: unknown;
  Condition?: Record<string, unknown>;
}

const actions = (s: PolicyStatement): string[] => (Array.isArray(s.Action) ? s.Action : [s.Action ?? '']);

function appApiEnv(template: Template): Record<string, unknown> {
  const env: Record<string, unknown> = {};
  for (const td of Object.values(template.findResources('AWS::ECS::TaskDefinition')) as any[]) {
    for (const container of td.Properties.ContainerDefinitions ?? []) {
      for (const entry of container.Environment ?? []) env[entry.Name] = entry.Value;
    }
  }
  return env;
}

function runtimeEnv(template: Template): Record<string, unknown> {
  const runtimes = Object.values(template.findResources('AWS::BedrockAgentCore::Runtime'));
  expect(runtimes).toHaveLength(1);
  return (runtimes[0] as any).Properties.EnvironmentVariables;
}

function projectsTable(template: Template): Record<string, any> {
  const tables = Object.values(template.findResources('AWS::DynamoDB::Table'))
    .map((t: any) => t.Properties)
    .filter((p: any) => p.TableName === 'test-project-projects');
  expect(tables).toHaveLength(1);
  return tables[0];
}

describe('pushNotifications config', () => {
  const saved = { ...process.env };
  let log: jest.SpyInstance;
  let warn: jest.SpyInstance;

  beforeEach(() => {
    delete process.env[FLAG_ENV];
    for (const name of ID_ENVS) delete process.env[name];
    log = jest.spyOn(console, 'log').mockImplementation(() => undefined);
    warn = jest.spyOn(console, 'warn').mockImplementation(() => undefined);
  });
  afterEach(() => {
    process.env = { ...saved };
    log.mockRestore();
    warn.mockRestore();
  });

  it('is off by default, with no APNs ids', () => {
    expect(load().pushNotifications).toEqual({ enabled: false, apnsTeamId: '', apnsKeyId: '', apnsBundleId: '' });
  });

  it.each(['', 'false', 'yes', '1'])('treats %j as off', (value) => {
    process.env[FLAG_ENV] = value;
    expect(load().pushNotifications.enabled).toBe(false);
  });

  it.each(['true', ' TRUE '])('turns on for %j', (value) => {
    process.env[FLAG_ENV] = value;
    expect(load().pushNotifications.enabled).toBe(true);
  });

  it('reads the APNs ids from their variables, trimmed', () => {
    process.env.CDK_APNS_TEAM_ID = ' TEAM123456 ';
    process.env.CDK_APNS_KEY_ID = 'KEY1234567';
    process.env.CDK_APNS_BUNDLE_ID = 'edu.example.agentcore';
    expect(load().pushNotifications).toMatchObject({
      apnsTeamId: 'TEAM123456',
      apnsKeyId: 'KEY1234567',
      apnsBundleId: 'edu.example.agentcore',
    });
  });
});

describe('push sender in PlatformStack', () => {
  const off = synth();
  const on = synth(ON);

  function senderFunction(): Record<string, any> {
    const matches = Object.entries(on.findResources('AWS::Lambda::Function'))
      .filter(([id]) => id.includes('PushSenderLambda'))
      .map(([, r]) => (r as any).Properties);
    expect(matches).toHaveLength(1);
    return matches[0];
  }

  function senderStatements(): PolicyStatement[] {
    return Object.entries(on.findResources('AWS::IAM::Policy'))
      .filter(([id]) => id.startsWith('PushSender'))
      .flatMap(([, r]) => (r as any).Properties.PolicyDocument.Statement as PolicyStatement[]);
  }

  describe('while off', () => {
    it('synthesizes nothing and leaves the projects table without a stream', () => {
      expect(Object.keys(off.toJSON().Resources).filter((id) => /PushSender/.test(id))).toEqual([]);
      expect(projectsTable(off)).not.toHaveProperty('StreamSpecification');
    });

    it('gives app-api the flag off', () => {
      expect(appApiEnv(off).PUSH_NOTIFICATIONS_ENABLED).toBe('false');
    });
  });

  describe('while on', () => {
    it('costs a pinned set of resources', () => {
      // The secret, the log group, the function, its role and policy, the event
      // source mapping, the error alarm and the function-name parameter. The
      // stream is a property of the existing projects table.
      const before = new Set(Object.keys(off.toJSON().Resources));
      const added = Object.entries(on.toJSON().Resources)
        .filter(([id]) => !before.has(id))
        .map(([, r]) => (r as any).Type)
        .sort();
      expect(added).toEqual([
        'AWS::CloudWatch::Alarm',
        'AWS::IAM::Policy',
        'AWS::IAM::Role',
        'AWS::Lambda::EventSourceMapping',
        'AWS::Lambda::Function',
        'AWS::Logs::LogGroup',
        'AWS::SSM::Parameter',
        'AWS::SecretsManager::Secret',
      ]);
    });

    it('turns the projects table stream on, new images only', () => {
      expect(projectsTable(on).StreamSpecification).toEqual({ StreamViewType: 'NEW_IMAGE' });
    });

    it('feeds the sender inserted INBOX# rows only', () => {
      const mappings = Object.values(on.findResources('AWS::Lambda::EventSourceMapping')).map((m: any) => m.Properties);
      const mapping = mappings.find((m: any) => JSON.stringify(m.FunctionName).includes('PushSenderLambda'));
      expect(mapping).toBeDefined();
      expect(mapping.BatchSize).toBe(PUSH_SENDER_ESM.BATCH_SIZE);
      expect(mapping.MaximumRetryAttempts).toBe(PUSH_SENDER_ESM.RETRY_ATTEMPTS);
      expect(mapping.BisectBatchOnFunctionError).toBe(true);
      expect(mapping.StartingPosition).toBe('LATEST');
      const patterns = mapping.FilterCriteria.Filters.map((f: any) => JSON.parse(f.Pattern));
      expect(patterns).toEqual([
        { eventName: ['INSERT'], dynamodb: { NewImage: { PK: { S: [{ prefix: 'INBOX#' }] } } } },
      ]);
    });

    it('configures the sender with the ids and the secret, never the key', () => {
      const env = senderFunction().Environment.Variables;
      expect(env).toMatchObject({
        PUSH_NOTIFICATIONS_ENABLED: 'true',
        APNS_TEAM_ID: 'TEAM123456',
        APNS_KEY_ID: 'KEY1234567',
        APNS_BUNDLE_ID: 'edu.example.agentcore',
      });
      expect(env.APNS_SIGNING_KEY_SECRET_ARN).toBeDefined();
      const secrets = Object.values(on.findResources('AWS::SecretsManager::Secret')).map((s: any) => s.Properties);
      const key = secrets.find((s: any) => s.Name === 'test-project-apns-signing-key');
      expect(key).toBeDefined();
      expect(key).not.toHaveProperty('SecretString');
    });

    it("can't read a session row's tokens and updates only device pointers", () => {
      const statements = senderStatements();
      const onSessions = statements.filter((s) => JSON.stringify(s.Resource).includes('BFFSessionsTable'));
      const sessionActions = onSessions.flatMap(actions).sort();
      expect(sessionActions).toEqual(['dynamodb:BatchGetItem', 'dynamodb:Query', 'dynamodb:UpdateItem']);
      const pointers = onSessions.find((s) => s.Sid === 'DevicePointers')!;
      expect(pointers.Condition).toEqual({ 'ForAllValues:StringLike': { 'dynamodb:LeadingKeys': ['DEVICES#*'] } });
      const liveness = onSessions.find((s) => s.Sid === 'SessionRowLiveness')!;
      expect(liveness.Condition).toMatchObject({
        'ForAllValues:StringEquals': { 'dynamodb:Attributes': ['PK', 'SK', 'session_id', 'ttl'] },
      });
      expect(statements.flatMap(actions)).not.toContain('dynamodb:GetItem*');
    });

    it('counts daily pushes under DEVICES# with the grants it already had (hold-for-brief §4.3)', () => {
      // The PUSHDAY#<day> counter sits in the user's DEVICES# partition, so the
      // DevicePointers statement's UpdateItem already covers it: no new action,
      // no new statement, no attribute list, and nothing outside DEVICES#.
      const onSessions = senderStatements().filter((s) => JSON.stringify(s.Resource).includes('BFFSessionsTable'));
      expect(onSessions.map((s) => s.Sid).sort()).toEqual(['DevicePointers', 'SessionRowLiveness']);
      const pointers = onSessions.find((s) => s.Sid === 'DevicePointers')!;
      expect(actions(pointers).sort()).toEqual(['dynamodb:Query', 'dynamodb:UpdateItem']);
      expect(pointers.Condition).toEqual({ 'ForAllValues:StringLike': { 'dynamodb:LeadingKeys': ['DEVICES#*'] } });
      expect(actions(onSessions.find((s) => s.Sid === 'SessionRowLiveness')!)).toEqual(['dynamodb:BatchGetItem']);
    });

    it('reads only the NOTIFY_PREFS attributes from user-settings, never personal instructions', () => {
      const onSettings = senderStatements().filter((s) => JSON.stringify(s.Resource).includes('UserSettingsTable'));
      expect(onSettings).toHaveLength(1);
      const [prefs] = onSettings;
      expect(prefs.Sid).toBe('NotificationPreferences');
      expect(actions(prefs)).toEqual(['dynamodb:GetItem']);
      expect(prefs.Condition).toEqual({
        'ForAllValues:StringLike': { 'dynamodb:LeadingKeys': ['USER#*'] },
        'ForAllValues:StringEquals': { 'dynamodb:Attributes': NOTIFY_PREFS_ATTRIBUTES },
        StringEqualsIfExists: { 'dynamodb:Select': 'SPECIFIC_ATTRIBUTES' },
      });
      expect(senderFunction().Environment.Variables.DYNAMODB_USER_SETTINGS_TABLE_NAME).toBeDefined();
    });

    it('lists the same attributes the repository projects', () => {
      const source = fs.readFileSync(
        path.join(__dirname, '..', '..', 'backend', 'src', 'apis', 'shared', 'notification_prefs', 'repository.py'),
        'utf8',
      );
      const tuple = /^ATTRIBUTES = \(([^)]*)\)/m.exec(source);
      expect(tuple).not.toBeNull();
      const names = [...tuple![1].matchAll(/"([A-Za-z]+)"/g)].map((m) => m[1]);
      expect(['PK', 'SK', ...names]).toEqual(NOTIFY_PREFS_ATTRIBUTES);
    });

    it('gives app-api the flag and the ids, and the Runtime nothing', () => {
      const env = appApiEnv(on);
      expect(env).toMatchObject({
        PUSH_NOTIFICATIONS_ENABLED: 'true',
        APNS_TEAM_ID: 'TEAM123456',
        APNS_KEY_ID: 'KEY1234567',
        APNS_BUNDLE_ID: 'edu.example.agentcore',
      });
      expect(env).not.toHaveProperty('APNS_SIGNING_KEY_SECRET_ARN');
      const runtime = runtimeEnv(on);
      for (const name of ['PUSH_NOTIFICATIONS_ENABLED', 'APNS_TEAM_ID', 'APNS_KEY_ID', 'APNS_BUNDLE_ID']) {
        expect(runtime).not.toHaveProperty(name);
      }
    });

    it('publishes the function name for the deploy script', () => {
      const params = Object.values(on.findResources('AWS::SSM::Parameter')).map((p: any) => p.Properties.Name);
      expect(params).toContain('/test-project/push-sender/function-name');
    });
  });

  it('ships a bootstrap image whose handler is at the real module path', () => {
    expect(fs.readFileSync(path.join(BOOTSTRAP_DIR, 'Dockerfile'), 'utf8')).toContain('handler.lambda_handler');
    expect(fs.readFileSync(path.join(BOOTSTRAP_DIR, 'handler.py'), 'utf8')).toContain('def lambda_handler');
  });
});
