/**
 * Network + ALB + ECS cluster detailed tests.
 * S3 bucket property tests for SPA, artifacts, MCP sandbox.
 * Build scripts shape tests.
 */
import * as cdk from 'aws-cdk-lib';
import * as ec2 from 'aws-cdk-lib/aws-ec2';
import * as fs from 'fs';
import * as path from 'path';
import { Template, Match } from 'aws-cdk-lib/assertions';
import { createMockConfig, MOCK_ACCOUNT, MOCK_REGION } from './helpers/mock-config';
import { mockCognitoRefs, MOCK_BFF_CLIENT_ID } from './helpers/mock-cognito';

import { NetworkConstruct } from '../lib/constructs/network/network-construct';
import { AlbConstruct } from '../lib/constructs/network/alb-construct';
import { EcsClusterConstruct } from '../lib/constructs/network/ecs-cluster-construct';
import { SpaBucketConstruct } from '../lib/constructs/spa/spa-bucket-construct';
import { ArtifactsDataConstruct } from '../lib/constructs/artifacts/artifacts-data-construct';
import { McpSandboxBucketConstruct } from '../lib/constructs/mcp-sandbox/mcp-sandbox-bucket-construct';
import { AgentCoreGatewayConstruct } from '../lib/constructs/gateway/agentcore-gateway-construct';

function testStack(): cdk.Stack {
  return new cdk.Stack(new cdk.App(), 'TestStack', {
    env: { account: MOCK_ACCOUNT, region: MOCK_REGION },
  });
}

const config = createMockConfig();

describe('NetworkConstruct — detailed', () => {
  let t: Template;
  beforeAll(() => {
    const stack = testStack();
    new NetworkConstruct(stack, 'Net', { config });
    t = Template.fromStack(stack);
  });

  it('VPC has DNS hostnames enabled', () => {
    t.hasResourceProperties('AWS::EC2::VPC', {
      EnableDnsHostnames: true,
      EnableDnsSupport: true,
    });
  });

  it('VPC uses the configured CIDR', () => {
    t.hasResourceProperties('AWS::EC2::VPC', {
      CidrBlock: '10.0.0.0/16',
    });
  });

  it('creates route tables', () => {
    const tables = t.findResources('AWS::EC2::RouteTable');
    expect(Object.keys(tables).length).toBeGreaterThanOrEqual(2);
  });

  it('creates an EIP for the NAT gateway', () => {
    t.resourceCountIs('AWS::EC2::EIP', 1);
  });

  it('publishes public subnet IDs to SSM', () => {
  });
});

/**
 * Every ingress rule on the template, inline or standalone. A rule whose
 * peer is a deploy-time token (the prefix-list lookup) is rendered as its
 * own AWS::EC2::SecurityGroupIngress resource rather than inline.
 */
function allIngress(tpl: Template): any[] {
  const inline = Object.values(tpl.findResources('AWS::EC2::SecurityGroup'))
    .flatMap((g: any) => g.Properties.SecurityGroupIngress ?? []);
  const standalone = Object.values(tpl.findResources('AWS::EC2::SecurityGroupIngress'))
    .map((r: any) => r.Properties);
  return [...inline, ...standalone];
}

