import { buildAppApiEnvironment, AppApiSsmParams } from '../lib/constructs/app-api/app-api-environment';
import { createMockConfig } from './helpers/mock-config';

/**
 * Guards the Memory Spaces env wiring on app-api. The service reads the table
 * and bucket names from `DYNAMODB_MEMORY_SPACES_TABLE_NAME` /
 * `S3_MEMORY_SPACES_BUCKET_NAME`; without them app-api falls back to the
 * default "memory-spaces" name and every read 502s (ResourceNotFoundException).
 * inference-api already sets the identical trio — app-api owns the CRUD
 * surface, so it must too.
 */
function stubParams(overrides: Partial<AppApiSsmParams> = {}): AppApiSsmParams {
  // Only the fields the env builder reads need real values; the rest are
  // filled with placeholders so the type is satisfied.
  return {
    memorySpacesTableName: 'test-project-memory-spaces',
    memorySpacesBucketName: 'test-project-memory-spaces',
    ...overrides,
  } as AppApiSsmParams;
}

describe('buildAppApiEnvironment — Memory Spaces', () => {  it('wires the table and bucket names the service reads', () => {
    const env = buildAppApiEnvironment(createMockConfig(), stubParams());

    expect(env.DYNAMODB_MEMORY_SPACES_TABLE_NAME).toBe('test-project-memory-spaces');
    expect(env.S3_MEMORY_SPACES_BUCKET_NAME).toBe('test-project-memory-spaces');
  });

  it('gates only feature existence on the flag, always wiring the names', () => {
    const off = buildAppApiEnvironment(createMockConfig(), stubParams());
    expect(off.MEMORY_SPACES_ENABLED).toBe('false');
    // Names are present even with the kill switch off — the service reads them
    // lazily, so a later flip to enabled needs no env change.
    expect(off.DYNAMODB_MEMORY_SPACES_TABLE_NAME).toBe('test-project-memory-spaces');

    const on = buildAppApiEnvironment(
      createMockConfig({ memorySpaces: { enabled: true } }),
      stubParams(),
    );
    expect(on.MEMORY_SPACES_ENABLED).toBe('true');
  });

  it('threads config.agents.enabled into the AGENTS_API_ENABLED env var', () => {
    // The mock config sets agents.enabled=false explicitly; the loadConfig default
    // is ON with a kill switch (covered in config.test.ts).
    const off = buildAppApiEnvironment(createMockConfig(), stubParams());
    expect(off.AGENTS_API_ENABLED).toBe('false');

    const on = buildAppApiEnvironment(
      createMockConfig({ agents: { enabled: true } }),
      stubParams(),
    );
    expect(on.AGENTS_API_ENABLED).toBe('true');
  });
});

describe('buildAppApiEnvironment — Shared Projects', () => {
  it('always wires the table name and gates only feature existence on the flag', () => {
    const params = stubParams({ projectsTableName: 'test-project-projects' });

    const off = buildAppApiEnvironment(createMockConfig(), params);
    expect(off.PROJECTS_ENABLED).toBe('false');
    expect(off.DYNAMODB_PROJECTS_TABLE_NAME).toBe('test-project-projects');

    const on = buildAppApiEnvironment(createMockConfig({ projects: { enabled: true } }), params);
    expect(on.PROJECTS_ENABLED).toBe('true');
  });
});

describe('buildAppApiEnvironment — direct user grants', () => {
  it('forwards the flag, off by default', () => {
    const off = buildAppApiEnvironment(createMockConfig(), stubParams());
    expect(off.USER_GRANTS_ENABLED).toBe('false');

    const on = buildAppApiEnvironment(createMockConfig({ userGrants: { enabled: true } }), stubParams());
    expect(on.USER_GRANTS_ENABLED).toBe('true');
  });
});

describe('buildAppApiEnvironment — session prewarm', () => {
  it('forwards the flag, off by default', () => {
    const off = buildAppApiEnvironment(createMockConfig(), stubParams());
    expect(off.SESSION_PREWARM_ENABLED).toBe('false');

    const on = buildAppApiEnvironment(createMockConfig({ sessionPrewarm: { enabled: true, prepareEnabled: false, prepareHoldoutPercent: 0 } }), stubParams());
    expect(on.SESSION_PREWARM_ENABLED).toBe('true');
  });
});

