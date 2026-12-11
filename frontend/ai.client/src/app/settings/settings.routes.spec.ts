import { describe, it, expect } from 'vitest';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Router, Routes } from '@angular/router';
import { FEATURES } from '../services/features';
import { notificationSettingsEnabled, settingsRoutes } from './settings.routes';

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

/**
 * The assistant's settings moved to `/assistant` (docs/specs/personal-assistants.md §8.1).
 * The routes are loaded through `loadChildren`, as the app loads them, because that is where
 * Angular validates a lazy config: an invalid route there breaks every Settings page.
 */
describe('Settings → Assistant redirect', () => {
  @Component({ template: '' })
  class BlankComponent {}

  async function navigate(url: string): Promise<string> {
    TestBed.resetTestingModule();
    const routes: Routes = [
      { path: 'assistant', pathMatch: 'full', component: BlankComponent },
      { path: 'settings', loadChildren: () => settingsRoutes },
    ];
    TestBed.configureTestingModule({
      providers: [
        provideRouter(routes),
        { provide: FEATURES, useValue: { proactiveRuns: false, pushNotifications: false } },
      ],
    });
    const router = TestBed.inject(Router);
    await router.navigateByUrl(url);
    return router.url;
  }

  it('sends the old path to the assistant page', async () => {
    expect(await navigate('/settings/assistant')).toBe('/assistant');
  });

  it('is a config Angular accepts, so the rest of Settings still loads', async () => {
    expect(await navigate('/settings/profile')).toBe('/settings/profile');
  });
});
