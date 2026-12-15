/**
 * Setup guides for the "Use with coding tools" tab (docs/specs/api-key-coding-tool-gateway.md §5.10).
 *
 * `apiBaseUrl` is the page's absolute app-api base (e.g. `https://host/api`), built from
 * the deployment the SPA runs on, so nothing here names a host.
 * Anthropic-format clients append `/v1/messages` themselves, so they take the base
 * as it is; OpenAI-format clients, OpenCode and Continue take `<base>/v1`.
 *
 * Every snippet reads the key from `KEY_FILE` (or names `KEY_PLACEHOLDER` where a tool
 * only takes a pasted key), so no snippet ever carries the user's key.
 *
 * Text fields may wrap code in backticks; the component renders those as `<code>`.
 * The configs that are marked `tested` are the ones live checks r6-r9 ran against dev.
 */

export type CodingToolId =
  | 'claude-code'
  | 'opencode'
  | 'codex'
  | 'cursor'
  | 'cline'
  | 'continue'
  | 'anthropic-python'
  | 'openai-python';

export interface CodeBlock {
  /** Where the text goes (a file path, or "Terminal"). */
  caption: string;
  code: string;
}

export interface DocLink {
  label: string;
  url: string;
}

export interface Snag {
  problem: string;
  fix: string;
  /** Optional text to copy for the fix. */
  code?: string;
}

export interface CodingToolGuide {
  id: CodingToolId;
  label: string;
  /** Which gateway route the tool uses, and what that means for models. */
  route: string;
  /** What we ran it with against the gateway, or null when we have not. */
  testedWith: string | null;
  intro: string;
  files: CodeBlock[];
  check: string[];
  snags: Snag[];
  docs: DocLink[];
}

export interface GatewayRoute {
  format: string;
  path: string;
  models: string;
  tools: string;
}

export const KEY_PLACEHOLDER = 'YOUR_API_KEY';

/** One file holds the key, so a new key means editing one file, not every tool. */
export const KEY_FILE = '~/.ai-gateway-key';

/**
 * Claude Code's main model, as Anthropic names it. The gateway maps an Anthropic name to
 * the one catalog row it names, whichever inference profile the deployment catalogs
 * (`us.` in dev, `global.` in prod). Any Claude model ID from `/v1/models` works too.
 */
export const MAIN_MODEL = 'claude-sonnet-4-6';

/**
 * Claude Code's background model. Pinned to Haiku 4.5 because Haiku 5.5 bills 5x
 * above 100K prompt tokens, a size Claude Code reaches routinely (plan review r0 #21).
 */
export const BACKGROUND_MODEL = 'claude-haiku-4-5';

/**
 * Models for OpenCode's OpenAI-compatible provider: ones live check r8 ran a coding
 * task on through OpenCode. Any ID from `/v1/models` that the route serves works.
 */
export const OPEN_MODELS: readonly { id: string; name: string }[] = [
  { id: 'moonshotai.kimi-k2.5', name: 'Kimi K2.5' },
  { id: 'zai.glm-4.7', name: 'GLM-4.7' },
  { id: 'qwen.qwen3-coder-next', name: 'Qwen3 Coder Next' },
  { id: 'us.openai.gpt-5.5', name: 'GPT-5.5' },
];

/**
 * Codex's model: a GPT model it ran a coding task on in live check r9.
 * Any GPT or Kimi K3 model ID from `/v1/models` works the same way.
 */
export const CODEX_MODEL = 'us.openai.gpt-5.5';

/** The Codex profile name: `codex --profile gateway` reads `~/.codex/gateway.config.toml`. */
export const CODEX_PROFILE = 'gateway';

const PROFILE_PREFIX = /^(?:us|us-gov|eu|apac|jp|au|ca|global)\./;

/**
 * `id` as this deployment catalogs it: the id in `modelIds` (the user's models) that differs
 * from `id` only by its inference-profile prefix, or `id` itself when none does. A non-Claude
 * id has no Anthropic name to map, so a `us.` id in a snippet is a 404 on a `global.` catalog.
 */
export function deploymentModelId(id: string, modelIds: readonly string[]): string {
  const bare = id.replace(PROFILE_PREFIX, '');
  return modelIds.find((m) => m.replace(PROFILE_PREFIX, '') === bare) ?? id;
}

