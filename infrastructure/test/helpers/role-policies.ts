import { Template } from 'aws-cdk-lib/assertions';
import { INLINE_POLICY_SUFFIX } from '../../lib/constructs/security/inline-role-policies';

/**
 * The same template with each policy that `InlineRolePolicies` moved onto its
 * role shown as an `AWS::IAM::Policy` again, under its original logical id.
 *
 * For tests about what a role may do, which should not care where the policy is
 * stored. Without this, `findResources('AWS::IAM::Policy')` misses most grants,
 * and a "never grants X" test passes without looking. Don't use it to count
 * resources.
 */
export function withPoliciesListed(template: Template): Template {
  // A copy: `toJSON` hands back the template's own object.
  const json = structuredClone(template.toJSON());
  const listed: Record<string, unknown> = {};
  for (const [roleId, resource] of Object.entries(json.Resources) as [string, any][]) {
    if (resource.Type !== 'AWS::IAM::Role' || !resource.Properties.Policies) continue;
    const kept = [];
    for (const policy of resource.Properties.Policies) {
      if (!String(policy.PolicyName).endsWith(INLINE_POLICY_SUFFIX)) {
        kept.push(policy);
        continue;
      }
      const id = policy.PolicyName.slice(0, -INLINE_POLICY_SUFFIX.length);
      listed[id] = {
        Type: 'AWS::IAM::Policy',
        Properties: { ...policy, PolicyName: id, Roles: [{ Ref: roleId }] },
      };
    }
    if (kept.length > 0) {
      resource.Properties.Policies = kept;
    } else {
      delete resource.Properties.Policies;
    }
  }
  return Template.fromJSON({ ...json, Resources: { ...json.Resources, ...listed } });
}
