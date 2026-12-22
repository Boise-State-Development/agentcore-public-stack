/**
 * Standing threads flag (docs/specs/chief-of-staff-thread.md §12, PR ST.1). Pinned:
 *   - CDK_STANDING_THREADS_ENABLED is opt-in while in development: unset, '' and
 *     junk are off; only 'true' (any case) turns it on, and the variable beats
 *     a cdk.json context;
 *   - it is true only while the quiet watcher is (`standingThreadsOn`);
 *   - app-api and the scheduled-runs worker get STANDING_THREADS_ENABLED; the
 *     dispatcher doesn't read it and doesn't get it;
 *   - the AgentCore Runtime never gets it: it acts only on rows the flagged
 *     writers create, so the flag spends none of the V2 environment budget;
 *   - the worker gets HANDOFFS_ENABLED, true only while standing threads and
 *     handoffs are both on: task cards (§9) are built from handoffs (ST.8).
 */
import * as cdk from 'aws-cdk-lib';
import { Template } from 'aws-cdk-lib/assertions';

import { AppConfig, loadConfig, standingThreadsOn } from '../lib/config';
import { PlatformStack } from '../lib/platform-stack';
import { createMockConfig, mockSsmContext, MOCK_ACCOUNT, MOCK_REGION } from './helpers/mock-config';

const FLAG_ENV = 'CDK_STANDING_THREADS_ENABLED';
const PARENT_ENV = 'CDK_PROACTIVE_RUNS_ENABLED';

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

function synth(enabled: boolean, standingThreadsEnabled: boolean, handoffsEnabled = false): Template {
  const config = createMockConfig({
    scheduledRuns: { enabled: true },
    proactiveRuns: { enabled, watchTriageEnabled: false, standingThreadsEnabled },
    ...(handoffsEnabled ? { handoffs: { enabled: true, briefEnabled: false, suggestionsEnabled: false } } : {}),
  });
  const app = new cdk.App();
  mockSsmContext(app, config);
  const stack = new PlatformStack(app, 'TestPlatformStack', {
    config,
    env: { account: MOCK_ACCOUNT, region: MOCK_REGION },
  });
  stack.wireCompute();
  return Template.fromStack(stack);
}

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

function lambdaEnvironment(template: Template, idFragment: string): Record<string, unknown> {
  const matches = Object.entries(template.findResources('AWS::Lambda::Function'))
    .filter(([id]) => id.includes(idFragment))
    .map(([, r]) => r.Properties?.Environment?.Variables ?? {});
  expect(matches).toHaveLength(1);
  return matches[0];
}

describe('standingThreads config', () => {
  const saved = { ...process.env };
  let log: jest.SpyInstance;
  let warn: jest.SpyInstance;

  beforeEach(() => {
    delete process.env[FLAG_ENV];
    delete process.env[PARENT_ENV];
    log = jest.spyOn(console, 'log').mockImplementation(() => undefined);
    warn = jest.spyOn(console, 'warn').mockImplementation(() => undefined);
  });
  afterEach(() => {
    process.env = { ...saved };
    log.mockRestore();
    warn.mockRestore();
  });

  it('is off by default', () => {
    expect(load().proactiveRuns.standingThreadsEnabled).toBe(false);
  });

  it.each(['', 'false', 'yes', '1'])('treats %j as off', (value) => {
    process.env[FLAG_ENV] = value;
    expect(load().proactiveRuns.standingThreadsEnabled).toBe(false);
  });

  it.each(['true', ' TRUE '])('turns on for %j', (value) => {
    process.env[FLAG_ENV] = value;
    expect(load().proactiveRuns.standingThreadsEnabled).toBe(true);
  });

  it('falls back to context, and the variable beats it', () => {
    expect(load({ proactiveRuns: { standingThreadsEnabled: true } }).proactiveRuns.standingThreadsEnabled).toBe(true);
    process.env[FLAG_ENV] = 'false';
    expect(load({ proactiveRuns: { standingThreadsEnabled: true } }).proactiveRuns.standingThreadsEnabled).toBe(false);
  });

  it('is on only while the quiet watcher is', () => {
    process.env[FLAG_ENV] = 'true';
    expect(standingThreadsOn(load())).toBe(false);
    process.env[PARENT_ENV] = 'true';
    expect(standingThreadsOn(load())).toBe(true);
  });
});

describe('standing threads wiring', () => {
  let off: Template;
  let parentOnly: Template;
  let onWithoutParent: Template;
  let on: Template;
  beforeAll(() => {
    off = synth(false, false);
    parentOnly = synth(true, false);
    onWithoutParent = synth(false, true);
    on = synth(true, true);
  });

  it('sets the flag on the worker and app-api, true only while both are on', () => {
    for (const [template, expected] of [
      [off, 'false'],
      [parentOnly, 'false'],
      [onWithoutParent, 'false'],
      [on, 'true'],
    ] as const) {
      expect(lambdaEnvironment(template, 'ScheduledRunsWorkerLambda').STANDING_THREADS_ENABLED).toBe(expected);
      expect(appApiEnv(template).STANDING_THREADS_ENABLED).toBe(expected);
    }
  });

  it('gives the worker HANDOFFS_ENABLED only while standing threads and handoffs are both on', () => {
    const withHandoffs = synth(true, true, true);
    const handoffsOnly = synth(true, false, true);
    expect(lambdaEnvironment(withHandoffs, 'ScheduledRunsWorkerLambda').HANDOFFS_ENABLED).toBe('true');
    expect(lambdaEnvironment(handoffsOnly, 'ScheduledRunsWorkerLambda').HANDOFFS_ENABLED).toBe('false');
    expect(lambdaEnvironment(on, 'ScheduledRunsWorkerLambda').HANDOFFS_ENABLED).toBe('false');
    expect(lambdaEnvironment(withHandoffs, 'ScheduledRunsDispatcherLambda')).not.toHaveProperty('HANDOFFS_ENABLED');
  });

  it('leaves the dispatcher and the AgentCore Runtime without it', () => {
    expect(lambdaEnvironment(on, 'ScheduledRunsDispatcherLambda')).not.toHaveProperty('STANDING_THREADS_ENABLED');
    expect(runtimeEnv(on)).not.toHaveProperty('STANDING_THREADS_ENABLED');
    expect(runtimeEnv(off)).not.toHaveProperty('STANDING_THREADS_ENABLED');
  });
});
