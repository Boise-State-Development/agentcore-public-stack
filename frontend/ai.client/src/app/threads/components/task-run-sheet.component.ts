import { ChangeDetectionStrategy, Component, ElementRef, computed, effect, inject, input, viewChild } from '@angular/core';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroPlay, heroXMark } from '@ng-icons/heroicons/outline';
import { SpinnerComponent } from '../../components/spinner/spinner.component';
import { TASK_PROMPT_MAX_CHARS } from '../task-card';
import { TaskCardsService } from '../task-cards.service';

let nextId = 0;

/**
 * A task card's Run sheet (chief-of-staff-thread.md §9.1, §9.4), opened by the card's **Edit
 * instructions**. It sits above the thread's composer where the handoff review sheet sits, in its
 * shape: the instructions the Agent will be given, in full and editable, then **Run** in place of
 * Send. The task runs in the background in its own conversation, and anything it would send or
 * change asks first. Esc cancels.
 */
@Component({
  selector: 'app-task-run-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgIcon, SpinnerComponent],
  providers: [provideIcons({ heroPlay, heroXMark })],
  host: { '(keydown.escape)': 'tasks.cancel()' },
  template: `
    @if (sheet(); as s) {
      <section
        #panel
        role="region"
        [attr.aria-label]="'Run: ' + (s.card.title || 'task')"
        tabindex="-1"
        class="mb-2 rounded-2xl border border-gray-200 bg-white p-4 shadow-sm dark:border-gray-700 dark:bg-gray-900"
      >
        <div class="flex items-start justify-between gap-3">
          <h2 class="text-sm/6 font-semibold text-gray-900 dark:text-white">{{ s.card.title || 'Run this task' }}</h2>
          <button
            type="button"
            (click)="tasks.cancel()"
            class="rounded-sm p-0.5 text-gray-500 hover:bg-gray-100 hover:text-gray-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-400 dark:hover:bg-white/10 dark:hover:text-gray-200"
            aria-label="Cancel"
          >
            <ng-icon name="heroXMark" class="size-4" aria-hidden="true" />
          </button>
        </div>
        <p class="mt-1 text-sm/6 text-gray-600 dark:text-gray-400">
          {{ s.agent.name }} works on it in the background, in its own conversation. Anything it would send or change asks you first.
        </p>

        @if (s.phase === 'loading') {
          <p class="mt-3 flex items-center gap-2 text-sm/6 text-gray-600 dark:text-gray-400" role="status">
            <app-spinner size="sm" />
            Loading the instructions…
          </p>
        } @else {
          <label [attr.for]="promptId" class="mt-3 block text-xs font-medium text-gray-700 dark:text-gray-300">Instructions</label>
          <textarea
            #prompt
            [id]="promptId"
            rows="5"
            [attr.maxlength]="maxChars"
            [attr.aria-describedby]="countId"
            [value]="s.prompt"
            (input)="tasks.setPrompt($any($event.target).value)"
            [disabled]="s.phase === 'running'"
            class="mt-1 block max-h-72 w-full resize-y rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500/30 dark:border-gray-600 dark:bg-gray-800 dark:text-white"
          ></textarea>
          <p [id]="countId" class="mt-1 text-right text-xs/5 tabular-nums text-gray-500 dark:text-gray-400">
            {{ s.prompt.length }} of {{ maxChars }} characters
          </p>
        }

        @if (s.error) {
          <p class="mt-2 text-sm/6 text-state-danger-700 dark:text-state-danger-400" role="alert">{{ s.error }}</p>
        }

        <div class="mt-3 flex justify-end gap-2">
          <button
            type="button"
            (click)="tasks.cancel()"
            class="rounded-2xl px-3 py-1.5 text-sm/6 font-medium text-gray-700 hover:bg-gray-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-gray-300 dark:hover:bg-white/10"
          >Cancel</button>
          <button
            type="button"
            (click)="tasks.run()"
            [disabled]="!canRun()"
            class="inline-flex items-center gap-1.5 rounded-2xl bg-primary-accessible px-3 py-1.5 text-sm/6 font-semibold text-white hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {{ s.phase === 'running' ? 'Starting…' : 'Run' }}
            <ng-icon name="heroPlay" class="size-4" aria-hidden="true" />
          </button>
        </div>
      </section>
    }
  `,
})
export class TaskRunSheetComponent {
  protected readonly tasks = inject(TaskCardsService);

  /** The thread session: the one being viewed. */
  readonly sessionId = input.required<string>();

  private readonly uid = nextId++;
  protected readonly promptId = `task-run-prompt-${this.uid}`;
  protected readonly countId = `task-run-count-${this.uid}`;
  protected readonly maxChars = TASK_PROMPT_MAX_CHARS;

  protected readonly sheet = computed(() => this.tasks.sheetFor(this.sessionId()));
  protected readonly canRun = computed(() => {
    const s = this.sheet();
    return !!s && s.phase === 'ready' && s.prompt.trim().length > 0 && s.prompt.length <= TASK_PROMPT_MAX_CHARS;
  });

  private readonly panel = viewChild<ElementRef<HTMLElement>>('panel');

  constructor() {
    // Move focus to the sheet when it opens, so a keyboard user lands on what Edit instructions opened.
    let focusedFor: string | null = null;
    effect(() => {
      const id = this.sheet()?.card.handoffId ?? null;
      const panel = this.panel()?.nativeElement;
      if (!id) {
        focusedFor = null;
        return;
      }
      if (panel && focusedFor !== id) {
        focusedFor = id;
        panel.focus();
      }
    });
  }
}
