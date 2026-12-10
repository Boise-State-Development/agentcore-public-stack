import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroChevronRight, heroExclamationTriangle, heroPlay, heroPlus, heroRectangleGroup, heroSquare2Stack } from '@ng-icons/heroicons/outline';

import { PROPOSAL_REVIEW_TEMPLATE } from './workflow-draft';
import { WorkflowSummary, designerLink } from './workflow.models';
import { permissionLabel, permissionOf } from '../services/workflows/workflow.models';
import { WorkflowStartService } from '../services/workflows/workflow-start.service';
import { WorkflowsApiService } from '../services/workflows/workflows-api.service';

interface ListRow {
  summary: WorkflowSummary;
  /** `skillId/name`: tracks the row, and which one is starting. */
  key: string;
  title: string;
  /** What a starter reads about it (#2787), under the title; empty for none. */
  description: string;
  meta: string;
  /**
   * The workflow's page. Owner and Can edit get the designer; Can use gets the same route, which
   * the designer opens read-only from the permission the server returns (§11.1).
   */
  link: string[];
  /** "Open" for owner and Can edit, "View" for Can use. */
  openLabel: string;
  /** "Can use" or "Can edit" on a workflow that isn't the caller's; null on their own. */
  access: string | null;
}

/**
 * The Workflows page (docs/specs/workflow-designer.md §8.1, D5): your workflows first, then the ones
 * shared with you, by a person (Can use or Can edit, §11.1) or through a role you have. Share lives
 * in the designer's header.
 *
 * New starts a blank draft or the one template; nothing is stored until the designer saves.
 *
 * Every row's Start (§8.3) begins a run through `WorkflowStartService`, the composer's `+` menu's
 * path: a new conversation, in the workflow's own Agent when it names one, with the sheet up.
 * Nothing runs until the person presses Start on the sheet.
 *
 * The list is the service's, kept for the tab: coming back shows it at once and refreshes it
 * behind the copy shown, so only the first visit has a "Loading" line.
 */
