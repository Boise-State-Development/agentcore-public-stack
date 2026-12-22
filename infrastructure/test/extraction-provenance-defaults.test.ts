/**
 * Structured extraction and source provenance are default-on feature switches
 * (promoted after running in production from 1.36.0, #1798). Pinned: the
 * AgentCore Runtime gets DOCUMENT_EXTRACT_ENABLED / SOURCE_PROVENANCE_ENABLED
 * only while OFF (as "false"), so an environment on the default spends none of
 * the V2 environment budget on the flags themselves. Extraction's model id is
 * written only while on, because the backend has no default for it.
 */
import { runtimeEnvironment, synthWorstCasePlatformStack } from './helpers/runtime-worst-case';

describe('extraction and provenance on the AgentCore Runtime', () => {
  it('writes no flag while both are on (the default), and the model id', () => {
    const { template } = synthWorstCasePlatformStack({
      sourceProvenance: { enabled: true },
      documentExtract: { enabled: true, modelId: 'us.anthropic.claude-haiku-4-5-20251001-v1:0' },
    });
    const env = runtimeEnvironment(template);
    expect(env).not.toHaveProperty('SOURCE_PROVENANCE_ENABLED');
    expect(env).not.toHaveProperty('DOCUMENT_EXTRACT_ENABLED');
    expect(env.DOCUMENT_EXTRACT_MODEL_ID).toBe('us.anthropic.claude-haiku-4-5-20251001-v1:0');
  });

  it('writes "false" while each is off, and no model id', () => {
    const { template } = synthWorstCasePlatformStack({
      sourceProvenance: { enabled: false },
      documentExtract: { enabled: false, modelId: 'us.anthropic.claude-haiku-4-5-20251001-v1:0' },
    });
    const env = runtimeEnvironment(template);
    expect(env.SOURCE_PROVENANCE_ENABLED).toBe('false');
    expect(env.DOCUMENT_EXTRACT_ENABLED).toBe('false');
    expect(env).not.toHaveProperty('DOCUMENT_EXTRACT_MODEL_ID');
  });
});
