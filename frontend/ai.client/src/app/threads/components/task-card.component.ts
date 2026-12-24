import { ChangeDetectionStrategy, Component, ElementRef, computed, effect, inject, input, signal, untracked, viewChild } from '@angular/core';
import { RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroCalendarDays,
  heroChevronRight,
  heroEnvelope,
  heroLightBulb,
  heroPencilSquare,
} from '@ng-icons/heroicons/outline';
import { AgentMentionService } from '../../agents/services/agent-mention.service';
import { SpinnerComponent } from '../../components/spinner/spinner.component';
import { AgentHandoffService } from '../../session/services/handoff/agent-handoff.service';
import { HandoffView } from '../../session/services/handoff/handoff.models';
import { matchSuggestedAgent } from '../../session/services/handoff/suggested-agent';
import { DEFAULT_THREAD_SCOPE, ThreadView } from '../thread.models';
import {
  TaskCardState,
  TaskKind,
  taskCardInFlight,
  taskCardState,
  taskCardStateLine,
  taskKind,
  taskKindLabel,
  taskPostExpected,
  taskProposal,
  taskProposalLabel,
  taskProposalLooksLong,
} from '../task-card';
import { TaskAgent, TaskCardsService } from '../task-cards.service';
import { TasksService } from '../tasks.service';

/** How often a working card re-reads its row. Its task runs headlessly, so nothing streams. */
const REFRESH_MS = 10_000;
/** A card that was just started re-reads sooner, for this long, so "I've started." shows promptly. */
const STARTING_REFRESH_MS = 3_000;
const STARTING_REFRESH_FOR_MS = 30_000;
/** A card stops re-reading after this long; a reload picks it up again. */
const REFRESH_FOR_MS = 30 * 60_000;

const KIND_ICONS: Record<TaskKind, string> = {
  reply: 'heroEnvelope',
  calendar: 'heroCalendarDays',
  other: 'heroLightBulb',
};

let nextId = 0;

/**
 * A task card under its post (chief-of-staff-thread.md §9.1, §9.6): something the agent offers to
 * do, shown as the offer itself. An icon and a label for its kind, the title, why, and the
 * **proposal**, the reply it would send or the changes it would make, as plain text. **Start**
 * runs it as written in one click; **Not now** puts it away; **Edit instructions** opens the Run
 * sheet above the composer. Once started the card is a compact row with the task's state from its
 * row, and opens the task's own conversation in the Tasks panel (§9.11).
 *
 * The Agent is the one the watcher named, matched against the Agents the user can mention as a
 * suggestion chip does; else the thread's own Agent. A thread on the default agent has no Agent of
 * its own, so there an unmatched card asks the user to pick one before Start.
 */