describe('buildAppApiEnvironment — session prewarm prepare', () => {
  it('is off by default and while session prewarm is off', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).SESSION_PREWARM_PREPARE_ENABLED).toBe('false');
    const prepareOnly = createMockConfig({ sessionPrewarm: { enabled: false, prepareEnabled: true, prepareHoldoutPercent: 0 } });
    expect(buildAppApiEnvironment(prepareOnly, stubParams()).SESSION_PREWARM_PREPARE_ENABLED).toBe('false');
  });

  it('is on only with both switches', () => {
    const both = createMockConfig({ sessionPrewarm: { enabled: true, prepareEnabled: true, prepareHoldoutPercent: 0 } });
    expect(buildAppApiEnvironment(both, stubParams()).SESSION_PREWARM_PREPARE_ENABLED).toBe('true');
  });

  it('passes the holdout percent through, and forces 0 while prepare is off', () => {
    const base = { enabled: true, prepareEnabled: true };
    expect(buildAppApiEnvironment(createMockConfig({ sessionPrewarm: { ...base, prepareHoldoutPercent: 0 } }), stubParams())
      .SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT).toBe('0');
    expect(buildAppApiEnvironment(createMockConfig({ sessionPrewarm: { ...base, prepareHoldoutPercent: 20 } }), stubParams())
      .SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT).toBe('20');
    expect(buildAppApiEnvironment(
      createMockConfig({ sessionPrewarm: { enabled: true, prepareEnabled: false, prepareHoldoutPercent: 20 } }), stubParams())
      .SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT).toBe('0');
    expect(buildAppApiEnvironment(
      createMockConfig({ sessionPrewarm: { enabled: false, prepareEnabled: true, prepareHoldoutPercent: 20 } }), stubParams())
      .SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT).toBe('0');
  });
});

describe('buildAppApiEnvironment — coding-tool gateway', () => {
  it('forwards the flag, off by default', () => {
    const off = buildAppApiEnvironment(createMockConfig(), stubParams());
    expect(off.API_KEY_GATEWAY_ENABLED).toBe('false');

    const on = buildAppApiEnvironment(createMockConfig({ apiKeyGateway: { enabled: true } }), stubParams());
    expect(on.API_KEY_GATEWAY_ENABLED).toBe('true');
  });
});

describe('buildAppApiEnvironment — compaction settings', () => {
  it('forwards the flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).COMPACTION_SETTINGS_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(createMockConfig({ compactionSettings: { enabled: true } }), stubParams());
    expect(on.COMPACTION_SETTINGS_ENABLED).toBe('true');
  });
});

describe('buildAppApiEnvironment — quota requests', () => {
  it('forwards the flag, off by default', () => {
    const off = buildAppApiEnvironment(createMockConfig(), stubParams());
    expect(off.QUOTA_REQUESTS_ENABLED).toBe('false');

    const on = buildAppApiEnvironment(createMockConfig({ quotaRequests: { enabled: true } }), stubParams());
    expect(on.QUOTA_REQUESTS_ENABLED).toBe('true');
  });

  it('forwards the field-set authoring flag both ways', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).FIELD_SET_AUTHORING_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(createMockConfig({ fieldSetAuthoring: { enabled: true } }), stubParams());
    expect(on.FIELD_SET_AUTHORING_ENABLED).toBe('true');
  });

  it('forwards the skill bundle import flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).SKILL_BUNDLE_IMPORT_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(createMockConfig({ skillBundleImport: { enabled: true } }), stubParams());
    expect(on.SKILL_BUNDLE_IMPORT_ENABLED).toBe('true');
  });

  it('forwards the skill version history flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).SKILL_VERSION_HISTORY_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(createMockConfig({ skillVersionHistory: { enabled: true } }), stubParams());
    expect(on.SKILL_VERSION_HISTORY_ENABLED).toBe('true');
  });

  it('forwards the AWS Limits flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).AWS_LIMITS_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(createMockConfig({ awsLimits: { enabled: true } }), stubParams());
    expect(on.AWS_LIMITS_ENABLED).toBe('true');
  });

  it('forwards the organize-lists flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).ORGANIZE_LISTS_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(createMockConfig({ organizeLists: { enabled: true } }), stubParams());
    expect(on.ORGANIZE_LISTS_ENABLED).toBe('true');
  });
});

