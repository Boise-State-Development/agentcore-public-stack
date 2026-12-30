/**
 * Personal assistants flag (docs/specs/personal-assistants.md §11, PR PA.1). Pinned:
 *   - CDK_PERSONAL_ASSISTANTS_ENABLED is opt-in while in development: unset, ''
 *     and junk are off; only 'true' (any case) turns it on, and the variable
 *     beats a cdk.json context;
 *   - it is true only while standing threads are (`personalAssistantsOn`), and
 *     so only while the quiet watcher is;
 *   - app-api gets PERSONAL_ASSISTANTS_ENABLED, and from PA.2 the scheduled-runs
 *     worker does too, with the assistants and agent-templates table names and an
 *     item-level grant on both, only while on (version adoption, §4.3). No other
 *     Lambda gets it, and the AgentCore Runtime never does, so the flag spends
 *     none of the V2 environment budget.
 */
import * as cdk from 'aws-cdk-lib';
import { Template } from 'aws-cdk-lib/assertions';

import { AppConfig, loadConfig, personalAssistantsOn } from '../lib/config';
import { buildAppApiEnvironment, AppApiSsmParams } from '../lib/constructs/app-api/app-api-environment';
import { PlatformStack } from '../lib/platform-stack';
import { createMockConfig, mockSsmContext, MOCK_ACCOUNT, MOCK_REGION } from './helpers/mock-config';
import { withPoliciesListed } from './helpers/role-policies';

const FLAG_ENV = 'CDK_PERSONAL_ASSISTANTS_ENABLED';
const PARENT_ENVS = ['CDK_PROACTIVE_RUNS_ENABLED', 'CDK_STANDING_THREADS_ENABLED'];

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

function load(ctx: Record<string, unknown> = {}): AppConfig {
  const app = new cdk.App();
  for (const [k, v] of Object.entries({ ...BASE, ...ctx })) app.node.setContext(k, v);
  return loadConfig(app);
}

function stubParams(): AppApiSsmParams {
  return {} as AppApiSsmParams;
}

function mockConfig(proactive: boolean, threads: boolean, assistants: boolean): AppConfig {
  return createMockConfig({
    scheduledRuns: { enabled: true },
    proactiveRuns: { enabled: proactive, watchTriageEnabled: false, standingThreadsEnabled: threads },
    personalAssistants: { enabled: assistants },
  });
}

describe('personalAssistants config', () => {
  const saved = { ...process.env };
  let log: jest.SpyInstance;
  let warn: jest.SpyInstance;

  beforeEach(() => {
    delete process.env[FLAG_ENV];
    for (const name of PARENT_ENVS) delete process.env[name];
    log = jest.spyOn(console, 'log').mockImplementation(() => undefined);
    warn = jest.spyOn(console, 'warn').mockImplementation(() => undefined);
  });
  afterEach(() => {
    process.env = { ...saved };
    log.mockRestore();
    warn.mockRestore();
  });

  it('is off by default', () => {
    expect(load().personalAssistants.enabled).toBe(false);
  });

  it.each(['', 'false', 'yes', '1'])('treats %j as off', (value) => {
    process.env[FLAG_ENV] = value;
    expect(load().personalAssistants.enabled).toBe(false);
  });

  it.each(['true', ' TRUE '])('turns on for %j', (value) => {
    process.env[FLAG_ENV] = value;
    expect(load().personalAssistants.enabled).toBe(true);
  });

  it('falls back to context, and the variable beats it', () => {
    expect(load({ personalAssistants: { enabled: true } }).personalAssistants.enabled).toBe(true);
    process.env[FLAG_ENV] = 'false';
    expect(load({ personalAssistants: { enabled: true } }).personalAssistants.enabled).toBe(false);
  });

  it('is on only while standing threads and the quiet watcher are', () => {
    process.env[FLAG_ENV] = 'true';
    expect(personalAssistantsOn(load())).toBe(false);
    process.env.CDK_PROACTIVE_RUNS_ENABLED = 'true';
    expect(personalAssistantsOn(load())).toBe(false);
    process.env.CDK_STANDING_THREADS_ENABLED = 'true';
    expect(personalAssistantsOn(load())).toBe(true);
  });
});

