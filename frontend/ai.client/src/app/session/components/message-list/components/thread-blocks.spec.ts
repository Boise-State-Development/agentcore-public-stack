import { describe, expect, it } from 'vitest';
import { withoutThreadBlocks } from './thread-blocks';

const CONTEXT =
  '<thread_context>\nThis starts today\'s conversation.\n{"notes": {"requests": ["No bot PRs"]}, "previous": [{"role": "user", "text": "a \\u003cb\\u003e tag"}]}\n</thread_context>\n';
const CHECK_INS =
  '<check_ins>\nMessages you posted to the user since their last message, oldest first.\n[{"at": "2026-12-01T14:00:00Z", "label": "Morning brief", "text": "Two things today."}]\n</check_ins>\n\n';

describe('withoutThreadBlocks', () => {
  it('leaves a message with no thread blocks alone', () => {
    expect(withoutThreadBlocks('Draft a reply to the budget email')).toBeNull();
    expect(withoutThreadBlocks('I wrote <check_ins> in prose')).toBeNull();
  });

  it('shows only what the user typed after the day context and check-ins', () => {
    expect(withoutThreadBlocks(`${CONTEXT}${CHECK_INS}thanks, send it`)).toBe('thanks, send it');
    expect(withoutThreadBlocks(`${CHECK_INS}send it`)).toBe('send it');
    expect(withoutThreadBlocks(`${CONTEXT}hello`)).toBe('hello');
  });

  it('removes the blocks under a note that sits above them', () => {
    const note = '<interrupted_turn>The last answer was cut off.</interrupted_turn>\n';
    expect(withoutThreadBlocks(`${note}${CHECK_INS}go on`)).toBe(`${note}go on`);
  });

  it('keeps a quoted reply line the user wrote', () => {
    expect(withoutThreadBlocks(`${CHECK_INS}> Two things today.\nsend the first`)).toBe('> Two things today.\nsend the first');
  });
});
