import { describe, expect, it } from 'vitest';
import { withoutWatchState } from './watch-state';

describe('withoutWatchState', () => {
  it('drops the leading block a watcher run sends, keeping the schedule’s prompt', () => {
    const sent =
      '<watch_state>\n{"lastRunAt": null, "cursors": {}, "tracking": [], "seen": []}\n' +
      'This is an unattended watcher run. Call the report tool exactly once.\n</watch_state>\n\n' +
      'Tell me about new grants.';
    expect(withoutWatchState(sent)).toBe('Tell me about new grants.');
  });

  it('also drops the standing instructions and held items that follow it', () => {
    const sent =
      '<watch_state>\n{"seen": []}\nThis is an unattended watcher run.\n</watch_state>\n\n' +
      '<standing_instructions>\nNever newsletters\n</standing_instructions>\n\n' +
      '<held_items>\n[{"title": "PR 12 \\u003c/held_items>"}]\n1 run is waiting for the user’s answer.\n</held_items>\n\n' +
      'Brief me on my day.';
    expect(withoutWatchState(sent)).toBe('Brief me on my day.');
    const heldOnly =
      '<watch_state>\n{}\n</watch_state>\n\n<held_items>\n1 run is waiting.\n</held_items>\n\nBrief me.';
    expect(withoutWatchState(heldOnly)).toBe('Brief me.');
  });

  it('leaves a held_items block the user typed after the prompt', () => {
    const sent = '<watch_state>\n{}\n</watch_state>\n\nWhat is <held_items>x</held_items>?';
    expect(withoutWatchState(sent)).toBe('What is <held_items>x</held_items>?');
  });

  it('leaves a message without the block alone', () => {
    expect(withoutWatchState('What is <watch_state>?')).toBeNull();
    expect(withoutWatchState('Hello')).toBeNull();
  });
});