describe('buildAppApiEnvironment — handoffs', () => {
  it('forwards the flag, off by default', () => {
    const off = buildAppApiEnvironment(createMockConfig(), stubParams());
    expect(off.HANDOFFS_ENABLED).toBe('false');

    const on = buildAppApiEnvironment(createMockConfig({ handoffs: { enabled: true, briefEnabled: false, suggestionsEnabled: false } }), stubParams());
    expect(on.HANDOFFS_ENABLED).toBe('true');
  });
});

describe('buildAppApiEnvironment — workflow runs', () => {
  const handoffsOn = { enabled: true, briefEnabled: false, suggestionsEnabled: false };

  it('forwards the flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).WORKFLOW_RUNS_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(
      createMockConfig({ handoffs: handoffsOn, workflowRuns: { enabled: true } }),
      stubParams(),
    );
    expect(on.WORKFLOW_RUNS_ENABLED).toBe('true');
  });

  it('stays off while handoffs are off', () => {
    const env = buildAppApiEnvironment(createMockConfig({ workflowRuns: { enabled: true } }), stubParams());
    expect(env.WORKFLOW_RUNS_ENABLED).toBe('false');
  });
});

describe('buildAppApiEnvironment — workflows', () => {
  const handoffsOn = { enabled: true, briefEnabled: false, suggestionsEnabled: false };

  it('forwards the flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).WORKFLOWS_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(
      createMockConfig({ handoffs: handoffsOn, workflowRuns: { enabled: true }, workflows: { enabled: true, promptStepsEnabled: false, checklistStepsEnabled: false } }),
      stubParams(),
    );
    expect(on.WORKFLOWS_ENABLED).toBe('true');
  });

  it('stays off while workflow runs are off', () => {
    const env = buildAppApiEnvironment(
      createMockConfig({ handoffs: handoffsOn, workflows: { enabled: true, promptStepsEnabled: false, checklistStepsEnabled: false } }),
      stubParams(),
    );
    expect(env.WORKFLOWS_ENABLED).toBe('false');
  });
});

describe('buildAppApiEnvironment — prompt steps', () => {
  const handoffsOn = { enabled: true, briefEnabled: false, suggestionsEnabled: false };
  const chain = { handoffs: handoffsOn, workflowRuns: { enabled: true } };

  it('forwards the flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).PROMPT_STEPS_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(
      createMockConfig({ ...chain, workflows: { enabled: true, promptStepsEnabled: true, checklistStepsEnabled: false } }),
      stubParams(),
    );
    expect(on.PROMPT_STEPS_ENABLED).toBe('true');
  });

  it('stays off while saved workflows are off', () => {
    const env = buildAppApiEnvironment(
      createMockConfig({ ...chain, workflows: { enabled: false, promptStepsEnabled: true, checklistStepsEnabled: false } }),
      stubParams(),
    );
    expect(env.PROMPT_STEPS_ENABLED).toBe('false');
  });
});

describe('buildAppApiEnvironment — checklist steps', () => {
  const handoffsOn = { enabled: true, briefEnabled: false, suggestionsEnabled: false };
  const chain = { handoffs: handoffsOn, workflowRuns: { enabled: true } };

  it('forwards the flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).CHECKLIST_STEPS_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(
      createMockConfig({ ...chain, workflows: { enabled: true, promptStepsEnabled: true, checklistStepsEnabled: true } }),
      stubParams(),
    );
    expect(on.CHECKLIST_STEPS_ENABLED).toBe('true');
  });

  it('stays off while prompt steps are off', () => {
    const env = buildAppApiEnvironment(
      createMockConfig({ ...chain, workflows: { enabled: true, promptStepsEnabled: false, checklistStepsEnabled: true } }),
      stubParams(),
    );
    expect(env.CHECKLIST_STEPS_ENABLED).toBe('false');
  });
});

