import { ChangeDetectionStrategy, Component, computed, effect, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroArrowTopRightOnSquare, heroSparkles } from '@ng-icons/heroicons/outline';
import { AgentMentionService } from '../../agents/services/agent-mention.service';
import { AgentHandoffService } from '../../session/services/handoff/agent-handoff.service';
import { HandoffView } from '../../session/services/handoff/handoff.models';
import { matchSuggestedAgent } from '../../session/services/handoff/suggested-agent';
import { DEFAULT_THREAD_SCOPE, ThreadView } from '../thread.models';
import { TaskCardState, taskCardInFlight, taskCardState, taskCardStateLine } from '../task-card';
import { TaskAgent, TaskCardsService } from '../task-cards.service';

/** How often a starting or working card re-reads its row. Its task runs headlessly, so nothing streams. */
const REFRESH_MS = 10_000;
/** A card stops re-reading after this long; a reload picks it up again. */
const REFRESH_FOR_MS = 30 * 60_000;

let nextId = 0;

/**
 * A task card under its post (chief-of-staff-thread.md §9.1, §9.6), like a quick reply in a
 * messages app: what the agent offers to do, why, and who would do it, with **Approve** (which
 * opens the Run sheet above the composer) and **Not now**. Once run, the card shows the task's
 * state from its row and links to the task's own conversation, the side thread.
 *
 * The Agent is the one the watcher named, matched against the Agents the user can mention as a
 * suggestion chip does; else the thread's own Agent. A thread on the default agent has no Agent of
 * its own, so there an unmatched card asks the user to pick one.
 */
@Component({
  selector: 'app-task-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgIcon, RouterLink],
  viewProviders: [provideIcons({ heroArrowTopRightOnSquare, heroSparkles })],
  host: { class: 'block' },
  template: `
    @if (state() !== 'dismissed') {
      <section
        [attr.aria-labelledby]="titleId"
        [attr.id]="'task-' + card().handoffId"
        class="w-fit max-w-[85%] rounded-2xl border border-gray-200 bg-white px-4 py-3 sm:max-w-[75%] dark:border-white/10 dark:bg-gray-900"
      >
        <p class="flex items-center gap-1 text-xs/5 font-medium text-gray-600 dark:text-gray-400">
          <ng-icon name="heroSparkles" class="size-3.5" aria-hidden="true" />
          Want me to do this?
        </p>
        <h3 [id]="titleId" class="text-sm/6 font-semibold text-gray-900 dark:text-white">{{ card().title || 'A task' }}</h3>
        @if (card().tldr) {
          <p class="text-sm/6 text-gray-700 dark:text-gray-300">{{ card().tldr }}</p>
        }

        @if (state() === 'open') {
          @if (agent(); as a) {
            <p class="mt-1 text-xs/5 text-gray-600 dark:text-gray-400">{{ a.name }} would do it.</p>
          } @else {
            <div class="mt-2">
              <label [attr.for]="selectId" class="block text-xs/5 font-medium text-gray-700 dark:text-gray-300">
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
                    <option [value]="option.agentId">{{ option.name }}</option>
                  }
                </select>
              } @else {
                <p class="mt-1 text-xs/5 text-gray-600 dark:text-gray-400">
                  You don’t have an Agent to hand this to yet.
                  <a routerLink="/agents" class="font-medium text-primary-accessible underline hover:no-underline dark:text-primary-300">Browse Agents</a>
                </p>
              }
            </div>
          }
          @if (inSheet()) {
            <p class="mt-2 text-xs/5 text-gray-600 dark:text-gray-400" role="status">Reviewing it below.</p>
          } @else {
            <div class="mt-2 flex flex-wrap gap-2">
              <button
                type="button"
                (click)="approve()"
                [disabled]="!agent()"
                class="rounded-2xl bg-primary-accessible px-3 py-1.5 text-sm/6 font-semibold text-white hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50"
              >Approve</button>
              <button
                type="button"
                (click)="notNow()"
                class="rounded-2xl px-3 py-1.5 text-sm/6 font-medium text-gray-700 hover:bg-gray-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-300 dark:hover:bg-white/10"
              >Not now</button>
            </div>
          }
        } @else {
          <p class="mt-2 flex flex-wrap items-center gap-x-2 text-sm/6" role="status">
            <span
              class="font-medium"
              [class]="state() === 'waiting' ? 'text-state-warning-700 dark:text-state-warning-400' : 'text-gray-700 dark:text-gray-300'"
            >{{ stateLine() }}</span>
            @if (card().targetSessionId; as side) {
              <a
                [routerLink]="['/s', side]"
                class="inline-flex items-center gap-1 font-medium text-primary-accessible underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-primary-300"
              >
                {{ state() === 'waiting' ? 'Answer it' : 'Open the task' }}
                <ng-icon name="heroArrowTopRightOnSquare" class="size-3.5" aria-hidden="true" />
              </a>
            }
          </p>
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
  private readonly handoff = inject(AgentHandoffService);
  private readonly mentions = inject(AgentMentionService);

  protected readonly titleId = `task-card-title-${nextId}`;
  protected readonly selectId = `task-card-agent-${nextId++}`;

  /** Re-evaluated on each refresh tick, so an open card passing `expiresAt` reads as expired. */
  private readonly now = signal(Date.now());
  protected readonly state = computed<TaskCardState>(() => taskCardState(this.card(), this.now()));
  protected readonly stateLine = computed(() => taskCardStateLine(this.state()));

  protected readonly agents = this.mentions.mentionable;
  protected readonly pickedId = signal('');
  protected readonly agent = computed<TaskAgent | null>(() => {
    const matched = matchSuggestedAgent(this.card().agentHint, this.agents());
    if (matched) return { agentId: matched.agentId, name: matched.name };
    const thread = this.thread();
    if (thread.scope !== DEFAULT_THREAD_SCOPE) return { name: thread.title || 'Your agent' };
    const picked = this.agents().find(candidate => candidate.agentId === this.pickedId());
    return picked ? { agentId: picked.agentId, name: picked.name } : null;
  });

  protected readonly inSheet = computed(() => this.tasks.sheetCardId() === this.card().handoffId);

  constructor() {
    void this.mentions.load();
    // A run card moves on the server, in a task nobody here streams: re-read it while it does.
    effect(onCleanup => {
      if (!taskCardInFlight(this.state())) return;
      const until = Date.now() + REFRESH_FOR_MS;
      const timer = setInterval(() => {
        this.now.set(Date.now());
        if (Date.now() > until) {
          clearInterval(timer);
          return;
        }
        void this.tasks.refresh(this.card());
      }, REFRESH_MS);
      onCleanup(() => clearInterval(timer));
    });
  }

  protected pick(event: Event): void {
    this.pickedId.set((event.target as HTMLSelectElement).value);
  }

  protected approve(): void {
    const agent = this.agent();
    if (agent) void this.tasks.approve(this.card(), agent);
  }

  /** Not now: the existing dismiss. The worker won't offer the same item's task again. */
  protected notNow(): void {
    void this.handoff.dismissSuggestion(this.card());
  }
}
