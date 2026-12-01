import { describe, expect, it } from 'vitest';
import { HandoffView } from '../session/services/handoff/handoff.models';
import { taskCardInFlight, taskCardState, taskCardStateLine } from './task-card';

function card(extra: Partial<HandoffView> = {}): HandoffView {
  return {
    handoffId: 'h1',
    sessionId: 'day-1',
    kind: 'suggested',
    status: 'open',
    agentId: '',
    agentName: '',
    request: '',
    sourceMessageIndex: -1,
    excerptTokens: 0,
    createdAt: '2026-12-01T14:00:00Z',
    updatedAt: '2026-12-01T14:00:00Z',
    expiresAt: '2026-12-08T14:00:00Z',
    ...extra,
  };
}

const NOW = Date.parse('2026-12-02T00:00:00Z');

describe('taskCardState', () => {
  it('reads a card the way §9.6 lays it out', () => {
    expect(taskCardState(card(), NOW)).toBe('open');
    expect(taskCardState(card({ runClaimedAt: '2026-12-01T15:00:00Z' }), NOW)).toBe('starting');
    expect(taskCardState(card({ status: 'running' }), NOW)).toBe('working');
    expect(taskCardState(card({ status: 'needs_input' }), NOW)).toBe('waiting');
    expect(taskCardState(card({ status: 'done' }), NOW)).toBe('done');
    expect(taskCardState(card({ status: 'stopped' }), NOW)).toBe('stopped');
    expect(taskCardState(card({ status: 'abandoned' }), NOW)).toBe('stopped');
  });

  it("tells the worker's expiry from the user's Not now", () => {
    expect(taskCardState(card({ status: 'dismissed', statusLine: 'Expired' }), NOW)).toBe('expired');
    expect(taskCardState(card({ status: 'dismissed' }), NOW)).toBe('dismissed');
  });

  it('reads an open card past expiresAt as expired, but never one already run', () => {
    const later = Date.parse('2026-12-09T00:00:00Z');
    expect(taskCardState(card(), later)).toBe('expired');
    expect(taskCardState(card({ runClaimedAt: '2026-12-01T15:00:00Z' }), later)).toBe('starting');
    expect(taskCardState(card({ expiresAt: 'not a time' }), later)).toBe('open');
  });

  it('has a state line for everything but an offer, and re-reads only a moving card', () => {
    expect(taskCardStateLine('open')).toBeNull();
    expect(taskCardStateLine('waiting')).toBe('Waiting for you');
    expect(taskCardStateLine('expired')).toBe('Expired');
    expect(['starting', 'working'].every(s => taskCardInFlight(s as never))).toBe(true);
    expect(['open', 'waiting', 'done', 'stopped', 'expired'].some(s => taskCardInFlight(s as never))).toBe(false);
  });
});
