import { ChangeDetectionStrategy, Component, computed, effect, inject, input, model, signal } from '@angular/core';
import { ConnectorStatusService } from '../../settings/connectors/services/connector-status.service';
import { UserConnectorsService } from '../../settings/connectors/services/user-connectors.service';
import { SourceOption, SourceServerTool } from '../personal-assistant.models';

interface Group {
  category: string;
  options: SourceOption[];
}

const CATEGORY_LABELS: Record<string, string> = {
  search: 'Search',
  data: 'Data',
  visualization: 'Charts',
  document: 'Documents',
  code: 'Code',
  browser: 'Browser',
  utility: 'Utilities',
  research: 'Research',
  finance: 'Finance',
  gateway: 'Connected services',
  custom: 'Other',
};

/**
 * The Sources screen (docs/specs/personal-assistants.md §5.2): every catalog tool the user's role
 * grants, grouped, as `GET /assistant/sources` lists them. Required ones are ticked and locked,
 * forbidden ones never arrive, and a server one of whose tools is forbidden (`wholeServer: false`)
 * is picked tool by tool. Each OAuth source says whether the user has signed in. The server applies
 * every rule again on save, so this only shows them.
 */
@Component({
  selector: 'app-assistant-sources-picker',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @for (group of groups(); track group.category) {
      <fieldset class="mt-5 first:mt-0">
        <legend class="text-xs/5 font-semibold uppercase tracking-wider text-gray-500 dark:text-gray-400">
          {{ group.category }}
        </legend>
        <ul role="list" class="mt-2 divide-y divide-gray-100 rounded-2xl border border-gray-200 bg-white dark:divide-white/5 dark:border-white/10 dark:bg-gray-900">
          @for (option of group.options; track option.toolId) {
            <li class="px-4 py-3">
              <div class="flex items-start gap-3">
                @if (option.wholeServer || option.required) {
                  <input
                    type="checkbox"
                    class="mt-1 size-4 rounded-sm border-gray-300 text-primary-600 focus:ring-primary-500 disabled:opacity-60 dark:border-gray-600 dark:bg-gray-800"
                    [id]="'src-' + option.toolId"
                    [checked]="option.required || picks().has(option.toolId)"
                    [disabled]="option.required"
                    (change)="toggle(option.toolId)"
                  />
                } @else {
                  <span class="mt-1 size-4 shrink-0" aria-hidden="true"></span>
                }
                <div class="min-w-0 flex-1">
                  <label [for]="'src-' + option.toolId" class="flex flex-wrap items-center gap-2 text-sm/6 font-medium text-gray-900 dark:text-white">
                    {{ option.displayName }}
                    @if (option.required) {
                      <span class="rounded-full bg-gray-100 px-2 text-xs/5 font-medium text-gray-700 dark:bg-white/10 dark:text-gray-300">Always on</span>
                    } @else if (option.recommended) {
                      <span class="rounded-full bg-primary-50 px-2 text-xs/5 font-medium text-primary-700 dark:bg-primary-900/40 dark:text-primary-200">Recommended</span>
                    }
                    @if (option.requiresOauthProvider; as provider) {
                      @switch (status.stateFor(provider)) {
                        @case ('connected') {
                          <span class="text-xs/5 font-medium text-state-success-700 dark:text-state-success-300">Signed in</span>
                        }
                        @case ('disconnected') {
                          <span class="text-xs/5 font-medium text-state-warning-700 dark:text-state-warning-300">Sign-in needed</span>
                        }
                      }
                    }
                  </label>
                  @if (option.description) {
                    <p class="text-sm/6 text-gray-600 dark:text-gray-400">{{ option.description }}</p>
                  }
                  @if (!option.wholeServer && !option.required) {
                    <p class="mt-1 text-xs/5 text-gray-600 dark:text-gray-400">Choose its tools one by one.</p>
                  } @else if (canChooseTools(option)) {
                    <button
                      type="button"
                      class="mt-1 rounded-sm text-xs/5 font-medium text-primary-700 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-600 dark:text-primary-300"
                      [attr.aria-expanded]="showTools(option)"
                      [attr.aria-controls]="'src-tools-' + option.toolId"
                      (click)="toggleExpanded(option.toolId)"
                    >
                      {{ showTools(option) ? 'Hide its tools' : 'Choose its tools one by one' }}
                    </button>
                  }
                  @if (showTools(option)) {
                    <ul role="list" class="mt-2 flex flex-col gap-1.5" [id]="'src-tools-' + option.toolId">
                      @for (tool of option.serverTools; track tool.ref) {
                        <li class="flex items-start gap-2">
                          <input
                            type="checkbox"
                            class="mt-1 size-4 rounded-sm border-gray-300 text-primary-600 focus:ring-primary-500 disabled:opacity-60 dark:border-gray-600 dark:bg-gray-800"
                            [id]="'src-' + tool.ref"
                            [checked]="toolChecked(option, tool)"
                            [disabled]="tool.required || option.required || (option.wholeServer && picks().has(option.toolId))"
                            (change)="toggle(tool.ref)"
                          />
                          <label [for]="'src-' + tool.ref" class="text-sm/6 text-gray-700 dark:text-gray-300">
                            <span class="font-medium">{{ tool.name }}</span>
                            @if (firstSentence(tool.description); as summary) {
                              <span class="text-gray-600 dark:text-gray-400"> — {{ summary }}</span>
                            }
                          </label>
                        </li>
                      }
                    </ul>
                  }
                </div>
              </div>
            </li>
          }
        </ul>
      </fieldset>
    } @empty {
      <p class="text-sm/6 text-gray-600 dark:text-gray-400">Your role doesn’t grant any sources your assistant can use.</p>
    }
  `,
})
export class AssistantSourcesPickerComponent {
  protected readonly status = inject(ConnectorStatusService);
  private readonly connectors = inject(UserConnectorsService);

  readonly options = input.required<SourceOption[]>();
  /** Ticked whole servers (`toolId`) and single tools (`ref`); required ones are never in it. */
  readonly picks = model.required<Set<string>>();

  protected readonly groups = computed<Group[]>(() => {
    const byCategory = new Map<string, SourceOption[]>();
    for (const option of this.options()) {
      const key = CATEGORY_LABELS[option.category] ?? (option.category ? option.category : 'Other');
      const list = byCategory.get(key) ?? [];
      list.push(option);
      byCategory.set(key, list);
    }
    return [...byCategory.entries()].map(([category, options]) => ({ category, options }));
  });

  constructor() {
    effect(() => {
      const providers = this.options().map(o => o.requiresOauthProvider);
      if (providers.some(Boolean)) {
        this.connectors.ensureLoaded();
        void this.status.ensure(providers);
      }
    });
  }

  /** Whole servers whose tools the user opened to pick one by one. */
  private readonly expanded = signal<ReadonlySet<string>>(new Set());

  /**
   * A server's tools are listed when it can only be picked one by one, when the user opened them,
   * or when it isn't ticked whole but some of its tools are on by themselves (a blueprint can
   * recommend or require one tool of a server, and a copy can keep one), so a pick is never hidden.
   */
  protected showTools(option: SourceOption): boolean {
    if (option.serverTools.length === 0) return false;
    if (!option.wholeServer) return true;
    if (option.required || this.picks().has(option.toolId)) return false;
    return this.expanded().has(option.toolId) || this.hasToolPicks(option);
  }

  /** A whole server not ticked can be opened to pick its tools, unless a pick keeps it open. */
  protected canChooseTools(option: SourceOption): boolean {
    return (
      option.wholeServer &&
      !option.required &&
      option.serverTools.length > 0 &&
      !this.picks().has(option.toolId) &&
      !this.hasToolPicks(option)
    );
  }

  /** A server tool's description, cut to its first sentence: some run to several paragraphs. */
  protected firstSentence(description: string): string {
    const line = description.trim().split('\n')[0].trim();
    const end = line.search(/[.!?](\s|$)/);
    return end === -1 ? line : line.slice(0, end + 1);
  }

  protected toggleExpanded(toolId: string): void {
    this.expanded.update(current => {
      const next = new Set(current);
      if (next.has(toolId)) next.delete(toolId);
      else next.add(toolId);
      return next;
    });
  }

  private hasToolPicks(option: SourceOption): boolean {
    return option.serverTools.some(tool => tool.required || this.picks().has(tool.ref));
  }

  protected toolChecked(option: SourceOption, tool: SourceServerTool): boolean {
    return tool.required || option.required || this.picks().has(tool.ref) || (option.wholeServer && this.picks().has(option.toolId));
  }

  protected toggle(key: string): void {
    this.picks.update(current => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }
}