describe('personal assistants app-api environment', () => {
  it.each([
    [false, false, false, 'false'],
    [true, true, false, 'false'],
    [true, false, true, 'false'],
    [false, true, true, 'false'],
    [true, true, true, 'true'],
  ])('proactive=%s threads=%s assistants=%s writes %s', (proactive, threads, assistants, expected) => {
    const env = buildAppApiEnvironment(mockConfig(proactive, threads, assistants), stubParams());
    expect(env.PERSONAL_ASSISTANTS_ENABLED).toBe(expected);
  });
});

function synth(config: AppConfig): Template {
  const app = new cdk.App();
  mockSsmContext(app, config);
  const stack = new PlatformStack(app, 'TestPlatformStack', {
    config,
    env: { account: MOCK_ACCOUNT, region: MOCK_REGION },
  });
  stack.wireCompute();
  return withPoliciesListed(Template.fromStack(stack));
}

function lambdaVariables(template: Template): Record<string, string>[] {
  return (Object.values(template.findResources('AWS::Lambda::Function')) as any[]).map(
    (fn) => fn.Properties?.Environment?.Variables ?? {},
  );
}

function workerVariables(template: Template): Record<string, any> {
  // The worker is the one function carrying the worker-only failure budget.
  const workers = lambdaVariables(template).filter((v) => 'SCHEDULED_RUNS_MAX_FAILURES' in v);
  expect(workers).toHaveLength(1);
  return workers[0];
}

function adoptionStatements(template: Template): any[] {
  const statements: any[] = [];
  for (const policy of Object.values(template.findResources('AWS::IAM::Policy')) as any[]) {
    for (const statement of policy.Properties?.PolicyDocument?.Statement ?? []) {
      if (statement.Sid === 'PersonalAssistantAdoption') statements.push(statement);
    }
  }
  return statements;
}

describe('personal assistants wiring', () => {
  let on: Template;
  let off: Template;

  beforeAll(() => {
    on = synth(mockConfig(true, true, true));
    off = synth(mockConfig(true, true, false));
  });

  it('never reaches the AgentCore Runtime', () => {
    const runtimes = Object.values(on.findResources('AWS::BedrockAgentCore::Runtime'));
    expect(runtimes).toHaveLength(1);
    expect((runtimes[0] as any).Properties.EnvironmentVariables).not.toHaveProperty('PERSONAL_ASSISTANTS_ENABLED');
  });

  it('reaches the scheduled-runs worker, and no other Lambda', () => {
    const worker = workerVariables(on);
    expect(worker.PERSONAL_ASSISTANTS_ENABLED).toBe('true');
    expect(worker).toHaveProperty('DYNAMODB_ASSISTANTS_TABLE_NAME');
    expect(worker).toHaveProperty('DYNAMODB_AGENT_TEMPLATES_TABLE_NAME');
    const others = lambdaVariables(on).filter((v) => !('SCHEDULED_RUNS_MAX_FAILURES' in v));
    for (const variables of others) {
      expect(variables).not.toHaveProperty('PERSONAL_ASSISTANTS_ENABLED');
    }
  });

  it('grants the worker item reads and updates on both tables only while on', () => {
    const statements = adoptionStatements(on);
    expect(statements).toHaveLength(1);
    expect(statements[0].Action).toEqual(['dynamodb:GetItem', 'dynamodb:UpdateItem']);
    expect(statements[0].Resource).toHaveLength(2);
    expect(adoptionStatements(off)).toHaveLength(0);
  });

  it('writes false and no table names to the worker while off', () => {
    const worker = workerVariables(off);
    expect(worker.PERSONAL_ASSISTANTS_ENABLED).toBe('false');
    expect(worker).not.toHaveProperty('DYNAMODB_ASSISTANTS_TABLE_NAME');
    expect(worker).not.toHaveProperty('DYNAMODB_AGENT_TEMPLATES_TABLE_NAME');
  });
});
