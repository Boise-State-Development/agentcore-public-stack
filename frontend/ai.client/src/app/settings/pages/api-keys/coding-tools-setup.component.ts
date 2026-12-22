import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroArrowTopRightOnSquare,
  heroCheck,
  heroCheckCircle,
  heroClipboardDocument,
  heroClock,
  heroCpuChip,
  heroExclamationTriangle,
  heroKey,
  heroScale,
  heroWrenchScrewdriver,
} from '@ng-icons/heroicons/outline';
import {
  anthropicBaseUrl,
  buildCodingToolGuides,
  CodingToolId,
  GATEWAY_ROUTES,
  gatewayBaseUrl,
  inlineCodeSegments,
  KEY_FILE,
  keyFileSnippet,
  listModelsSnippet,
} from './coding-tool-snippets';

const FOCUS_RING =
  'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-secondary-accessible dark:focus-visible:outline-secondary-accessible-dark';

const CARD = 'rounded-lg border border-gray-200 bg-white p-5 dark:border-white/10 dark:bg-gray-800';

/**
 * "Use with coding tools": copy-only setup for the API-key gateway (`/v1`), shown on
 * the API Keys page while `features.apiKeyGateway` is on. Copy only; it calls nothing.
 */
@Component({
  selector: 'app-coding-tools-setup',
  imports: [NgIcon, NgTemplateOutlet],
  changeDetection: ChangeDetectionStrategy.OnPush,
  providers: [
    provideIcons({
      heroArrowTopRightOnSquare,
      heroCheck,
      heroCheckCircle,
      heroClipboardDocument,
      heroClock,
      heroCpuChip,
      heroExclamationTriangle,
      heroKey,
      heroScale,
      heroWrenchScrewdriver,
    }),
  ],
  host: { class: 'block' },
  template: `
    <!-- Text with backtick-wrapped code, shown with <code> for those parts. -->
    <ng-template #rich let-text>
      @for (s of segments(text); track $index) {
        @if (s.code) {
          <code
            class="rounded-xs bg-gray-100 px-1 py-0.5 font-mono text-gray-900 dark:bg-gray-900 dark:text-gray-100"
            >{{ s.text }}</code
          >
        } @else {
          <span>{{ s.text }}</span>
        }
      }
    </ng-template>

    <ng-template #codeBlock let-caption="caption" let-code="code" let-copyId="copyId">
      <div class="overflow-hidden rounded-lg border border-gray-700 shadow-sm">
        <div class="flex items-center justify-between gap-2 bg-gray-800 px-4 py-1">
          <span class="min-w-0 break-all font-mono text-xs/5 font-medium text-gray-300">{{
            caption
          }}</span>
          <button
            type="button"
            (click)="copy(code, copyId)"
            class="inline-flex min-h-11 shrink-0 items-center gap-1.5 rounded-xs px-3 text-xs/5 font-medium text-secondary-accessible-dark hover:bg-gray-700 {{
              focusRing
            }}"
            [attr.aria-label]="'Copy ' + caption"
          >
            <ng-icon
              [name]="copied() === copyId ? 'heroCheck' : 'heroClipboardDocument'"
              class="size-4"
              aria-hidden="true"
            />
            {{ copied() === copyId ? 'Copied' : 'Copy' }}
          </button>
        </div>
        <pre
          class="overflow-x-auto bg-gray-950 p-4 text-sm/6"
        ><code data-testid="coding-tool-snippet" class="font-mono text-gray-300">{{ code }}</code></pre>
      </div>
    </ng-template>

    <!-- A numbered marker for a step heading. -->
    <ng-template #stepNumber let-n>
      <span
        class="flex size-7 shrink-0 items-center justify-center rounded-full bg-secondary-accessible text-sm/6 font-semibold text-white dark:bg-secondary-accessible-dark dark:text-gray-950"
        aria-hidden="true"
        >{{ n }}</span
      >
    </ng-template>

    <div class="flex flex-col gap-6">
      <div [class]="card">
        <div class="flex items-start gap-3">
          <div
            class="flex size-10 shrink-0 items-center justify-center rounded-lg bg-secondary-50 text-secondary-accessible dark:bg-secondary-900/30 dark:text-secondary-accessible-dark"
          >
            <ng-icon name="heroWrenchScrewdriver" class="size-5" aria-hidden="true" />
          </div>
          <div>
            <h3 class="text-base/7 font-semibold text-gray-900 dark:text-white">
              Use with coding tools
            </h3>
            <p class="text-sm/6 text-gray-600 dark:text-gray-300">
              Claude Code, Codex, OpenCode, SDKs and editor extensions all work. Point the tool at
              one of these addresses and give it your API key; usage counts against your quota, like
              the web app.
            </p>
          </div>
        </div>

        <dl class="mt-4 grid gap-4 md:grid-cols-2">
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
                  class="block min-w-0 flex-1 break-all rounded-lg bg-gray-100 px-3 py-2 font-mono text-sm/6 text-gray-900 dark:bg-gray-900 dark:text-gray-100"
                  >{{ url.value }}</code
                >
                <button
                  type="button"
                  (click)="copy(url.value, 'base-url-' + url.id)"
                  class="inline-flex size-11 shrink-0 items-center justify-center rounded-lg text-gray-500 hover:bg-gray-100 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-700 dark:hover:text-white {{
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
        <p class="mt-3 text-xs/5 text-gray-500 dark:text-gray-400">
          Claude Code, the Anthropic SDK and Cline's Anthropic provider add
          <code class="font-mono">/v1</code> themselves, so they take the first address. OpenCode
          and the OpenAI-format tools take the second.
        </p>
        <span class="sr-only" aria-live="polite" data-testid="copy-status">{{
          copied() ? 'Copied' : ''
        }}</span>
      </div>

      <section [class]="card" aria-labelledby="coding-tools-step-key">
        <h3
          id="coding-tools-step-key"
          class="flex items-center gap-3 text-base/7 font-semibold text-gray-900 dark:text-white"
        >
          <ng-container [ngTemplateOutlet]="stepNumber" [ngTemplateOutletContext]="{ $implicit: 1 }" />
          Save your key in one file
        </h3>
        <p class="mt-2 text-sm/6 text-gray-600 dark:text-gray-300">
          Every setup below reads your key from
          <code class="font-mono text-gray-900 dark:text-gray-100">{{ keyFile }}</code>, so the key
          never sits in a settings file you might share. Paths on this page are for macOS and Linux.
        </p>
        <ul role="list" class="mt-3 grid gap-3 text-sm/6 text-gray-700 sm:grid-cols-2 dark:text-gray-300">
          <li class="flex gap-2.5">
            <ng-icon name="heroKey" class="mt-0.5 size-4 shrink-0 text-gray-400" aria-hidden="true" />
            <div>
              <span class="font-semibold text-gray-900 dark:text-white">Use the same key in every tool.</span>
              You have one API key, and a new one turns the old one off everywhere at once. With the
              key file, you only update that one file.
            </div>
          </li>
          <li class="flex gap-2.5">
            <ng-icon name="heroClock" class="mt-0.5 size-4 shrink-0 text-gray-400" aria-hidden="true" />
            <div>
              <span class="font-semibold text-gray-900 dark:text-white">Keys expire after 90 days.</span>
              On that day every tool set up with the key stops working. Create a new key and save it
              to the key file again.
            </div>
          </li>
        </ul>
        <div class="mt-4">
          <ng-container
            [ngTemplateOutlet]="codeBlock"
            [ngTemplateOutletContext]="{
              caption: 'Terminal',
              code: keyFileCode,
              copyId: 'key-file',
            }"
          />
        </div>
      </section>

      <section [class]="card" aria-labelledby="coding-tools-step-route">
        <h3
          id="coding-tools-step-route"
          class="flex items-center gap-3 text-base/7 font-semibold text-gray-900 dark:text-white"
        >
          <ng-container [ngTemplateOutlet]="stepNumber" [ngTemplateOutletContext]="{ $implicit: 2 }" />
          Check which models your tool can use
        </h3>
        <p class="mt-2 text-sm/6 text-gray-600 dark:text-gray-300">
          Each tool speaks one of three formats, and the format decides the models.
        </p>
        <div class="mt-3 overflow-x-auto rounded-lg border border-gray-200 dark:border-gray-700">
          <table class="block min-w-full text-left text-sm/6 sm:table" data-testid="gateway-routes">
            <!-- Below sm each row stacks, so three columns are not squeezed onto a phone. -->
            <thead
              class="hidden bg-gray-50 text-xs/5 text-gray-500 sm:table-header-group dark:bg-gray-900 dark:text-gray-400"
            >
              <tr>
                <th scope="col" class="px-3 py-2 font-medium">Format</th>
                <th scope="col" class="px-3 py-2 font-medium">Models</th>
                <th scope="col" class="px-3 py-2 font-medium">Used by</th>
              </tr>
            </thead>
            <tbody class="block divide-y divide-gray-200 sm:table-row-group dark:divide-gray-700">
              @for (route of routes; track route.path) {
                <tr class="block py-2 sm:table-row sm:py-0">
                  <th
                    scope="row"
                    class="block px-3 py-1 align-top font-normal sm:table-cell sm:py-2"
                  >
                    <span class="block font-medium text-gray-900 dark:text-white">{{
                      route.format
                    }}</span>
                    <code class="font-mono text-xs/5 text-gray-500 dark:text-gray-400">{{
                      route.path
                    }}</code>
                  </th>
                  <td
                    class="block px-3 py-1 align-top text-gray-700 sm:table-cell sm:py-2 dark:text-gray-300"
                  >
                    <span class="font-medium sm:hidden">Models: </span>{{ route.models }}
                  </td>
                  <td
                    class="block px-3 py-1 align-top text-gray-700 sm:table-cell sm:py-2 dark:text-gray-300"
                  >
                    <span class="font-medium sm:hidden">Used by: </span>{{ route.tools }}
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <p
          class="mt-3 flex gap-2.5 rounded-lg bg-state-warning-50 p-3 text-sm/6 text-state-warning-900 dark:bg-state-warning-900/20 dark:text-state-warning-100"
        >
          <ng-icon
            name="heroScale"
            class="mt-0.5 size-4 shrink-0 text-state-warning-700 dark:text-state-warning-300"
            aria-hidden="true"
          />
          <span>
            <span class="font-semibold">Coding tools use quota fast.</span> They resend your whole
            project context on every step. A heavy model such as Opus can use up a day's quota in one
            long session, so start on a lighter model.
          </span>
        </p>
        <p class="mt-3 text-sm/6 text-gray-600 dark:text-gray-300">
          Take model IDs from
          <code class="font-mono text-gray-900 dark:text-gray-100">/v1/models</code>: it lists what
          your role allows on the gateway. The model list on the API examples tab can include models
          the gateway does not serve.
        </p>
        <div class="mt-3">
          <ng-container
            [ngTemplateOutlet]="codeBlock"
            [ngTemplateOutletContext]="{
              caption: 'Terminal: list your model IDs',
              code: listModelsCode(),
              copyId: 'list-models',
            }"
          />
        </div>
      </section>

      <section class="flex flex-col gap-3" aria-labelledby="coding-tools-step-tool">
        <h3
          id="coding-tools-step-tool"
          class="flex items-center gap-3 text-base/7 font-semibold text-gray-900 dark:text-white"
        >
          <ng-container [ngTemplateOutlet]="stepNumber" [ngTemplateOutletContext]="{ $implicit: 3 }" />
          Set up your tool
        </h3>
        <div
          role="tablist"
          aria-label="Coding tools"
          (keydown)="onTabKeydown($event)"
          class="grid grid-cols-2 gap-2 sm:grid-cols-4"
        >
          @for (tool of guides(); track tool.id) {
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
                  ? 'border-secondary-accessible bg-secondary-50 ring-1 ring-secondary-accessible dark:border-secondary-accessible-dark dark:bg-secondary-900/20 dark:ring-secondary-accessible-dark'
                  : 'border-gray-200 bg-white hover:border-gray-300 hover:bg-gray-50 dark:border-white/10 dark:bg-gray-800 dark:hover:border-white/20 dark:hover:bg-gray-700/50') +
                ' flex min-h-16 flex-col items-start justify-center rounded-lg border px-3 py-2 text-left transition-colors ' +
                focusRing
              "
            >
              <span
                data-testid="coding-tool-label"
                class="text-sm/6 font-semibold text-gray-900 dark:text-white"
                >{{ tool.label }}</span
              >
              <span
                class="inline-flex items-center gap-1 text-xs/5"
                [class]="
                  tool.testedWith
                    ? 'text-state-success-700 dark:text-state-success-400'
                    : 'text-gray-500 dark:text-gray-400'
                "
              >
                @if (tool.testedWith) {
                  <ng-icon name="heroCheckCircle" class="size-3.5" aria-hidden="true" /> Tested
                } @else {
                  Not tested yet
                }
              </span>
            </button>
          }
        </div>

        @if (selected(); as tool) {
          <div
            role="tabpanel"
            id="coding-tool-panel"
            [attr.aria-labelledby]="'coding-tool-tab-' + tool.id"
            [class]="card + ' flex flex-col gap-4'"
          >
            <div class="flex flex-wrap items-center gap-2 text-xs/5">
              <span
                class="rounded-xs bg-gray-100 px-2 py-1 font-medium text-gray-700 dark:bg-gray-900 dark:text-gray-300"
                >{{ tool.route }}</span
              >
              @if (tool.testedWith) {
                <span
                  data-testid="coding-tool-tested"
                  class="inline-flex items-center gap-1 rounded-xs bg-state-success-50 px-2 py-1 font-medium text-state-success-800 dark:bg-state-success-900/30 dark:text-state-success-300"
                >
                  <ng-icon name="heroCheckCircle" class="size-4" aria-hidden="true" />
                  Tested with {{ tool.testedWith }}
                </span>
              } @else {
                <span
                  data-testid="coding-tool-untested"
                  class="inline-flex items-center gap-1 rounded-xs bg-state-warning-50 px-2 py-1 font-medium text-state-warning-800 dark:bg-state-warning-900/30 dark:text-state-warning-300"
                >
                  <ng-icon name="heroExclamationTriangle" class="size-4" aria-hidden="true" />
                  Not tested with this gateway yet
                </span>
              }
            </div>

            <p class="text-sm/6 text-gray-700 dark:text-gray-300" data-testid="coding-tool-intro">
              <ng-container
                [ngTemplateOutlet]="rich"
                [ngTemplateOutletContext]="{ $implicit: tool.intro }"
              />
            </p>

            @if (tool.id === 'claude-code') {
              <p
                class="flex gap-2.5 rounded-lg bg-state-warning-50 p-3 text-sm/6 text-state-warning-900 dark:bg-state-warning-900/20 dark:text-state-warning-100"
              >
                <ng-icon
                  name="heroCpuChip"
                  class="mt-0.5 size-4 shrink-0 text-state-warning-700 dark:text-state-warning-300"
                  aria-hidden="true"
                />
                <span>
                  <span class="font-semibold">Keep Claude Code's background model on Haiku 4.5.</span>
                  Claude Code runs small background tasks on a second model, and the setup below
                  pins it. Don't use Claude Haiku 5.5 there: it bills 5× its normal rate once a
                  prompt passes 100K tokens, and Claude Code's prompts often do.
                </span>
              </p>
            }

            @for (block of tool.files; track block.caption; let i = $index) {
              <ng-container
                [ngTemplateOutlet]="codeBlock"
                [ngTemplateOutletContext]="{
                  caption: block.caption,
                  code: block.code,
                  copyId: 'file-' + i,
                }"
              />
            }

            <div>
              <h4 class="text-sm/6 font-semibold text-gray-900 dark:text-white">Check it works</h4>
              <ol
                class="mt-1 list-decimal pl-5 text-sm/6 text-gray-700 dark:text-gray-300"
                data-testid="coding-tool-check"
              >
                @for (step of tool.check; track $index) {
                  <li>
                    <ng-container
                      [ngTemplateOutlet]="rich"
                      [ngTemplateOutletContext]="{ $implicit: step }"
                    />
                  </li>
                }
              </ol>
            </div>

            @if (tool.snags.length) {
              <div>
                <h4 class="text-sm/6 font-semibold text-gray-900 dark:text-white">
                  If something goes wrong
                </h4>
                <ul role="list" class="mt-1 flex flex-col gap-3" data-testid="coding-tool-snags">
                  @for (snag of tool.snags; track $index; let i = $index) {
                    <li class="border-l-2 border-gray-200 pl-3 text-sm/6 dark:border-gray-700">
                      <p class="font-medium text-gray-900 dark:text-white">
                        <ng-container
                          [ngTemplateOutlet]="rich"
                          [ngTemplateOutletContext]="{ $implicit: snag.problem }"
                        />
                      </p>
                      <p class="text-gray-700 dark:text-gray-300">
                        <ng-container
                          [ngTemplateOutlet]="rich"
                          [ngTemplateOutletContext]="{ $implicit: snag.fix }"
                        />
                      </p>
                      @if (snag.code) {
                        <div class="mt-1 flex items-center gap-2">
                          <code
                            class="block min-w-0 flex-1 break-all rounded-xs bg-gray-100 px-3 py-1.5 font-mono text-xs/5 text-gray-900 dark:bg-gray-900 dark:text-gray-100"
                            >{{ snag.code }}</code
                          >
                          <button
                            type="button"
                            (click)="copy(snag.code, 'snag-' + i)"
                            class="inline-flex size-11 shrink-0 items-center justify-center rounded-sm text-gray-500 hover:bg-gray-100 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-700 dark:hover:text-white {{
                              focusRing
                            }}"
                            [attr.aria-label]="'Copy ' + snag.code"
                          >
                            <ng-icon
                              [name]="
                                copied() === 'snag-' + i ? 'heroCheck' : 'heroClipboardDocument'
                              "
                              class="size-5"
                              aria-hidden="true"
                            />
                          </button>
                        </div>
                      }
                    </li>
                  }
                </ul>
              </div>
            }

            <div>
              <h4 class="text-sm/6 font-semibold text-gray-900 dark:text-white">
                {{ tool.label }}'s own docs
              </h4>
              <ul role="list" class="mt-1 flex flex-col gap-1" data-testid="coding-tool-docs">
                @for (doc of tool.docs; track doc.url) {
                  <li>
                    <a
                      [href]="doc.url"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="inline-flex min-h-11 items-center gap-1.5 rounded-xs text-sm/6 font-medium text-secondary-accessible underline-offset-2 hover:underline dark:text-secondary-accessible-dark {{
                        focusRing
                      }}"
                    >
                      {{ doc.label }}
                      <ng-icon name="heroArrowTopRightOnSquare" class="size-4" aria-hidden="true" />
                      <span class="sr-only">(opens in a new tab)</span>
                    </a>
                  </li>
                }
              </ul>
            </div>
          </div>
        }
      </section>
    </div>
  `,
})
export class CodingToolsSetupComponent {
  /** The page's absolute app-api base, e.g. `https://host/api`. */
  readonly baseUrl = input.required<string>();
  /** The user's model IDs; GPT and open-model snippets use this deployment's profile prefix. */
  readonly modelIds = input<readonly string[]>([]);

