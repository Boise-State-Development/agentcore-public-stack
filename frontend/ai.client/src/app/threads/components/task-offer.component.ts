import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { NgIcon, provideIcons } from '@ng-icons/core';
import {
  heroCalendarDays,
  heroChevronRight,
  heroEnvelope,
  heroLightBulb,
  heroMagnifyingGlass,
  heroUser,
} from '@ng-icons/heroicons/outline';
import { AgentMentionService } from '../../agents/services/agent-mention.service';
import { relativeTime } from '../../components/notification-bell/notification-bell.component';
import { SpinnerComponent } from '../../components/spinner/spinner.component';
import { StreamingTextComponent } from '../../session/components/message-list/components/streaming-text.component';
import { HandoffView } from '../../session/services/handoff/handoff.models';
import { matchSuggestedAgent } from '../../session/services/handoff/suggested-agent';
import { TASK_PROMPT_MAX_CHARS, TaskKind, taskKind, taskKindLabel, taskProposal, taskProposalLabel } from '../task-card';
import { TaskAgent, TaskCardsService } from '../task-cards.service';
import { TaskFiles } from '../task-files';
import { taskListState } from '../task-list';
import { DEFAULT_THREAD_SCOPE, ThreadView, isTaskUpdatePost } from '../thread.models';
import { ThreadPostsStateService } from '../thread-posts-state.service';
import { postBubbles } from '../thread-timeline';
import { TaskFilesComponent } from './task-files.component';

const KIND_ICONS: Record<TaskKind, string> = {
  reply: 'heroEnvelope',
  calendar: 'heroCalendarDays',
  other: 'heroLightBulb',
};

/** Goes between the instructions and the user's note, so the note wins where the two differ. */
export const TASK_NOTE_HEADING = '\n\nA note from me, which comes first where it differs from the above:\n';

/** What starting an offer sends: `prompt` only when the user added something to the instructions. */
export interface TaskOfferStart {
  agent: TaskAgent;
  prompt?: string;
  /** Files for its first message, in the conversation it will run in (`TaskFiles`). */
  fileUploadIds?: readonly string[];
}

/**
 * A suggested task in the Tasks panel (chief-of-staff-thread.md §9.11), with what the user needs
 * to decide: why it was offered, what it proposes, the message in the thread it came from, and the
 * exact instructions its Agent would get. A note goes along with those instructions, and Start
 * runs it.
 *
 * The message comes from the thread's own replay. A task from an earlier day is in a session this
 * tab may never have read, so that day's posts are read once.
 */