@Component({
  selector: 'app-workflows-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgIcon, NgTemplateOutlet, RouterLink],
  providers: [provideIcons({ heroChevronRight, heroExclamationTriangle, heroPlay, heroPlus, heroRectangleGroup, heroSquare2Stack })],
  template: `
    <div class="min-h-dvh">
      <div class="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
        <div class="mb-10 flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 class="text-2xl font-bold tracking-tight text-gray-900 sm:text-3xl dark:text-white">Workflows</h1>
            <p class="mt-1.5 max-w-2xl text-sm/6 text-gray-600 dark:text-gray-400">
              Several Agents working on one request, from one approval. Design a workflow once and start it whenever you need it.
            </p>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <a
              routerLink="/workflows/new"
              [queryParams]="{ template: template }"
              class="inline-flex items-center gap-2 rounded-2xl border border-gray-200 bg-white px-3.5 py-2 text-sm/6 font-medium text-gray-700 shadow-xs transition hover:bg-gray-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:focus-visible:outline-primary-accessible-dark dark:border-gray-700 dark:bg-gray-800 dark:text-gray-200 dark:hover:bg-gray-700"
            >
              <ng-icon name="heroSquare2Stack" class="size-4" aria-hidden="true" />
              From the proposal review template
            </a>
            <a
              routerLink="/workflows/new"
              class="inline-flex items-center gap-2 rounded-2xl bg-primary-accessible px-4 py-2 text-sm/6 font-semibold text-white shadow-xs transition hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:focus-visible:outline-primary-accessible-dark"
            >
              <ng-icon name="heroPlus" class="size-4" aria-hidden="true" />
              New workflow
            </a>
          </div>
        </div>

        @if (!list.hasValue() && list.isLoading()) {
          <p class="sr-only" role="status">Loading workflows…</p>
          <!-- Rows shaped like the real ones (same height and spacing), so nothing moves when the list arrives. -->
          <div aria-hidden="true" class="animate-pulse motion-reduce:animate-none">
            <div class="flex h-7 items-center">
              <div class="h-4 w-16 rounded-sm bg-gray-200 dark:bg-gray-700"></div>
            </div>
            <ul class="mt-1">
              @for (width of skeletonWidths; track $index) {
                <li class="flex items-center gap-4 border-b border-gray-100 py-3.5 last:border-0 dark:border-white/5">
                  <div class="size-9 shrink-0 rounded-xl bg-gray-100 dark:bg-gray-700/50"></div>
                  <div class="min-w-0 flex-1">
                    <div class="flex h-6 items-center"><div class="h-3.5 rounded-sm bg-gray-200 dark:bg-gray-700" [class]="width"></div></div>
                    <div class="flex h-5 items-center"><div class="h-3 w-28 rounded-sm bg-gray-100 dark:bg-gray-700/50"></div></div>
                  </div>
                </li>
              }
            </ul>
          </div>
        } @else if (list.error()) {
          <div role="alert" class="rounded-2xl border border-state-danger-200 bg-state-danger-50 px-4 py-3 text-sm/6 text-state-danger-800 dark:border-state-danger-800/60 dark:bg-state-danger-900/20 dark:text-state-danger-300">
            Your workflows couldn’t be loaded.
            <button type="button" (click)="list.reload()" class="ml-2 font-medium underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:focus-visible:outline-primary-accessible-dark">Try again</button>
          </div>
        } @else if (!yours().length && !others().length) {
          <div class="rounded-2xl border border-dashed border-gray-300 px-6 py-12 text-center dark:border-gray-600">
            <ng-icon name="heroRectangleGroup" class="mx-auto size-8 text-gray-500 dark:text-gray-400" aria-hidden="true" />
            <h2 class="mt-3 text-base/7 font-semibold text-gray-900 dark:text-white">No workflows yet</h2>
            <p class="mx-auto mt-1 max-w-md text-sm/6 text-gray-600 dark:text-gray-400">
              Start from blank or the template here, or hand off to several Agents in a conversation and choose Save as workflow on its run.
            </p>
          </div>
        } @else {
          @if (yours().length) {
            <section aria-labelledby="wf-yours">
              <h2 id="wf-yours" class="flex items-baseline gap-2 text-base/7 font-semibold text-gray-900 dark:text-white">
                Yours
                <span class="font-mono text-xs/5 font-normal text-gray-600 tabular-nums dark:text-gray-400">{{ yours().length }}</span>
              </h2>
              <ul role="list" class="mt-1">
                @for (row of yours(); track row.key) {
                  <ng-container *ngTemplateOutlet="rowTpl; context: { $implicit: row }" />
                }
              </ul>
            </section>
          }
          @if (others().length) {
            <section aria-labelledby="wf-others" [class.mt-10]="yours().length > 0">
              <h2 id="wf-others" class="flex items-baseline gap-2 text-base/7 font-semibold text-gray-900 dark:text-white">
                Shared with you
                <span class="font-mono text-xs/5 font-normal text-gray-600 tabular-nums dark:text-gray-400">{{ others().length }}</span>
              </h2>
              <p class="mt-0.5 text-sm/6 text-gray-600 dark:text-gray-400">
                Shared by a person or granted to a role you have. Can use views and starts one; Can edit also changes it.
              </p>
              <ul role="list" class="mt-1">
                @for (row of others(); track row.key) {
                  <ng-container *ngTemplateOutlet="rowTpl; context: { $implicit: row }" />
                }
              </ul>
            </section>
          }
        }
      </div>
    </div>

    <ng-template #rowTpl let-row>
      <li class="relative flex items-center gap-4 border-b border-gray-100 py-3.5 last:border-0 dark:border-white/5">
        <span class="grid size-9 shrink-0 place-items-center rounded-xl bg-gray-100 text-primary-accessible dark:bg-gray-700 dark:text-primary-50" aria-hidden="true">
          <ng-icon name="heroRectangleGroup" class="size-5" />
        </span>
        <div class="min-w-0 flex-1">
          <h3 class="truncate text-sm/6 font-semibold text-gray-900 dark:text-white">
            <a [routerLink]="row.link" class="after:absolute after:inset-0 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:focus-visible:outline-primary-accessible-dark">{{ row.title }}</a>
          </h3>
          @if (row.description) {
            <!-- Plain text, never HTML. Two lines here; the sheet shows all of it before Start. -->
            <p class="line-clamp-2 max-w-3xl text-sm/6 break-words text-gray-700 dark:text-gray-300" data-testid="wf-row-description">{{ row.description }}</p>
          }
          @if (row.summary.problem) {
            <p class="flex items-center gap-1 text-xs/5 font-medium text-state-warning-700 dark:text-state-warning-300">
              <ng-icon name="heroExclamationTriangle" class="size-3.5 shrink-0" aria-hidden="true" />
              <span class="truncate">Can’t be read: {{ row.summary.problem }}</span>
            </p>
          } @else {
            <p class="truncate text-xs/5 text-gray-600 dark:text-gray-400">{{ row.meta }}</p>
          }
        </div>
        @if (row.access) {
          <span class="relative z-10 shrink-0 rounded-2xl bg-gray-100 px-2.5 py-0.5 text-xs/5 font-medium text-gray-700 dark:bg-gray-700 dark:text-gray-200">
            {{ row.access }}
          </span>
        }
        @if (!row.summary.problem) {
          <button
            type="button"
            (click)="start(row)"
            [disabled]="starting() !== null"
            data-testid="wf-row-start"
            class="relative z-10 inline-flex min-h-11 shrink-0 items-center gap-1.5 rounded-2xl bg-primary-accessible px-3 py-1.5 text-sm/6 font-semibold text-white shadow-xs transition hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50 dark:focus-visible:outline-primary-accessible-dark"
          >
            <ng-icon name="heroPlay" class="size-4" aria-hidden="true" />
            {{ starting() === row.key ? 'Opening…' : 'Start' }}<span class="sr-only"> {{ row.title }}</span>
          </button>
        }
        <span class="hidden shrink-0 items-center gap-1 text-sm/6 font-medium text-primary-accessible sm:flex dark:text-primary-accessible-dark" aria-hidden="true" data-testid="wf-row-open">
          {{ row.openLabel }}
          <ng-icon name="heroChevronRight" class="size-4" />
        </span>
      </li>
    </ng-template>
  `,
})
export class WorkflowsPage {
  private readonly workflows = inject(WorkflowsApiService);
  private readonly starter = inject(WorkflowStartService);