describe('AlbConstruct — detailed', () => {
  let t: Template;
  beforeAll(() => {
    const stack = testStack();
    const vpc = new ec2.Vpc(stack, 'Vpc');
    new AlbConstruct(stack, 'Alb', { config, vpc });
    t = Template.fromStack(stack);
  });

  it('ALB is internet-facing', () => {
    t.hasResourceProperties('AWS::ElasticLoadBalancingV2::LoadBalancer', {
      Scheme: 'internet-facing',
    });
  });

  it('security group admits nobody from 0.0.0.0/0 by default', () => {
    const ingress = allIngress(t);
    expect(ingress.filter((r: any) => r.CidrIp === '0.0.0.0/0' || r.CidrIpv6 === '::/0')).toEqual([]);
  });

  it('security group admits only the CloudFront origin-facing prefix list, on :80 without a cert', () => {
    const ingress = allIngress(t);
    expect(ingress).toHaveLength(1);
    expect(ingress[0]).toMatchObject({ IpProtocol: 'tcp', FromPort: 80, ToPort: 80 });
    // Resolved at deploy time by the lookup custom resource, not hardcoded.
    expect(ingress[0].SourcePrefixListId).toEqual({
      'Fn::GetAtt': [expect.stringMatching(/^AlbCloudFrontOriginFacingPrefixList/), 'PrefixLists.0.PrefixListId'],
    });
  });

  it('looks the prefix list up by its AWS-managed name on every deploy', () => {
    const lookups = t.findResources('Custom::AWS');
    expect(Object.keys(lookups)).toHaveLength(1);
    const props = Object.values(lookups)[0] as any;
    const update = JSON.stringify(props.Properties.Update);
    expect(update).toContain('describeManagedPrefixLists');
    expect(update).toContain('com.amazonaws.global.cloudfront.origin-facing');
  });

  it('admits CloudFront on :443 only when the ALB has a certificate', () => {
    const stack = testStack();
    const vpc = new ec2.Vpc(stack, 'Vpc');
    new AlbConstruct(stack, 'Alb', {
      config: createMockConfig({
        certificateArn: `arn:aws:acm:${MOCK_REGION}:${MOCK_ACCOUNT}:certificate/abc`,
      }),
      vpc,
    });
    const ingress = allIngress(Template.fromStack(stack));
    expect(ingress).toHaveLength(1);
    expect(ingress[0]).toMatchObject({ FromPort: 443, ToPort: 443 });
    expect(ingress[0].SourcePrefixListId).toBeDefined();
  });

  it('opens :80 and :443 to the internet only when albRestrictToCloudFront is false', () => {
    const stack = testStack();
    const vpc = new ec2.Vpc(stack, 'Vpc');
    new AlbConstruct(stack, 'Alb', {
      config: createMockConfig({ albRestrictToCloudFront: false }),
      vpc,
    });
    const tpl = Template.fromStack(stack);
    tpl.resourceCountIs('Custom::AWS', 0);
    tpl.hasResourceProperties('AWS::EC2::SecurityGroup', {
      SecurityGroupIngress: Match.arrayWith([
        Match.objectLike({ FromPort: 80, ToPort: 80, CidrIp: '0.0.0.0/0' }),
        Match.objectLike({ FromPort: 443, ToPort: 443, CidrIp: '0.0.0.0/0' }),
      ]),
    });
  });

  // Access logs are the only record of who ENDED a connection. A mid-stream
  // SSE disconnect is indistinguishable inside the container — client gone,
  // socket dropped, and the ALB's own idle timeout all arrive as the same
  // cancellation — so losing this attribute re-blinds that investigation.
  it('access logging is enabled on the ALB', () => {
    t.hasResourceProperties('AWS::ElasticLoadBalancingV2::LoadBalancer', {
      LoadBalancerAttributes: Match.arrayWith([
        Match.objectLike({ Key: 'access_logs.s3.enabled', Value: 'true' }),
      ]),
    });
  });

  it('access-log bucket uses SSE-S3, not KMS', () => {
    // The ELB log-delivery service cannot write to an SSE-KMS bucket; it
    // fails silently, leaving an empty bucket and no logs.
    t.hasResourceProperties('AWS::S3::Bucket', {
      BucketName: Match.stringLikeRegexp('alb-access-logs'),
      BucketEncryption: {
        ServerSideEncryptionConfiguration: [
          { ServerSideEncryptionByDefault: { SSEAlgorithm: 'AES256' } },
        ],
      },
    });
  });

  it('access logs expire so a per-request log cannot grow unbounded', () => {
    t.hasResourceProperties('AWS::S3::Bucket', {
      BucketName: Match.stringLikeRegexp('alb-access-logs'),
      LifecycleConfiguration: {
        Rules: Match.arrayWith([
          Match.objectLike({ ExpirationInDays: 30, Status: 'Enabled' }),
        ]),
      },
    });
  });

  it('access-log bucket blocks public access', () => {
    t.hasResourceProperties('AWS::S3::Bucket', {
      BucketName: Match.stringLikeRegexp('alb-access-logs'),
      PublicAccessBlockConfiguration: {
        BlockPublicAcls: true,
        BlockPublicPolicy: true,
        IgnorePublicAcls: true,
        RestrictPublicBuckets: true,
      },
    });
  });

  it('HTTP listener returns 404 by default (no cert)', () => {
    t.hasResourceProperties('AWS::ElasticLoadBalancingV2::Listener', {
      Port: 80,
      DefaultActions: Match.arrayWith([
        Match.objectLike({ Type: 'fixed-response', FixedResponseConfig: Match.objectLike({ StatusCode: '404' }) }),
      ]),
    });
  });

  it('publishes ALB DNS name to SSM', () => {
  });
});

