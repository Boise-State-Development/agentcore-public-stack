import * as cdk from 'aws-cdk-lib';
import * as iam from 'aws-cdk-lib/aws-iam';
import { IConstruct } from 'constructs';

/** IAM's limit on a role's inline policies, all of them added together. */
const ROLE_INLINE_POLICY_LIMIT = 10_240;

/**
 * What one unresolved reference is counted as. An ARN with the longest project
 * prefix renders to about 120 characters; 150 is the figure CDK itself uses.
 */
const REFERENCE_SIZE_ESTIMATE = 150;

/** Runs after CDK's own role aspect has split an oversized default policy. */
const AFTER_CDK_POLICY_SPLIT = cdk.AspectPriority.DEFAULT + 100;

/** Ends the name of every policy this moves onto its role. */
export const INLINE_POLICY_SUFFIX = '-inline';

const KEEP_STANDALONE = Symbol.for('agentcore-public-stack.keepPolicyStandalone');

/**
 * Leave this role's policies as separate `AWS::IAM::Policy` resources.
 *
 * Needed when the policy names a resource that itself refers to the role (a
 * file system whose resource policy names the role, say). A separate policy
 * breaks that loop; an inline one makes CloudFormation refuse the template with
 * a circular dependency. `Template.fromStack` reports the same loop in CI.
 */
export function keepPolicyStandalone(role: iam.Role): void {
  Object.defineProperty(role.node.defaultChild, KEEP_STANDALONE, { value: true });
}

/**
 * Moves each role's `AWS::IAM::Policy` into the role's own `Policies` property.
 *
 * CDK gives nearly every role a separate policy resource, and each one counts
 * against CloudFormation's 500 resources per stack. The permissions and the
 * IAM size limit are the same either way.
 *
 * A policy stays separate when:
 *
 *   - `keepPolicyStandalone` was called for its role;
 *   - it isn't attached to exactly one role of this stack and nothing else; or
 *   - two copies of it would not fit on the role. A deploy that moves a policy
 *     adds the inline copy before it deletes the separate one, so for a moment
 *     the role holds both.
 */
export class InlineRolePolicies implements cdk.IAspect {
  static applyTo(stack: cdk.Stack): void {
    cdk.Aspects.of(stack).add(new InlineRolePolicies(stack), { priority: AFTER_CDK_POLICY_SPLIT });
  }

  private roles?: Map<string, iam.CfnRole>;

  private constructor(private readonly stack: cdk.Stack) {}

  visit(node: IConstruct): void {
    if (!(node instanceof iam.Policy)) return;
    const cfnPolicy = node.node.defaultChild;
    if (!(cfnPolicy instanceof iam.CfnPolicy)) return;

    const role = this.onlyRole(cfnPolicy);
    if (!role || KEEP_STANDALONE in role) return;

    const document = this.stack.resolve(cfnPolicy.policyDocument);
    if (!document?.Statement?.length) return;

    const existing = this.stack.resolve(role.policies) ?? [];
    if (estimateSize(existing) + 2 * estimateSize(document) > ROLE_INLINE_POLICY_LIMIT) return;

    role.policies = [
      ...(Array.isArray(role.policies) ? role.policies : []),
      {
        policyName: inlinePolicyName(this.stack.resolve(cfnPolicy.logicalId)),
        policyDocument: cfnPolicy.policyDocument,
      },
    ];

    this.repointDependencies(node, cfnPolicy, role);
    node.node.tryRemoveChild(cfnPolicy.node.id);
  }

  /** The one role this policy is attached to, if it is attached to nothing else. */
  private onlyRole(policy: iam.CfnPolicy): iam.CfnRole | undefined {
    const attached = (value: unknown): unknown[] => this.stack.resolve(value) ?? [];
    const roles = attached(policy.roles);
    if (roles.length !== 1 || attached(policy.users).length || attached(policy.groups).length) {
      return undefined;
    }
    const logicalId = (roles[0] as { Ref?: string })?.Ref;
    return logicalId === undefined ? undefined : this.rolesByLogicalId().get(logicalId);
  }

  private rolesByLogicalId(): Map<string, iam.CfnRole> {
    this.roles ??= new Map(
      this.stack.node
        .findAll()
        .filter((c): c is iam.CfnRole => c instanceof iam.CfnRole)
        .map((role) => [this.stack.resolve(role.logicalId), role]),
    );
    return this.roles;
  }

  /**
   * Whatever waited for the policy waits for the role instead, so a function or
   * custom resource still can't run before its permissions exist.
   */
  private repointDependencies(
    policy: iam.Policy,
    cfnPolicy: iam.CfnPolicy,
    role: iam.CfnRole,
  ): void {
    for (const construct of this.stack.node.findAll()) {
      if (construct === role) continue;
      const waits = construct.node.dependencies;
      if (waits.includes(policy) || waits.includes(cfnPolicy)) {
        construct.node.addDependency(role);
      }
      if (cdk.CfnResource.isCfnResource(construct)) {
        if (construct.obtainDependencies().includes(cfnPolicy)) {
          construct.replaceDependency(cfnPolicy, role);
        }
      }
    }
  }
}

/**
 * Never the separate policy's own name: CloudFormation deletes that policy by
 * name once the update is done, and would take the inline copy with it.
 */
function inlinePolicyName(logicalId: string): string {
  // IAM allows 128 characters; the end of a logical id is its unique hash.
  return `${logicalId.slice(-(128 - INLINE_POLICY_SUFFIX.length))}${INLINE_POLICY_SUFFIX}`;
}

/** Rendered length, counting every unresolved reference at a flat size. */
function estimateSize(value: unknown): number {
  const flat = (node: unknown): unknown => {
    if (Array.isArray(node)) return node.map(flat);
    if (!node || typeof node !== 'object') return node;
    const entries = Object.entries(node);
    if (entries.length === 1) {
      const [key, inner] = entries[0];
      if (key === 'Fn::Join') {
        const [separator, parts] = inner as [string, unknown[]];
        return parts
          .map((part) => (typeof part === 'string' ? part : String(flat(part))))
          .join(separator);
      }
      if (key === 'Ref' && String(inner).startsWith('AWS::')) return 'x'.repeat(14);
      if (key === 'Ref' || key.startsWith('Fn::')) return 'x'.repeat(REFERENCE_SIZE_ESTIMATE);
    }
    return Object.fromEntries(entries.map(([key, inner]) => [key, flat(inner)]));
  };
  return JSON.stringify(flat(value)).length;
}