@Component({
  selector: 'app-task-offer',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DatePipe, NgIcon, RouterLink, SpinnerComponent, StreamingTextComponent, TaskFilesComponent],
  viewProviders: [
    provideIcons({ heroCalendarDays, heroChevronRight, heroEnvelope, heroLightBulb, heroMagnifyingGlass, heroUser }),
  ],
  host: { class: 'flex min-h-0 flex-1 flex-col' },
  template: `
    <div class="min-h-0 flex-1 space-y-6 overflow-y-auto px-4 py-5">
      <div>
        <div class="flex items-center gap-3">
          <span
            class="flex size-9 shrink-0 items-center justify-center rounded-lg bg-primary-100 text-primary-800 dark:bg-primary-900/50 dark:text-primary-100"
            aria-hidden="true"
          >
            <ng-icon [name]="kindIcon()" class="size-5" />
          </span>
          <p class="text-xs/5 text-gray-600 dark:text-gray-400">
            <span class="block text-sm/5 font-medium text-gray-700 dark:text-gray-300">{{ kindLabel() }}</span>
            Suggested {{ age() }}@if (isOpen() && row().expiresAt; as expires) { · Expires {{ expires | date: 'MMM d' }}}
          </p>
        </div>
        <h3 class="mt-3 text-lg/7 font-semibold break-words text-gray-900 dark:text-white">{{ row().title || 'A task' }}</h3>
        @if (row().tldr; as why) {
          <p class="mt-1 text-sm/6 break-words text-gray-700 dark:text-gray-300">{{ why }}</p>
        }
      </div>

      @if (proposal(); as text) {
        <section aria-labelledby="task-offer-proposal">
          <h4 id="task-offer-proposal" class="text-sm/6 font-semibold text-gray-900 dark:text-white">{{ proposalLabel() }}</h4>
          <p
            class="mt-2 rounded-2xl border border-gray-200 bg-gray-50 px-4 py-3 text-sm/6 break-words whitespace-pre-wrap text-gray-900 dark:border-white/10 dark:bg-white/5 dark:text-gray-100"
          >{{ text }}</p>
        </section>
      }

      @if (source(); as post) {
        <section aria-labelledby="task-offer-source">
          <h4 id="task-offer-source" class="text-sm/6 font-semibold text-gray-900 dark:text-white">Where this came from</h4>
          <div class="mt-2 rounded-2xl border border-gray-200 px-4 py-3 dark:border-white/10">
            <p class="text-xs/5 text-gray-600 dark:text-gray-400">
              <span class="font-medium text-gray-700 dark:text-gray-300">{{ post.label || 'Your thread' }}</span>
              · {{ post.postedAt | date: 'EEE, MMM d, h:mm a' }}
            </p>
            @if (item(); as found) {
              <p class="mt-2 text-sm/6 font-medium break-words text-gray-900 dark:text-white">{{ found.title }}</p>
            }
            @for (bubble of bubbles(); track $index) {
              <app-streaming-text class="mt-1 block text-sm/6 text-gray-700 dark:text-gray-300" [text]="bubble" />
            }
            @if (post.runSessionId; as run) {
              <a
                [routerLink]="['/s', run]"
                class="mt-2 inline-flex items-center gap-1 rounded-md text-xs/5 font-medium text-primary-accessible underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-primary-300"
              >
                <ng-icon name="heroMagnifyingGlass" class="size-3.5" aria-hidden="true" />
                How I found this
              </a>
            }
          </div>
        </section>
      }

      <section>
        <h4>
          <button
            type="button"
            (click)="instructionsOpen.set(!showInstructions())"
            [attr.aria-expanded]="showInstructions()"
            class="flex items-center gap-1 rounded-md text-sm/6 font-semibold text-gray-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-white"
          >
            What {{ agent()?.name ?? 'the Agent' }} will be told
            <ng-icon
              name="heroChevronRight"
              class="size-4 transition-transform motion-reduce:transition-none"
              [class.rotate-90]="showInstructions()"
              aria-hidden="true"
            />
          </button>
        </h4>
        @if (showInstructions()) {
          @if (instructions(); as text) {
            <p class="mt-2 text-sm/6 break-words whitespace-pre-wrap text-gray-700 dark:text-gray-300">{{ text }}</p>
          } @else if (loadFailed()) {
            <p class="mt-2 text-sm/6 text-gray-700 dark:text-gray-300" role="alert">
              Couldn’t load the instructions.
              <button
                type="button"
                (click)="load()"
                class="rounded-sm font-medium text-primary-accessible underline hover:no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-primary-300"
              >Try again</button>
            </p>
          } @else {
            <app-spinner class="mt-2 block" size="sm" label="Loading the instructions" />
          }
        }
      </section>
    </div>

    <div class="shrink-0 border-t border-gray-200 px-4 pt-3 pb-4 dark:border-gray-700">
      @if (isOpen()) {
        @if (needsPick()) {
          <label for="task-offer-agent" class="block text-sm/6 font-medium text-gray-900 dark:text-white">Who should do it?</label>
          <select
            id="task-offer-agent"
            (change)="pick($event)"
            class="mt-1 mb-3 block w-full rounded-2xl border border-gray-300 bg-white px-3 py-1.5 text-sm/6 text-gray-900 focus:border-primary-500 focus:ring-2 focus:ring-primary-500/40 focus:outline-hidden dark:border-gray-600 dark:bg-gray-800 dark:text-white"
          >
            <option value="">Choose an Agent…</option>
            @for (option of agents(); track option.agentId) {
              <option [value]="option.agentId" [selected]="option.agentId === pickedId()">{{ option.name }}</option>
            }
          </select>
        }
        <label for="task-offer-note" class="block text-sm/6 font-medium text-gray-900 dark:text-white">
          Add a note or files <span class="font-normal text-gray-600 dark:text-gray-400">(optional)</span>
        </label>
        <app-task-files
          [files]="files"
          class="mt-1 rounded-2xl border border-gray-300 bg-white p-1 focus-within:border-primary-500 focus-within:ring-2 focus-within:ring-primary-500/40 dark:border-gray-600 dark:bg-gray-800"
        >
        <textarea
          id="task-offer-note"
          rows="2"
          [value]="note()"
          (input)="setNote($event)"
          [disabled]="!instructions()"
          [attr.maxlength]="noteMax()"
          placeholder="Anything to change or keep in mind"
          class="block field-sizing-content max-h-40 min-h-10 min-w-0 flex-1 resize-none bg-transparent px-2 py-2 text-sm/6 text-gray-900 placeholder:text-gray-500 focus:outline-hidden disabled:opacity-50 dark:text-white dark:placeholder:text-gray-400"
        ></textarea>
        </app-task-files>
        @if (error(); as message) {
          <p class="mt-2 text-sm/6 text-state-danger-700 dark:text-state-danger-400" role="alert">{{ message }}</p>
        }
        <div class="mt-3 grid grid-cols-2 gap-3">
          <button
            type="button"
            (click)="dismissed.emit()"
            class="rounded-full bg-gray-100 px-4 py-2 text-sm/6 font-semibold text-gray-900 hover:bg-gray-200 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:bg-white/10 dark:text-white dark:hover:bg-white/20"
          >Not now</button>
          <button
            type="button"
            (click)="start()"
            [disabled]="!agent() || files.busy()"
            class="rounded-full bg-primary-accessible px-4 py-2 text-sm/6 font-semibold text-white hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50"
          >Start</button>
        </div>
        <p class="mt-2 text-xs/5 text-gray-600 dark:text-gray-400">
          {{ agent()?.name ?? 'The Agent' }} works in the background and asks you before it sends or changes anything.
        </p>
      } @else if (starting()) {
        <p class="flex items-center gap-2 py-2 text-sm/6 text-gray-700 dark:text-gray-300" role="status">
          <app-spinner size="sm" label="Starting" /> Starting…
        </p>
      } @else {
        <p class="py-2 text-sm/6 text-gray-600 dark:text-gray-400">This task never ran, so it has no conversation.</p>
      }
    </div>
  `,
})
export class TaskOfferComponent {
  readonly row = input.required<HandoffView>();
  readonly thread = input.required<ThreadView>();
  /** Start was pressed and hasn't been answered yet. */
  readonly starting = input(false);
  /** Why the last Start was refused. */
  readonly error = input<string | null>(null);
  readonly started = output<TaskOfferStart>();
  /** Not now. */
  readonly dismissed = output<void>();

