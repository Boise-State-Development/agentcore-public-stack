import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { firstValueFrom } from 'rxjs';
import { DialogShellComponent } from '../../../components/dialog/dialog-shell.component';
import { DialogDescriptionDirective } from '../../../components/dialog/dialog-description.directive';
import { ScheduleApiService } from '../../services/schedule-api.service';
import { PendingSuggestion, ScheduledPrompt } from '../../models/schedule.model';
import { relativePast } from '../../schedule-wording';

export interface InstructionSuggestionDialogData {
  scheduleId: string;
  /** The schedule's label, from the bell row, for the description while it loads. */
  label?: string | null;
  /** The suggestion the bell row named. A newer one may have replaced it. */
  suggestionId?: string | null;
}

/** `undefined` means closed with no answer; otherwise how it was answered, with the new schedule on accept. */
export type InstructionSuggestionDialogResult =
  | { kind: 'accepted'; schedule: ScheduledPrompt }
  | { kind: 'dismissed' };

/** One line of the diff: kept, removed (only in the current text) or added (only in the suggestion). */
export interface DiffLine {
  kind: 'same' | 'removed' | 'added';
  text: string;
}

/**
 * A line diff of the current instructions against the suggestion: the longest common run of lines
 * kept, the rest removed or added. Instructions are at most 2,000 characters, so the table is small.
 */
export function diffLines(before: string, after: string): DiffLine[] {
  const a = before ? before.split('\n') : [];
  const b = after ? after.split('\n') : [];
  const lcs: number[][] = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
    }
  }
  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      out.push({ kind: 'same', text: a[i] });
      i++;
      j++;
    } else if (lcs[i + 1][j] >= lcs[i][j + 1]) {
      out.push({ kind: 'removed', text: a[i++] });
    } else {
      out.push({ kind: 'added', text: b[j++] });
    }
  }
  while (i < a.length) out.push({ kind: 'removed', text: a[i++] });
  while (j < b.length) out.push({ kind: 'added', text: b[j++] });
  return out;
}

/**
 * Review a watcher's suggested standing instructions (proactive-trust §3.3): the current and the
 * suggested text side by side, each line it removes or adds marked, and the watcher's one-line
 * reason. Nothing changes until Accept. A watcher reads untrusted content, so the text is shown in
 * full and never rendered as markup.
 *
 * Accept and Dismiss both name the suggestion shown. A 409 means a newer one replaced it (or it was
 * answered elsewhere): the dialog re-reads and shows the newer one, or says it was answered.
 */
