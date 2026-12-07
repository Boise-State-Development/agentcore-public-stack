/**
 * How a schedule is described in words, wherever it appears: the personal
 * `/schedules` page, a project's Schedules dialog, the notification bell and a
 * project's Activity. One copy, so the bell and the dialog never disagree about
 * why a schedule stopped.
 */

import { parseIso } from '../utils/date';
import { decisionLine } from '../services/notifications/needs-user';
import { ActiveHours, IntervalUnit, ScheduleCadence } from './models/schedule.model';

/**
 * Day names indexed by a schedule's `weekday`, which is the backend's
 * 0=Monday..6=Sunday (Python's `datetime.weekday()`, `compute_next_run_at`).
 * The form's day picker reads this too, so the day a user picks, the day every
 * summary names and the day the dispatcher runs are one convention.
 */
export const WEEKDAY_LABELS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

/** The fields a cadence summary reads. */
export interface ScheduleCadenceFields {
  cadence: ScheduleCadence;
  hourLocal: number;
  weekday?: number | null;
  intervalValue?: number | null;
  intervalUnit?: IntervalUnit | null;
  /** The run window, read only on an interval cadence. */
  activeHours?: ActiveHours | null;
}

/** "7:00 AM", "12:00 PM". */
export function formatHour(hour: number): string {
  if (hour === 0) return '12:00 AM';
  if (hour < 12) return `${hour}:00 AM`;
  if (hour === 12) return '12:00 PM';
  return `${hour - 12}:00 PM`;
}

/** "07:00" → "7:00 AM", "22:30" → "10:30 PM"; the input unchanged when it isn't `HH:MM`. */
export function formatClock(hhmm: string): string {
  const match = /^(\d{2}):(\d{2})$/.exec(hhmm ?? '');
  if (!match) return hhmm;
  const hour = Number(match[1]);
  const suffix = hour < 12 ? 'AM' : 'PM';
  const twelve = hour % 12 === 0 ? 12 : hour % 12;
  return `${twelve}:${match[2]} ${suffix}`;
}

/** Minutes past midnight for `HH:MM`, or null. */
function clockMinutes(hhmm: string | undefined): number | null {
  const match = /^(\d{2}):(\d{2})$/.exec(hhmm ?? '');
  return match ? Number(match[1]) * 60 + Number(match[2]) : null;
}

/**
 * How many minutes a day a run window is open: 15 hours for 07:00–22:00, 8 for 22:00–06:00
 * (it crosses midnight). A whole day (1440) for no window or a malformed one.
 */
export function windowMinutes(activeHours: ActiveHours | null | undefined): number {
  const start = clockMinutes(activeHours?.start);
  const end = clockMinutes(activeHours?.end);
  if (start === null || end === null || start === end) return 24 * 60;
  return start < end ? end - start : 24 * 60 - start + end;
}

/** "Every day at 7:00 AM", "Every Monday at 9:00 AM", "Every 6 hours", "Every 30 minutes, 7:00 AM–10:00 PM". */
export function cadenceSummary(schedule: ScheduleCadenceFields): string {
  const time = formatHour(schedule.hourLocal);
  switch (schedule.cadence) {
    case 'daily':
      return `Every day at ${time}`;
    case 'weekday':
      return `Every weekday at ${time}`;
    case 'weekly': {
      const day = schedule.weekday !== null && schedule.weekday !== undefined ? WEEKDAY_LABELS[schedule.weekday] : '';
      return `Every ${day} at ${time}`;
    }
    case 'interval': {
      const value = schedule.intervalValue ?? 0;
      const unit = schedule.intervalUnit ?? 'hours';
      const singular = value === 1 ? unit.replace(/s$/, '') : unit;
      const every = value === 1 ? `Every ${singular}` : `Every ${value} ${singular}`;
      const runWindow = schedule.activeHours;
      return runWindow ? `${every}, ${formatClock(runWindow.start)}–${formatClock(runWindow.end)}` : every;
    }
    default:
      return time;
  }
}

/**
 * Why a project schedule stopped, worded for its creator (`mine`) and for anyone
 * else (`theirs`), by the backend's `stateReason` code (`apis/shared/projects/schedules.py`
 * and the scheduled-runs worker). Each phrase follows "stopped".
 */
