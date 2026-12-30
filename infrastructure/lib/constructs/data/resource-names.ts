import * as cdk from 'aws-cdk-lib';
import * as ssm from 'aws-cdk-lib/aws-ssm';
import { Construct } from 'constructs';

import { AppConfig } from '../../config';

/**
 * Which manifest a name goes in.
 *
 *   - `deploy`: what the deploy scripts act on (functions, the ECS service, the
 *     SPA bucket). Published at `/{prefix}/deploy/targets`.
 *   - `data`: where the data is (tables, buckets, the Memory id). Published at
 *     `/{prefix}/data/resources`.
 *
 * Two, because a Standard parameter holds 4,096 characters.
 */
export type ResourceManifest = 'deploy' | 'data';

export const RESOURCE_MANIFEST_PATHS: Record<ResourceManifest, string> = {
  deploy: 'deploy/targets',
  data: 'data/resources',
};

const SCHEMA_VERSION = 1;

type Names = Record<ResourceManifest, Map<string, string>>;

const namesByStack = new WeakMap<cdk.Stack, Names>();

function namesOf(scope: Construct): Names {
  const stack = cdk.Stack.of(scope);
  let names = namesByStack.get(stack);
  if (!names) {
    names = { deploy: new Map(), data: new Map() };
    namesByStack.set(stack, names);
  }
  return names;
}

export interface ResourceNameProps {
  manifest: ResourceManifest;
  /** Where the name's own parameter was before the manifests, without `/{prefix}/`. */
  key: string;
  value: string;
  description: string;
}

/**
 * Publish a resource's name for scripts to look up.
 *
 * The name goes in one of two JSON parameters instead of a parameter of its
 * own, because each parameter is one of CloudFormation's 500 resources. The
 * key is the old parameter's path, so `/{prefix}/users/users-table-name` is
 * `.["users/users-table-name"]` in the manifest. Scripts read names through
 * `scripts/common/platform-resources.sh` or `scripts/common/platform_resources.py`.
 *
 * While `config.legacySsmParameters.enabled`, the old parameter is published
 * as well (docs/specs/platform-stack-resource-budget.md §3).
 *
 * Don't use this for a parameter a running service reads: those keep a
 * parameter of their own.
 */
export function publishResourceName(
  scope: Construct,
  id: string,
  config: AppConfig,
  props: ResourceNameProps,
): void {
  const names = namesOf(scope)[props.manifest];
  if (names.has(props.key)) {
    throw new Error(`Resource name '${props.key}' is published twice in the ${props.manifest} manifest.`);
  }
  names.set(props.key, props.value);

  if (config.legacySsmParameters.enabled) {
    new ssm.StringParameter(scope, id, {
      parameterName: `/${config.projectPrefix}/${props.key}`,
      stringValue: props.value,
      description: props.description,
      tier: ssm.ParameterTier.STANDARD,
    });
  }
}

/** The two manifest parameters, holding every name published in this stack. */
export class ResourceManifestsConstruct extends Construct {
  constructor(scope: Construct, id: string, props: { config: AppConfig }) {
    super(scope, id);
    const { config } = props;
    const stack = cdk.Stack.of(this);
    const names = namesOf(this);

    const publish = (manifest: ResourceManifest, logicalId: string, description: string): void => {
      new ssm.StringParameter(this, logicalId, {
        parameterName: `/${config.projectPrefix}/${RESOURCE_MANIFEST_PATHS[manifest]}`,
        // Lazy: constructs keep publishing names after this one is created.
        stringValue: cdk.Lazy.string({
          produce: () =>
            stack.toJsonString({
              schemaVersion: SCHEMA_VERSION,
              ...Object.fromEntries([...names[manifest]].sort(([a], [b]) => (a < b ? -1 : 1))),
            }),
        }),
        description,
        tier: ssm.ParameterTier.STANDARD,
      });
    };

    publish('deploy', 'DeployTargets', 'JSON: names of the resources the deploy scripts update');
    publish('data', 'DataResources', 'JSON: names of the tables, buckets and Memory that hold data');
  }
}
