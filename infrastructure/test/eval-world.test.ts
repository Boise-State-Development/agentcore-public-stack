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

function synth(overrides: Partial<AppConfig> = {}): Template {
  const config = createMockConfig(overrides);
  const app = new cdk.App();
  mockSsmContext(app, config);
  const stack = new PlatformStack(app, 'TestPlatformStack', {
    config,
    env: { account: MOCK_ACCOUNT, region: MOCK_REGION },
  });
  stack.wireCompute();
  return Template.fromStack(stack);
}

/** Table, log group, function, role, default policy, URL, and its public-invoke permission(s). */
const ADDED_WHILE_ON = 8;

const count = (t: Template) => Object.keys(t.toJSON().Resources).length;

function worldFunction(template: Template): any {
  const fns = Object.values(template.findResources('AWS::Lambda::Function')) as any[];
  return fns.find((f) => f.Properties.Environment?.Variables?.EVAL_WORLD_ENABLED === 'true');
}

describe('Eval world in PlatformStack', () => {
  const off = synth();
  const on = synth({ evalWorld: { enabled: true } });

  it('adds nothing while off', () => {
    expect(worldFunction(off)).toBeUndefined();
    expect(Object.keys(off.findResources('AWS::DynamoDB::Table')).some((k) => k.includes('EvalWorld'))).toBe(false);
  });

  it('adds exactly its own resources while on', () => {
    // Table, log group, function, its role and default policy, the URL and its
    // public-invoke permission(s). PlatformStack sits near CloudFormation's 500:
    // growing this is a deliberate change.
    expect(count(on) - count(off)).toBe(ADDED_WHILE_ON);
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
});
