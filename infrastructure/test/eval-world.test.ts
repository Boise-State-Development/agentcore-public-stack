/**
 * Eval world (docs/specs/personal-assistants.md §14, PA.8): a synthetic MCP server for
 * simulated users and evals. Test infrastructure, so it must cost nothing while off and stay
 * small, least-privileged and token-gated while on.
 */
import * as cdk from 'aws-cdk-lib';
import { Template, Match } from 'aws-cdk-lib/assertions';
import { PlatformStack } from '../lib/platform-stack';
import { AppConfig } from '../lib/config';
import { createMockConfig, mockSsmContext, MOCK_ACCOUNT, MOCK_REGION } from './helpers/mock-config';
import { withPoliciesListed } from './helpers/role-policies';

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

/**
 * The world: table, log group, function, role, default policy, URL, and its public-invoke
 * permission(s). The simulator: function, log group, role, default policy, rule, and the
 * rule's invoke permission.
 */
const ADDED_WHILE_ON = 14;

const count = (t: Template) => Object.keys(t.toJSON().Resources).length;

function worldFunction(template: Template): any {
  const fns = Object.values(template.findResources('AWS::Lambda::Function')) as any[];
  return fns.find((f) => f.Properties.Environment?.Variables?.EVAL_WORLD_ENABLED === 'true');
}

function simulatorFunction(template: Template): any {
  const fns = Object.values(template.findResources('AWS::Lambda::Function')) as any[];
  return fns.find((f) => f.Properties.Handler === 'simulator.handler');
}

function policiesOf(template: Template, fn: any): any[] {
  const roleRef = fn.Properties.Role['Fn::GetAtt'][0];
  const policies = Object.values(template.findResources('AWS::IAM::Policy')) as any[];
  return policies.filter((p) => (p.Properties.Roles ?? []).some((r: any) => r.Ref === roleRef));
}

describe('Eval world in PlatformStack', () => {
  const off = synth();
  const on = synth({ evalWorld: { enabled: true } });
  const cert = 'arn:aws:acm:us-east-1:123456789012:certificate/test';
  const onWithDomain = synth({
    evalWorld: { enabled: true },
    domainName: 'app.example.com',
    infrastructureHostedZoneDomain: 'example.com',
    certificateArn: cert,
    frontend: { cloudFrontPriceClass: 'PriceClass_100', certificateArn: cert },
    artifacts: { shareInboxEnabled: false, retentionDays: 90, extraFrameAncestors: [], certificateArn: cert },
    mcpSandbox: { extraFrameAncestors: [], certificateArn: cert },
  });

  it('adds nothing while off', () => {
    expect(worldFunction(off)).toBeUndefined();
    expect(Object.keys(off.findResources('AWS::DynamoDB::Table')).some((k) => k.includes('EvalWorld'))).toBe(false);
  });

  it('adds exactly its own resources while on', () => {
    // PlatformStack sits near CloudFormation's 500: growing this is a deliberate change.
    expect(count(on) - count(off)).toBe(ADDED_WHILE_ON);
    expect(simulatorFunction(off)).toBeUndefined();
  });

  it('reaches the world only through a token the handler checks', () => {
    on.hasResourceProperties('AWS::Lambda::Url', { AuthType: 'NONE', InvokeMode: 'BUFFERED' });
    const env = worldFunction(on).Properties.Environment.Variables;
    expect(Object.keys(env).sort()).toEqual([
      'EVAL_WORLD_CLIENT_IDS',
      'EVAL_WORLD_ENABLED',
      'EVAL_WORLD_TABLE_NAME',
      'EVAL_WORLD_TOKEN_ISSUER',
    ]);
    expect(env.EVAL_WORLD_TOKEN_ISSUER).toBeDefined();
    expect(env.EVAL_WORLD_CLIENT_IDS).toBeDefined();
  });

  it('grants the function its own table and nothing else', () => {
    const fn = worldFunction(on);
    const roleRef = fn.Properties.Role['Fn::GetAtt'][0];
    const policies = Object.values(on.findResources('AWS::IAM::Policy')) as any[];
    const mine = policies.filter((p) => (p.Properties.Roles ?? []).some((r: any) => r.Ref === roleRef));
    expect(mine).toHaveLength(1);
    const statements = mine[0].Properties.PolicyDocument.Statement as any[];
    for (const s of statements) {
      const actions = ([] as string[]).concat(s.Action);
      expect(actions.every((a) => a.startsWith('dynamodb:'))).toBe(true);
    }
  });

  it('expires the call log with a TTL', () => {
    on.hasResourceProperties('AWS::DynamoDB::Table', {
      TableName: Match.stringLikeRegexp('eval-world'),
      TimeToLiveSpecification: { AttributeName: 'ttl', Enabled: true },
      BillingMode: 'PAY_PER_REQUEST',
    });
  });

  it('ships the handler without its tests', () => {
    expect(worldFunction(on).Properties.Handler).toBe('handler.handler');
    expect(worldFunction(on).Properties.Runtime).toBe('python3.13');
  });

  it('runs the simulator three times a day, once each time', () => {
    on.hasResourceProperties('AWS::Events::Rule', {
      ScheduleExpression: 'cron(30 1,15,20 * * ? *)',
      Targets: [Match.objectLike({ RetryPolicy: { MaximumRetryAttempts: 0 } })],
    });
    expect(simulatorFunction(on).Properties.Runtime).toBe('python3.13');
  });

  it('signs the simulated users in where the SPA serves app-api', () => {
    const env = simulatorFunction(onWithDomain).Properties.Environment.Variables;
    expect(Object.keys(env).sort()).toEqual(['EVAL_SIM_APP_URL', 'EVAL_SIM_PARAMETER_PREFIX', 'EVAL_WORLD_TABLE_NAME']);
    expect(env.EVAL_SIM_APP_URL).toBe('https://app.example.com/api');
    // No domain, no app to sign in to: the function is there (the count is fixed) and idle.
    expect(simulatorFunction(on).Properties.Environment.Variables.EVAL_SIM_APP_URL).toBe('');
  });

  it("grants the simulator the world's table and the simulated users' credentials only", () => {
    const mine = policiesOf(on, simulatorFunction(on));
    expect(mine).toHaveLength(1);
    const statements = mine[0].Properties.PolicyDocument.Statement as any[];
    const ssm = statements.filter((s) => ([] as string[]).concat(s.Action).some((a) => a.startsWith('ssm:')));
    expect(ssm).toHaveLength(1);
    expect(ssm[0].Action).toBe('ssm:GetParameter');
    expect(JSON.stringify(ssm[0].Resource)).toContain('/pa8-*/credentials');
    for (const s of statements.filter((x) => !ssm.includes(x))) {
      expect(([] as string[]).concat(s.Action).every((a) => a.startsWith('dynamodb:'))).toBe(true);
    }
  });
});