export const SCHEDULE_STOPS: Record<string, { mine: string; theirs: string }> = {
  member_removed: { mine: 'because you’re no longer a member', theirs: 'because its creator is no longer a member' },
  not_editor: { mine: 'because you’re no longer an editor', theirs: 'because its creator is no longer an editor' },
  project_archived: { mine: 'because the project was archived', theirs: 'because the project was archived' },
  project_deleted: { mine: 'because the project was deleted', theirs: 'because the project was deleted' },
  projects_disabled: { mine: 'because Projects is switched off', theirs: 'because Projects is switched off' },
  repeated_failures: { mine: 'after failing several times in a row', theirs: 'after failing several times in a row' },
  reauth_required: {
    mine: 'until you turn scheduled runs back on in Schedules',
    theirs: 'until its creator turns scheduled runs back on',
  },
  oauth_required: { mine: 'until you reconnect a tool it uses', theirs: 'until its creator reconnects a tool it uses' },
  max_runs_per_day_exceeded: { mine: 'after reaching its daily run limit', theirs: 'after reaching its daily run limit' },
  // A personal schedule's daily budget, reached three days in a row (proactive-trust §4.2).
  budget: {
    mine: 'after reaching its daily budget three days in a row',
    theirs: 'after reaching its daily budget three days in a row',
  },
};

/**
 * The sentence for a stopped schedule's reason, or null when there is nothing to
 * say: an active schedule, a plain pause by its creator, or a code this build
 * doesn't know.
 */
export function scheduleStopSentence(reason: string | null | undefined, mine: boolean): string | null {
  if (!reason) return null;
  if (reason === 'paused_by_editor') return mine ? 'An editor paused your schedule.' : 'An editor paused it.';
  const stop = SCHEDULE_STOPS[reason];
  return stop ? `Stopped ${mine ? stop.mine : stop.theirs}.` : null;
}

/** "in 5m", "in 3h", "in 2d", "due now"; "—" for an unreadable time. */
export function relativeFuture(iso: string, now = Date.now()): string {
  const then = parseIso(iso).getTime();
  if (Number.isNaN(then)) return '—';
  const diffMins = Math.round((then - now) / 60_000);
  if (diffMins <= 0) return 'due now';
  if (diffMins < 60) return `in ${diffMins}m`;
  const diffHours = Math.round(diffMins / 60);
  if (diffHours < 24) return `in ${diffHours}h`;
  return `in ${Math.round(diffHours / 24)}d`;
}

/** "just now", "5m ago", "3h ago", "2d ago"; empty for an unreadable time. */
export function relativePast(iso: string, now = Date.now()): string {
  const then = parseIso(iso).getTime();
  if (Number.isNaN(then)) return '';
  const diffMins = Math.floor((now - then) / 60_000);
  if (diffMins < 1) return 'just now';
  if (diffMins < 60) return `${diffMins}m ago`;
  const diffHours = Math.floor(diffMins / 60);
  if (diffHours < 24) return `${diffHours}h ago`;
  return `${Math.floor(diffHours / 24)}d ago`;
}

/** What a `needs_user` run's history row says about its pause (answer-from-inbox §3.8). */
export interface RunPauseFields {
  /** How it was answered: `approved`, `declined`, `answered`, `skipped`, `answered_elsewhere`. */
  resolution?: string | null;
  /** What the resumed run did: `finished`, `waiting_again`, `failed`. */
  resumeOutcome?: string | null;
  /** When the pause expires, while it waits. */
  expiresAt?: string | null;
}

