import { describe, expect, it } from 'vitest';
import { HandoffView } from '../session/services/handoff/handoff.models';
import { groupTasks, taskIsWorking, taskListState } from './task-list';

const NOW = Date.parse('2026-12-23T15:00:00Z');

function task(handoffId: string, over: Partial<HandoffView> = {}): HandoffView {
  return {
    handoffId,
    sessionId: 'day-1',
    kind: 'suggested',
    status: 'open',
    agentId: '',
    agentName: '',
    request: '',
    sourceMessageIndex: -1,
    excerptTokens: 0,
    createdAt: '2026-12-23T14:00:00Z',
    updatedAt: '2026-12-23T14:00:00Z',
    expiresAt: '2026-12-30T14:00:00Z',
    title: handoffId,
    ...over,
  };
}

describe('task list', () => {
  it('names what each row shows', () => {
    expect(taskListState(task('a'), NOW)).toBe('suggested');
    expect(taskListState(task('a', { status: 'running', targetSessionId: 's' }), NOW)).toBe('working');
    expect(taskListState(task('a', { status: 'done', targetSessionId: 's' }), NOW)).toBe('review');
    expect(taskListState(task('a', { expiresAt: '2026-12-22T00:00:00Z' }), NOW)).toBeNull();
    expect(taskListState(task('a', { status: 'dismissed' }), NOW)).toBeNull();
  });

  it('counts a suggestion marked done as resolved, though its row was put away', () => {
    expect(taskListState(task('a', { status: 'dismissed', resolvedAt: '2026-12-23T14:30:00Z' }), NOW)).toBe('resolved');
  });

  it('groups the rows, with a finished task ahead of one still working and the newest first', () => {
    const groups = groupTasks(
      [
        task('working', { status: 'running', targetSessionId: 's1' }),
        task('suggested'),
        task('new-review', { status: 'done', targetSessionId: 's2' }),
        task('old-review', { status: 'done', targetSessionId: 's3' }),
        task('resolved', { status: 'done', targetSessionId: 's4', resolvedAt: '2026-12-23T14:30:00Z' }),
        task('not-now', { status: 'dismissed' }),
      ],
      NOW,
    );
    expect(groups.active.map(row => row.handoffId)).toEqual(['new-review', 'old-review', 'working']);
    expect(groups.suggested.map(row => row.handoffId)).toEqual(['suggested']);
    expect(groups.resolved.map(row => row.handoffId)).toEqual(['resolved']);
  });

  it('is working only while starting or running', () => {
    expect(taskIsWorking('starting')).toBe(true);
    expect(taskIsWorking('working')).toBe(true);
    expect(taskIsWorking('waiting')).toBe(false);
    expect(taskIsWorking(null)).toBe(false);
  });
});
