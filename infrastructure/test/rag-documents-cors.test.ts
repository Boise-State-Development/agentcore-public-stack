/**
 * The RAG documents bucket takes presigned uploads straight from the browser,
 * so its CORS rules must name the origin the SPA is served from. With a custom
 * domain that is the domain; without one it is the CloudFront distribution's
 * own name, which exists only as a reference at synth time.
 *
 * `Template.fromStack` also fails on a circular dependency, which is the risk
 * in pointing a bucket at a distribution.
 */
import * as cdk from 'aws-cdk-lib';
import { Template } from 'aws-cdk-lib/assertions';
import { AppConfig } from '../lib/config';
import { PlatformStack } from '../lib/platform-stack';
import { createMockConfig, mockSsmContext, MOCK_ACCOUNT, MOCK_REGION } from './helpers/mock-config';

const METHODS = ['GET', 'PUT', 'HEAD'];

function synth(overrides: Partial<AppConfig>): Template {
  const config = createMockConfig(overrides);
  const app = new cdk.App();
  mockSsmContext(app, config);
  const stack = new PlatformStack(app, 'RagDocumentsCorsPlatformStack', {
    config,
    env: { account: MOCK_ACCOUNT, region: MOCK_REGION },
  });
  stack.wireCompute();
  return Template.fromStack(stack);
}

function corsRules(template: Template): any[] {
  const buckets = Object.entries(template.findResources('AWS::S3::Bucket')).filter(([id]) =>
    id.includes('RagDocumentsBucket'),
  );
  expect(buckets).toHaveLength(1);
  return buckets[0][1].Properties.CorsConfiguration.CorsRules;
}

describe('RAG documents bucket CORS', () => {
  it('allows the CloudFront origin when there is no custom domain', () => {
    const template = synth({ domainName: undefined, corsOrigins: 'https://extra.example.com' });
    const [distributionId] = Object.keys(
      template.findResources('AWS::CloudFront::Distribution'),
    ).filter((id) => id.startsWith('SpaDistribution'));

    const rules = corsRules(template);
    expect(rules).toHaveLength(2);
    expect(rules[0].AllowedOrigins).toEqual(['https://extra.example.com']);
    expect(rules[1]).toEqual({
      AllowedOrigins: [
        { 'Fn::Join': ['', ['https://', { 'Fn::GetAtt': [distributionId, 'DomainName'] }]] },
      ],
      AllowedMethods: METHODS,
      AllowedHeaders: ['Content-Type', 'Content-Length', 'x-amz-*'],
      ExposedHeaders: ['ETag', 'Content-Length', 'Content-Type'],
      MaxAge: 3600,
    });
  });

  it('allows the CloudFront origin when no origins are configured at all', () => {
    const rules = corsRules(synth({ domainName: undefined, corsOrigins: '' }));
    expect(rules).toHaveLength(1);
    expect(JSON.stringify(rules[0].AllowedOrigins)).toContain('DomainName');
  });

  it('allows only the configured origins when there is a custom domain', () => {
    // Each iframe origin needs a certificate once a domain is set.
    const certificateArn = 'arn:aws:acm:us-east-1:123456789012:certificate/test';
    const base = createMockConfig();
    const rules = corsRules(
      synth({
        domainName: 'chat.example.com',
        infrastructureHostedZoneDomain: 'example.com',
        corsOrigins: 'https://chat.example.com',
        certificateArn,
        frontend: { ...base.frontend, certificateArn },
        artifacts: { ...base.artifacts, certificateArn },
        mcpSandbox: { ...base.mcpSandbox, certificateArn },
      }),
    );
    expect(rules).toHaveLength(1);
    expect(rules[0].AllowedOrigins).toEqual(['https://chat.example.com']);
    expect(rules[0].AllowedMethods).toEqual(METHODS);
  });

  it('has no deploy-time CORS updater', () => {
    const json = JSON.stringify(synth({}).toJSON());
    expect(json).not.toContain('PutBucketCors');
  });
});
