import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { Dialog } from '@angular/cdk/dialog';
import { RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroBars3,
  heroChevronRight,
  heroExclamationTriangle,
  heroEye,
  heroPencilSquare,
  heroPlay,
  heroPlus,
  heroRectangleGroup,
  heroShare,
  heroSquare2Stack,
  heroSquares2x2,
} from '@ng-icons/heroicons/outline';

import { TooltipDirective } from '../components/tooltip/tooltip.directive';
import { LocalSettingsService, ViewMode } from '../services/local-settings.service';
import {
  ShareWorkflowDialogComponent,
  ShareWorkflowDialogData,
  ShareWorkflowDialogResult,
} from './components/share-workflow-dialog.component';
import { PROPOSAL_REVIEW_TEMPLATE } from './workflow-draft';
import { WorkflowPermission, WorkflowSummary, agentNamesOf, designerLink } from './workflow.models';
import { permissionLabel, permissionOf } from '../services/workflows/workflow.models';
import { WorkflowStartService } from '../services/workflows/workflow-start.service';
import { WorkflowsApiService } from '../services/workflows/workflows-api.service';

type WorkflowFilter = 'all' | 'mine' | 'shared';

const FILTERS: { value: WorkflowFilter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'mine', label: 'Mine' },
  { value: 'shared', label: 'Shared with me' },
];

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
  permission: WorkflowPermission;
  /** "Open" for owner and Can edit, "View" for Can use. */
  openLabel: string;
  /** "Can use" or "Can edit" on a workflow that isn't the caller's; null on their own. */
  access: string | null;
  /**
   * A card's footer label: "Yours", or the access above. The list call can't tell a workflow
   * you shared from one you didn't, so it never says "private" or "shared".
   */
  accessLabel: string;
  /** The designer's Share condition: owner or Can edit (§11.1). */
  canShare: boolean;
}

/**
 * The Workflows page (docs/specs/workflow-designer.md §8.1, D5), laid out as the Agents page is: a
 * header with the grid/list toggle, All / Mine / Shared with me, then cards or rows. Shared means
 * by a person (Can use or Can edit, §11.1) or through a role you have.
 *
 * Order is the list's own: yours first, then by title. A summary carries no date, so there is no
 * "Recently added" to offer, and no other sort.
 *
 * New starts a blank draft or the one template; nothing is stored until the designer saves.
 *
 * Every Start (§8.3) begins a run through `WorkflowStartService`, the composer's `+` menu's path:
 * a new conversation, in the workflow's own Agent when it names one, with the sheet up. Nothing
 * runs until the person presses Start on the sheet. A card's Share opens the designer's dialog.
 *
 * The list is the service's, kept for the tab: coming back shows it at once and refreshes it
 * behind the copy shown, so only the first visit has a "Loading" line.
 */