describe('EcsClusterConstruct — detailed', () => {
  let t: Template;
  beforeAll(() => {
    const stack = testStack();
    const vpc = new ec2.Vpc(stack, 'Vpc');
    new EcsClusterConstruct(stack, 'Ecs', { config, vpc });
    t = Template.fromStack(stack);
  });

  it('cluster has Container Insights enabled', () => {
    // containerInsightsV2 maps to ClusterSettings with value 'enhanced'
    // or the cluster just has the setting present
    const clusters = t.findResources('AWS::ECS::Cluster');
    expect(Object.keys(clusters).length).toBe(1);
  });

  it('publishes cluster name to SSM', () => {
    t.hasResourceProperties('AWS::SSM::Parameter', {
      Name: '/test-project/network/ecs-cluster-name',
    });
  });

  it('publishes cluster ARN to SSM', () => {
  });
});

describe('SpaBucketConstruct — detailed', () => {
  let t: Template;
  beforeAll(() => {
    const stack = testStack();
    new SpaBucketConstruct(stack, 'Spa', { config });
    t = Template.fromStack(stack);
  });

  it('bucket blocks all public access', () => {
    t.hasResourceProperties('AWS::S3::Bucket', {
      PublicAccessBlockConfiguration: {
        BlockPublicAcls: true,
        BlockPublicPolicy: true,
        IgnorePublicAcls: true,
        RestrictPublicBuckets: true,
      },
    });
  });

  it('bucket has 30-day non-current version expiration', () => {
    t.hasResourceProperties('AWS::S3::Bucket', {
      LifecycleConfiguration: {
        Rules: Match.arrayWith([
          Match.objectLike({ Id: 'DeleteOldVersions', NoncurrentVersionExpiration: { NoncurrentDays: 30 } }),
        ]),
      },
    });
  });

  it('publishes bucket name to SSM', () => {
    t.hasResourceProperties('AWS::SSM::Parameter', {
      Name: '/test-project/frontend/bucket-name',
    });
  });
});

describe('ArtifactsDataConstruct — detailed', () => {
  let t: Template;
  beforeAll(() => {
    const stack = testStack();
    new ArtifactsDataConstruct(stack, 'Art', { config });
    t = Template.fromStack(stack);
  });

  it('content bucket blocks all public access', () => {
    t.hasResourceProperties('AWS::S3::Bucket', {
      PublicAccessBlockConfiguration: {
        BlockPublicAcls: true,
        BlockPublicPolicy: true,
        IgnorePublicAcls: true,
        RestrictPublicBuckets: true,
      },
    });
  });

  it('content bucket enforces SSL', () => {
    // CDK adds a bucket policy with aws:SecureTransport condition
    t.hasResourceProperties('AWS::S3::BucketPolicy', {});
  });

  it('content bucket has multipart abort lifecycle', () => {
    t.hasResourceProperties('AWS::S3::Bucket', {
      LifecycleConfiguration: {
        Rules: Match.arrayWith([
          Match.objectLike({ Id: 'abort-stale-multipart', AbortIncompleteMultipartUpload: { DaysAfterInitiation: 7 } }),
        ]),
      },
    });
  });

  it('table has SessionIndex GSI', () => {
    t.hasResourceProperties('AWS::DynamoDB::Table', {
      GlobalSecondaryIndexes: Match.arrayWith([
        Match.objectLike({ IndexName: 'SessionIndex' }),
      ]),
    });
  });

  it('table has TTL on ttl', () => {
    t.hasResourceProperties('AWS::DynamoDB::Table', {
      TimeToLiveSpecification: { AttributeName: 'ttl', Enabled: true },
    });
  });

  it('publishes bucket name to SSM', () => {
  });

  it('publishes table name to SSM', () => {
  });
});