/** "Tue 3:40 PM" within the week, else "Dec 2, 3:40 PM". */
function expiryMoment(at: Date, now: number): string {
  const withinWeek = at.getTime() - now < 6 * 24 * 60 * 60_000;
  return withinWeek
    ? at.toLocaleString('en-US', { weekday: 'short', hour: 'numeric', minute: '2-digit' })
    : at.toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

/**
 * A run that paused on the user: "Waiting for you · expires Tue 3:40 PM" while it waits, then
 * "Expired", "Approved · finished", "Answered · failed", "Approved · waiting for you again" or
 * "Answered in the conversation". `expired` is derived here, on this clock: nothing writes it.
 */
export function pausedRunLabel(run: RunPauseFields | null | undefined, now = Date.now()): string {
  if (run?.resolution === 'answered_elsewhere') return 'Answered in the conversation';
  if (run?.resolution) return decisionLine(run.resolution, run.resumeOutcome);
  const at = run?.expiresAt ? parseIso(run.expiresAt) : null;
  if (!at || Number.isNaN(at.getTime())) return 'Waiting for you';
  if (at.getTime() <= now) return 'Expired';
  return `Waiting for you · expires ${expiryMoment(at, now)}`;
}

/** Whether a `needs_user` run still waits: no answer recorded and its pause not past expiry. */
export function runStillWaiting(status: string, run: RunPauseFields | null | undefined, now = Date.now()): boolean {
  if (status !== 'needs_user' || run?.resolution) return false;
  const at = run?.expiresAt ? parseIso(run.expiresAt).getTime() : Number.NaN;
  return Number.isNaN(at) || at > now;
}

/**
 * A run's outcome as a word: the worker's `completed` / `error` / `timeout`, a
 * recorded pause, and a watcher's `quiet` ("Nothing new") and `notify` ("Found 2",
 * from the run's `itemCount`). A run that paused on the user reads from `run` (its
 * resolution and expiry, {@link pausedRunLabel}).
 */
export function runStatusLabel(
  status: string | null | undefined,
  itemCount?: number | null,
  run?: RunPauseFields | null,
  now = Date.now(),
): string {
  switch (status) {
    case 'completed':
      return 'Completed';
    case 'error':
      return 'Failed';
    case 'timeout':
      return 'Timed out';
    case 'paused':
      return 'Paused';
    case 'quiet':
      return 'Nothing new';
    case 'notify':
      return itemCount && itemCount > 0 ? `Found ${itemCount}` : 'Found something';
    case 'needs_user':
      return pausedRunLabel(run, now);
    default:
      return status ? status.charAt(0).toUpperCase() + status.slice(1) : 'Unknown';
  }
}

/** "1 time", "3 times". */
function times(count: number): string {
  return count === 1 ? '1 time' : `${count} times`;
}

/**
 * Run statuses that mean the run did its work: a standard run, or a watcher's check either way.
 * A run that paused on the user (`needs_user`) did its work too, and is never a failure.
 */
const FINISHED: ReadonlySet<string> = new Set(['completed', 'quiet', 'notify', 'needs_user']);
/**
 * A watcher's checks that found something. A run that paused on the user is not one: while it
 * waits it is counted as waiting, and once answered its history row can't tell whether the resume
 * found anything new (`resumeOutcome` is only finished, waiting again or failed).
 */
const FOUND: ReadonlySet<string> = new Set(['notify']);

/** The fields a last-24-hours summary reads from each run. */
export interface RunSummaryFields extends RunPauseFields {
  status: string;
  finishedAt: string;
}

/**
 * One line for a schedule's last 24 hours of runs: a watcher's
 * "Checked 22 times · found something 2 times", a standard schedule's
 * "Ran 3 times", or "No runs in the last 24 hours". A run that ended in an
 * error, a timeout or a pause is not a check or a run: it is counted after
 * them ("· 1 failed"), so a run that stopped before it started never reads
 * as one that looked. Runs still waiting on the user add a last tail
 * ("· 1 waiting for you", answer-from-inbox §3.8).
 */
export function lastDayRunSummary(runs: readonly RunSummaryFields[], watching: boolean, now = Date.now()): string {
  const since = now - 24 * 60 * 60_000;
  const recent = runs.filter((run) => {
    const at = parseIso(run.finishedAt).getTime();
    return !Number.isNaN(at) && at >= since && at <= now;
  });
  if (recent.length === 0) return 'No runs in the last 24 hours';
  const finished = recent.filter((run) => FINISHED.has(run.status)).length;
  const failed = recent.length - finished;
  const waiting = recent.filter((run) => runStillWaiting(run.status, run, now)).length;
  const tail = (failed ? ` · ${failed} failed` : '') + (waiting ? ` · ${waiting} waiting for you` : '');
  if (!watching) return `Ran ${times(finished)}${tail}`;
  const found = recent.filter((run) => FOUND.has(run.status)).length;
  return `Checked ${times(finished)} · found something ${times(found)}${tail}`;
}

/**
 * How many runs a day an interval of `minutes` makes (a 15-minute interval is 96), or within a run
 * window open `openMinutes` a day (a 30-minute interval from 7:00 AM to 10:00 PM is 30).
 */
export function runsPerDay(minutes: number, openMinutes = 24 * 60): number {
  return minutes > 0 ? Math.floor(openMinutes / minutes) : 0;
}
