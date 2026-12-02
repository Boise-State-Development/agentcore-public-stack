import { describe, expect, it } from 'vitest';
import { HandoffView } from '../session/services/handoff/handoff.models';
import {
  TASK_PROPOSAL_MAX_CHARS,
  taskCardInFlight,
  taskCardState,
  taskCardStateLine,
  taskKind,
  taskKindLabel,
  taskPostExpected,
  taskProposal,
  taskProposalLabel,
  taskProposalLooksLong,
} from './task-card';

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

describe('what a card offers', () => {
  it('reads the kind leniently: absent or unknown is other', () => {
    expect(taskKind(card({ taskKind: 'reply' }))).toBe('reply');
    expect(taskKind(card({ taskKind: 'calendar' }))).toBe('calendar');
    expect(taskKind(card({ taskKind: 'other' }))).toBe('other');
    expect(taskKind(card({ taskKind: 'payment' }))).toBe('other');
    expect(taskKind(card())).toBe('other');
    expect(['reply', 'calendar', 'other'].map(kind => taskKindLabel(kind as never))).toEqual(['Draft reply', 'Calendar', 'Suggestion']);
    expect(['reply', 'calendar', 'other'].map(kind => taskProposalLabel(kind as never))).toEqual(['The draft', 'The changes', 'The plan']);
  });

  it('keeps a proposal as plain text with its line breaks, trimmed and cut to the cap', () => {
    expect(taskProposal(card())).toBe('');
    expect(taskProposal(card({ proposal: 7 as never }))).toBe('');
    expect(taskProposal(card({ proposal: '  Hi Dana,\r\n\r\n**Thanks**\n ' }))).toBe('Hi Dana,\n\n**Thanks**');
    const cut = taskProposal(card({ proposal: 'x'.repeat(1500) }));
    expect(cut.length).toBe(TASK_PROPOSAL_MAX_CHARS);
    expect(cut.endsWith('…')).toBe(true);
  });

  it('judges a proposal long by its lines or its length', () => {
    expect(taskProposalLooksLong('One line.')).toBe(false);
    expect(taskProposalLooksLong('a\nb\nc\nd\ne\nf')).toBe(false);
    expect(taskProposalLooksLong('a\nb\nc\nd\ne\nf\ng')).toBe(true);
    expect(taskProposalLooksLong('x'.repeat(400))).toBe(true);
  });
});

describe('taskPostExpected', () => {
  it("expects the started message once the task's first turn took the card", () => {
    expect(taskPostExpected('starting', 'working')).toBe('task_started');
  });

  it('expects the result once a moving card finishes, however it ended', () => {
    expect(taskPostExpected('working', 'done')).toBe('task_result');
    expect(taskPostExpected('working', 'stopped')).toBe('task_result');
    expect(taskPostExpected('starting', 'done')).toBe('task_result');
    expect(taskPostExpected('working', 'waiting')).toBe('any');
  });

  it('expects nothing from a card that was not moving, did not change, or went back to its offer', () => {
    expect(taskPostExpected('open', 'starting')).toBeNull();
    expect(taskPostExpected('starting', 'open')).toBeNull();
    expect(taskPostExpected('working', 'working')).toBeNull();
    expect(taskPostExpected('waiting', 'done')).toBeNull();
    expect(taskPostExpected('done', 'done')).toBeNull();
    expect(taskPostExpected('starting', 'expired')).toBeNull();
  });
});