@Component({
  selector: 'app-task-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgIcon, RouterLink, SpinnerComponent],
  viewProviders: [
    provideIcons({ heroCalendarDays, heroChevronRight, heroEnvelope, heroLightBulb, heroPencilSquare }),
  ],
  host: { class: 'block' },
  template: `
    @if (state() !== 'dismissed') {
      <section
        [attr.aria-labelledby]="titleId"
        [attr.id]="'task-' + card().handoffId"
        [attr.data-task-state]="state()"
        class="w-full border border-gray-200 bg-white shadow-sm dark:border-white/10 dark:bg-gray-900"
        [class]="state() === 'open' ? 'rounded-3xl p-5' : 'rounded-2xl px-4 py-3'"
      >
        @if (state() === 'open') {
          <div class="flex items-center gap-3">
            <span
              class="flex size-10 shrink-0 items-center justify-center rounded-xl bg-primary-50 text-primary-accessible dark:bg-primary-900/30 dark:text-primary-200"
              aria-hidden="true"
            >
              <ng-icon [name]="kindIcon()" class="size-5" />
            </span>
            <p class="text-sm/6 font-medium text-gray-600 dark:text-gray-400" data-task-kind>{{ kindLabel() }}</p>
          </div>

          <h3 [id]="titleId" class="mt-3 text-xl/7 font-bold text-balance break-words text-gray-900 dark:text-white">{{ title() }}</h3>
          @if (card().tldr) {
            <p class="mt-1 text-base/7 break-words text-gray-700 dark:text-gray-300">{{ card().tldr }}</p>
          }

          @if (proposal(); as text) {
            <div
              role="group"
              [attr.aria-labelledby]="proposalLabelId"
              class="mt-4 rounded-2xl border-l-4 border-gray-300 bg-gray-50 px-4 py-3 dark:border-gray-600 dark:bg-white/5"
            >
              <p [id]="proposalLabelId" class="text-xs/5 font-semibold text-gray-600 dark:text-gray-400">{{ proposalLabel() }}</p>
              <p
                #proposalText
                [id]="proposalId"
                class="mt-1 text-sm/6 break-words whitespace-pre-wrap text-gray-900 dark:text-gray-100"
                [class.line-clamp-6]="!expanded()"
              >{{ text }}</p>
              @if (canToggle()) {
                <button
                  type="button"
                  (click)="expanded.set(!expanded())"
                  [attr.aria-expanded]="expanded()"
                  [attr.aria-controls]="proposalId"
                  class="mt-1 rounded-md text-sm/6 font-medium text-primary-accessible underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-primary-300"
                >{{ expanded() ? 'Show less' : 'Show more' }}</button>
              }
            </div>
          }

          @if (needsPick()) {
            <div class="mt-4">
              <label [attr.for]="selectId" class="block text-sm/6 font-medium text-gray-700 dark:text-gray-300">
                {{ card().agentHint ? 'Who should do it? (“' + card().agentHint + '” isn’t one of yours)' : 'Who should do it?' }}
              </label>
              @if (agents().length > 0) {
                <select
                  [id]="selectId"
                  [value]="pickedId()"
                  (change)="pick($event)"
                  class="mt-1 block w-full max-w-xs rounded-2xl border border-gray-300 bg-white px-3 py-1.5 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-hidden focus:ring-2 focus:ring-primary-500/40 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
                >
                  <option value="">Choose an Agent…</option>
                  @for (option of agents(); track option.agentId) {
                    <option [value]="option.agentId" [selected]="option.agentId === pickedId()">{{ option.name }}</option>
                  }
                </select>
              } @else {
                <p class="mt-1 text-sm/6 text-gray-600 dark:text-gray-400">
                  You don’t have an Agent to hand this to yet.
                  <a routerLink="/agents" class="font-medium text-primary-accessible underline hover:no-underline dark:text-primary-300">Browse Agents</a>
                </p>
              }
            </div>
          }

          <div class="mt-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
            <p [id]="noteId" class="text-sm/6 text-gray-600 dark:text-gray-400">
              @if (agent(); as a) {
                {{ a.name }} will do it.
              }
              It asks you before it sends or changes anything.
            </p>
            @if (!inSheet()) {
              <button
                type="button"
                (click)="edit()"
                [disabled]="!agent()"
                class="inline-flex items-center gap-1 rounded-md text-sm/6 font-medium text-primary-accessible underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:no-underline disabled:opacity-50 dark:text-primary-300"
              >
                <ng-icon name="heroPencilSquare" class="size-4" aria-hidden="true" />
                Edit instructions
              </button>
            }
          </div>

          @if (startError(); as message) {
            <p class="mt-3 text-sm/6 text-state-danger-700 dark:text-state-danger-400" role="alert">{{ message }}</p>
          }

          @if (inSheet()) {
            <p class="mt-4 text-sm/6 text-gray-600 dark:text-gray-400" role="status">Editing the instructions below.</p>
          } @else {
            <div class="mt-4 grid grid-cols-2 gap-3">
              <button
                type="button"
                (click)="notNow()"
                [attr.aria-describedby]="titleId"
                class="rounded-full bg-gray-100 px-4 py-2.5 text-base/6 font-semibold text-gray-900 hover:bg-gray-200 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:bg-white/10 dark:text-white dark:hover:bg-white/20"
              >Not now</button>
              <button
                type="button"
                (click)="start()"
                [disabled]="!agent()"
                [attr.aria-describedby]="titleId + ' ' + noteId"
                class="rounded-full bg-primary-accessible px-4 py-2.5 text-base/6 font-semibold text-white hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50"
              >Start</button>
            </div>
          }
        } @else {
          <div class="relative flex items-center gap-3">
            <span
              class="flex size-9 shrink-0 items-center justify-center rounded-lg bg-gray-100 text-gray-600 dark:bg-white/10 dark:text-gray-300"
              aria-hidden="true"
            >
              <ng-icon [name]="kindIcon()" class="size-5" />
            </span>
            <div class="min-w-0 flex-1">
              <h3 [id]="titleId" class="truncate text-sm/6 font-semibold text-gray-900 dark:text-white">{{ title() }}</h3>
              @if (inFlight()) {
                <div class="flex items-center gap-2 text-sm/6">
                  <app-spinner size="sm" [label]="stateLine() ?? 'Working'" />
                  <span class="font-medium text-gray-700 dark:text-gray-300" aria-hidden="true">{{ stateLine() }}</span>
                </div>
              } @else {
                <p class="text-sm/6 font-medium" [class]="stateClass()" role="status">{{ stateLine() }}</p>
              }
            </div>
            @if (card().targetSessionId; as side) {
              <button
                type="button"
                (click)="list.openTask({ taskId: card().handoffId, title: title(), sessionId: side })"
                [attr.aria-describedby]="titleId"
                class="inline-flex shrink-0 items-center gap-1 rounded-md text-sm/6 font-medium text-primary-accessible underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-primary-300 after:absolute after:-inset-3 after:content-['']"
              >
                {{ state() === 'waiting' ? 'Answer it' : 'Open task' }}
                <ng-icon name="heroChevronRight" class="size-3.5" aria-hidden="true" />
              </button>
            }
          </div>
        }
      </section>
    }
  `,
})
export class TaskCardComponent {
  readonly card = input.required<HandoffView>();
  /** The thread the card's post is in: its scope and name are the default Agent. */
  readonly thread = input.required<ThreadView>();

