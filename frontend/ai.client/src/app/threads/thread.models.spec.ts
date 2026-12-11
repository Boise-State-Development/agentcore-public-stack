import { describe, expect, it } from 'vitest';
import { isTaskUpdatePost, normalizeThreadNotes, normalizeThreadPosts } from './thread.models';
import { withQuote } from '../session/services/session/composer-draft.service';

describe('normalizeThreadPosts', () => {
  it('reads posts leniently, oldest first, and drops one it cannot place', () => {
    const posts = normalizeThreadPosts([
      { postId: 'b', postedAt: '2026-12-01T16:00:00Z', label: 'W', kind: 'finding', text: 'two', items: [{ title: 'X', notificationId: 'n' }, { nope: 1 }] },
      { postId: 'a', postedAt: '2026-12-01T14:00:00Z', text: 'one', future: true },
      { postId: 'c', postedAt: 'not a time' },
      { postedAt: '2026-12-01T14:00:00Z' },
      'junk',
    ]);
    expect(posts.map(p => p.postId)).toEqual(['a', 'b']);
    expect(posts[0]).toMatchObject({ kind: 'finding', label: '', items: [] });
    expect(posts[1].items).toEqual([{ title: 'X', notificationId: 'n' }]);
    expect(normalizeThreadPosts(undefined)).toEqual([]);
  });

  it("reads a task's started and result messages, each naming its card and its conversation", () => {
    const posts = normalizeThreadPosts([
      { postId: 's', postedAt: '2026-12-01T15:00:00Z', label: 'Reply to Finance?', kind: 'task_started', text: "I've started.", taskIds: ['h1', 3, ''], runSessionId: 'side-1' },
      { postId: 'r', postedAt: '2026-12-01T15:05:00Z', label: 'Reply to Finance?', kind: 'task_result', text: 'Sent.', taskIds: ['h1'], runSessionId: 'side-1' },
    ]);
    expect(posts[0]).toMatchObject({ kind: 'task_started', label: 'Reply to Finance?', text: "I've started.", taskIds: ['h1'], runSessionId: 'side-1', items: [] });
    expect(posts.map(isTaskUpdatePost)).toEqual([true, true]);
  });

  it('keeps a kind it does not know, which is not a task message and renders as a finding', () => {
    const [post] = normalizeThreadPosts([{ postId: 'x', postedAt: '2026-12-01T15:00:00Z', kind: 'task_paused', text: 'Later.' }]);
    expect(post.kind).toBe('task_paused');
    expect(isTaskUpdatePost(post)).toBe(false);
    expect(isTaskUpdatePost({ kind: 'finding' })).toBe(false);
  });
});

describe('normalizeThreadNotes', () => {
  it('fills every section and keeps only text', () => {
    expect(normalizeThreadNotes({ requests: ['No bot PRs', 3], extra: ['x'] })).toEqual({
      forTheBrief: [],
      talkedThrough: [],
      whatLands: [],
      aboutUser: [],
      requests: ['No bot PRs'],
      openLoops: [],
    });
  });

  it('keeps open loops whole, so a save sends them back exactly, and drops one it cannot send back', () => {
    const loop = {
      id: 'loop-0123456789ab',
      text: 'Reply to Sam about the deadline extension',
      ref: { source: 'gmail', kind: 'mail_thread', id: '18c2a' },
      waitingOn: 'user',
      since: '2026-11-30',
      due: '2026-12-05',
    };
    const notes = normalizeThreadNotes({
      openLoops: [
        { ...loop, unknown: 'dropped' },
        { ...loop, id: 'loop-2', due: null },
        { ...loop, id: 'loop-3', waitingOn: 'both' },
        { ...loop, id: 'loop-4', ref: { source: 'gmail' } },
        'not a loop',
      ],
    });
    const { due: _due, ...withoutDue } = loop;
    expect(notes.openLoops).toEqual([loop, { ...withoutDue, id: 'loop-2' }]);
    expect(normalizeThreadNotes({ openLoops: 'nope' }).openLoops).toEqual([]);
  });
});

describe('withQuote', () => {
  it('puts the quote first and replaces an earlier one, keeping the draft', () => {
    expect(withQuote('> Budget email', '')).toBe('> Budget email\n');
    expect(withQuote('> Budget email', 'send it')).toBe('> Budget email\nsend it');
    expect(withQuote('> Room booking', '> Budget email\nsend it')).toBe('> Room booking\nsend it');
  });
});