/** The base Anthropic-format tools take, `<apiBaseUrl>` with no trailing slash; they append `/v1` themselves. */
export function anthropicBaseUrl(apiBaseUrl: string): string {
  return apiBaseUrl.replace(/\/+$/, '');
}

/** The base OpenAI-format tools, OpenCode and Continue take, `<apiBaseUrl>/v1`. */
export function gatewayBaseUrl(apiBaseUrl: string): string {
  return `${anthropicBaseUrl(apiBaseUrl)}/v1`;
}

/** The three wire formats the gateway serves, and which models each takes. */
export const GATEWAY_ROUTES: readonly GatewayRoute[] = [
  {
    format: 'Anthropic Messages',
    path: '/v1/messages',
    models: 'Claude only',
    tools: 'Claude Code, Anthropic SDK, Cline (Anthropic), Continue, OpenCode (anthropic)',
  },
  {
    format: 'OpenAI Chat Completions',
    path: '/v1/chat/completions',
    models: 'Claude, GPT and open models (Kimi, GLM, Qwen)',
    tools: 'OpenCode, Cursor, Cline (OpenAI Compatible), OpenAI SDK',
  },
  {
    format: 'OpenAI Responses',
    path: '/v1/responses',
    models: 'GPT and Kimi K3, no Claude. GPT-6.1 Sol and 6.2 Sol can code only here.',
    tools: 'Codex',
  },
];

/** Saves the key once; every snippet reads this file. */
export function keyFileSnippet(): string {
  return `# macOS: copy your key from this page first, then run:
pbpaste > ${KEY_FILE}
chmod 600 ${KEY_FILE}

# Linux: open the file in an editor, paste the key, save, then run:
# chmod 600 ${KEY_FILE}`;
}

/** Lists the model IDs this key may use on the gateway (`GET /v1/models`). */
export function listModelsSnippet(apiBaseUrl: string): string {
  return `curl -s ${gatewayBaseUrl(apiBaseUrl)}/models \\
  -H "Authorization: Bearer $(cat ${KEY_FILE})" \\
  | python3 -c 'import json,sys; [print(m["id"]) for m in json.load(sys.stdin)["data"]]'`;
}

