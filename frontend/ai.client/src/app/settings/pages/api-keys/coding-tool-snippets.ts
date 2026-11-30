/**
 * Setup snippets for the "Use with coding tools" tab (docs/specs/api-key-coding-tool-gateway.md §5.10).
 *
 * `apiBaseUrl` is the page's absolute app-api base (e.g. `https://host/api`).
 * Anthropic-format clients append `/v1/messages` themselves, so they take the base
 * as it is; OpenAI-format clients and Continue take `<base>/v1`.
 *
 * Snippets never carry the user's key, only the `KEY_PLACEHOLDER`.
 */

export type CodingToolId =
  'claude-code' | 'anthropic-python' | 'cline' | 'continue' | 'openai-python';

export interface CodingToolSnippet {
  id: CodingToolId;
  label: string;
  /** Shown above the code block: the language, or where the text goes. */
  caption: string;
  code: string;
  /** True while the gateway route this tool needs is not built yet (`/v1/chat/completions`). */
  comingSoon: boolean;
}

export const KEY_PLACEHOLDER = 'YOUR_API_KEY';

/** Claude Code's main model. Any Claude model ID from "Available Models" works. */
export const MAIN_MODEL = 'us.anthropic.claude-sonnet-4-6';

/**
 * Claude Code's background model. Pinned to Haiku 4.5 because Haiku 5.5 bills 5x
 * above 100K prompt tokens, a size Claude Code reaches routinely (plan review r0 #21).
 */
export const BACKGROUND_MODEL = 'us.anthropic.claude-haiku-4-5-20251001-v1:0';

/** The gateway's own base, `<apiBaseUrl>/v1`: what the tab shows as "your base URL". */
export function gatewayBaseUrl(apiBaseUrl: string): string {
  return `${apiBaseUrl.replace(/\/+$/, '')}/v1`;
}

export function buildCodingToolSnippets(apiBaseUrl: string): CodingToolSnippet[] {
  const base = apiBaseUrl.replace(/\/+$/, '');
  const v1 = gatewayBaseUrl(base);
  return [
    {
      id: 'claude-code',
      label: 'Claude Code',
      caption: 'Shell (add to your shell profile to keep it)',
      comingSoon: false,
      code: `export ANTHROPIC_BASE_URL="${base}"
export ANTHROPIC_AUTH_TOKEN="${KEY_PLACEHOLDER}"
export ANTHROPIC_MODEL="${MAIN_MODEL}"
# Background tasks: keep this on a model with no long-context surcharge
export ANTHROPIC_DEFAULT_HAIKU_MODEL="${BACKGROUND_MODEL}"
export CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1

claude`,
    },
    {
      id: 'anthropic-python',
      label: 'Anthropic SDK',
      caption: 'Python (pip install anthropic)',
      comingSoon: false,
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
      comingSoon: false,
      code: `API Provider:          Anthropic
Anthropic API Key:     ${KEY_PLACEHOLDER}
Use custom base URL:   on
Base URL:              ${base}
Model:                 a Claude model that is also in your Available Models list`,
    },
    {
      id: 'continue',
      label: 'Continue',
      caption: 'YAML (~/.continue/config.yaml)',
      comingSoon: false,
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
      comingSoon: true,
      code: `from openai import OpenAI

client = OpenAI(
    base_url="${v1}",
    api_key="${KEY_PLACEHOLDER}",
)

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
