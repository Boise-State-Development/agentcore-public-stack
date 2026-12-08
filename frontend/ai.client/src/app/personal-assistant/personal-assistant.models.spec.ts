import { describe, expect, it } from 'vitest';
import { SourceOption, cadenceLabel, defaultBriefHour, hourLabel, initialPicks, selectedRefs } from './personal-assistant.models';

function option(over: Partial<SourceOption>): SourceOption {
  return {
    toolId: 'tool',
    displayName: 'Tool',
    description: '',
    category: 'data',
    required: false,
    recommended: false,
    selected: false,
    wholeServer: true,
    serverTools: [],
    ...over,
  };
}

const MAIL = option({
  toolId: 'mail',
  wholeServer: false,
  recommended: false,
  serverTools: [
    { name: 'search', ref: 'mail::search', description: '', required: false, recommended: true, selected: true },
    { name: 'read', ref: 'mail::read', description: '', required: false, recommended: false, selected: false },
  ],
});

describe('personal assistant models', () => {
  it('starts setup from the recommended sources and settings from the selected ones', () => {
    const options = [option({ toolId: 'calendar', recommended: true }), option({ toolId: 'files', selected: true }), MAIL];
    expect([...initialPicks(options, 'setup')]).toEqual(['calendar', 'mail::search']);
    expect([...initialPicks(options, 'settings')]).toEqual(['files', 'mail::search']);
  });

  it('never ticks or saves a required source', () => {
    const options = [option({ toolId: 'calculator', required: true, recommended: true, selected: true })];
    expect(initialPicks(options, 'setup').size).toBe(0);
    expect(selectedRefs(options, new Set(['calculator']))).toEqual([]);
  });

  it('saves a server picked tool by tool as its scoped refs', () => {
    const options = [option({ toolId: 'calendar' }), MAIL];
    expect(selectedRefs(options, new Set(['calendar', 'mail', 'mail::read']))).toEqual(['calendar', 'mail::read']);
  });

  it('defaults the brief to the blueprint brief hour, else 7', () => {
    expect(defaultBriefHour(null)).toBe(7);
    const schedules = [
      { role: 'watch', label: 'x', cadence: 'interval', intervalValue: 30, intervalUnit: 'minutes' },
      { role: 'brief', label: 'y', cadence: 'daily', hourLocal: 6 },
    ];
    expect(
      defaultBriefHour({
        blueprintId: 'bp-1',
        version: 1,
        name: 'Assistant',
        emoji: '',
        description: '',
        aboutPrompt: '',
        requiredTools: [],
        recommendedTools: [],
        forbiddenTools: [],
        schedules,
      }),
    ).toBe(6);
  });

  it('says when a schedule runs', () => {
    expect(hourLabel(0)).toBe('12:00 AM');
    expect(hourLabel(13)).toBe('1:00 PM');
    expect(cadenceLabel({ cadence: 'daily', hourLocal: 7 })).toBe('Every day at 7:00 AM');
    expect(cadenceLabel({ cadence: 'weekday', hourLocal: 8 })).toBe('Weekdays at 8:00 AM');
    expect(cadenceLabel({ cadence: 'weekly', hourLocal: 9, weekday: 0 })).toBe('Every Monday at 9:00 AM');
    expect(
      cadenceLabel({ cadence: 'interval', intervalValue: 30, intervalUnit: 'minutes', activeHours: { start: '07:00', end: '22:00' } }),
    ).toBe('Every 30 minutes, 07:00–22:00');
    expect(cadenceLabel({ cadence: 'interval', intervalValue: 1, intervalUnit: 'hours' })).toBe('Every hour');
  });
});
