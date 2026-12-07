/**
 * Personal assistants flag (docs/specs/personal-assistants.md §11, PR PA.1). Pinned:
 *   - CDK_PERSONAL_ASSISTANTS_ENABLED is opt-in while in development: unset, ''
 *     and junk are off; only 'true' (any case) turns it on, and the variable
 *     beats a cdk.json context;
 *   - it is true only while standing threads are (`personalAssistantsOn`), and
 *     so only while the quiet watcher is;
 *   - app-api gets PERSONAL_ASSISTANTS_ENABLED; in PA.1 nothing else does: the
 *     scheduled-runs worker gets it with PA.2, and the AgentCore Runtime never
 *     does, so the flag spends none of the V2 environment budget.
 */
import * as cdk from 'aws-cdk-lib';
import { Template } from 'aws-cdk-lib/assertions';

import { AppConfig, loadConfig, personalAssistantsOn } from '../lib/config';
import { buildAppApiEnvironment, AppApiSsmParams } from '../lib/constructs/app-api/app-api-environment';
import { PlatformStack } from '../lib/platform-stack';
import { createMockConfig, mockSsmContext, MOCK_ACCOUNT, MOCK_REGION } from './helpers/mock-config';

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

describe('personal assistants wiring', () => {
  let template: Template;

  beforeAll(() => {
    const config = mockConfig(true, true, true);
    const app = new cdk.App();
    mockSsmContext(app, config);
    const stack = new PlatformStack(app, 'TestPlatformStack', {
      config,
      env: { account: MOCK_ACCOUNT, region: MOCK_REGION },
    });
    stack.wireCompute();
    template = Template.fromStack(stack);
  });

  it('never reaches the AgentCore Runtime', () => {
    const runtimes = Object.values(template.findResources('AWS::BedrockAgentCore::Runtime'));
    expect(runtimes).toHaveLength(1);
    expect((runtimes[0] as any).Properties.EnvironmentVariables).not.toHaveProperty('PERSONAL_ASSISTANTS_ENABLED');
  });

  it('reaches no Lambda in PA.1', () => {
    for (const fn of Object.values(template.findResources('AWS::Lambda::Function')) as any[]) {
      expect(fn.Properties?.Environment?.Variables ?? {}).not.toHaveProperty('PERSONAL_ASSISTANTS_ENABLED');
    }
  });
});
