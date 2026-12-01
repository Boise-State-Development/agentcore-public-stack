import { describe, expect, it } from 'vitest';
import { ThreadPost } from './thread.models';
import { burstLabels, dayLabel, firstLine, placePosts, postBubbles, quoteLine } from './thread-timeline';

function post(postId: string, postedAt: string, extra: Partial<ThreadPost> = {}): ThreadPost {
  return { postId, postedAt, label: 'Watcher', kind: 'finding', text: 'The budget email needs you.', items: [], ...extra };
}

describe('placePosts', () => {
  const turns = [
    { key: 't1', at: '2026-12-01T15:00:00Z' },
    { key: 't2', at: '2026-12-01T17:00:00Z' },
  ];

  it('puts a post before the turn whose message carried it, and after the turn it arrived in', () => {
    const placed = placePosts(
      [post('a', '2026-12-01T14:00:00Z'), post('b', '2026-12-01T16:00:00Z'), post('c', '2026-12-01T18:00:00Z')],
      turns,
    );
    expect(placed.before.map(p => p.postId)).toEqual(['a']);
    expect(placed.after.get('t1')?.map(p => p.postId)).toEqual(['b']);
    expect(placed.after.get('t2')?.map(p => p.postId)).toEqual(['c']);
  });

  it('shows every post before any turn on a day the user has not written yet', () => {
    const placed = placePosts([post('a', '2026-12-01T14:00:00Z'), post('b', '2026-12-01T15:00:00Z')], []);
    expect(placed.before.map(p => p.postId)).toEqual(['a', 'b']);
  });

  it('treats a turn with no time yet (just sent) as now', () => {
    const placed = placePosts([post('a', '2026-12-01T14:00:00Z')], [{ key: 'live', at: undefined }], Date.parse('2026-12-01T20:00:00Z'));
    expect(placed.before.map(p => p.postId)).toEqual(['a']);
  });
});

describe('burstLabels', () => {
  it('labels the first message and each one after a long gap, nothing in between', () => {
    const labels = burstLabels(
      [
        { key: 'brief', at: '2026-12-01T14:00:00Z' },
        { key: 'reply', at: '2026-12-01T14:03:00Z' },
        { key: 'answer', at: '2026-12-01T14:03:30Z' },
        { key: 'later', at: '2026-12-01T16:00:00Z' },
      ],
      undefined,
      undefined,
      'en-US',
    );
    expect([...labels.keys()]).toEqual(['brief', 'later']);
    expect(labels.get('brief')).toMatch(/\d{1,2}:\d{2}\s?[AP]M/);
  });
});

describe('dayLabel', () => {
  const now = new Date(2026, 11, 3, 12).getTime();
  it('reads like a messages app', () => {
    expect(dayLabel(new Date(2026, 11, 3, 7).toISOString(), now)).toBe('Today');
    expect(dayLabel(new Date(2026, 11, 2, 23).toISOString(), now)).toBe('Yesterday');
    expect(dayLabel(new Date(2026, 10, 30, 9).toISOString(), now, 'en-US')).toBe('Monday');
    expect(dayLabel(new Date(2026, 10, 20, 9).toISOString(), now, 'en-US')).toBe('Fri, Nov 20');
    expect(dayLabel('not a date', now)).toBe('');
  });
});

describe('quoting a post', () => {
  it('quotes the first line, without a list marker', () => {
    expect(firstLine('\n• Budget email needs you\n• Room booking')).toBe('Budget email needs you');
    expect(quoteLine(post('a', '2026-12-01T14:00:00Z', { text: 'Two things today.\nFirst, the budget.' }))).toBe('> Two things today.');
  });

  it("quotes a brief's first bubble, and cuts a long line to one", () => {
    const long = 'x'.repeat(400);
    expect(quoteLine(post('a', '2026-12-01T14:00:00Z', { kind: 'brief', parts: ['Morning.', 'Second'] }))).toBe('> Morning.');
    const quoted = quoteLine(post('a', '2026-12-01T14:00:00Z', { text: long }));
    expect(quoted.length).toBeLessThanOrEqual(142);
    expect(quoted.endsWith('…')).toBe(true);
  });

  it('falls back to the first item, then the label, for a post with no text', () => {
    expect(quoteLine(post('a', '2026-12-01T14:00:00Z', { text: '', items: [{ title: 'Budget email' }] }))).toBe('> Budget email');
    expect(quoteLine(post('a', '2026-12-01T14:00:00Z', { text: '' }))).toBe('> Watcher');
  });
});

describe('postBubbles', () => {
  it("is a brief's parts as one burst, else the text, else nothing", () => {
    expect(postBubbles(post('a', 'x', { parts: ['One', 'Two'] }))).toEqual(['One', 'Two']);
    expect(postBubbles(post('a', 'x'))).toEqual(['The budget email needs you.']);
    expect(postBubbles(post('a', 'x', { text: '  ' }))).toEqual([]);
  });
});
