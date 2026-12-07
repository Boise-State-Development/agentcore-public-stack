import { describe, it, expect } from 'vitest';
import { parseIdList } from './blueprint-editor.page';

describe('parseIdList', () => {
  it('splits on commas and new lines and drops blanks', () => {
    expect(parseIdList('gmail, calendar\n\n  canvas ,')).toEqual(['gmail', 'calendar', 'canvas']);
  });

  it('reads an empty field as no tools', () => {
    expect(parseIdList('   ')).toEqual([]);
  });
});
