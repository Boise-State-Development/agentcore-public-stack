/**
 * Shared Projects storage and wiring (docs/specs/shared-projects.md §3.1, PR-1.1).
 *
 * The runtime's grant is read + update only. Project rows are created and
 * deleted by app-api's CRUD surface; the invocation path resolves membership,
 * back-fills a member's userId and bumps COST# rollups.
 */
import * as fs from 'fs';
import * as path from 'path';
import * as cdk from 'aws-cdk-lib';
import { Template, Match } from 'aws-cdk-lib/assertions';
import { PlatformStack } from '../lib/platform-stack';
import { ProjectsConstruct } from '../lib/constructs/data/projects-construct';
import { createMockConfig, mockSsmContext, MOCK_ACCOUNT, MOCK_PREFIX, MOCK_REGION } from './helpers/mock-config';
import { withPoliciesListed } from './helpers/role-policies';

describe('ProjectsConstruct', () => {
  const config = createMockConfig();
  let t: Template;

  beforeAll(() => {
    const stack = new cdk.Stack(new cdk.App(), 'TestStack', {
      env: { account: MOCK_ACCOUNT, region: MOCK_REGION },
    });
    new ProjectsConstruct(stack, 'Projects', { config });
    t = withPoliciesListed(Template.fromStack(stack));
  });

  it('names the table `${projectPrefix}-projects` with PK/SK string keys', () => {
    t.hasResourceProperties('AWS::DynamoDB::Table', {
      TableName: `${config.projectPrefix}-projects`,
      KeySchema: [
        { AttributeName: 'PK', KeyType: 'HASH' },
        { AttributeName: 'SK', KeyType: 'RANGE' },
      ],
      BillingMode: 'PAY_PER_REQUEST',
    });
  });

  it('carries OwnerIndex and MemberIndex, created with the table', () => {
    const tables = t.findResources('AWS::DynamoDB::Table');
    const [table] = Object.values(tables);
    const indexes = (table as any).Properties.GlobalSecondaryIndexes.map((g: any) => ({
      name: g.IndexName,
      keys: g.KeySchema.map((k: any) => k.AttributeName),
      projection: g.Projection.ProjectionType,
    }));
    expect(indexes).toEqual([
      { name: 'OwnerIndex', keys: ['GSI1PK', 'GSI1SK'], projection: 'ALL' },
      { name: 'MemberIndex', keys: ['GSI2PK', 'GSI2SK'], projection: 'ALL' },
    ]);
  });

  it('expires notification rows on `ttl` and keeps point-in-time recovery', () => {
    t.hasResourceProperties('AWS::DynamoDB::Table', {
      TableName: `${config.projectPrefix}-projects`,
      TimeToLiveSpecification: { AttributeName: 'ttl', Enabled: true },
      PointInTimeRecoverySpecification: { PointInTimeRecoveryEnabled: true },
    });
  });
});

/**
 * Both compute roles are past the inline-policy size limit, so CDK spills newer
 * statements into an `OverflowPolicy` managed policy. Search both kinds.
 */
function findStatement(template: Template, sid: string): any {
  return ['AWS::IAM::Policy', 'AWS::IAM::ManagedPolicy']
    .flatMap((type) => Object.values(template.findResources(type)))
    .flatMap((p: any) => p.Properties.PolicyDocument.Statement)
    .find((s: any) => s.Sid === sid);
}