  private readonly cards = inject(TaskCardsService);
  private readonly posts = inject(ThreadPostsStateService);
  private readonly mentions = inject(AgentMentionService);

  private readonly kind = computed(() => taskKind(this.row()));
  /** A task the user typed isn't a suggestion; one can be here only if it never ran. */
  private readonly isOwn = computed(() => this.row().origin?.source === 'user');
  protected readonly kindLabel = computed(() => (this.isOwn() ? 'Your task' : taskKindLabel(this.kind())));
  protected readonly kindIcon = computed(() => (this.isOwn() ? 'heroUser' : KIND_ICONS[this.kind()]));
  protected readonly age = computed(() => relativeTime(this.row().createdAt, Date.now()));
  protected readonly isOpen = computed(() => !this.starting() && taskListState(this.row()) === 'suggested');
  protected readonly proposal = computed(() => taskProposal(this.row()));
  protected readonly proposalLabel = computed(() => taskProposalLabel(this.kind()));

  /** The message that offered this task, and the item in it the task is about. */
  protected readonly source = computed(
    () =>
      this.posts
        .postsFor(this.row().sessionId)
        .find(post => !isTaskUpdatePost(post) && (post.taskIds ?? []).includes(this.row().handoffId)) ?? null,
  );
  protected readonly item = computed(() => {
    const key = this.row().origin?.itemKey;
    return key ? (this.source()?.items.find(item => item.key === key) ?? null) : null;
  });
  protected readonly bubbles = computed(() => {
    const post = this.source();
    return post ? postBubbles(post) : [];
  });

  protected readonly instructions = signal('');
  protected readonly loadFailed = signal(false);
  protected readonly instructionsOpen = signal<boolean | null>(null);
  /** Open unless there is a proposal, which already says what would happen. */
  protected readonly showInstructions = computed(() => this.instructionsOpen() ?? !this.proposal());

  protected readonly note = signal('');
  protected readonly noteMax = computed(() =>
    Math.max(0, TASK_PROMPT_MAX_CHARS - this.instructions().length - TASK_NOTE_HEADING.length),
  );

  protected readonly agents = this.mentions.mentionable;
  protected readonly pickedId = signal('');
  private readonly matched = computed(() => matchSuggestedAgent(this.row().agentHint, this.agents()));
  protected readonly needsPick = computed(() => !this.matched() && this.thread().scope === DEFAULT_THREAD_SCOPE);
  /** The Agent the watcher named, when the user has it; else the thread's own, or the one picked. */
  protected readonly agent = computed<TaskAgent | null>(() => {
    const agent =
      this.matched() ?? (this.needsPick() ? this.agents().find(option => option.agentId === this.pickedId()) : undefined);
    if (agent) return { agentId: agent.agentId, name: agent.name };
    return this.needsPick() ? null : { name: this.thread().title || 'Your agent' };
  });

  protected readonly files = new TaskFiles('task-offer-');
  private readonly taskId = computed(() => this.row().handoffId);

  constructor() {
    effect(() => {
      this.taskId();
      untracked(() => {
        this.note.set('');
        this.pickedId.set('');
        this.files.clear();
        this.instructionsOpen.set(null);
        void this.load();
        if (!this.source()) void this.cards.refreshThread(this.row().sessionId);
      });
    });
  }

  protected async load(): Promise<void> {
    const row = this.row();
    this.instructions.set('');
    this.loadFailed.set(false);
    const text = await this.cards.instructions(row);
    if (this.taskId() !== row.handoffId) return;
    this.instructions.set(text ?? '');
    this.loadFailed.set(!text);
  }

  protected setNote(event: Event): void {
    this.note.set((event.target as HTMLTextAreaElement).value);
  }

  protected pick(event: Event): void {
    this.pickedId.set((event.target as HTMLSelectElement).value);
  }

  protected start(): void {
    const agent = this.agent();
    if (!agent || this.files.busy()) return;
    const note = this.note().trim();
    const fileUploadIds = this.files.fileIds();
    this.started.emit({
      agent,
      ...(note ? { prompt: `${this.instructions()}${TASK_NOTE_HEADING}${note}` } : {}),
      ...(fileUploadIds.length ? { fileUploadIds } : {}),
    });
  }
}