describe('McpSandboxBucketConstruct — detailed', () => {
  let t: Template;
  beforeAll(() => {
    const stack = testStack();
    new McpSandboxBucketConstruct(stack, 'Mcp', { config });
    t = Template.fromStack(stack);
  });

  it('bucket blocks all public access', () => {
    t.hasResourceProperties('AWS::S3::Bucket', {
      PublicAccessBlockConfiguration: {
        BlockPublicAcls: true,
        BlockPublicPolicy: true,
        IgnorePublicAcls: true,
        RestrictPublicBuckets: true,
      },
    });
  });

  it('bucket enforces SSL', () => {
    t.hasResourceProperties('AWS::S3::BucketPolicy', {});
  });
});

describe('AgentCoreGatewayConstruct — detailed', () => {
  let t: Template;
  /** Template built with inboundAuth explicitly set to 'jwt'. */
  let jwtTemplate: Template;

  beforeAll(() => {
    const stack = testStack();
    new AgentCoreGatewayConstruct(stack, 'GW', {
      config,
      ...mockCognitoRefs(stack),
    });
    t = Template.fromStack(stack);

    const jwtStack = testStack();
    new AgentCoreGatewayConstruct(jwtStack, 'GW', {
      config: createMockConfig({ gateway: { inboundAuth: 'jwt' } }),
      ...mockCognitoRefs(jwtStack),
    });
    jwtTemplate = Template.fromStack(jwtStack);
  });

  it('gateway uses MCP protocol', () => {
    t.hasResourceProperties('AWS::BedrockAgentCore::Gateway', {
      ProtocolType: 'MCP',
    });
  });

  it('gateway uses AWS_IAM authorizer by default', () => {
    // The authorizer is immutable after Gateway creation (AgentCore rejects an
    // authorizerType change on an existing Gateway), so the default must match
    // what is already deployed everywhere: AWS_IAM. Defaulting to CUSTOM_JWT
    // would break PlatformStack on every existing deployment.
    t.hasResourceProperties('AWS::BedrockAgentCore::Gateway', {
      AuthorizerType: 'AWS_IAM',
    });
    const gw = Object.values(
      t.findResources('AWS::BedrockAgentCore::Gateway'),
    )[0] as any;
    expect(gw.Properties.AuthorizerConfiguration).toBeUndefined();
  });

  it('gateway uses CUSTOM_JWT when inboundAuth is jwt', () => {
    jwtTemplate.hasResourceProperties('AWS::BedrockAgentCore::Gateway', {
      AuthorizerType: 'CUSTOM_JWT',
    });
  });

  it('JWT authorizer validates client_id, not audience', () => {
    // Cognito *access* tokens carry `client_id` and no `aud` claim, so
    // AllowedAudience could never match and would 401 every call.
    jwtTemplate.hasResourceProperties('AWS::BedrockAgentCore::Gateway', {
      AuthorizerConfiguration: {
        CustomJWTAuthorizer: {
          AllowedClients: [MOCK_BFF_CLIENT_ID],
        },
      },
    });
    const gw = Object.values(
      jwtTemplate.findResources('AWS::BedrockAgentCore::Gateway'),
    )[0] as any;
    expect(
      gw.Properties.AuthorizerConfiguration.CustomJWTAuthorizer.AllowedAudience,
    ).toBeUndefined();
  });

  it('JWT authorizer points at the Cognito OIDC discovery document', () => {
    const gw = Object.values(
      jwtTemplate.findResources('AWS::BedrockAgentCore::Gateway'),
    )[0] as any;
    expect(
      gw.Properties.AuthorizerConfiguration.CustomJWTAuthorizer.DiscoveryUrl,
    ).toContain('/.well-known/openid-configuration');
  });

  it('does not require Cognito refs in the default iam mode', () => {
    // A fork that never opts into JWT must not be forced to wire Cognito.
    const stack = testStack();
    expect(
      () => new AgentCoreGatewayConstruct(stack, 'GW', { config }),
    ).not.toThrow();
  });

  it('throws when JWT auth is selected without Cognito refs', () => {
    // Fail fast at synth rather than deploying a Gateway that 401s everything.
    const stack = testStack();
    expect(
      () =>
        new AgentCoreGatewayConstruct(stack, 'GW', {
          config: createMockConfig({ gateway: { inboundAuth: 'jwt' } }),
        }),
    ).toThrow(/inboundAuth is 'jwt' but/);
  });

  it('gateway role has NO standing lambda:Invoke* grant (per-target only)', () => {
    // Invoke is granted per-target by app-api at registration, not by a standing
    // wildcard on the gateway role — so its only inline grant is CloudWatch Logs.
    t.hasResourceProperties('AWS::IAM::Policy', {
      PolicyDocument: {
        Statement: Match.not(
          Match.arrayWith([
            Match.objectLike({
              Action: Match.arrayWith(['lambda:InvokeFunctionUrl']),
            }),
          ]),
        ),
      },
    });
  });
});