describe('Shared Projects compute wiring', () => {
  let template: Template;
  let runtimeEnv: Record<string, unknown>;

  beforeAll(() => {
    const config = createMockConfig({ projects: { enabled: true } });
    const app = new cdk.App();
    mockSsmContext(app, config);
    const stack = new PlatformStack(app, 'TestPlatformStack', {
      config,
      env: { account: MOCK_ACCOUNT, region: MOCK_REGION },
    });
    stack.wireCompute();
    template = withPoliciesListed(Template.fromStack(stack));
    const runtimes = template.findResources('AWS::BedrockAgentCore::Runtime');
    runtimeEnv = (Object.values(runtimes)[0] as any).Properties.EnvironmentVariables;
  });

  it('gives the Runtime the kill switch, and derives the table name rather than sending it', () => {
    expect(runtimeEnv.PROJECTS_ENABLED).toBe('true');
    // The inference-api rebuilds `{prefix}-projects` from PROJECT_PREFIX
    // (backend/src/apis/shared/config/derived_environment.json, held to the
    // template by runtime-derived-environment-manifest.test.ts).
    expect(runtimeEnv).not.toHaveProperty('DYNAMODB_PROJECTS_TABLE_NAME');
    const manifest = JSON.parse(fs.readFileSync(
      path.resolve(__dirname, '../../backend/src/apis/shared/config/derived_environment.json'), 'utf8',
    )) as { variables: Array<{ name: string; suffix: string }> };
    expect(manifest.variables).toContainEqual(expect.objectContaining({ name: 'DYNAMODB_PROJECTS_TABLE_NAME', suffix: 'projects' }));
  });

  it('gives the Runtime the content-lint settings packed into one variable, in MEMORY_ARN\'s slot', () => {
    // Shared Projects 2.7: the Runtime is at 49 of 50 variables, so the lint's
    // two settings travel as one JSON value, and MEMORY_ARN (only ever logged at
    // startup; AGENTCORE_MEMORY_ID is what code reads) was retired to make room.
    expect(JSON.parse(runtimeEnv.MEMORY_LINT as string)).toEqual({ mode: 'warn' });
    expect(runtimeEnv).not.toHaveProperty('MEMORY_ARN');
    expect(runtimeEnv).not.toHaveProperty('MEMORY_LINT_MODE');
    // No patterns, no parameter: a deployment without them adds no resource.
    const params = Object.values(template.findResources('AWS::SSM::Parameter')).map((p: any) => p.Properties.Name);
    expect(params).not.toContain(`/${MOCK_PREFIX}/memory/sensitive-patterns`);
  });

  it('no longer sets the OAuth variables nothing on the Runtime reads', () => {
    // Retired to make room: no Python has read either since OAuth tokens moved
    // to the AgentCore Identity vault (1.0.0-beta.23). The KMS key and secret
    // grants stay; only the env entries were dead.
    expect(runtimeEnv).not.toHaveProperty('OAUTH_TOKEN_ENCRYPTION_KEY_ARN');
    expect(runtimeEnv).not.toHaveProperty('OAUTH_CLIENT_SECRETS_ARN');
  });

  it('expires archived memory items on `ttl` in the memory-spaces table (2.5a-2)', () => {
    const tables = Object.values(template.findResources('AWS::DynamoDB::Table')) as any[];
    const memory = tables.find((r) => String(JSON.stringify(r.Properties.TableName)).includes('memory-spaces'));
    expect(memory.Properties.TimeToLiveSpecification).toEqual({ AttributeName: 'ttl', Enabled: true });
  });

  it('grants the Runtime read + update on the table and its indexes, never put or delete', () => {
    const statement = findStatement(template, 'ProjectsTableReadUpdate');

    expect(statement).toBeDefined();
    expect([...statement.Action].sort()).toEqual([
      'dynamodb:BatchGetItem',
      'dynamodb:GetItem',
      'dynamodb:Query',
      'dynamodb:UpdateItem',
    ]);
    // One `<tableArn>*` entry: IAM matches it against the table and its
    // `/index/*` (dynamodb-table-grants.test.ts holds it to this one table).
    expect(statement.Resource).toEqual({
      'Fn::Join': ['', [{ 'Fn::GetAtt': [expect.stringMatching(/^ProjectsProjectsTable/), 'Arn'] }, '*']],
    });
  });

  it('lets the Runtime put notification rows on the projects table and nothing else (2.5a)', () => {
    const statement = findStatement(template, 'ProjectsInboxWrite');
    expect([...statement.Action].sort()).toEqual(['dynamodb:BatchWriteItem', 'dynamodb:PutItem']);
    expect(statement.Condition).toEqual({
      'ForAllValues:StringLike': { 'dynamodb:LeadingKeys': ['INBOX#*'] },
    });
    expect(JSON.stringify(statement.Resource)).not.toContain('/index/');
  });

  it('lets the Runtime read one share row and its snapshot body, nothing else (2.5c)', () => {
    const table = findStatement(template, 'SharedConversationsTableRead');
    expect(table.Action).toEqual('dynamodb:GetItem');
    expect(JSON.stringify(table.Resource)).not.toContain('/index/');

    const body = findStatement(template, 'SharedConversationsBodyRead');
    expect(body.Action).toEqual('s3:GetObject');
    expect(JSON.stringify(body.Resource)).toContain('/shares/*');
  });

  it('gives app-api the table name, the flag and full CRUD on the table', () => {
    template.hasResourceProperties('AWS::ECS::TaskDefinition', {
      ContainerDefinitions: Match.arrayWith([
        Match.objectLike({
          Environment: Match.arrayWith([
            { Name: 'PROJECTS_ENABLED', Value: 'true' },
            Match.objectLike({ Name: 'DYNAMODB_PROJECTS_TABLE_NAME' }),
          ]),
        }),
      ]),
    });
    // The projects table is one of the tables app-api's prefix-scoped grant
    // covers; dynamodb-table-grants.test.ts evaluates it against every table.
    const statement = findStatement(template, 'DeploymentTablesReadWrite');
    expect(statement.Action).toEqual(
      expect.arrayContaining(['dynamodb:PutItem', 'dynamodb:DeleteItem', 'dynamodb:Query']),
    );
    expect(statement.Resource).toBe(
      `arn:aws:dynamodb:${MOCK_REGION}:${MOCK_ACCOUNT}:table/${MOCK_PREFIX}-*`,
    );
  });
});
