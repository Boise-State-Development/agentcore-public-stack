import { describe, it, expect } from 'vitest';
import { activeHours, parseIdList } from './blueprint-editor.page';

describe('parseIdList', () => {
  it('splits on commas and new lines and drops blanks', () => {
    expect(parseIdList('gmail, calendar\n\n  canvas ,')).toEqual(['gmail', 'calendar', 'canvas']);
  });

  it('reads an empty field as no tools', () => {
    expect(parseIdList('   ')).toEqual([]);
  });
});

describe('activeHours', () => {
  it('is a window only when both times are set', () => {
    expect(activeHours('07:00', '22:00')).toEqual({ start: '07:00', end: '22:00' });
    expect(activeHours('07:00', '')).toBeNull();
    expect(activeHours(' ', ' ')).toBeNull();
  });
});