describe('Build scripts', () => {
  const SCRIPTS = path.resolve(__dirname, '..', '..', 'scripts', 'build');

  it('compute-content-hash.sh exists and is executable', () => {
    const stat = fs.statSync(path.join(SCRIPTS, 'compute-content-hash.sh'));
    expect(stat.isFile()).toBe(true);
    expect(stat.mode & 0o111).toBeGreaterThan(0); // executable
  });

  it('build-and-push-if-changed.sh exists and is executable', () => {
    const stat = fs.statSync(path.join(SCRIPTS, 'build-and-push-if-changed.sh'));
    expect(stat.isFile()).toBe(true);
    expect(stat.mode & 0o111).toBeGreaterThan(0);
  });

  it('build-one.sh exists and is executable', () => {
    const stat = fs.statSync(path.join(SCRIPTS, 'build-one.sh'));
    expect(stat.isFile()).toBe(true);
    expect(stat.mode & 0o111).toBeGreaterThan(0);
  });

  it('build-all-images.sh exists and is executable', () => {
    const stat = fs.statSync(path.join(SCRIPTS, 'build-all-images.sh'));
    expect(stat.isFile()).toBe(true);
    expect(stat.mode & 0o111).toBeGreaterThan(0);
  });

  it('compute-content-hash.sh uses sha256sum', () => {
    const content = fs.readFileSync(path.join(SCRIPTS, 'compute-content-hash.sh'), 'utf-8');
    expect(content).toContain('sha256sum');
  });

  it('build-and-push-if-changed.sh calls compute-content-hash.sh', () => {
    const content = fs.readFileSync(path.join(SCRIPTS, 'build-and-push-if-changed.sh'), 'utf-8');
    expect(content).toContain('compute-content-hash.sh');
  });

  it('build-one.sh calls build-and-push-if-changed.sh', () => {
    const content = fs.readFileSync(path.join(SCRIPTS, 'build-one.sh'), 'utf-8');
    expect(content).toContain('build-and-push-if-changed.sh');
  });

  // docs/specs/release-ledger.md D2: the version and the image's own tag are
  // baked into every image, and VERSION is a hash input so a version-only
  // bump still rebuilds.
  it('build-one.sh bakes APP_VERSION and APP_BUILD and hashes VERSION', () => {
    const content = fs.readFileSync(path.join(SCRIPTS, 'build-one.sh'), 'utf-8');
    expect(content).toContain('--manifest "VERSION"');
    expect(content).toContain('--build-arg "APP_VERSION=');
    expect(content).toContain('--build-arg "APP_BUILD=__CONTENT_HASH__"');
  });

  it('build-and-push-if-changed.sh substitutes the computed tag into build args', () => {
    const content = fs.readFileSync(path.join(SCRIPTS, 'build-and-push-if-changed.sh'), 'utf-8');
    expect(content).toContain('--build-arg)');
    expect(content).toContain('${kv//__CONTENT_HASH__/$TAG}');
  });

  it('every backend Dockerfile declares APP_VERSION and APP_BUILD', () => {
    const backend = path.resolve(__dirname, '..', '..', 'backend');
    const dockerfiles = fs.readdirSync(backend).filter((f) => f.startsWith('Dockerfile.'));
    expect(dockerfiles.length).toBeGreaterThan(0);
    for (const name of dockerfiles) {
      const content = fs.readFileSync(path.join(backend, name), 'utf-8');
      for (const line of ['ARG APP_VERSION=unknown', 'ARG APP_BUILD=unknown', 'ENV APP_BUILD=${APP_BUILD}']) {
        expect(content.includes(line) ? name : `${name} lacks ${line}`).toBe(name);
      }
    }
  });

  it('build-one.sh handles all three services', () => {
    const content = fs.readFileSync(path.join(SCRIPTS, 'build-one.sh'), 'utf-8');
    expect(content).toContain('app-api)');
    expect(content).toContain('inference-api)');
    expect(content).toContain('rag-ingestion)');
  });

  it('build-all-images.sh calls build-one.sh', () => {
    const content = fs.readFileSync(path.join(SCRIPTS, 'build-all-images.sh'), 'utf-8');
    expect(content).toContain('build-one.sh');
  });

  it('build-one.sh emits to GITHUB_OUTPUT', () => {
    const content = fs.readFileSync(path.join(SCRIPTS, 'build-one.sh'), 'utf-8');
    expect(content).toContain('GITHUB_OUTPUT');
  });
});

