import {
  BACKGROUND_MODEL,
  buildCodingToolSnippets,
  gatewayBaseUrl,
  KEY_PLACEHOLDER,
} from './coding-tool-snippets';

describe('coding tool snippets', () => {
  const base = 'https://ai.example.edu/api';
  const byId = (id: string) => buildCodingToolSnippets(base).find((s) => s.id === id)!;

  it('derives the gateway base URL as <apiBaseUrl>/v1, trailing slash or not', () => {
    expect(gatewayBaseUrl(base)).toBe('https://ai.example.edu/api/v1');
    expect(gatewayBaseUrl(base + '/')).toBe('https://ai.example.edu/api/v1');
  });

  it('gives Anthropic-format clients the base without /v1, since they append it', () => {
    expect(byId('claude-code').code).toContain(`export ANTHROPIC_BASE_URL="${base}"\n`);
    expect(byId('anthropic-python').code).toContain(`base_url="${base}",`);
    expect(byId('cline').code).toContain(`Base URL:              ${base}\n`);
  });

  it('gives Continue and the OpenAI SDK the /v1 base', () => {
    expect(byId('continue').code).toContain(`apiBase: ${base}/v1/`);
    expect(byId('openai-python').code).toContain(`base_url="${base}/v1",`);
  });

  it('pins Claude Code background tasks to a model without the long-context surcharge', () => {
    expect(byId('claude-code').code).toContain(
      `ANTHROPIC_DEFAULT_HAIKU_MODEL="${BACKGROUND_MODEL}"`,
    );
    expect(BACKGROUND_MODEL).not.toMatch(/haiku-5/);
  });

  it('marks only the OpenAI-format snippet coming soon (no /v1/chat/completions yet)', () => {
    const soon = buildCodingToolSnippets(base)
      .filter((s) => s.comingSoon)
      .map((s) => s.id);
    expect(soon).toEqual(['openai-python']);
  });

  it('never carries a key, only the placeholder', () => {
    for (const s of buildCodingToolSnippets(base)) {
      expect(s.code).toContain(KEY_PLACEHOLDER);
    }
  });
});
