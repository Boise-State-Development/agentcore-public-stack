import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroCheck,
  heroClipboardDocument,
  heroClock,
  heroCpuChip,
  heroKey,
  heroWrenchScrewdriver,
} from '@ng-icons/heroicons/outline';
import {
  anthropicBaseUrl,
  buildCodingToolSnippets,
  CodingToolId,
  gatewayBaseUrl,
} from './coding-tool-snippets';

const FOCUS_RING =
  'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-secondary-accessible dark:focus-visible:outline-secondary-accessible-dark';

/**
 * "Use with coding tools": copy-only setup for the API-key gateway (`/v1`), shown on
 * the API Keys page while `features.apiKeyGateway` is on. Copy only; it calls nothing.
 */
@Component({
  selector: 'app-coding-tools-setup',
  imports: [NgIcon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  providers: [
    provideIcons({
      heroCheck,
      heroClipboardDocument,
      heroClock,
      heroCpuChip,
      heroKey,
      heroWrenchScrewdriver,
    }),
  ],
  host: { class: 'block' },
  template: `
    <div class="flex flex-col gap-5">
      <div
        class="rounded-sm border border-gray-200 bg-white p-5 dark:border-gray-700 dark:bg-gray-800"
      >
        <p
          class="text-xs/5 font-semibold uppercase tracking-wider text-secondary-accessible dark:text-secondary-accessible-dark"
        >
          Claude Code, SDKs and editor extensions
        </p>
        <div class="mt-2 flex items-center gap-3">
          <ng-icon
            name="heroWrenchScrewdriver"
            class="size-6 text-secondary-accessible dark:text-secondary-accessible-dark"
            aria-hidden="true"
          />
          <h2 class="text-xl/7 font-bold tracking-tight text-gray-900 dark:text-white">
            Use with coding tools
          </h2>
        </div>
        <p class="mt-2 text-sm/6 text-gray-600 dark:text-gray-300">
          Point a coding tool at this address and give it your API key. Usage counts against your
          quota, like the web app.
        </p>

        <dl class="mt-4 flex flex-col gap-3">
          @for (url of baseUrls(); track url.id) {
            <div>
              <dt
                [id]="'gateway-url-label-' + url.id"
                class="text-xs/5 font-medium text-gray-500 dark:text-gray-400"
              >
                {{ url.label }}
              </dt>
              <dd class="mt-1 flex items-center gap-2">
                <code
                  [attr.data-testid]="'gateway-base-url-' + url.id"
                  [attr.aria-labelledby]="'gateway-url-label-' + url.id"
                  class="block min-w-0 flex-1 break-all rounded-xs bg-gray-100 px-3 py-2 font-mono text-sm/6 text-gray-900 dark:bg-gray-900 dark:text-gray-100"
                  >{{ url.value }}</code
                >
                <button
                  type="button"
                  (click)="copy(url.value, 'base-url-' + url.id)"
                  class="inline-flex size-11 shrink-0 items-center justify-center rounded-sm text-gray-500 hover:bg-gray-100 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-700 dark:hover:text-white {{
                    focusRing
                  }}"
                  [attr.aria-label]="'Copy ' + url.label + ' base URL'"
                >
                  <ng-icon
                    [name]="
                      copied() === 'base-url-' + url.id ? 'heroCheck' : 'heroClipboardDocument'
                    "
                    class="size-5"
                    aria-hidden="true"
                  />
                </button>
              </dd>
            </div>
          }
        </dl>
        <p class="mt-2 text-xs/5 text-gray-500 dark:text-gray-400">
          Claude Code, the Anthropic SDK and Cline's Anthropic provider add
          <code class="font-mono">/v1</code> themselves, so they take the first address.
        </p>
        <p class="mt-2 text-xs/5 text-gray-500 dark:text-gray-400" data-testid="claude-code-only">
          Claude Code works with Claude models only. For open models (Kimi, GLM, Qwen) and GPT, use
          an OpenAI-format tool such as OpenCode. Codex works with GPT and Kimi K3 models only.
        </p>
        <span class="sr-only" aria-live="polite" data-testid="copy-status">{{
          copied() ? 'Copied' : ''
        }}</span>
      </div>

      <ul
        role="list"
        class="flex flex-col gap-3 rounded-sm border border-state-warning-200 bg-state-warning-50 p-4 text-sm/6 text-state-warning-900 dark:border-state-warning-800 dark:bg-state-warning-900/20 dark:text-state-warning-100"
      >
        <li class="flex gap-3">
          <ng-icon
            name="heroKey"
            class="mt-0.5 size-4 shrink-0 text-state-warning-700 dark:text-state-warning-300"
            aria-hidden="true"
          />
          <div>
            <span class="font-semibold">Use the same key in every tool.</span> You have one API key.
            Creating a new key turns off the old one everywhere at once, so paste the new key into
            each tool.
          </div>
        </li>
        <li class="flex gap-3">
          <ng-icon
            name="heroClock"
            class="mt-0.5 size-4 shrink-0 text-state-warning-700 dark:text-state-warning-300"
            aria-hidden="true"
          />
          <div>
            <span class="font-semibold">Keys expire after 90 days.</span> On that day every tool set
            up with the key stops working. Create a new key and update each tool.
          </div>
        </li>
        <li class="flex gap-3">
          <ng-icon
            name="heroCpuChip"
            class="mt-0.5 size-4 shrink-0 text-state-warning-700 dark:text-state-warning-300"
            aria-hidden="true"
          />
          <div>
            <span class="font-semibold">Keep Claude Code's background model on Haiku 4.5.</span>
            Claude Code runs small background tasks on a second model, and the setup below pins it.
            Don't use Claude Haiku 5.5 there: it bills 5× its normal rate once a prompt passes 100K
            tokens, and Claude Code's prompts often do.
          </div>
        </li>
      </ul>

      <div class="flex flex-col gap-3">
        <div
          role="tablist"
          aria-label="Coding tools"
          (keydown)="onTabKeydown($event)"
          class="flex flex-wrap gap-1 rounded-sm border border-gray-200 bg-white p-1 dark:border-gray-700 dark:bg-gray-800"
        >
          @for (tool of snippets(); track tool.id) {
            <button
              type="button"
              role="tab"
              [id]="'coding-tool-tab-' + tool.id"
              [attr.aria-selected]="selectedId() === tool.id"
              [attr.aria-controls]="'coding-tool-panel'"
              [tabindex]="selectedId() === tool.id ? 0 : -1"
              (click)="selectedId.set(tool.id)"
              [class]="
                (selectedId() === tool.id
                  ? 'bg-secondary-accessible text-white shadow-xs'
                  : 'text-gray-600 hover:bg-gray-100 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-700 dark:hover:text-white') +
                ' inline-flex min-h-11 grow items-center justify-center gap-2 rounded-xs px-3 py-2 text-sm/6 font-medium transition-colors ' +
                focusRing
              "
            >
              {{ tool.label }}
            </button>
          }
        </div>

        @if (selected(); as tool) {
          <div
            role="tabpanel"
            id="coding-tool-panel"
            [attr.aria-labelledby]="'coding-tool-tab-' + tool.id"
            class="overflow-hidden rounded-sm border border-gray-700 shadow-sm"
          >
            <div class="flex items-center justify-between gap-2 bg-gray-800 px-4 py-1">
              <span class="text-xs/5 font-medium text-gray-300">{{ tool.caption }}</span>
              <button
                type="button"
                (click)="copy(tool.code, 'snippet')"
                class="inline-flex min-h-11 items-center gap-1.5 rounded-xs px-3 text-xs/5 font-medium text-secondary-accessible-dark hover:bg-gray-700 {{
                  focusRing
                }}"
                [attr.aria-label]="'Copy ' + tool.label + ' setup'"
              >
                <ng-icon
                  [name]="copied() === 'snippet' ? 'heroCheck' : 'heroClipboardDocument'"
                  class="size-4"
                  aria-hidden="true"
                />
                {{ copied() === 'snippet' ? 'Copied' : 'Copy' }}
              </button>
            </div>
            <pre
              class="overflow-x-auto bg-gray-950 p-4 text-sm/6"
            ><code data-testid="coding-tool-snippet" class="font-mono text-gray-300">{{ tool.code }}</code></pre>
          </div>
        }
      </div>
    </div>
  `,
})
export class CodingToolsSetupComponent {
  /** The page's absolute app-api base, e.g. `https://host/api`. */
  readonly baseUrl = input.required<string>();

  protected readonly focusRing = FOCUS_RING;
  readonly selectedId = signal<CodingToolId>('claude-code');
  readonly copied = signal<string | null>(null);

  /** Two bases, by wire format: a `/v1` pasted into an Anthropic-format tool becomes `/v1/v1` (r3 #8). */
  readonly baseUrls = computed(() => [
    {
      id: 'anthropic',
      label: 'Anthropic-format tools',
      value: anthropicBaseUrl(this.baseUrl()),
    },
    {
      id: 'openai',
      label: 'OpenAI-format tools and Continue',
      value: gatewayBaseUrl(this.baseUrl()),
    },
  ]);
  readonly snippets = computed(() => buildCodingToolSnippets(this.baseUrl()));
  readonly selected = computed(
    () => this.snippets().find((s) => s.id === this.selectedId()) ?? this.snippets()[0],
  );

  copy(text: string, field: string): void {
    navigator.clipboard.writeText(text).then(() => {
      this.copied.set(field);
      setTimeout(() => this.copied.set(null), 2000);
    });
  }

  /** Arrow keys move between tool tabs (WAI-ARIA tabs pattern). */
  onTabKeydown(event: KeyboardEvent): void {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
    const ids = this.snippets().map((s) => s.id);
    const step = event.key === 'ArrowRight' ? 1 : -1;
    const next = ids[(ids.indexOf(this.selectedId()) + step + ids.length) % ids.length];
    this.selectedId.set(next);
    event.preventDefault();
    (event.currentTarget as HTMLElement)
      .querySelector<HTMLElement>(`#coding-tool-tab-${next}`)
      ?.focus();
  }
}