@Component({
  selector: 'app-workflows-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgIcon, NgTemplateOutlet, RouterLink, TooltipDirective],
  providers: [
    provideIcons({
      heroBars3,
      heroChevronRight,
      heroExclamationTriangle,
      heroEye,
      heroPencilSquare,
      heroPlay,
      heroPlus,
      heroRectangleGroup,
      heroShare,
      heroSquare2Stack,
      heroSquares2x2,
    }),
  ],
  template: `
    <div class="min-h-dvh">
      <div class="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
        <!-- flex-wrap, unlike Agents: the template button is long enough to overflow at 320px. -->
        <div class="mb-10 flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 class="text-2xl font-bold tracking-tight text-gray-900 sm:text-3xl dark:text-white">Workflows</h1>
            <p class="mt-1.5 max-w-2xl text-sm/6 text-gray-600 dark:text-gray-400">
              Several Agents working on one request, from one approval. Design a workflow once and start it whenever you need it.
            </p>
          </div>
          <div class="flex flex-wrap items-center gap-3">
            <!-- Grid / list, as on Agents: one setting with two values, so a radiogroup. -->
            @if (rows().length > 0) {
              <div
                role="radiogroup"
                aria-label="Layout"
                class="inline-flex gap-1 rounded-xl border border-gray-200 bg-gray-50 p-1 dark:border-gray-700 dark:bg-gray-800"
                data-testid="wf-layout"
              >
                @for (mode of viewModes; track mode.value) {
                  <button
                    type="button"
                    role="radio"
                    [attr.aria-checked]="viewMode() === mode.value"
                    (click)="setViewMode(mode.value)"
                    [appTooltip]="mode.label"
                    appTooltipPosition="top"
                    class="grid size-8 place-items-center rounded-lg transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:focus-visible:outline-primary-accessible-dark"
                    [class]="
                      viewMode() === mode.value
                        ? 'bg-white text-gray-900 shadow-xs dark:bg-gray-900 dark:text-white'
                        : 'text-gray-500 hover:text-gray-900 dark:text-gray-400 dark:hover:text-white'
                    "
                  >
                    <ng-icon [name]="mode.icon" class="size-4" aria-hidden="true" />
                    <span class="sr-only">{{ mode.label }}</span>
                  </button>
                }
              </div>
            }
            <a
              routerLink="/workflows/new"
              [queryParams]="{ template: template }"
              class="inline-flex items-center gap-2 rounded-2xl bg-white px-4 py-2.5 text-sm/6 font-semibold text-gray-900 shadow-xs ring-1 ring-gray-300 ring-inset transition duration-200 hover:bg-gray-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 active:scale-[0.98] dark:bg-white/10 dark:text-white dark:shadow-none dark:ring-white/5 dark:hover:bg-white/20 dark:focus-visible:outline-primary-accessible-dark"
            >
              <ng-icon name="heroSquare2Stack" class="size-4" aria-hidden="true" />
              From the proposal review template
            </a>
            <a
              routerLink="/workflows/new"
              class="group inline-flex items-center gap-2 rounded-2xl bg-primary-accessible px-4 py-2.5 text-sm/6 font-semibold text-white shadow-xs transition duration-200 hover:shadow-sm hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 active:scale-[0.98] dark:focus-visible:outline-primary-accessible-dark"
            >
              <ng-icon name="heroPlus" class="size-4 transition-transform duration-200 group-hover:rotate-90 motion-reduce:transition-none" aria-hidden="true" />
              New workflow
            </a>
          </div>
        </div>

        @if (rows().length > 0 && !list.error()) {
          <div class="mb-6">
            <div
              class="inline-flex flex-wrap gap-1 rounded-2xl border border-gray-200 bg-gray-50 p-1 dark:border-gray-700 dark:bg-gray-800"
              role="radiogroup"
              aria-label="Show"
              data-testid="wf-filters"
            >
              @for (f of filters; track f.value) {
                <button
                  type="button"
                  role="radio"
                  [attr.aria-checked]="filter() === f.value"
                  (click)="filter.set(f.value)"
                  class="rounded-xl px-4 py-1.5 text-sm/6 font-medium text-gray-600 transition-colors hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 aria-checked:bg-white aria-checked:text-gray-900 aria-checked:shadow-xs dark:text-gray-400 dark:hover:text-white dark:focus-visible:outline-primary-accessible-dark dark:aria-checked:bg-gray-900 dark:aria-checked:text-white"
                >
                  {{ f.label }}
                </button>
              }
            </div>
            @if (filter() === 'shared') {
              <p class="mt-2 text-sm/6 text-gray-600 dark:text-gray-400">
                Shared by a person or granted to a role you have. Can use views and starts one; Can edit also changes it.
              </p>
            }
          </div>
        }

        @if (!list.hasValue() && list.isLoading()) {
          <p class="sr-only" role="status">Loading workflows…</p>
          <!-- Shaped like the real cards or rows, so nothing moves when the list arrives. -->
          <div aria-hidden="true" class="animate-pulse motion-reduce:animate-none" data-testid="wf-skeleton">
            @if (viewMode() === 'grid') {
              <ul class="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
                @for (width of skeletonWidths; track $index) {
                  <li class="flex flex-col rounded-2xl border border-gray-200/80 bg-white p-5 dark:border-gray-700/60 dark:bg-gray-800/80">
                    <div class="flex items-start gap-3">
                      <div class="size-13 shrink-0 rounded-xl bg-gray-100 dark:bg-gray-700/50"></div>
                      <div class="min-w-0 flex-1">
                        <div class="flex h-6 items-center"><div class="h-3.5 rounded-sm bg-gray-200 dark:bg-gray-700" [class]="width"></div></div>
                        <div class="mt-1 h-3 w-4/5 rounded-sm bg-gray-100 dark:bg-gray-700/50"></div>
                      </div>
                    </div>
                    <div class="mt-4 flex h-11 items-center border-t border-gray-100 pt-3 dark:border-gray-700/60">
                      <div class="h-3 w-12 rounded-sm bg-gray-100 dark:bg-gray-700/50"></div>
                    </div>
                  </li>
                }
              </ul>
            } @else {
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
            }
          </div>
        } @else if (list.error()) {
          <div role="alert" class="rounded-2xl border border-state-danger-200 bg-state-danger-50 px-4 py-3 text-sm/6 text-state-danger-800 dark:border-state-danger-800/60 dark:bg-state-danger-900/20 dark:text-state-danger-300">
            Your workflows couldn’t be loaded.
            <button type="button" (click)="list.reload()" class="ml-2 font-medium underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:focus-visible:outline-primary-accessible-dark">Try again</button>
          </div>
        } @else if (!rows().length) {
          <div class="rounded-2xl border border-dashed border-gray-300 px-6 py-12 text-center dark:border-gray-600">
            <ng-icon name="heroRectangleGroup" class="mx-auto size-8 text-gray-500 dark:text-gray-400" aria-hidden="true" />
            <h2 class="mt-3 text-base/7 font-semibold text-gray-900 dark:text-white">No workflows yet</h2>
            <p class="mx-auto mt-1 max-w-md text-sm/6 text-gray-600 dark:text-gray-400">
              Start from blank or the template here, or hand off to several Agents in a conversation and choose Save as workflow on its run.
            </p>
          </div>
        } @else if (!shown().length) {
          <div class="rounded-2xl border border-dashed border-gray-300 bg-white p-12 text-center dark:border-gray-700 dark:bg-gray-800">
            <p class="text-sm/6 text-gray-600 dark:text-gray-400">No workflows here.</p>
          </div>
        } @else if (viewMode() === 'list') {
          <ul role="list" class="mt-1" data-testid="wf-list">
            @for (row of shown(); track row.key) {
              <ng-container *ngTemplateOutlet="rowTpl; context: { $implicit: row }" />
            }
          </ul>
        } @else {
          <ul role="list" class="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3" data-testid="wf-grid">
            @for (row of shown(); track row.key) {
              <ng-container *ngTemplateOutlet="cardTpl; context: { $implicit: row }" />
            }
          </ul>
        }
      </div>
    </div>

    <!-- A card, as an Agent's: one generic glyph (workflows carry no icon setting), the title and
         two lines, then who it is to you and what you can do with it. -->
    <ng-template #cardTpl let-row>
      <li
        class="flex flex-col overflow-hidden rounded-2xl border border-gray-200/80 bg-white p-5 shadow-xs transition-all duration-200 hover:border-gray-300 hover:shadow-sm dark:border-gray-700/60 dark:bg-gray-800/80 dark:hover:border-gray-600"
        data-testid="wf-card"
      >
        <!-- A focus ring here, which Agents' head button lacks. -->
        <a
          [routerLink]="row.link"
          class="flex items-start gap-3 rounded-xl text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:focus-visible:outline-primary-accessible-dark"
        >
          <span class="grid size-13 shrink-0 place-items-center rounded-xl bg-gray-100 text-primary-accessible dark:bg-gray-700 dark:text-primary-50" aria-hidden="true">
            <ng-icon name="heroRectangleGroup" class="size-6" />
          </span>
          <div class="min-w-0 flex-1">
            <h3 class="truncate text-sm/6 font-semibold text-gray-900 dark:text-white">{{ row.title }}</h3>
            @if (row.description) {
              <!-- Plain text, never HTML. Two lines here; the sheet shows all of it before Start. -->
              <p class="mt-0.5 line-clamp-2 text-xs/5 break-words text-gray-600 dark:text-gray-400" data-testid="wf-row-description">{{ row.description }}</p>
            } @else if (!row.summary.problem) {
              <p class="mt-0.5 line-clamp-2 text-xs/5 text-gray-600 dark:text-gray-400">{{ row.meta }}</p>
            }
          </div>
        </a>

        <!-- Pushes the footer to the bottom of a stretched grid row. -->
        <div class="flex-1"></div>

        <div class="mt-4 flex min-h-11 flex-wrap items-center justify-between gap-2 border-t border-gray-100 pt-3 dark:border-gray-700/60">
          @if (row.summary.problem) {
            <p class="flex min-w-0 items-center gap-1 text-xs/5 font-medium text-state-warning-700 dark:text-state-warning-300">
              <ng-icon name="heroExclamationTriangle" class="size-3.5 shrink-0" aria-hidden="true" />
              <span class="truncate">Can’t be read: {{ row.summary.problem }}</span>
            </p>
          } @else {
            <!-- gray-600, not Agents' lowercase gray-400: gray-400 is under 4.5:1 on white. -->
            <span class="text-xs/5 text-gray-600 dark:text-gray-400" data-testid="wf-card-access">{{ row.accessLabel }}</span>
            <div class="flex items-center gap-0.5">
              <button
                type="button"
                (click)="start(row)"
                [disabled]="starting() !== null"
                [appTooltip]="starting() === row.key ? 'Opening…' : 'Start'"
                appTooltipPosition="top"
                data-testid="wf-row-start"
                [class]="iconButton"
              >
                <ng-icon name="heroPlay" class="size-4" aria-hidden="true" />
                <span class="sr-only">{{ starting() === row.key ? 'Opening…' : 'Start' }} {{ row.title }}</span>
              </button>
              <a
                [routerLink]="row.link"
                [appTooltip]="row.openLabel"
                appTooltipPosition="top"
                data-testid="wf-row-open"
                [class]="iconButton"
              >
                @if (row.permission === 'viewer') {
                  <ng-icon name="heroEye" class="size-4" aria-hidden="true" />
                } @else {
                  <ng-icon name="heroPencilSquare" class="size-4" aria-hidden="true" />
                }
                <span class="sr-only">{{ row.openLabel }} {{ row.title }}</span>
              </a>
              @if (row.canShare) {
                <!-- Never [disabled] while busy: disabling a focused button can drop focus, and the
                     dialog hands focus back to this button on close. share() ignores a second click. -->
                <button
                  #shareButton
                  type="button"
                  (click)="share(row, shareButton)"
                  [attr.aria-disabled]="sharing() !== null ? 'true' : null"
                  [appTooltip]="sharing() === row.key ? 'Opening…' : 'Share'"
                  appTooltipPosition="top"
                  data-testid="wf-row-share"
                  [class]="iconButton"
                >
                  <ng-icon name="heroShare" class="size-4" aria-hidden="true" />
                  <span class="sr-only">{{ sharing() === row.key ? 'Opening…' : 'Share' }} {{ row.title }}</span>
                </button>
              }
            </div>
          }
        </div>
      </li>
    </ng-template>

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
  private readonly dialog = inject(Dialog);
  private readonly localSettings = inject(LocalSettingsService);

  /** The key of the row whose Start is opening its conversation, or null. */
  protected readonly starting = signal<string | null>(null);

  /** The key of the card whose Share is reading the workflow for its dialog, or null. */
  protected readonly sharing = signal<string | null>(null);

  protected readonly template = PROPOSAL_REVIEW_TEMPLATE;

  /** Title widths for the first-load skeleton, varied so it reads as a list, not a block. */
  protected readonly skeletonWidths = ['w-2/5', 'w-1/3', 'w-1/2'];

  protected readonly filters = FILTERS;
  protected readonly filter = signal<WorkflowFilter>('all');

  protected readonly viewModes: { value: ViewMode; label: string; icon: string }[] = [
    { value: 'grid', label: 'Grid view', icon: 'heroSquares2x2' },
    { value: 'list', label: 'List view', icon: 'heroBars3' },
  ];

  /** Grid or list, remembered per device, as Agents does. */
  protected readonly viewMode = this.localSettings.workflowsViewMode;

  /**
   * A card's icon action: a 44px target, as the rows' Start is. gray-500, not Agents' gray-400,
   * for 3:1 on a graphic.
   */
  protected readonly iconButton =
    'grid size-11 place-items-center rounded-xl text-gray-500 transition hover:bg-gray-100 hover:text-primary-accessible focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50 aria-disabled:cursor-wait aria-disabled:opacity-50 dark:text-gray-400 dark:hover:bg-gray-700 dark:hover:text-primary-accessible-dark dark:focus-visible:outline-primary-accessible-dark';

  protected readonly list = this.workflows.workflows;

  constructor() {
    this.workflows.openList();
  }

  protected readonly rows = computed<ListRow[]>(() =>
    (this.list.hasValue() ? this.list.value() : []).map((summary) => {
      const steps = summary.stepCount ?? 0;
      const parts = [`${steps} ${steps === 1 ? 'step' : 'steps'}`];
      if (summary.version) parts.push(`version ${summary.version}`);
      if (!summary.designerMade) parts.push(`in the skill ${summary.skillName}`);
      if (summary.sharedBy) parts.push(`shared by ${summary.sharedBy}`);
      const permission = permissionOf(summary);
      const access = permission === 'owner' ? null : permissionLabel(permission);
      return {
        summary,
        key: `${summary.skillId}/${summary.name}`,
        title: summary.title || summary.name,
        description: summary.problem ? '' : (summary.description ?? '').trim(),
        meta: parts.join(' · '),
        link: designerLink(summary),
        permission,
        openLabel: permission === 'viewer' ? 'View' : 'Open',
        access,
        accessLabel: access ?? 'Yours',
        canShare: permission !== 'viewer',
      };
    }),
  );

  /** The rows the chosen filter shows, in the list's order. */
  protected readonly shown = computed(() => {
    switch (this.filter()) {
      case 'mine':
        return this.rows().filter((row) => row.summary.isOwned);
      case 'shared':
        return this.rows().filter((row) => !row.summary.isOwned);
      default:
        return this.rows();
    }
  });

  protected setViewMode(mode: ViewMode): void {
    this.localSettings.setWorkflowsViewMode(mode);
  }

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

  /**
   * Share (§11.1), the designer's dialog, handing focus back to its button on close. An owner's
   * dialog lists the Agents from the server, so it opens at once. Can edit's note names them from
   * the workflow, so that path reads it first; a failed read opens the dialog without the note.
   */
  protected async share(row: ListRow, trigger: HTMLElement): Promise<void> {
    if (this.sharing()) return;
    const ref = { skillId: row.summary.skillId, name: row.summary.name };
    let agentNames: string[] = [];
    if (row.permission !== 'owner') {
      this.sharing.set(row.key);
      try {
        agentNames = agentNamesOf((await this.workflows.get(ref)).workflow.steps);
      } catch {
        // Shares are still listed in the dialog; only the note about the Agents is left out.
      } finally {
        this.sharing.set(null);
      }
    }
    this.dialog.open<ShareWorkflowDialogResult>(ShareWorkflowDialogComponent, {
      data: {
        ref,
        title: row.title,
        description: row.description,
        permission: row.permission,
        agentNames,
      } satisfies ShareWorkflowDialogData,
      restoreFocus: trigger,
    });
  }
}
