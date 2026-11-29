import { ChangeDetectionStrategy, Component, computed, inject, input, resource } from '@angular/core';
import { RouterLink } from '@angular/router';
import { firstValueFrom } from 'rxjs';
import { ScheduleApiService } from '../services/schedule-api.service';
import { ScheduleAction } from '../models/schedule.model';
import { parseIso } from '../../utils/date';

/** One audited call as the list shows it. */
export interface ActionRow {
  action: ScheduleAction;
  key: string;
  /** "Ran send_message", "Ran list_files (not marked read-only)". */
  headline: string;
  /** "on GitHub · approved in the bell · Tue 9:15 AM". */
  detail: string;
  outcome: string;
  outcomeClass: string;
  absolute: string;
}

const BADGE = 'inline-flex shrink-0 items-center rounded-2xl px-2.5 py-0.5 text-xs/5 font-medium';

/** "9:15 AM" today, "Tue 9:15 AM" this week, else "Nov 3, 9:15 AM". */
export function actionMoment(iso: string, now = Date.now()): string {
  const at = parseIso(iso);
  if (Number.isNaN(at.getTime())) return '';
  const time = { hour: 'numeric', minute: '2-digit' } as const;
  if (new Date(now).toDateString() === at.toDateString()) return at.toLocaleTimeString('en-US', time);
  if (now - at.getTime() < 6 * 24 * 60 * 60_000) return at.toLocaleString('en-US', { weekday: 'short', ...time });
  return at.toLocaleString('en-US', { month: 'short', day: 'numeric', ...time });
}

/** Who let it run (proactive-trust §7.4): approved in the bell, in the conversation, or no one had to. */
export function approvalPhrase(action: ScheduleAction): string {
  if (action.approval === 'approved') {
    if (action.approvedVia === 'inbox') return 'approved in the bell';
    if (action.approvedVia === 'conversation') return 'approved in the conversation';
    return 'approved';
  }
  return action.class === 'write' ? 'ran without asking' : '';
}

/** `ok` is Done, `error` Failed, and `started` May have run: a lost update never reads as "didn't". */
export function outcomeLabel(outcome: string): string {
  switch (outcome) {
    case 'ok':
      return 'Done';
    case 'error':
      return 'Failed';
    default:
      return 'May have run';
  }
}

export function actionRow(action: ScheduleAction, now = Date.now()): ActionRow {
  const unclassified = action.class !== 'write';
  const parts = [
    action.serverName ? `on ${action.serverName}` : '',
    approvalPhrase(action),
    actionMoment(action.startedAt, now),
  ].filter(Boolean);
  const outcomeClass =
    action.outcome === 'ok'
      ? `${BADGE} bg-state-success-100 text-state-success-800 dark:bg-state-success-900/30 dark:text-state-success-300`
      : action.outcome === 'error'
        ? `${BADGE} bg-state-danger-100 text-state-danger-800 dark:bg-state-danger-900/30 dark:text-state-danger-300`
        : `${BADGE} bg-state-warning-100 text-state-warning-800 dark:bg-state-warning-900/30 dark:text-state-warning-300`;
  return {
    action,
    key: `${action.runId}#${action.toolUseId}`,
    headline: unclassified ? `Ran ${action.toolName} (not marked read-only)` : `Ran ${action.toolName}`,
    detail: parts.join(' · '),
    outcome: outcomeLabel(action.outcome),
    outcomeClass,
    absolute: parseIso(action.startedAt).toLocaleString(),
  };
}

/**
 * A personal schedule's **Actions** (proactive-trust §7.4): every call its unattended runs made that
 * isn't known to be read-only, newest first, at most 50, each linking to its run's conversation. A
 * tool that may write and one nobody has marked read-only are both listed; the second says so.
 *
 * The rows belong to this view and are read fresh on each visit, so the resource lives here.
 */
