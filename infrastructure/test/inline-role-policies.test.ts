/**
 * `InlineRolePolicies` stores each role's policy on the role instead of in an
 * `AWS::IAM::Policy` of its own. These hold it to: same permissions, no
 * circular dependency, no wait lost, and room for both copies mid-deploy.
 */
import * as cdk from 'aws-cdk-lib';
import * as iam from 'aws-cdk-lib/aws-iam';
import { Template } from 'aws-cdk-lib/assertions';
import {
  INLINE_POLICY_SUFFIX,
  InlineRolePolicies,
  keepPolicyStandalone,
} from '../lib/constructs/security/inline-role-policies';
import { withPoliciesListed } from './helpers/role-policies';

const POLICY = 'AWS::IAM::Policy';

function build(define: (stack: cdk.Stack) => void, inline = true): Template {
  const stack = new cdk.Stack(new cdk.App(), 'Test');
  if (inline) InlineRolePolicies.applyTo(stack);
  define(stack);
  return Template.fromStack(stack);
}

function role(stack: cdk.Stack, id = 'Role'): iam.Role {
  return new iam.Role(stack, id, { assumedBy: new iam.ServicePrincipal('lambda.amazonaws.com') });
}

function allow(actions: string[], resources = ['*']): iam.PolicyStatement {
  return new iam.PolicyStatement({ actions, resources });
}

/** One statement that renders to about `characters`. */
function sized(characters: number): iam.PolicyStatement {
  const resources: string[] = [];
  for (let i = 0; i * 103 < characters; i++) {
    resources.push(`arn:aws:s3:::${String(i).padStart(4, '0')}${'b'.repeat(83)}`);
  }
  return allow(['s3:GetObject'], resources);
}

describe('InlineRolePolicies', () => {
  it('moves a default policy onto its role with the same permissions', () => {
    const define = (stack: cdk.Stack) => {
      role(stack).addToPolicy(allow(['s3:GetObject'], ['arn:aws:s3:::a/*']));
    };
    const before = build(define, false);
    const after = build(define);

    after.resourceCountIs(POLICY, 0);
    const listed = withPoliciesListed(after).findResources(POLICY);
    const original = before.findResources(POLICY);
    expect(Object.keys(listed)).toEqual(Object.keys(original));
    const [id] = Object.keys(original);
    expect(listed[id].Properties.PolicyDocument).toEqual(original[id].Properties.PolicyDocument);
    expect(listed[id].Properties.Roles).toEqual(original[id].Properties.Roles);
  });

  it('gives the inline copy a new name, because CloudFormation deletes the old one by name', () => {
    const define = (stack: cdk.Stack) => role(stack).addToPolicy(allow(['s3:GetObject']));
    const [old] = Object.values(build(define, false).findResources(POLICY));
    const [moved] = Object.values(build(define).findResources('AWS::IAM::Role'));
    const name = moved.Properties.Policies[0].PolicyName;
    expect(name).not.toBe(old.Properties.PolicyName);
    expect(name.endsWith(INLINE_POLICY_SUFFIX)).toBe(true);
    expect(name.length).toBeLessThanOrEqual(128);
  });

  it('keeps inline policies the role already had', () => {
    const template = build((stack) => {
      new iam.Role(stack, 'Role', {
        assumedBy: new iam.ServicePrincipal('lambda.amazonaws.com'),
        inlinePolicies: { own: new iam.PolicyDocument({ statements: [allow(['sqs:SendMessage'])] }) },
      }).addToPolicy(allow(['s3:GetObject']));
    });
    const [resource] = Object.values(template.findResources('AWS::IAM::Role'));
    expect(resource.Properties.Policies).toHaveLength(2);
    expect(resource.Properties.Policies[0].PolicyName).toBe('own');
  });

  it('makes whatever waited for the policy wait for the role', () => {
    const template = build((stack) => {
      const r = role(stack);
      r.addToPolicy(allow(['s3:GetObject']));
      const policy = r.node.findChild('DefaultPolicy');
      const byConstruct = new cdk.CfnResource(stack, 'ByConstruct', { type: 'Test::Thing' });
      byConstruct.node.addDependency(policy);
      const byResource = new cdk.CfnResource(stack, 'ByResource', { type: 'Test::Thing' });
      byResource.addDependency(policy.node.defaultChild as cdk.CfnResource);
    });
    const [roleId] = Object.keys(template.findResources('AWS::IAM::Role'));
    for (const resource of Object.values(template.findResources('Test::Thing'))) {
      expect(resource.DependsOn).toEqual([roleId]);
    }
  });

  it('leaves a policy separate when two copies would not fit on the role mid-deploy', () => {
    build((stack) => role(stack).addToPolicy(sized(4_800))).resourceCountIs(POLICY, 0);
    build((stack) => role(stack).addToPolicy(sized(5_300))).resourceCountIs(POLICY, 1);
  });

  it('leaves a policy shared by two roles separate', () => {
    build((stack) => {
      new iam.Policy(stack, 'Shared', {
        statements: [allow(['s3:GetObject'])],
        roles: [role(stack, 'A'), role(stack, 'B')],
      });
    }).resourceCountIs(POLICY, 1);
  });

  it('leaves the policy separate for a role that asked, which breaks a reference loop', () => {
    const loop = (standalone: boolean) => (stack: cdk.Stack) => {
      const r = role(stack);
      if (standalone) keepPolicyStandalone(r);
      const target = new cdk.CfnResource(stack, 'Target', {
        type: 'Test::Thing',
        properties: { Allowed: r.roleArn },
      });
      r.addToPolicy(allow(['test:Use'], [target.ref]));
    };
    expect(() => build(loop(false))).toThrow(/cycl|circular/i);
    build(loop(true)).resourceCountIs(POLICY, 1);
  });
});