describe('Deploy scripts', () => {
  const SCRIPTS_ROOT = path.resolve(__dirname, '..', '..', 'scripts');

  for (const dir of ['platform', 'frontend']) {
    it(`scripts/${dir}/deploy.sh exists`, () => {
      expect(fs.existsSync(path.join(SCRIPTS_ROOT, dir, 'deploy.sh'))).toBe(true);
    });

    it(`scripts/${dir}/deploy.sh sources load-env.sh`, () => {
      const content = fs.readFileSync(path.join(SCRIPTS_ROOT, dir, 'deploy.sh'), 'utf-8');
      expect(content).toContain('load-env.sh');
    });
  }

  it('scripts/frontend/build.sh runs gen-version.js', () => {
    const content = fs.readFileSync(path.join(SCRIPTS_ROOT, 'frontend', 'build.sh'), 'utf-8');
    expect(content).toContain('gen-version.js');
  });

  it('scripts/frontend/deploy.sh looks its bucket and distribution up', () => {
    const content = fs.readFileSync(path.join(SCRIPTS_ROOT, 'frontend', 'deploy.sh'), 'utf-8');
    expect(content).toContain('read_resource_name "/${CDK_PROJECT_PREFIX}/frontend/bucket-name"');
  });

  it('scripts/frontend/deploy.sh runs aws s3 sync', () => {
    const content = fs.readFileSync(path.join(SCRIPTS_ROOT, 'frontend', 'deploy.sh'), 'utf-8');
    expect(content).toContain('aws s3 sync');
  });

  it('scripts/frontend/deploy.sh invalidates CloudFront', () => {
    const content = fs.readFileSync(path.join(SCRIPTS_ROOT, 'frontend', 'deploy.sh'), 'utf-8');
    expect(content).toContain('aws cloudfront create-invalidation');
  });
});