@Component({
  selector: 'app-schedule-actions',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink],
  host: { class: 'block' },
  template: `
    <section aria-labelledby="schedule-actions">
      <h2 id="schedule-actions" class="text-base/7 font-semibold text-gray-900 dark:text-white">Actions</h2>
      <p class="mt-1 text-sm/6 text-gray-600 dark:text-gray-400">
        What its runs did that could change something, recorded before each one ran. Reads aren’t listed.
      </p>

      @if (!actions.hasValue() && actions.isLoading()) {
        <p class="sr-only" role="status">Loading actions…</p>
        <ul aria-hidden="true" class="mt-3 animate-pulse rounded-2xl border border-gray-200 px-4 motion-reduce:animate-none dark:border-gray-700">
          @for (row of skeletonRows; track row) {
            <li class="flex items-center gap-4 border-b border-gray-100 py-3 last:border-0 dark:border-white/5">
              <div class="min-w-0 flex-1">
                <div class="flex h-6 items-center"><div class="h-3.5 w-40 rounded-sm bg-gray-200 dark:bg-gray-700"></div></div>
                <div class="flex h-5 items-center"><div class="h-3 w-56 rounded-sm bg-gray-100 dark:bg-gray-700/50"></div></div>
              </div>
              <div class="h-6 w-16 shrink-0 rounded-2xl bg-gray-100 dark:bg-gray-700/50"></div>
            </li>
          }
        </ul>
      } @else if (actions.error()) {
        <div role="alert" class="mt-3 rounded-2xl border border-state-danger-200 bg-state-danger-50 px-4 py-3 text-sm/6 text-state-danger-800 dark:border-state-danger-800/60 dark:bg-state-danger-900/20 dark:text-state-danger-300">
          The actions couldn’t be loaded.
          <button type="button" (click)="actions.reload()" class="ml-2 font-medium underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500">Try again</button>
        </div>
      } @else if (rows().length === 0) {
        <p data-testid="actions-empty" class="mt-3 rounded-2xl border border-dashed border-gray-300 px-6 py-6 text-center text-sm/6 text-gray-600 dark:border-gray-600 dark:text-gray-400">
          None yet. Its runs have only read.
        </p>
      } @else {
        <ul role="list" data-testid="action-list" class="mt-3 rounded-2xl border border-gray-200 bg-white px-4 dark:border-gray-700 dark:bg-gray-800">
          @for (row of rows(); track row.key) {
            <li class="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-gray-100 py-3 last:border-0 dark:border-white/5">
              <!-- A 14rem basis, not flex-1's 0: on a phone the outcome and the link wrap below the headline
                   instead of squeezing a tool name into a column one letter wide. -->
              <div data-testid="action-text" class="min-w-0 grow basis-56">
                <p class="text-sm/6 break-words text-gray-900 dark:text-white">{{ row.headline }}</p>
                <p class="text-xs/5 text-gray-600 dark:text-gray-400">
                  <time [attr.datetime]="row.action.startedAt" [attr.title]="row.absolute">{{ row.detail }}</time>
                </p>
              </div>
              <span [class]="row.outcomeClass">{{ row.outcome }}</span>
              @if (row.action.sessionId) {
                <a
                  [routerLink]="['/s', row.action.sessionId]"
                  class="shrink-0 rounded-2xl px-3 py-1.5 text-sm/6 font-medium text-primary-accessible hover:bg-gray-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 dark:text-primary-accessible-dark dark:hover:bg-gray-700"
                >
                  Open conversation<span class="sr-only"> for {{ row.headline }}</span>
                </a>
              }
            </li>
          }
        </ul>
      }
    </section>
  `,
})
export class ScheduleActionsComponent {
  private readonly api = inject(ScheduleApiService);

  readonly scheduleId = input.required<string>();

  readonly actions = resource({
    params: () => ({ id: this.scheduleId() }),
    loader: ({ params }) => firstValueFrom(this.api.actions(params.id)),
  });

  /** Newest first, whatever order the server sent. */
  readonly rows = computed<ActionRow[]>(() => {
    const actions = this.actions.hasValue() ? this.actions.value().actions : [];
    const now = Date.now();
    return [...actions]
      .sort((a, b) => parseIso(b.startedAt).getTime() - parseIso(a.startedAt).getTime())
      .map((action) => actionRow(action, now));
  });

  readonly skeletonRows = [0, 1];
}
