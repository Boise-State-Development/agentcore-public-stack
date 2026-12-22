import { describe, it, expect } from 'vitest';
import {
  budgetHold,
  budgetRequired,
  formatCost,
  localDate,
  medianRunCost,
  projectDailyCost,
  runsOnARunDay,
  spendLine,
  spentToday,
} from './schedule-budget';
import { ScheduledPrompt, ScheduleRun } from './models/schedule.model';

const NOW = Date.parse('2026-11-29T18:00:00Z'); // 11:00 AM in America/Boise

function schedule(overrides: Partial<ScheduledPrompt> = {}): ScheduledPrompt {
  return {
    scheduleId: 'sched-1',
    label: 'Inbox watch',
    promptText: 'Check',
    cadence: 'interval',
    hourLocal: 0,
    intervalValue: 15,
    intervalUnit: 'minutes',
    timezone: 'America/Boise',
    state: 'active',
    runsToday: 0,
    maxRunsPerDay: 100,
    deliverEmail: false,
    maxCostPerDay: 0.25,
    spendToday: 0.04,
    spendTodayDate: '2026-11-29',
    createdAt: '2026-11-25T00:00:00Z',
    updatedAt: '2026-11-25T00:00:00Z',
    ...overrides,
  };
}

function run(costUsd: number | null | undefined, minutesAgo: number): ScheduleRun {
  return {
    runId: `r${minutesAgo}`,
    scheduleId: 'sched-1',
    status: 'quiet',
    itemCount: 0,
    finishedAt: new Date(NOW - minutesAgo * 60_000).toISOString(),
    inputTokens: 0,
    outputTokens: 0,
    cacheReadTokens: 0,
    costUsd,
  };
}

describe('budgetRequired', () => {
  it('holds only for an interval under 60 minutes', () => {
    expect(budgetRequired('interval', 15)).toBe(true);
    expect(budgetRequired('interval', 59)).toBe(true);
    expect(budgetRequired('interval', 60)).toBe(false);
    expect(budgetRequired('daily', null)).toBe(false);
  });
});

describe('runsOnARunDay', () => {
  it('is 96 at 15 minutes and 1 for a clock cadence', () => {
    expect(runsOnARunDay('interval', 15)).toBe(96);
    expect(runsOnARunDay('weekly', null)).toBe(1);
    expect(runsOnARunDay('interval', null)).toBe(0);
    expect(runsOnARunDay('interval', 30, 15 * 60)).toBe(30);
  });
});

describe('formatCost', () => {
  it('shows cents, and says when a cost is under one', () => {
    expect(formatCost(0.063)).toBe('$0.06');
    expect(formatCost(0.001)).toBe('less than $0.01');
    expect(formatCost(0)).toBe('$0.00');
  });
});

describe('medianRunCost', () => {
  it('takes the median of the newest 20 runs with a cost, skipping pending ones', () => {
    const runs = [run(0.03, 1), run(null, 2), run(0.01, 3), run(undefined, 4), run(0.02, 5)];
    expect(medianRunCost(runs)).toEqual({ usd: 0.02, count: 3 });
    const many = Array.from({ length: 25 }, (_, i) => run(i < 20 ? 0.01 : 9, i));
    expect(medianRunCost(many)).toEqual({ usd: 0.01, count: 20 });
    expect(medianRunCost([run(null, 1)])).toBeNull();
  });
});

describe('projectDailyCost', () => {
  it('labels an estimate, and has nothing to say without a rate or runs', () => {
    const estimate = projectDailyCost({
      cadence: 'interval',
      intervalMinutes: 15,
      runs: [],
      inputPricePerMillionTokens: 0.11,
      modelName: 'Haiku',
    });
    expect(estimate?.estimate).toBe(true);
    expect(estimate?.sentence).toMatch(/^About \$0\.06 a day at this interval on Haiku\. That’s an estimate/);
    expect(
      projectDailyCost({ cadence: 'daily', intervalMinutes: null, runs: [], inputPricePerMillionTokens: null, modelName: null }),
    ).toBeNull();
  });

  it('words a clock cadence per run day', () => {
    const projection = projectDailyCost({
      cadence: 'daily',
      intervalMinutes: null,
      runs: [run(0.02, 1)],
      inputPricePerMillionTokens: null,
      modelName: null,
    });
    expect(projection?.sentence).toBe('About $0.02 on each day it runs, from its last run.');
  });
});

describe('today’s spend', () => {
  it('counts spendToday only on its own local day', () => {
    expect(localDate('America/Boise', NOW)).toBe('2026-11-29');
    expect(spentToday(schedule(), NOW)).toBe(0.04);
    expect(spentToday(schedule({ spendTodayDate: '2026-11-28' }), NOW)).toBe(0);
    expect(spendLine(schedule(), NOW)).toBe('$0.04 of $0.25 today');
    expect(spendLine(schedule({ spendTodayDate: '2026-11-28' }), NOW)).toBe('$0.00 of $0.25 today');
    expect(spendLine(schedule({ maxCostPerDay: null }), NOW)).toBeNull();
  });
});

describe('budgetHold', () => {
  const hold = '2026-11-30T07:00:00Z'; // local midnight in Boise

  it('reads "Paused until midnight" while the hold is ahead, with when it runs again', () => {
    const held = budgetHold(schedule({ budgetHoldUntil: hold, spendToday: 0.25 }), NOW);
    expect(held?.title).toBe('Paused until midnight');
    expect(held?.sentence).toContain('It spent its $0.25 budget for today');
    expect(held?.sentence).toContain('12:00 AM');
    expect(held?.sentence).toContain('(America/Boise)');
    expect(held?.sentence).not.toContain('pauses until you resume');
  });

  it('warns on the second day at the limit that the third pauses it', () => {
    const held = budgetHold(schedule({ budgetHoldUntil: hold, budgetDaysAtLimit: 2 }), NOW);
    expect(held?.sentence).toContain('it pauses until you resume it');
  });

  it('is gone once past, and for a schedule the third day paused', () => {
    expect(budgetHold(schedule({ budgetHoldUntil: '2026-11-29T07:00:00Z' }), NOW)).toBeNull();
    expect(budgetHold(schedule({ budgetHoldUntil: hold, state: 'paused_error', stateReason: 'budget' }), NOW)).toBeNull();
    expect(budgetHold(schedule(), NOW)).toBeNull();
  });
});