/** `modelIds`: the user's model IDs, so GPT and open-model snippets name this deployment's ids. */
export function buildCodingToolGuides(apiBaseUrl: string, modelIds: readonly string[] = []): CodingToolGuide[] {
  const base = anthropicBaseUrl(apiBaseUrl);
  const v1 = gatewayBaseUrl(base);
  const openModels = OPEN_MODELS.map((m) => ({ ...m, id: deploymentModelId(m.id, modelIds) }));
  const codexModel = deploymentModelId(CODEX_MODEL, modelIds);
  const openCodeModels = openModels.map(
    (m) => `        "${m.id}": { "name": "${m.name}", "tool_call": true }`,
  ).join(',\n');
  return [
    {
      id: 'claude-code',
      label: 'Claude Code',
      route: '/v1/messages: Claude models only',
      testedWith: 'Claude Code 2.1.112',
      intro:
        'Put this in `~/.claude/settings.json` to use the gateway in every project, or in `.claude/settings.local.json` for one project. If the file already has settings, add these keys to it. Claude Code reads the key from your key file with `apiKeyHelper`.',
      files: [
        {
          caption: '~/.claude/settings.json',
          code: `{
  "apiKeyHelper": "cat ${KEY_FILE}",
  "env": {
    "ANTHROPIC_BASE_URL": "${base}",
    "ANTHROPIC_MODEL": "${MAIN_MODEL}",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "${BACKGROUND_MODEL}",
    "CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY": "1",
    "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1"
  }
}`,
        },
      ],
      check: [
        'Run `unset ANTHROPIC_API_KEY` if you ever set a personal Anthropic key, then start `claude`.',
        'Type `/status`. It should show the gateway address and `apiKeyHelper` as the credential.',
        'Send a short message. A normal reply means it works.',
      ],
      snags: [
        {
          problem:
            'A sign-in screen with three choices (Claude account, 3rd party, Anthropic Console) appears on first start.',
          fix: "Don't pick any of them. Quit Claude Code. In `~/.claude.json` (a different file from `~/.claude/settings.json`), set `hasCompletedOnboarding` to `true`, then start `claude` again.",
          code: '"hasCompletedOnboarding": true',
        },
        {
          problem: 'Every request fails with 404.',
          fix: '`ANTHROPIC_BASE_URL` must end in `/api`, not `/api/v1`. Claude Code adds `/v1` itself.',
        },
        {
          problem: 'Startup warns about two credentials, or `/status` names `ANTHROPIC_API_KEY`.',
          fix: 'Run `unset ANTHROPIC_API_KEY` and remove that export from your shell profile. The gateway refuses a second key.',
        },
        {
          problem: '`/model opus` or `/model sonnet` says the model is not offered.',
          fix: 'Add `ANTHROPIC_DEFAULT_OPUS_MODEL` or `ANTHROPIC_DEFAULT_SONNET_MODEL` to the `env` block, set to a Claude ID from `/v1/models`.',
        },
        {
          problem: 'You want Kimi, GLM, Qwen or GPT.',
          fix: 'Claude Code works with Claude only. Use OpenCode or Codex for those.',
        },
      ],
      docs: [
        {
          label: 'Connect Claude Code to an LLM gateway',
          url: 'https://code.claude.com/docs/en/llm-gateway-connect',
        },
        { label: 'Claude Code settings files', url: 'https://code.claude.com/docs/en/settings' },
      ],
    },
    {
      id: 'opencode',
      label: 'OpenCode',
      route: '/v1/messages for Claude, /v1/chat/completions for GPT and open models',
      testedWith: 'OpenCode 1.15.11; settings also read correctly by 2.4.4',
      intro:
        'Put this in your regular settings file, `~/.config/opencode/opencode.jsonc`, or in `opencode.json` at the root of one project. If the file already has settings, merge these keys into it. The `{file:...}` lines read your key file, so the key never sits in the settings.',
      files: [
        {
          caption: '~/.config/opencode/opencode.jsonc',
          code: `{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "anthropic": {
      "options": {
        "baseURL": "${v1}",
        "apiKey": "{file:${KEY_FILE}}"
      }
    },
    "gateway": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "Coding-tool gateway",
      "options": {
        "baseURL": "${v1}",
        "apiKey": "{file:${KEY_FILE}}"
      },
      "models": {
${openCodeModels}
      }
    }
  },
  "model": "anthropic/claude-sonnet-4-6",
  "small_model": "anthropic/claude-haiku-4-5"
}`,
        },
      ],
      check: [
        'Run `opencode models gateway`. It should list the models in the `gateway` block.',
        'Start `opencode`, pick a model with `/models`, and send a short message.',
      ],
      snags: [
        {
          problem: 'Claude requests fail with 404.',
          fix: "OpenCode's anthropic `baseURL` ends in `/api/v1`. That differs from Claude Code, which takes `/api`.",
        },
        {
          problem: 'A GPT or open model you can use is not in the list.',
          fix: 'OpenCode cannot read `/v1/models` for a custom provider, so type each ID into the `gateway` block by hand. Get the IDs with the `/v1/models` command above.',
        },
        {
          problem: 'The model list shows Claude models the gateway does not serve.',
          fix: 'OpenCode lists every Claude model it knows. Pick one that `/v1/models` lists. On OpenCode 1.x you can hide the rest with a `whitelist` in the anthropic block (OpenCode 2.x ignores it).',
          code: '"whitelist": ["claude-sonnet-4-6", "claude-haiku-4-5"]',
        },
        {
          problem: "OpenCode's cost figure looks wrong.",
          fix: 'It uses public list prices. Your real usage is the quota this platform shows.',
        },
      ],
      docs: [
        { label: 'OpenCode providers', url: 'https://opencode.ai/docs/providers/' },
        { label: 'OpenCode config and {file:} variables', url: 'https://opencode.ai/docs/config/' },
      ],
    },
    {
      id: 'codex',
      label: 'Codex',
      route: '/v1/responses: GPT and Kimi K3 models, no Claude',
      testedWith: 'Codex 0.173.0',
      intro: `Needs Codex 0.134 or later (check with \`codex --version\`). Put the gateway in its own profile file, \`~/.codex/${CODEX_PROFILE}.config.toml\`, and start Codex with \`codex --profile ${CODEX_PROFILE}\`. Plain \`codex\` keeps your ChatGPT sign-in.`,
      files: [
        {
          caption: `~/.codex/${CODEX_PROFILE}.config.toml`,
          code: `# These two lines must stay above the first [table] line.
model = "${codexModel}"
model_provider = "gateway"

[model_providers.gateway]
name = "Coding-tool gateway"
base_url = "${v1}"
env_key = "GATEWAY_API_KEY"
wire_api = "responses"`,
        },
        {
          caption: '~/.zshrc (or your shell profile), then open a new terminal',
          code: `export GATEWAY_API_KEY="$(cat ${KEY_FILE})"`,
        },
      ],
      check: [
        `Start \`codex --profile ${CODEX_PROFILE}\` and type \`/status\`. It should show the \`gateway\` provider and the model.`,
        'Send `Reply with exactly: gateway-ok` and expect that reply.',
      ],
      snags: [
        {
          problem: 'Codex shows its ChatGPT sign-in screen.',
          fix: `Start it with \`--profile ${CODEX_PROFILE}\`. If you put the settings in \`~/.codex/config.toml\` instead, \`model\` and \`model_provider\` must come before any \`[table]\` heading. Below one, Codex silently ignores them.`,
        },
        {
          problem: 'Codex refuses a `[profiles.gateway]` table in `config.toml`.',
          fix: `Codex 0.134 and later no longer read that table. Move its settings into \`~/.codex/${CODEX_PROFILE}.config.toml\` as above and delete the table.`,
        },
        {
          problem: 'Codex says the key is missing.',
          fix: 'Open a new terminal after editing your shell profile, or run `source ~/.zshrc`.',
        },
        {
          problem: 'Codex warns "Model metadata for ... not found".',
          fix: 'Harmless. Codex uses default settings for model IDs it does not know.',
        },
        {
          problem: 'You want Claude.',
          fix: 'Codex cannot use Claude here. Use Claude Code or OpenCode.',
        },
      ],
      docs: [
        {
          label: 'Codex: connect to a gateway',
          url: 'https://learn.chatgpt.com/docs/enterprise/connect-to-a-gateway',
        },
        {
          label: 'Codex profiles and model providers',
          url: 'https://learn.chatgpt.com/docs/config-file/config-advanced',
        },
      ],
    },
    {
      id: 'cursor',
      label: 'Cursor',
      route: '/v1/chat/completions',
      testedWith: null,
      intro:
        'Cursor is set up in its settings screen, not a file. Cursor sends every request through its own servers before it reaches this gateway, so your prompts and code pass through Cursor. Check that this is allowed for the data you work with.',
      files: [
        {
          caption: 'Cursor Settings > Models',
          code: `OpenAI API Key:            ${KEY_PLACEHOLDER}
Override OpenAI Base URL:  on
Base URL:                  ${v1}
Models:                    add each model ID from /v1/models by hand`,
        },
      ],
      check: ['Pick one of the models you added in the chat panel and send a short message.'],
      snags: [
        {
          problem: 'Tab completion does not use the gateway.',
          fix: "That's expected. Cursor's tab completion always uses Cursor's own models.",
        },
        {
          problem: 'There is no Override OpenAI Base URL setting.',
          fix: 'Your Cursor version or plan does not offer it. Use another tool from this page.',
        },
      ],
      docs: [
        {
          label: 'Cursor: bring your own API key',
          url: 'https://docs.grok.com/build/agents-window/help/models-and-usage/api-keys',
        },
      ],
    },
    {
      id: 'cline',
      label: 'Cline',
      route: '/v1/messages for Claude, /v1/chat/completions for GPT and open models',
      testedWith: null,
      intro:
        'Set Cline up in its settings panel (the gear icon). Use the first block for Claude, the second for GPT and open models.',
      files: [
        {
          caption: 'Cline settings: Claude',
          code: `API Provider:          Anthropic
Anthropic API Key:     ${KEY_PLACEHOLDER}
Use custom base URL:   on
Base URL:              ${base}
Model:                 pick the Claude model whose name matches one in /v1/models
                       (for example Claude Sonnet 4.6)`,
        },
        {
          caption: 'Cline settings: GPT and open models',
          code: `API Provider:              OpenAI Compatible
Base URL:                  ${v1}
OpenAI Compatible API Key: ${KEY_PLACEHOLDER}
Model ID:                  a model ID from /v1/models (for example ${openModels[0].id})`,
        },
      ],
      check: ['Send a short message in the Cline panel.'],
      snags: [
        {
          problem: 'Claude requests fail with 404.',
          fix: "The Anthropic provider's base URL ends in `/api`; the OpenAI Compatible one ends in `/api/v1`.",
        },
      ],
      docs: [
        {
          label: 'Cline: Anthropic provider',
          url: 'https://docs.cline.bot/provider-config/anthropic',
        },
        {
          label: 'Cline: OpenAI Compatible provider',
          url: 'https://docs.cline.bot/provider-config/openai-compatible',
        },
      ],
    },
    {
      id: 'continue',
      label: 'Continue',
      route: '/v1/messages: Claude models only',
      testedWith: null,
      intro:
        'Put this in `~/.continue/config.yaml`. If the file already has models, add this one to the list.',
      files: [
        {
          caption: '~/.continue/config.yaml',
          code: `name: My Config
version: 1.0.0
schema: v1
models:
  - name: Claude Sonnet
    provider: anthropic
    model: ${MAIN_MODEL}
    apiBase: ${v1}/
    apiKey: ${KEY_PLACEHOLDER}`,
        },
      ],
      check: ['Pick "Claude Sonnet" in the Continue chat panel and send a short message.'],
      snags: [],
      docs: [
        { label: 'Continue config.yaml reference', url: 'https://docs.continue.dev/reference' },
      ],
    },
    {
      id: 'anthropic-python',
      label: 'Anthropic SDK',
      route: '/v1/messages: Claude models only',
      testedWith: 'anthropic 2.15.0 (Python)',
      intro: 'For scripts and notebooks. Install with `pip install anthropic`.',
      files: [
        {
          caption: 'Python',
          code: `import os
from anthropic import Anthropic

client = Anthropic(
    base_url="${base}",
    api_key=open(os.path.expanduser("${KEY_FILE}")).read().strip(),
)

# Stream: a call that waits over 60 seconds for a whole answer is cut off.
with client.messages.stream(
    model="${MAIN_MODEL}",
    max_tokens=1024,
    messages=[{"role": "user", "content": "Hello, what can you help me with?"}],
) as stream:
    for text in stream.text_stream:
        print(text, end="", flush=True)`,
        },
      ],
      check: ['Run the script. It should print a reply.'],
      snags: [],
      docs: [
        {
          label: 'Anthropic Python SDK',
          url: 'https://github.com/anthropics/anthropic-sdk-python',
        },
      ],
    },
    {
      id: 'openai-python',
      label: 'OpenAI SDK',
      route: '/v1/chat/completions: Claude, GPT and open models',
      testedWith: 'openai 3.61.0 (Python)',
      intro: 'For scripts and notebooks. Install with `pip install openai`.',
      files: [
        {
          caption: 'Python',
          code: `import os
from openai import OpenAI

client = OpenAI(
    base_url="${v1}",
    api_key=open(os.path.expanduser("${KEY_FILE}")).read().strip(),
)

# model: any model ID from /v1/models (Claude, Kimi, GLM, Qwen, GPT).
stream = client.chat.completions.create(
    model="${MAIN_MODEL}",
    messages=[{"role": "user", "content": "Hello, what can you help me with?"}],
    stream=True,
)
for chunk in stream:
    if chunk.choices and chunk.choices[0].delta.content:
        print(chunk.choices[0].delta.content, end="", flush=True)`,
        },
      ],
      check: ['Run the script. It should print a reply.'],
      snags: [],
      docs: [{ label: 'OpenAI Python SDK', url: 'https://github.com/openai/openai-python' }],
    },
  ];
}

/** Splits text on backticks so the template can show the odd segments as `<code>`. */
export function inlineCodeSegments(text: string): { text: string; code: boolean }[] {
  return text
    .split('`')
    .map((part, i) => ({ text: part, code: i % 2 === 1 }))
    .filter((s) => s.text !== '');
}
