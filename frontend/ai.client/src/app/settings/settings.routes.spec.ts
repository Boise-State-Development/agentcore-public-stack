import { describe, it, expect } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { FEATURES } from '../services/features';
import { notificationSettingsEnabled } from './settings.routes';

describe('Settings → Notifications route', () => {
  function enabled(features: { proactiveRuns: boolean; pushNotifications: boolean }): boolean {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({ providers: [{ provide: FEATURES, useValue: features }] });
    return TestBed.runInInjectionContext(() => notificationSettingsEnabled());
  }

  it('matches while proactive runs or push is on, and not while both are off', () => {
    expect(enabled({ proactiveRuns: false, pushNotifications: false })).toBe(false);
    expect(enabled({ proactiveRuns: true, pushNotifications: false })).toBe(true);
    expect(enabled({ proactiveRuns: false, pushNotifications: true })).toBe(true);
  });
});