describe('buildAppApiEnvironment — agent version pinning', () => {
  const handoffsOn = { enabled: true, briefEnabled: false, suggestionsEnabled: false };
  const workflowsOn = { enabled: true, promptStepsEnabled: false, checklistStepsEnabled: false };
  const chain = { handoffs: handoffsOn, workflowRuns: { enabled: true }, workflows: workflowsOn };

  it('forwards the flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).AGENT_VERSION_PINNING_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(
      createMockConfig({ ...chain, agentVersionPinning: { enabled: true } }),
      stubParams(),
    );
    expect(on.AGENT_VERSION_PINNING_ENABLED).toBe('true');
  });

  it('stays off while saved workflows are off', () => {
    const env = buildAppApiEnvironment(
      createMockConfig({ ...chain, workflows: { ...workflowsOn, enabled: false }, agentVersionPinning: { enabled: true } }),
      stubParams(),
    );
    expect(env.AGENT_VERSION_PINNING_ENABLED).toBe('false');
  });
});

describe('buildAppApiEnvironment — session rewind', () => {
  it('forwards the flag either way', () => {
    const on = buildAppApiEnvironment(createMockConfig({ sessionRewind: { enabled: true } }), stubParams());
    expect(on.SESSION_REWIND_ENABLED).toBe('true');

    const off = buildAppApiEnvironment(createMockConfig({ sessionRewind: { enabled: false } }), stubParams());
    expect(off.SESSION_REWIND_ENABLED).toBe('false');
  });
});

describe('buildAppApiEnvironment — session fork', () => {
  it('forwards the flag either way', () => {
    const on = buildAppApiEnvironment(createMockConfig({ sessionFork: { enabled: true } }), stubParams());
    expect(on.SESSION_FORK_ENABLED).toBe('true');
    const off = buildAppApiEnvironment(createMockConfig({ sessionFork: { enabled: false } }), stubParams());
    expect(off.SESSION_FORK_ENABLED).toBe('false');
  });
});

describe('buildAppApiEnvironment — folder sync', () => {
  it('forwards the flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).FOLDER_SYNC_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(createMockConfig({ folderSync: { enabled: true } }), stubParams());
    expect(on.FOLDER_SYNC_ENABLED).toBe('true');
  });
});

describe('buildAppApiEnvironment — source provenance', () => {
  it('forwards the flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).ATTACHMENT_PLAN_ENABLED).toBe('false');
    expect(
      buildAppApiEnvironment(createMockConfig({ attachmentPlan: { enabled: true } }), stubParams()).ATTACHMENT_PLAN_ENABLED,
    ).toBe('true');
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).SOURCE_PROVENANCE_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(
      createMockConfig({ sourceProvenance: { enabled: true } }),
      stubParams(),
    );
    expect(on.SOURCE_PROVENANCE_ENABLED).toBe('true');
  });
});

describe('buildAppApiEnvironment — release ledger', () => {
  it('forwards the flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).RELEASE_LEDGER_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(createMockConfig({ releaseLedger: { enabled: true } }), stubParams());
    expect(on.RELEASE_LEDGER_ENABLED).toBe('true');
  });
});

describe('buildAppApiEnvironment — client turn timing', () => {
  it('forwards the flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).CLIENT_TURN_TIMING_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(createMockConfig({ clientTurnTiming: { enabled: true } }), stubParams());
    expect(on.CLIENT_TURN_TIMING_ENABLED).toBe('true');
  });
});

describe('buildAppApiEnvironment — project-memory content lint (2.7)', () => {
  it('always sets the mode and sets the patterns only when there are some', () => {
    const plain = buildAppApiEnvironment(createMockConfig(), stubParams());
    expect(plain.MEMORY_LINT_MODE).toBe('warn');
    expect(plain).not.toHaveProperty('MEMORY_SENSITIVE_PATTERNS');

    const patterns = '["\\\\bS\\\\d{8}\\\\b"]';
    const set = buildAppApiEnvironment(
      createMockConfig({ memoryLint: { mode: 'block', sensitivePatterns: patterns } }),
      stubParams(),
    );
    expect(set.MEMORY_LINT_MODE).toBe('block');
    expect(set.MEMORY_SENSITIVE_PATTERNS).toBe(patterns);
  });
});