  protected readonly focusRing = FOCUS_RING;
  protected readonly card = CARD;
  protected readonly routes = GATEWAY_ROUTES;
  protected readonly keyFile = KEY_FILE;
  protected readonly keyFileCode = keyFileSnippet();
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
      label: 'OpenAI-format tools, OpenCode and Continue',
      value: gatewayBaseUrl(this.baseUrl()),
    },
  ]);
  readonly listModelsCode = computed(() => listModelsSnippet(this.baseUrl()));
  readonly guides = computed(() => buildCodingToolGuides(this.baseUrl(), this.modelIds()));
  readonly selected = computed(
    () => this.guides().find((s) => s.id === this.selectedId()) ?? this.guides()[0],
  );

  protected segments(text: string) {
    return inlineCodeSegments(text);
  }

  copy(text: string, field: string): void {
    navigator.clipboard.writeText(text).then(() => {
      this.copied.set(field);
      setTimeout(() => this.copied.set(null), 2000);
    });
  }

  /** Arrow keys move between tool tabs (WAI-ARIA tabs pattern). */
  onTabKeydown(event: KeyboardEvent): void {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
    const ids = this.guides().map((s) => s.id);
    const step = event.key === 'ArrowRight' ? 1 : -1;
    const next = ids[(ids.indexOf(this.selectedId()) + step + ids.length) % ids.length];
    this.selectedId.set(next);
    event.preventDefault();
    (event.currentTarget as HTMLElement)
      .querySelector<HTMLElement>(`#coding-tool-tab-${next}`)
      ?.focus();
  }
}