  private readonly tasks = inject(TaskCardsService);
  protected readonly list = inject(TasksService);
  private readonly handoff = inject(AgentHandoffService);
  private readonly mentions = inject(AgentMentionService);

  private readonly uid = nextId++;
  protected readonly titleId = `task-card-title-${this.uid}`;
  protected readonly selectId = `task-card-agent-${this.uid}`;
  protected readonly noteId = `task-card-note-${this.uid}`;
  protected readonly proposalId = `task-card-proposal-${this.uid}`;
  protected readonly proposalLabelId = `task-card-proposal-label-${this.uid}`;

  /** Re-evaluated on each refresh tick, so an open card passing `expiresAt` reads as expired. */
  private readonly now = signal(Date.now());
  /** From the row, except that a card whose Start is on its way already reads as starting. */
  protected readonly state = computed<TaskCardState>(() => {
    const state = taskCardState(this.card(), this.now());
    return state === 'open' && this.tasks.isStarting(this.card().handoffId) ? 'starting' : state;
  });
  protected readonly stateLine = computed(() => taskCardStateLine(this.state()));
  protected readonly inFlight = computed(() => taskCardInFlight(this.state()));
  protected readonly stateClass = computed(() => {
    switch (this.state()) {
      case 'waiting':
        return 'text-state-warning-700 dark:text-state-warning-400';
      case 'done':
        return 'text-state-success-700 dark:text-state-success-400';
      default:
        return 'text-gray-700 dark:text-gray-300';
    }
  });

  protected readonly title = computed(() => this.card().title || 'A task');
  private readonly kind = computed(() => taskKind(this.card()));
  protected readonly kindLabel = computed(() => taskKindLabel(this.kind()));
  protected readonly kindIcon = computed(() => KIND_ICONS[this.kind()]);

  protected readonly proposal = computed(() => taskProposal(this.card()));
  protected readonly proposalLabel = computed(() => taskProposalLabel(this.kind()));
  protected readonly expanded = signal(false);
  private readonly proposalText = viewChild<ElementRef<HTMLElement>>('proposalText');
  /** Whether the clamped proposal is cut off, once the block could be measured. */
  private readonly measuredLong = signal<boolean | null>(null);
  /** Show more is offered only when there is more: measured where it can be, else judged from the text. */
  protected readonly canToggle = computed(
    () => this.expanded() || (this.measuredLong() ?? taskProposalLooksLong(this.proposal())),
  );

