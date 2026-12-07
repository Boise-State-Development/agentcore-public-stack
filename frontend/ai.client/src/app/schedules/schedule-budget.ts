/**
 * A schedule's daily budget in words and numbers (docs/specs/proactive-trust.md §4.2–§4.3): what
 * it would cost a day, what it spent today, and whether it is held until midnight. Pure, so the
 * form, the schedule page and their specs share one copy.
 */

import { parseIso } from '../utils/date';
import { BUDGET_REQUIRED_UNDER_MINUTES, ScheduleCadence, ScheduledPrompt, ScheduleRun } from './models/schedule.model';

/** The input tokens a run is assumed to read before it has any history (§4.3's stated estimate). */
export const ESTIMATED_INPUT_TOKENS_PER_RUN = 6000;

/** How many of the newest runs with a cost the projection reads (§4.3). */
export const PROJECTION_RUNS = 20;

/** The sentence the form shows when a short schedule has no budget (§4.4). */
export const BUDGET_REQUIRED_MESSAGE =
  'A schedule that runs more often than every hour needs a daily budget, so it can’t run up a bill unnoticed.';

/** Whether a cadence must carry a budget: an interval under 60 minutes. */
export function budgetRequired(cadence: ScheduleCadence, intervalMinutes: number | null): boolean {
  return cadence === 'interval' && intervalMinutes !== null && intervalMinutes < BUDGET_REQUIRED_UNDER_MINUTES;
}

/**
 * Runs on a day the schedule runs: 96 for every 15 minutes, 1 for daily, weekday and weekly. A
 * budget is per day, so a weekly schedule spends one run's cost on its day.
 */
export function runsOnARunDay(cadence: ScheduleCadence, intervalMinutes: number | null, openMinutes = 24 * 60): number {
  if (cadence !== 'interval') return 1;
  return intervalMinutes && intervalMinutes > 0 ? openMinutes / intervalMinutes : 0;
}

/** "$0.04", "$1.20", "less than $0.01" for a cost too small to show in cents. */
export function formatCost(usd: number): string {
  if (!Number.isFinite(usd) || usd <= 0) return '$0.00';
  if (usd < 0.005) return 'less than $0.01';
  return `$${usd.toFixed(2)}`;
}

/** A budget as the user typed it: "$0.50", "$2". */
export function formatBudget(usd: number): string {
  return Number.isInteger(usd) ? `$${usd}` : `$${usd.toFixed(2)}`;
}

/** The median of the newest {@link PROJECTION_RUNS} runs that recorded a cost, or null with none. */
export function medianRunCost(runs: readonly ScheduleRun[]): { usd: number; count: number } | null {
  const costs = [...runs]
    .filter((run) => typeof run.costUsd === 'number' && Number.isFinite(run.costUsd))
    .sort((a, b) => parseIso(b.finishedAt).getTime() - parseIso(a.finishedAt).getTime())
    .slice(0, PROJECTION_RUNS)
    .map((run) => run.costUsd as number)
    .sort((a, b) => a - b);
  if (costs.length === 0) return null;
  const mid = Math.floor(costs.length / 2);
  const usd = costs.length % 2 ? costs[mid] : (costs[mid - 1] + costs[mid]) / 2;
  return { usd, count: costs.length };
}

/** What the projection is built from: the schedule's own runs, or the stated estimate. */
export interface DailyProjection {
  /** Expected USD on a day the schedule runs. */
  perDay: number;
  /** The line the form shows. */
  sentence: string;
  /** True when no run has a cost yet, so the figure is the ~6k-token estimate. */
  estimate: boolean;
}

/**
 * "About $0.06 a day at this interval, from its last 20 runs." Built from the schedule's own runs
 * when it has some; before that from ~6k input tokens a run at the model's input rate, labelled
 * as an estimate. Null when there is nothing to build it from (no runs and no rate).
 */
