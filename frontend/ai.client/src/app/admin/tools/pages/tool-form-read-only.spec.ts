import { describe, expect, it } from 'vitest';
import { toolEntryOf } from './tool-form.page';

describe('toolEntryOf', () => {
  it('sends a read-only marker the admin ticked', () => {
    expect(toolEntryOf({ name: ' list_messages ', readOnly: true })).toEqual({
      name: 'list_messages',
      needsApproval: false,
      alwaysOn: false,
      readOnly: true,
      writes: false,
      description: null,
    });
  });

  it('keeps a write marker through a save', () => {
    expect(toolEntryOf({ name: 'send_message', writes: true }).writes).toBe(true);
  });

  it('never sends a tool as both read-only and a write', () => {
    const entry = toolEntryOf({ name: 'send_message', writes: true, readOnly: true });
    expect(entry.writes).toBe(true);
    expect(entry.readOnly).toBe(false);
  });
});