describe('buildAppApiEnvironment — dictation', () => {
  it('threads the kill switch and the language list', () => {
    const env = buildAppApiEnvironment(createMockConfig(), stubParams());
    expect(env.DICTATION_ENABLED).toBe('true');
    expect(env.DICTATION_LANGUAGES).toBe('en-US');

    const off = buildAppApiEnvironment(
      createMockConfig({ dictation: { enabled: false, languages: 'en-US,es-US' } }),
      stubParams(),
    );
    expect(off.DICTATION_ENABLED).toBe('false');
    expect(off.DICTATION_LANGUAGES).toBe('en-US,es-US');
  });
});

/**
 * Agent Templates: the admin CRUD routes and the public `/templates` picker
 * feed read the table name from `DYNAMODB_AGENT_TEMPLATES_TABLE_NAME`. Mirrors
 * the system-prompts wiring. Read by app-api only — inference-api never sets it.
 */
describe('buildAppApiEnvironment — Agent Templates', () => {
  it('wires DYNAMODB_AGENT_TEMPLATES_TABLE_NAME from the resolved table name', () => {
    const env = buildAppApiEnvironment(
      createMockConfig(),
      stubParams({ agentTemplatesTableName: 'test-project-agent-templates' }),
    );
    expect(env.DYNAMODB_AGENT_TEMPLATES_TABLE_NAME).toBe('test-project-agent-templates');
  });
});

/**
 * Guards the owner-facing upgrade offer's flag wiring.
 *
 * `apis/app_api/kb_upgrade/service.py` reads `MANAGED_KB_MIGRATION_ENABLED` from
 * THIS task's environment to decide whether to offer the upgrade at all. The
 * migration Lambdas get their own copy from `kb-migration-construct.ts`; app-api
 * was originally missed, and the failure mode is the reason this test exists:
 * the card renders `phase: "none"` for every user, forever, no matter what the
 * environment's flag is set to. It deploys clean, logs nothing, and the feature
 * is simply unreachable — the same shape as the unregistered-backend and
 * no-enrolment-surface defects before it.
 */
describe('buildAppApiEnvironment — managed KB upgrade offer', () => {
  /** The helper's own documented pattern: start from off, opt in explicitly. */
  const managedKbDefaults = () => createMockConfig().managedKb;

  it('threads config.managedKb.migrationEnabled into the env the service reads', () => {
    const on = buildAppApiEnvironment(
      createMockConfig({ managedKb: { ...managedKbDefaults(), migrationEnabled: true } }),
      stubParams(),
    );
    expect(on.MANAGED_KB_MIGRATION_ENABLED).toBe('true');
  });

  it("ships 'false' explicitly rather than omitting the variable", () => {
    // Absent and 'false' behave identically in the service (it uses an
    // allow-list of affirmative spellings), but an explicit value makes the
    // shipped state readable in the task definition rather than inferred from
    // an absence that could equally mean "someone forgot".
    const off = buildAppApiEnvironment(createMockConfig(), stubParams());
    expect(off.MANAGED_KB_MIGRATION_ENABLED).toBe('false');
    expect(Object.keys(off)).toContain('MANAGED_KB_MIGRATION_ENABLED');
  });

  it('uses the same flag as the migration worker, not a second one', () => {
    // Two independent flags would let the offer and the capability disagree —
    // a user could enrol a knowledge base that nothing will ever migrate.
    const env = buildAppApiEnvironment(
      createMockConfig({ managedKb: { ...managedKbDefaults(), migrationEnabled: true } }),
      stubParams(),
    );
    const strays = Object.keys(env).filter(
      (key) => key.startsWith('MANAGED_KB_') && key.includes('OFFER'),
    );
    expect(strays).toEqual([]);
  });
});