export function projectDailyCost(input: {
  cadence: ScheduleCadence;
  intervalMinutes: number | null;
  runs: readonly ScheduleRun[];
  inputPricePerMillionTokens: number | null;
  modelName: string | null;
  /** Minutes a day the run window is open (`windowMinutes`); a whole day when left out. */
  openMinutes?: number;
}): DailyProjection | null {
  const runs = runsOnARunDay(input.cadence, input.intervalMinutes, input.openMinutes);
  if (runs <= 0) return null;
  const when = input.cadence === 'interval' ? 'a day at this interval' : 'on each day it runs';
  const median = medianRunCost(input.runs);
  if (median) {
    const perDay = median.usd * runs;
    const from = median.count === 1 ? 'its last run' : `its last ${median.count} runs`;
    return { perDay, estimate: false, sentence: `About ${formatCost(perDay)} ${when}, from ${from}.` };
  }
  const rate = input.inputPricePerMillionTokens;
  if (rate === null || !Number.isFinite(rate) || rate <= 0) return null;
  const perDay = ((ESTIMATED_INPUT_TOKENS_PER_RUN * rate) / 1_000_000) * runs;
  const model = input.modelName ? ` on ${input.modelName}` : '';
  return {
    perDay,
    estimate: true,
    sentence: `About ${formatCost(perDay)} ${when}${model}. That’s an estimate of about 6,000 tokens a run until it has runs of its own.`,
  };
}

/** Today's date in `timezone`, as `YYYY-MM-DD`; UTC when the zone is unknown. */
export function localDate(timezone: string, now = Date.now()): string {
  try {
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: timezone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(new Date(now));
  } catch {
    return new Date(now).toISOString().slice(0, 10);
  }
}

/** What the schedule spent today in its own day: `spendToday` counts only on `spendTodayDate`. */
export function spentToday(schedule: ScheduledPrompt, now = Date.now()): number {
  if (!schedule.spendTodayDate || schedule.spendTodayDate !== localDate(schedule.timezone, now)) return 0;
  const spend = Number(schedule.spendToday ?? 0);
  return Number.isFinite(spend) && spend > 0 ? spend : 0;
}

/** "$0.04 of $0.25 today", or null for a schedule with no budget. */
export function spendLine(schedule: ScheduledPrompt, now = Date.now()): string | null {
  const budget = schedule.maxCostPerDay;
  if (budget === null || budget === undefined) return null;
  return `${formatCost(spentToday(schedule, now))} of ${formatBudget(budget)} today`;
}

/** A schedule held for its spent budget (§4.2): it stays on and runs again after local midnight. */
export interface BudgetHold {
  title: string;
  sentence: string;
}

/**
 * The hold's banner, or null when it isn't held: no `budgetHoldUntil`, one already past, or a
 * schedule the third day paused instead (that one reads as stopped, from its `stateReason`).
 */
export function budgetHold(schedule: ScheduledPrompt, now = Date.now()): BudgetHold | null {
  if (schedule.state !== 'active' || !schedule.budgetHoldUntil) return null;
  const until = parseIso(schedule.budgetHoldUntil);
  if (Number.isNaN(until.getTime()) || until.getTime() <= now) return null;
  const budget = schedule.maxCostPerDay;
  const spent = budget !== null && budget !== undefined ? ` its ${formatBudget(budget)} budget for today` : ' today’s budget';
  let at: string;
  try {
    at = until.toLocaleString('en-US', { timeZone: schedule.timezone, hour: 'numeric', minute: '2-digit', weekday: 'short' });
  } catch {
    at = until.toLocaleString('en-US', { hour: 'numeric', minute: '2-digit', weekday: 'short' });
  }
  const days = schedule.budgetDaysAtLimit ?? 0;
  const warning = days >= 2 ? ' If it reaches its budget again tomorrow, it pauses until you resume it.' : '';
  return {
    title: 'Paused until midnight',
    sentence: `It spent${spent}, so it runs again at ${at} (${schedule.timezone}).${warning} Raise the budget to run again today.`,
  };
}
