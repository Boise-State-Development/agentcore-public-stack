/**
 * Setup snippets for the "Use with coding tools" tab (docs/specs/api-key-coding-tool-gateway.md §5.10).
 *
 * `apiBaseUrl` is the page's absolute app-api base (e.g. `https://host/api`).
 * Anthropic-format clients append `/v1/messages` themselves, so they take the base
 * as it is; OpenAI-format clients and Continue take `<base>/v1`.
 *
 * Claude Code takes Claude models only. Open-weight models (Kimi, GLM, Qwen) and GPT
 * are served on `/v1/chat/completions`, so they appear in the OpenAI-format
 * snippets (OpenCode, Cline's OpenAI Compatible provider). Codex speaks only the
 * Responses API, which `/v1/responses` serves for GPT and Kimi K3, not Claude.
 *
 * Snippets never carry the user's key, only the `KEY_PLACEHOLDER`.
 */

export type CodingToolId =
  'claude-code' | 'opencode' | 'codex' | 'anthropic-python' | 'cline' | 'continue' | 'openai-python';

export interface CodingToolSnippet {
  id: CodingToolId;
  label: string;
  /** Shown above the code block: the language, or where the text goes. */
  caption: string;
  code: string;
}

export const KEY_PLACEHOLDER = 'YOUR_API_KEY';

/** Claude Code's main model. Any Claude model ID from "Available Models" works. */
export const MAIN_MODEL = 'us.anthropic.claude-sonnet-4-6';

/**
 * Claude Code's background model. Pinned to Haiku 4.5 because Haiku 5.5 bills 5x
 * above 100K prompt tokens, a size Claude Code reaches routinely (plan review r0 #21).
 */
export const BACKGROUND_MODEL = 'us.anthropic.claude-haiku-4-5-20251001-v1:0';

/**
 * Open-weight models for the OpenAI-format snippets: the ones the gateway's live
 * check ran a coding task on. Any ID from "Available Models" works the same way.
 */
export const OPEN_MODELS: readonly { id: string; name: string }[] = [
  { id: 'moonshotai.kimi-k2.5', name: 'Kimi K2.5' },
  { id: 'zai.glm-4.7', name: 'GLM-4.7' },
  { id: 'qwen.qwen3-coder-next', name: 'Qwen3 Coder Next' },
];

/**
 * Codex's model: a GPT model it ran a coding task on in the gateway's live check.
 * Any GPT or Kimi K3 model ID from "Available Models" works the same way.
 */
export const CODEX_MODEL = 'us.openai.gpt-5.5';

/** The base Anthropic-format tools take, `<apiBaseUrl>` with no trailing slash; they append `/v1` themselves. */
export function anthropicBaseUrl(apiBaseUrl: string): string {
  return apiBaseUrl.replace(/\/+$/, '');
}

/** The base OpenAI-format tools and Continue take, `<apiBaseUrl>/v1`. */
export function gatewayBaseUrl(apiBaseUrl: string): string {
  return `${anthropicBaseUrl(apiBaseUrl)}/v1`;
}

export function buildCodingToolSnippets(apiBaseUrl: string): CodingToolSnippet[] {
  const base = anthropicBaseUrl(apiBaseUrl);
  const v1 = gatewayBaseUrl(base);
  const openCodeModels = OPEN_MODELS.map(
    (m) => `        "${m.id}": { "name": "${m.name}", "tool_call": true }`,
  ).join(',\n');
  return [
    {
      id: 'claude-code',
      label: 'Claude Code',
      caption: 'Shell (add to your shell profile to keep it)',
      code: `# The gateway refuses a second key, so drop any personal Anthropic key
unset ANTHROPIC_API_KEY
export ANTHROPIC_BASE_URL="${base}"
export ANTHROPIC_AUTH_TOKEN="${KEY_PLACEHOLDER}"
export ANTHROPIC_MODEL="${MAIN_MODEL}"
# Background tasks: keep this on a model with no long-context surcharge
export ANTHROPIC_DEFAULT_HAIKU_MODEL="${BACKGROUND_MODEL}"
export CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1
# Claude Code's experimental features need headers Bedrock refuses
export CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1
# If /model opus or /model sonnet says "not offered", pin it
# to a model ID from Available Models:
# export ANTHROPIC_DEFAULT_OPUS_MODEL="<Opus model ID>"
# export ANTHROPIC_DEFAULT_SONNET_MODEL="${MAIN_MODEL}"
# Claude Code works with Claude models only. For Kimi, GLM, Qwen or GPT,
# use OpenCode, Codex or Cline's OpenAI Compatible provider.

claude`,
    },
    {
      id: 'opencode',
      label: 'OpenCode',
      caption: 'JSON (opencode.json in your project, or ~/.config/opencode/opencode.json)',
      code: `{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "gateway": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "Coding-tool gateway",
      "options": {
        "baseURL": "${v1}",
        "apiKey": "${KEY_PLACEHOLDER}"
      },
      "models": {
${openCodeModels}
      }
    }
  },
  "model": "gateway/${OPEN_MODELS[0].id}"
}`,
    },
    {
      id: 'codex',
      label: 'Codex',
      caption: 'TOML (~/.codex/config.toml)',
      code: `# Codex works with GPT and Kimi K3 models (any of their IDs from
# Available Models). For Claude, use Claude Code.
model = "${CODEX_MODEL}"
model_provider = "gateway"

[model_providers.gateway]
name = "Coding-tool gateway"
base_url = "${v1}"
env_key = "GATEWAY_API_KEY"
wire_api = "responses"

# Then, in your shell profile:
# export GATEWAY_API_KEY="${KEY_PLACEHOLDER}"`,
    },
    {
      id: 'anthropic-python',
      label: 'Anthropic SDK',
      caption: 'Python (pip install anthropic)',
      code: `from anthropic import Anthropic

client = Anthropic(
    base_url="${base}",
    api_key="${KEY_PLACEHOLDER}",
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
    {
      id: 'cline',
      label: 'Cline',
      caption: 'Cline settings',
      code: `API Provider:          Anthropic
Anthropic API Key:     ${KEY_PLACEHOLDER}
Use custom base URL:   on
Base URL:              ${base}
Model:                 pick the Claude model whose name matches one in Available Models
                       (for example Claude Sonnet 4.6)

For open models (Kimi, GLM, Qwen) and GPT:
API Provider:          OpenAI Compatible
Base URL:              ${v1}
OpenAI Compatible API Key: ${KEY_PLACEHOLDER}
Model ID:              a model ID from Available Models (for example ${OPEN_MODELS[0].id})`,
    },
    {
      id: 'continue',
      label: 'Continue',
      caption: 'YAML (~/.continue/config.yaml)',
      code: `models:
  - name: Claude Sonnet
    provider: anthropic
    model: ${MAIN_MODEL}
    apiBase: ${v1}/
    apiKey: ${KEY_PLACEHOLDER}`,
    },
    {
      id: 'openai-python',
      label: 'OpenAI SDK',
      caption: 'Python (pip install openai)',
      code: `from openai import OpenAI

client = OpenAI(
    base_url="${v1}",
    api_key="${KEY_PLACEHOLDER}",
)

# model: any model ID from your Available Models list (Claude, Kimi, GLM, Qwen, GPT).
stream = client.chat.completions.create(
    model="${MAIN_MODEL}",
    messages=[{"role": "user", "content": "Hello, what can you help me with?"}],
    stream=True,
)
for chunk in stream:
    if chunk.choices and chunk.choices[0].delta.content:
        print(chunk.choices[0].delta.content, end="", flush=True)`,
    },
  ];
}
