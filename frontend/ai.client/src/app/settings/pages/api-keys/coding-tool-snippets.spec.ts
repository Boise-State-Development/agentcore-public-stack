import {
  anthropicBaseUrl,
  BACKGROUND_MODEL,
  buildCodingToolSnippets,
  CODEX_MODEL,
  gatewayBaseUrl,
  KEY_PLACEHOLDER,
  OPEN_MODELS,
} from './coding-tool-snippets';

describe('coding tool snippets', () => {
  const base = 'https://ai.example.edu/api';
  const byId = (id: string) => buildCodingToolSnippets(base).find((s) => s.id === id)!;

  it('derives the gateway base URL as <apiBaseUrl>/v1, trailing slash or not', () => {
    expect(gatewayBaseUrl(base)).toBe('https://ai.example.edu/api/v1');
    expect(gatewayBaseUrl(base + '/')).toBe('https://ai.example.edu/api/v1');
    expect(anthropicBaseUrl(base + '/')).toBe(base);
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

  it('unsets a personal ANTHROPIC_API_KEY before Claude Code sets the gateway token', () => {
    const code = byId('claude-code').code;
    expect(code).toMatch(/^unset ANTHROPIC_API_KEY$/m);
    expect(code.indexOf('unset ANTHROPIC_API_KEY')).toBeLessThan(
      code.indexOf('ANTHROPIC_AUTH_TOKEN'),
    );
  });

  it('turns off Claude Code experimental betas, which Bedrock refuses', () => {
    // Live check r6: without it Claude Code 2.1.112 sends an anthropic-beta
    // value Bedrock answers 400 to, and does not retry.
    expect(byId('claude-code').code).toMatch(/^export CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1$/m);
  });

  it('offers the Opus and Sonnet pins commented out, so they change nothing by default', () => {
    const code = byId('claude-code').code;
    expect(code).toMatch(/^# export ANTHROPIC_DEFAULT_OPUS_MODEL=/m);
    expect(code).toMatch(/^# export ANTHROPIC_DEFAULT_SONNET_MODEL=/m);
  });

  it('tells Cline users to pick the model by its display name', () => {
    expect(byId('cline').code).toContain(
      'pick the Claude model whose name matches one in Available Models',
    );
    expect(byId('cline').code).toContain('Claude Sonnet 4.6');
  });

  it('gives a working OpenAI SDK example against /v1/chat/completions', () => {
    const code = byId('openai-python').code;
    expect(code).toContain('from openai import OpenAI');
    expect(code).toContain(`api_key="${KEY_PLACEHOLDER}",`);
    expect(code).toContain('client.chat.completions.create(');
    expect(code).toMatch(/model="us\.anthropic\.claude-/);
  });

  it('gives OpenCode an OpenAI-compatible provider on /v1 with open models', () => {
    const code = byId('opencode').code;
    const config = JSON.parse(code.replace(KEY_PLACEHOLDER, 'k'));
    const provider = config.provider.gateway;
    expect(provider.npm).toBe('@ai-sdk/openai-compatible');
    expect(provider.options.baseURL).toBe(`${base}/v1`);
    expect(Object.keys(provider.models)).toEqual(OPEN_MODELS.map((m) => m.id));
    expect(config.model).toBe(`gateway/${OPEN_MODELS[0].id}`);
  });

  it('gives Cline an OpenAI Compatible block for open models on /v1', () => {
    const code = byId('cline').code;
    expect(code).toContain('API Provider:          OpenAI Compatible');
    expect(code).toContain(`Base URL:              ${base}/v1\n`);
  });

  it('gives Codex a Responses provider on /v1 with its key from an env var', () => {
    // Codex 0.173 speaks only the Responses API (wire_api = "chat" is gone).
    const code = byId('codex').code;
    expect(code).toMatch(/^model_provider = "gateway"$/m);
    expect(code).toMatch(/^\[model_providers\.gateway\]$/m);
    expect(code).toContain(`base_url = "${base}/v1"\n`);
    expect(code).toMatch(/^wire_api = "responses"$/m);
    expect(code).toMatch(/^env_key = "GATEWAY_API_KEY"$/m);
    expect(code).toContain(`model = "${CODEX_MODEL}"`);
    expect(CODEX_MODEL).toMatch(/openai\.gpt-/);
    // The key is never in the TOML itself, only in the shell line.
    expect(code).toMatch(new RegExp(`^# export GATEWAY_API_KEY="${KEY_PLACEHOLDER}"$`, 'm'));
  });

  it('says Claude Code stays Claude-only', () => {
    expect(byId('claude-code').code).toContain('# Claude Code works with Claude models only.');
  });

  it('never carries a key, only the placeholder', () => {
    for (const s of buildCodingToolSnippets(base)) {
      expect(s.code).toContain(KEY_PLACEHOLDER);
    }
  });
});
