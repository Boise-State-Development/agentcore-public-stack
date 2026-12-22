import {
  anthropicBaseUrl,
  BACKGROUND_MODEL,
  buildCodingToolGuides,
  CODEX_MODEL,
  deploymentModelId,
  CODEX_PROFILE,
  CodingToolId,
  GATEWAY_ROUTES,
  gatewayBaseUrl,
  inlineCodeSegments,
  KEY_FILE,
  KEY_PLACEHOLDER,
  keyFileSnippet,
  listModelsSnippet,
  MAIN_MODEL,
  OPEN_MODELS,
} from './coding-tool-snippets';

describe('coding tool guides', () => {
  const base = 'https://ai.example.edu/api';
  const guides = buildCodingToolGuides(base);
  const byId = (id: CodingToolId) => guides.find((g) => g.id === id)!;
  const code = (id: CodingToolId, i = 0) => byId(id).files[i].code;

  it('derives the gateway base URL as <apiBaseUrl>/v1, trailing slash or not', () => {
    expect(gatewayBaseUrl(base)).toBe('https://ai.example.edu/api/v1');
    expect(gatewayBaseUrl(base + '/')).toBe('https://ai.example.edu/api/v1');
    expect(anthropicBaseUrl(base + '/')).toBe(base);
  });

  it('has a guide for every tool, each with a check step and an https doc link', () => {
    expect(guides.map((g) => g.id)).toEqual([
      'claude-code',
      'opencode',
      'codex',
      'cursor',
      'cline',
      'continue',
      'anthropic-python',
      'openai-python',
    ]);
    for (const g of guides) {
      expect(g.files.length).toBeGreaterThan(0);
      expect(g.check.length).toBeGreaterThan(0);
      expect(g.docs.length).toBeGreaterThan(0);
      for (const d of g.docs) expect(d.url).toMatch(/^https:\/\//);
    }
  });

  it('marks only the tools the live checks ran as tested', () => {
    const tested = guides.filter((g) => g.testedWith).map((g) => g.id);
    expect(tested).toEqual([
      'claude-code',
      'opencode',
      'codex',
      'anthropic-python',
      'openai-python',
    ]);
    expect(byId('cursor').testedWith).toBeNull();
    expect(byId('cline').testedWith).toBeNull();
    expect(byId('continue').testedWith).toBeNull();
  });

  it('never carries a key: every setup reads the key file or names the placeholder', () => {
    for (const g of guides) {
      const all = g.files.map((f) => f.code).join('\n');
      expect(all.includes(KEY_FILE) || all.includes(KEY_PLACEHOLDER)).toBe(true);
    }
    expect(keyFileSnippet()).toContain(`pbpaste > ${KEY_FILE}`);
    expect(keyFileSnippet()).toContain(`chmod 600 ${KEY_FILE}`);
  });

  it('builds no host into any guide except the page base it was given', () => {
    const other = buildCodingToolGuides('https://other.example.org/api');
    const text = JSON.stringify(other);
    expect(text).not.toContain('ai.example.edu');
    expect(text).not.toMatch(/boisestate/i);
  });

  it('lists the model IDs from /v1/models with the key file', () => {
    const cmd = listModelsSnippet(base);
    expect(cmd).toContain(`curl -s ${base}/v1/models`);
    expect(cmd).toContain(`Authorization: Bearer $(cat ${KEY_FILE})`);
  });

  it('describes the three routes and which models each takes', () => {
    expect(GATEWAY_ROUTES.map((r) => r.path)).toEqual([
      '/v1/messages',
      '/v1/chat/completions',
      '/v1/responses',
    ]);
    expect(GATEWAY_ROUTES[0].models).toBe('Claude only');
    expect(GATEWAY_ROUTES[2].models).toContain('no Claude');
    expect(GATEWAY_ROUTES[2].tools).toBe('Codex');
  });

  describe('Claude Code', () => {
    const settings = () => JSON.parse(code('claude-code'));

    it('is a settings.json block with apiKeyHelper and the base URL without /v1', () => {
      expect(byId('claude-code').files[0].caption).toBe('~/.claude/settings.json');
      const s = settings();
      expect(s.apiKeyHelper).toBe(`cat ${KEY_FILE}`);
      expect(s.env.ANTHROPIC_BASE_URL).toBe(base);
      expect(s.env.ANTHROPIC_MODEL).toBe(MAIN_MODEL);
    });

    it('names Claude models as Anthropic does, so any inference profile resolves', () => {
      expect(MAIN_MODEL).toBe('claude-sonnet-4-6');
      expect(BACKGROUND_MODEL).toBe('claude-haiku-4-5');
    });

    it('pins background tasks to a model without the long-context surcharge', () => {
      expect(settings().env.ANTHROPIC_DEFAULT_HAIKU_MODEL).toBe(BACKGROUND_MODEL);
      expect(BACKGROUND_MODEL).not.toMatch(/haiku-5/);
    });

    it('turns off experimental betas, which Bedrock refuses', () => {
      // Live check r6: without it Claude Code 2.1.112 sends an anthropic-beta
      // value Bedrock answers 400 to, and does not retry.
      expect(settings().env.CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS).toBe('1');
    });

    it('says to unset a personal key and check with /status', () => {
      const check = byId('claude-code').check.join('\n');
      expect(check).toContain('unset ANTHROPIC_API_KEY');
      expect(check).toContain('/status');
    });

    it('fixes the first-run sign-in screen with hasCompletedOnboarding, not a sign-in', () => {
      const snag = byId('claude-code').snags.find((s) => s.problem.includes('sign-in screen'))!;
      expect(snag.fix).toContain("Don't pick any of them");
      expect(snag.fix).toContain('~/.claude.json');
      expect(snag.code).toBe('"hasCompletedOnboarding": true');
    });
  });

  describe('OpenCode', () => {
    const config = () => JSON.parse(code('opencode'));

    it('goes in the regular settings file and reads the key with {file:}', () => {
      expect(byId('opencode').files[0].caption).toBe('~/.config/opencode/opencode.jsonc');
      const c = config();
      expect(c.provider.anthropic.options.apiKey).toBe(`{file:${KEY_FILE}}`);
      expect(c.provider.gateway.options.apiKey).toBe(`{file:${KEY_FILE}}`);
      expect(byId('opencode').intro).not.toContain('OPENCODE_CONFIG');
    });

    it('gives the anthropic provider the /v1 base, unlike Claude Code', () => {
      expect(config().provider.anthropic.options.baseURL).toBe(`${base}/v1`);
    });

    it('adds an OpenAI-compatible provider with a hand-typed model list', () => {
      const gw = config().provider.gateway;
      expect(gw.npm).toBe('@ai-sdk/openai-compatible');
      expect(gw.options.baseURL).toBe(`${base}/v1`);
      expect(Object.keys(gw.models)).toEqual(OPEN_MODELS.map((m) => m.id));
    });

    it('offers the whitelist as an optional OpenCode 1.x tip, not in the snippet', () => {
      expect(config().provider.anthropic.whitelist).toBeUndefined();
      const snag = byId('opencode').snags.find((s) => s.code?.includes('whitelist'))!;
      expect(snag.fix).toContain('OpenCode 1.x');
    });
  });

  describe('Codex', () => {
    it('is a profile file with top-level keys before the first table', () => {
      const guide = byId('codex');
      expect(guide.files[0].caption).toBe(`~/.codex/${CODEX_PROFILE}.config.toml`);
      const toml = guide.files[0].code;
      const firstTable = toml.indexOf('\n[');
      expect(toml.indexOf('model = ')).toBeLessThan(firstTable);
      expect(toml.indexOf('model_provider = "gateway"')).toBeLessThan(firstTable);
      expect(toml).toMatch(/^\[model_providers\.gateway\]$/m);
      expect(toml).toContain(`base_url = "${base}/v1"\n`);
      expect(toml).toMatch(/^wire_api = "responses"$/m);
      expect(toml).toMatch(/^env_key = "GATEWAY_API_KEY"$/m);
      expect(toml).toContain(`model = "${CODEX_MODEL}"`);
      expect(toml).not.toContain('[profiles.');
      expect(CODEX_MODEL).toMatch(/openai\.gpt-/);
    });

    it("names the deployment's own profile of the GPT model", () => {
      const prod = buildCodingToolGuides(base, ['global.openai.gpt-5.5', 'global.anthropic.claude-sonnet-5-5']);
      const toml = prod.find((g) => g.id === 'codex')!.files[0].code;
      expect(toml).toContain('model = "global.openai.gpt-5.5"');
      expect(toml).not.toContain('us.openai.gpt-5.5');
    });

    it('exports the key from the key file in the shell profile', () => {
      expect(byId('codex').files[1].caption).toContain('~/.zshrc');
      expect(code('codex', 1)).toBe(`export GATEWAY_API_KEY="$(cat ${KEY_FILE})"`);
    });

    it('says the minimum version and to start with --profile', () => {
      const guide = byId('codex');
      expect(guide.intro).toContain('0.134');
      expect(guide.intro).toContain(`codex --profile ${CODEX_PROFILE}`);
      expect(guide.check.join('\n')).toContain('/status');
      expect(guide.snags.some((s) => s.problem.includes('Model metadata'))).toBe(true);
    });
  });

  it('warns that Cursor routes requests through its own servers', () => {
    const guide = byId('cursor');
    expect(guide.intro).toContain('through its own servers');
    expect(guide.snags.some((s) => s.problem.includes('Tab completion'))).toBe(true);
    expect(code('cursor')).toContain(`Base URL:                  ${base}/v1`);
  });

  it('gives Cline the base without /v1 for Anthropic and with /v1 for OpenAI Compatible', () => {
    expect(code('cline', 0)).toContain(`Base URL:              ${base}\n`);
    expect(code('cline', 1)).toContain(`Base URL:                  ${base}/v1\n`);
  });

  it('gives Continue a full config.yaml with the /v1 base', () => {
    const yaml = code('continue');
    expect(yaml).toMatch(/^name: /m);
    expect(yaml).toMatch(/^schema: v1$/m);
    expect(yaml).toContain(`apiBase: ${base}/v1/`);
  });

  it('gives the SDKs their own base and reads the key file', () => {
    expect(code('anthropic-python')).toContain(`base_url="${base}",`);
    expect(code('openai-python')).toContain(`base_url="${base}/v1",`);
    expect(code('openai-python')).toContain('client.chat.completions.create(');
    expect(code('openai-python')).toContain(`os.path.expanduser("${KEY_FILE}")`);
  });

  it('splits backtick text into code and plain segments', () => {
    expect(inlineCodeSegments('Run `claude` now')).toEqual([
      { text: 'Run ', code: false },
      { text: 'claude', code: true },
      { text: ' now', code: false },
    ]);
    expect(inlineCodeSegments('`/status`')).toEqual([{ text: '/status', code: true }]);
    expect(inlineCodeSegments('plain')).toEqual([{ text: 'plain', code: false }]);
  });
});

describe('deploymentModelId', () => {
  it('swaps only the inference-profile prefix', () => {
    expect(deploymentModelId('us.openai.gpt-5.5', ['global.openai.gpt-5.5'])).toBe('global.openai.gpt-5.5');
    expect(deploymentModelId('us.openai.gpt-5.5', ['global.openai.gpt-5.6-sol'])).toBe('us.openai.gpt-5.5');
    expect(deploymentModelId('zai.glm-4.7', ['zai.glm-4.7'])).toBe('zai.glm-4.7');
    expect(deploymentModelId('us.openai.gpt-5.5', [])).toBe('us.openai.gpt-5.5');
  });
});