  /** The key of the row whose Start is opening its conversation, or null. */
  protected readonly starting = signal<string | null>(null);

  protected readonly template = PROPOSAL_REVIEW_TEMPLATE;

  /** Title widths for the first-load skeleton's rows, varied so it reads as a list, not a block. */
  protected readonly skeletonWidths = ['w-2/5', 'w-1/3', 'w-1/2'];

  protected readonly list = this.workflows.workflows;

  constructor() {
    this.workflows.openList();
  }

  private readonly rows = computed<ListRow[]>(() =>
    (this.list.hasValue() ? this.list.value() : []).map((summary) => {
      const steps = summary.stepCount ?? 0;
      const parts = [`${steps} ${steps === 1 ? 'step' : 'steps'}`];
      if (summary.version) parts.push(`version ${summary.version}`);
      if (!summary.designerMade) parts.push(`in the skill ${summary.skillName}`);
      if (summary.sharedBy) parts.push(`shared by ${summary.sharedBy}`);
      const permission = permissionOf(summary);
      return {
        summary,
        key: `${summary.skillId}/${summary.name}`,
        title: summary.title || summary.name,
        description: summary.problem ? '' : (summary.description ?? '').trim(),
        meta: parts.join(' · '),
        link: designerLink(summary),
        openLabel: permission === 'viewer' ? 'View' : 'Open',
        access: permission === 'owner' ? null : permissionLabel(permission),
      };
    }),
  );

  /** Start (§8.3): a new conversation with the sheet up. The service toasts when it can't. */
  protected async start(row: ListRow): Promise<void> {
    if (this.starting()) return;
    this.starting.set(row.key);
    try {
      await this.starter.start({ skillId: row.summary.skillId, name: row.summary.name });
    } finally {
      this.starting.set(null);
    }
  }

  protected readonly yours = computed(() => this.rows().filter((row) => row.summary.isOwned));
  protected readonly others = computed(() => this.rows().filter((row) => !row.summary.isOwned));
}
