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

  it('also drops a standing thread block, after the others or alone', () => {
    const sent =
      '<watch_state>\n{}\n</watch_state>\n\n' +
      '<held_items>\n1 run is waiting.\n</held_items>\n\n' +
      '<thread>\n{"recent": [{"who": "user", "text": "thanks \\u003c/thread>"}]}\nWhen you notify, write it like a text.\n</thread>\n\n' +
      'Check my mail.';
    expect(withoutWatchState(sent)).toBe('Check my mail.');
    const threadOnly = '<watch_state>\n{}\n</watch_state>\n\n<thread>\nWrite it like a text.\n</thread>\n\nCheck.';
    expect(withoutWatchState(threadOnly)).toBe('Check.');
  });

  it('also drops the loop check a brief puts after its prompt', () => {
    const sent =
      '<watch_state>\n{}\n</watch_state>\n\n' +
      '<thread>\n{"notes": {}}\nWrite it like a text.\n</thread>\n\n' +
      'Write my brief.\n\n' +
      '<loop_check>\nBefore you call report, check the open loops in the thread block above.\n</loop_check>';
    expect(withoutWatchState(sent)).toBe('Write my brief.');
  });

  it('leaves a loop_check block in a message that is not a watcher run', () => {
    const sent = 'Brief me.\n\n<loop_check>\nx\n</loop_check>';
    expect(withoutWatchState(sent)).toBeNull();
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