@Component({
  selector: 'app-instruction-suggestion-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DialogShellComponent, DialogDescriptionDirective],
  host: { class: 'block' },
  template: `
    <app-dialog-shell title="Review suggested instructions" size="xl" (closed)="cancel()">
      <p appDialogDescription class="mt-1 text-sm/6 text-gray-600 dark:text-gray-400">{{ description() }}</p>

      @if (loading()) {
        <p class="sr-only" role="status">Loading the suggestion…</p>
        <div aria-hidden="true" class="grid animate-pulse gap-4 motion-reduce:animate-none sm:grid-cols-2">
          <div class="h-32 rounded-2xl bg-gray-100 dark:bg-gray-700/50"></div>
          <div class="h-32 rounded-2xl bg-gray-100 dark:bg-gray-700/50"></div>
        </div>
      } @else if (loadError(); as error) {
        <div role="alert" class="rounded-2xl border border-gray-200 px-4 py-3 text-sm/6 text-gray-700 dark:border-gray-700 dark:text-gray-200">
          {{ error }}
          <button
            type="button"
            (click)="load()"
            class="ml-1 font-medium text-primary-accessible underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-primary-accessible-dark"
          >
            Try again
          </button>
        </div>
      } @else if (!suggestion()) {
        <p role="status" data-testid="suggestion-none" class="rounded-2xl bg-gray-50 px-4 py-3 text-sm/6 text-gray-700 dark:bg-white/5 dark:text-gray-200">
          {{ notice() || 'There’s no suggestion waiting. It was already accepted or dismissed.' }}
        </p>
      } @else {
        @if (notice(); as text) {
          <p role="status" data-testid="suggestion-notice" class="mb-4 rounded-2xl bg-state-info-50 px-4 py-2.5 text-sm/6 text-state-info-800 dark:bg-state-info-900/20 dark:text-state-info-300">
            {{ text }}
          </p>
        }
        @if (suggestion()!.reason) {
          <p class="mb-4 text-sm/6 text-gray-700 dark:text-gray-200" data-testid="suggestion-reason">
            <span class="font-medium text-gray-900 dark:text-white">Why:</span> {{ suggestion()!.reason }}
          </p>
        }
        <div class="grid gap-4 sm:grid-cols-2">
          <section aria-labelledby="instructions-now" class="min-w-0">
            <h3 id="instructions-now" class="text-sm/6 font-medium text-gray-900 dark:text-white">Now</h3>
            <div class="mt-1.5 rounded-2xl border border-gray-200 bg-gray-50 p-3 text-sm/6 dark:border-gray-700 dark:bg-gray-900/40" data-testid="instructions-current">
              @if (current()) {
                @for (line of currentLines(); track $index) {
                  @if (line.kind === 'removed') {
                    <del class="block rounded-sm bg-state-danger-50 px-1 break-words whitespace-pre-wrap text-state-danger-800 no-underline dark:bg-state-danger-900/30 dark:text-state-danger-300"><span class="sr-only">Removed: </span><span aria-hidden="true" class="select-none">− </span>{{ line.text || ' ' }}</del>
                  } @else {
                    <span class="block px-1 break-words whitespace-pre-wrap text-gray-700 dark:text-gray-200">{{ line.text || ' ' }}</span>
                  }
                }
              } @else {
                <p class="px-1 text-gray-600 italic dark:text-gray-400">No standing instructions yet.</p>
              }
            </div>
          </section>
          <section aria-labelledby="instructions-suggested" class="min-w-0">
            <h3 id="instructions-suggested" class="text-sm/6 font-medium text-gray-900 dark:text-white">Suggested</h3>
            <div class="mt-1.5 rounded-2xl border border-gray-200 bg-white p-3 text-sm/6 dark:border-gray-700 dark:bg-gray-800" data-testid="instructions-suggested">
              @for (line of suggestedLines(); track $index) {
                @if (line.kind === 'added') {
                  <ins class="block rounded-sm bg-state-success-50 px-1 break-words whitespace-pre-wrap text-state-success-800 no-underline dark:bg-state-success-900/30 dark:text-state-success-300"><span class="sr-only">Added: </span><span aria-hidden="true" class="select-none">+ </span>{{ line.text || ' ' }}</ins>
                } @else {
                  <span class="block px-1 break-words whitespace-pre-wrap text-gray-700 dark:text-gray-200">{{ line.text || ' ' }}</span>
                }
              }
            </div>
          </section>
        </div>
        <p class="mt-4 text-xs/5 text-gray-600 dark:text-gray-400">
          Suggested {{ when() }}. Accepting replaces its standing instructions, and its next run checks everything again.
          You can edit them any time from the schedule’s Edit page.
        </p>
        @if (actionError(); as error) {
          <p role="alert" data-testid="suggestion-error" class="mt-3 text-sm/6 text-state-danger-700 dark:text-state-danger-400">{{ error }}</p>
        }
      }

      <div dialogFooter class="flex flex-wrap justify-end gap-3 border-t border-gray-200 px-6 py-4 dark:border-gray-700">
        @if (suggestion()) {
          <button
            type="button"
            (click)="dismiss()"
            [disabled]="busy()"
            class="rounded-2xl px-4 py-2 text-sm/6 font-medium text-gray-700 hover:bg-gray-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-500 disabled:cursor-not-allowed disabled:opacity-50 dark:text-gray-200 dark:hover:bg-gray-700"
          >
            {{ busy() === 'dismiss' ? 'Dismissing…' : 'Dismiss' }}
          </button>
          <button
            type="button"
            (click)="accept()"
            [disabled]="busy()"
            class="rounded-2xl bg-primary-accessible px-4 py-2 text-sm/6 font-semibold text-white hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {{ busy() === 'accept' ? 'Accepting…' : 'Accept' }}
          </button>
        } @else {
          <button
            type="button"
            (click)="cancel()"
            class="rounded-2xl px-4 py-2 text-sm/6 font-medium text-gray-700 hover:bg-gray-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gray-500 dark:text-gray-200 dark:hover:bg-gray-700"
          >
            Close
          </button>
        }
      </div>
    </app-dialog-shell>
  `,
})
export class InstructionSuggestionDialogComponent {
  private readonly dialogRef = inject<DialogRef<InstructionSuggestionDialogResult>>(DialogRef);
  private readonly data = inject<InstructionSuggestionDialogData>(DIALOG_DATA);
  private readonly api = inject(ScheduleApiService);