  protected readonly agents = this.mentions.mentionable;
  protected readonly pickedId = signal('');
  private readonly matched = computed(() => matchSuggestedAgent(this.card().agentHint, this.agents()));
  /** No Agent was matched and the thread has none of its own: the user chooses. */
  protected readonly needsPick = computed(() => !this.matched() && this.thread().scope === DEFAULT_THREAD_SCOPE);
  protected readonly agent = computed<TaskAgent | null>(() => {
    const matched = this.matched();
    if (matched) return { agentId: matched.agentId, name: matched.name };
    const thread = this.thread();
    if (thread.scope !== DEFAULT_THREAD_SCOPE) return { name: thread.title || 'Your agent' };
    const picked = this.agents().find(candidate => candidate.agentId === this.pickedId());
    return picked ? { agentId: picked.agentId, name: picked.name } : null;
  });

  protected readonly inSheet = computed(() => this.tasks.sheetCardId() === this.card().handoffId);
  protected readonly startError = computed(() => this.tasks.startError(this.card().handoffId));

  constructor() {
    void this.mentions.load();

    // A started card moves on the server, in a task nobody here streams: re-read it while it does.
    effect(onCleanup => {
      const state = this.state();
      if (!taskCardInFlight(state)) return;
      const began = Date.now();
      let timer: ReturnType<typeof setTimeout>;
      const tick = (): void => {
        const elapsed = Date.now() - began;
        this.now.set(Date.now());
        if (elapsed > REFRESH_FOR_MS) return;
        void this.tasks.refresh(this.card());
        timer = setTimeout(tick, refreshDelay(state, elapsed));
      };
      timer = setTimeout(tick, refreshDelay(state, 0));
      onCleanup(() => clearTimeout(timer));
    });

    // The thread's posts never stream either. When this card's task starts, pauses or finishes,
    // re-read them, so "I've started." and the result show without a reload.
    let before: TaskCardState | null = null;
    effect(() => {
      const after = this.state();
      const previous = before;
      before = after;
      if (previous === null) return;
      const expected = taskPostExpected(previous, after);
      if (expected === null) return;
      untracked(() => {
        const { sessionId, handoffId } = this.card();
        void this.tasks.refreshThread(sessionId, expected === 'any' ? undefined : { taskId: handoffId, kind: expected });
      });
    });

    // Measure the clamped proposal, so Show more appears only when lines are hidden. The observer
    // fires once on observe and again whenever the block's size changes (a narrower window).
    effect(onCleanup => {
      const element = this.proposalText()?.nativeElement;
      if (!element || typeof ResizeObserver === 'undefined') return;
      const observer = new ResizeObserver(() => {
        if (untracked(this.expanded) || element.clientHeight === 0) return;
        this.measuredLong.set(element.scrollHeight > element.clientHeight + 1);
      });
      observer.observe(element);
      onCleanup(() => observer.disconnect());
    });
  }

  protected pick(event: Event): void {
    this.pickedId.set((event.target as HTMLSelectElement).value);
  }

  /** Start: run the card as written. The card reads as Starting at once. */
  protected start(): void {
    const agent = this.agent();
    if (agent) void this.tasks.start(this.card(), agent);
  }

  /** Edit instructions: the Run sheet, with the card's full prompt to change before Run. */
  protected edit(): void {
    const agent = this.agent();
    if (agent) void this.tasks.editInstructions(this.card(), agent);
  }

  /** Not now: the existing dismiss. The worker won't offer the same item's task again. */
  protected notNow(): void {
    void this.handoff.dismissSuggestion(this.card());
  }
}

function refreshDelay(state: TaskCardState, elapsedMs: number): number {
  return state === 'starting' && elapsedMs < STARTING_REFRESH_FOR_MS ? STARTING_REFRESH_MS : REFRESH_MS;
}