/**
 * Born-managed: `apis/app_api/kb_upgrade/service.py` reads `MANAGED_KB_NEW_DEFAULT`
 * to enrol newly finalized agents onto the managed backend. The migration Lambdas
 * already receive it; before this it never reached the API, so flipping the flag
 * was a no-op. These pin the wiring.
 */
describe('buildAppApiEnvironment — born-managed (NEW_DEFAULT)', () => {
  const managedKbDefaults = () => createMockConfig().managedKb;

  it('threads config.managedKb.newDefault into MANAGED_KB_NEW_DEFAULT', () => {
    const on = buildAppApiEnvironment(
      createMockConfig({ managedKb: { ...managedKbDefaults(), newDefault: true } }),
      stubParams(),
    );
    expect(on.MANAGED_KB_NEW_DEFAULT).toBe('true');
  });

  it("ships 'false' explicitly rather than omitting the variable", () => {
    const off = buildAppApiEnvironment(createMockConfig(), stubParams());
    expect(off.MANAGED_KB_NEW_DEFAULT).toBe('false');
    expect(Object.keys(off)).toContain('MANAGED_KB_NEW_DEFAULT');
  });
});

describe('buildAppApiEnvironment — knowledge-base per-file upload limit', () => {
  it('forwards KB_UPLOAD_MAX_FILE_BYTES, 50 MiB by default', () => {
    const env = buildAppApiEnvironment(createMockConfig(), stubParams());
    expect(env.KB_UPLOAD_MAX_FILE_BYTES).toBe('52428800');
  });

  it('forwards an operator-lowered limit unchanged', () => {
    const base = createMockConfig();
    const config = createMockConfig({
      managedKb: { ...base.managedKb, uploadMaxFileBytes: 10 * 1024 * 1024 },
    });
    expect(buildAppApiEnvironment(config, stubParams()).KB_UPLOAD_MAX_FILE_BYTES).toBe('10485760');
  });
});

describe('buildAppApiEnvironment — MCP elicitation', () => {
  it('forwards the flag, off by default', () => {
    expect(buildAppApiEnvironment(createMockConfig(), stubParams()).MCP_ELICITATION_ENABLED).toBe('false');
    const on = buildAppApiEnvironment(
      createMockConfig({ mcpElicitation: { enabled: true } }),
      stubParams(),
    );
    expect(on.MCP_ELICITATION_ENABLED).toBe('true');
  });
});

describe('buildAppApiEnvironment — structured extraction model id', () => {
  // The admin Task models tab shows the deployment's extraction default, which only
  // the Runtime used to receive. Same value, same on-only rule as the Runtime's copy.
  it('forwards the model id only while extraction is on', () => {
    const off = buildAppApiEnvironment(createMockConfig(), stubParams());
    expect(off.DOCUMENT_EXTRACT_MODEL_ID).toBeUndefined();

    const on = buildAppApiEnvironment(
      createMockConfig({ documentExtract: { enabled: true, modelId: 'us.anthropic.test-model' } }),
      stubParams(),
    );
    expect(on.DOCUMENT_EXTRACT_ENABLED).toBe('true');
    expect(on.DOCUMENT_EXTRACT_MODEL_ID).toBe('us.anthropic.test-model');
  });
});

describe('buildAppApiEnvironment — native sign-in', () => {
  it('writes an empty allowlist by default, which keeps native sign-in at 404', () => {
    const env = buildAppApiEnvironment(createMockConfig(), stubParams());
    expect(env.NATIVE_AUTH_REDIRECT_URIS).toBe('');
  });

  it('joins the allowlist with commas for the backend reader', () => {
    const base = createMockConfig();
    const env = buildAppApiEnvironment(
      createMockConfig({
        appApi: {
          ...base.appApi,
          nativeAuthRedirectUris: ['edu.example.agentcore://auth/callback', 'http://127.0.0.1/callback'],
        },
      }),
      stubParams(),
    );
    expect(env.NATIVE_AUTH_REDIRECT_URIS).toBe(
      'edu.example.agentcore://auth/callback,http://127.0.0.1/callback',
    );
  });
});