  readonly loading = signal(true);
  readonly loadError = signal<string | null>(null);
  readonly schedule = signal<ScheduledPrompt | null>(null);
  readonly suggestion = signal<PendingSuggestion | null>(null);
  /** Why what's shown isn't what the bell row named: a newer suggestion, or an answered one. */
  readonly notice = signal<string | null>(null);
  readonly actionError = signal<string | null>(null);
  readonly busy = signal<'accept' | 'dismiss' | null>(null);

  readonly current = computed(() => this.schedule()?.standingInstructions?.trim() ?? '');
  private readonly diff = computed(() => diffLines(this.current(), this.suggestion()?.text ?? ''));
  readonly currentLines = computed(() => this.diff().filter((line) => line.kind !== 'added'));
  readonly suggestedLines = computed(() => this.diff().filter((line) => line.kind !== 'removed'));
  readonly when = computed(() => {
    const at = this.suggestion()?.at;
    return at ? relativePast(at) || 'just now' : 'recently';
  });

  readonly description = computed(() => {
    const label = this.schedule()?.label || this.data.label || 'This watcher';
    return `“${label}” suggests a change to what it tells you, based on what you marked Not useful and Useful.`;
  });

  constructor() {
    void this.load();
  }

  /** The schedule (for the current instructions) and the pending suggestion, both fresh. */
  async load(notice: string | null = null): Promise<void> {
    this.loading.set(true);
    this.loadError.set(null);
    this.actionError.set(null);
    try {
      const [schedule, feedback] = await Promise.all([
        firstValueFrom(this.api.get(this.data.scheduleId)),
        firstValueFrom(this.api.feedback(this.data.scheduleId)),
      ]);
      this.schedule.set(schedule);
      const pending = feedback?.pendingSuggestion ?? null;
      this.suggestion.set(pending);
      const named = this.data.suggestionId;
      if (notice !== null) {
        this.notice.set(pending ? notice : 'That suggestion was already answered, and there’s no newer one.');
      } else if (named && pending && pending.suggestionId !== named) {
        this.notice.set('A newer suggestion replaced the one in your notification. This is the newer one.');
      } else {
        this.notice.set(null);
      }
    } catch (error) {
      const status = error instanceof HttpErrorResponse ? error.status : undefined;
      this.loadError.set(status === 404 ? 'This watcher no longer exists.' : 'The suggestion couldn’t be loaded.');
    } finally {
      this.loading.set(false);
    }
  }

  async accept(): Promise<void> {
    const pending = this.suggestion();
    if (!pending || this.busy()) return;
    this.busy.set('accept');
    this.actionError.set(null);
    try {
      const schedule = await firstValueFrom(this.api.acceptSuggestion(this.data.scheduleId, pending.suggestionId));
      this.dialogRef.close({ kind: 'accepted', schedule });
    } catch (error) {
      await this.onRefused(error, 'Accept');
    } finally {
      this.busy.set(null);
    }
  }

  async dismiss(): Promise<void> {
    const pending = this.suggestion();
    if (!pending || this.busy()) return;
    this.busy.set('dismiss');
    this.actionError.set(null);
    try {
      await firstValueFrom(this.api.dismissSuggestion(this.data.scheduleId, pending.suggestionId));
      this.dialogRef.close({ kind: 'dismissed' });
    } catch (error) {
      await this.onRefused(error, 'Dismiss');
    } finally {
      this.busy.set(null);
    }
  }

  cancel(): void {
    this.dialogRef.close();
  }

  /** A 409 is a replaced suggestion: show the newer one. Anything else stays on this one to retry. */
  private async onRefused(error: unknown, action: string): Promise<void> {
    const status = error instanceof HttpErrorResponse ? error.status : undefined;
    const detail = error instanceof HttpErrorResponse ? (error.error as { detail?: unknown } | null)?.detail : null;
    if (status === 409 && typeof detail === 'string' && detail.includes('watch mode')) {
      this.actionError.set('This schedule no longer watches, so it has no standing instructions to change.');
      return;
    }
    if (status === 409) {
      await this.load('A newer suggestion replaced the one you were reviewing, so nothing changed. Here is the newer one.');
      return;
    }
    if (status === 422) {
      this.actionError.set(typeof detail === 'string' ? detail : `${action} didn’t work. Try again.`);
      return;
    }
    this.actionError.set(`${action} didn’t work. Try again.`);
  }
}
