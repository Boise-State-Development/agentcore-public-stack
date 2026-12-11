import { describe, expect, it } from 'vitest';
import { ASSISTANT_LESSONS, briefArrival, firstBriefLine } from './onboarding';

const NOW = new Date(2026, 11, 1, 6, 0).getTime();
const at = (day: number, hour: number) => new Date(2026, 11, day, hour, 0).toISOString();
const brief = (extra: object = {}) => ({ role: 'brief', cadence: 'daily', hourLocal: 7, state: 'active', ...extra });

describe('ASSISTANT_LESSONS', () => {
  it('teaches the brief, the thread, memory and asking first, in that order', () => {
    expect(ASSISTANT_LESSONS.map(l => l.id)).toEqual(['brief', 'thread', 'memory', 'asks']);
  });
});

describe('briefArrival', () => {
  it('names today, tomorrow, then the weekday', () => {
    expect(briefArrival([brief({ nextRunAt: at(1, 7) })], NOW, 'en-US')).toBe('today at 7:00 AM');
    expect(briefArrival([brief({ nextRunAt: at(2, 7) })], NOW, 'en-US')).toBe('tomorrow at 7:00 AM');
    expect(briefArrival([brief({ nextRunAt: at(4, 7) })], NOW, 'en-US')).toBe('Friday at 7:00 AM');
    expect(briefArrival([brief({ nextRunAt: at(20, 7) })], NOW, 'en-US')).toBe('Dec 20 at 7:00 AM');
  });

  it('falls back to the hour when the server gave no next run, or one in the past', () => {
    expect(briefArrival([brief()], NOW)).toBe('at 7:00 AM');
    expect(briefArrival([brief({ nextRunAt: at(1, 5) })], NOW)).toBe('at 7:00 AM');
  });

  it('promises nothing without an active brief', () => {
    expect(briefArrival([], NOW)).toBeNull();
    expect(briefArrival(undefined, NOW)).toBeNull();
    expect(briefArrival([brief({ state: 'paused' })], NOW)).toBeNull();
    expect(briefArrival([{ role: 'watch', cadence: 'interval' }], NOW)).toBeNull();
  });
});

describe('firstBriefLine', () => {
  it('says when the first brief comes, else what the page holds', () => {
    expect(firstBriefLine([brief()])).toBe('First brief at 7:00 AM');
    expect(firstBriefLine([brief({ state: 'paused' })])).toBe('Sources, schedules and memory');
    expect(firstBriefLine(undefined)).toBe('Sources, schedules and memory');
  });
});
