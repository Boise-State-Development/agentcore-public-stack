import { describe, it, expect, afterEach } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { NotificationSettingsPage } from './notification-settings.page';
import { NotificationPreferences } from './notification-preferences.service';
import { ConfigService } from '../../../services/config.service';
import { FEATURES } from '../../../services/features';
import { SUPPRESS_ERROR_TOAST } from '../../../auth/error.interceptor';

const URL = 'http://localhost:8000/users/me/notification-preferences';

const DEFAULTS: NotificationPreferences = {
  timezone: 'UTC',
  quietHours: null,
  nowBreaksThrough: true,
  channels: { now: ['bell', 'push'], today: ['bell', 'push'], fyi: ['bell'] },
  version: 0,
  updatedAt: null,
};

const STORED: NotificationPreferences = {
  timezone: 'America/Denver',
  quietHours: { start: '22:00', end: '06:30', days: [0, 1, 2, 3, 4] },
  nowBreaksThrough: false,
  channels: { now: ['bell', 'push'], today: ['bell'], fyi: [] },
  version: 3,
  updatedAt: '2026-11-28T15:00:00Z',
};

describe('NotificationSettingsPage', () => {
  let http: HttpTestingController;

  function setup(features: { proactiveRuns?: boolean; pushNotifications?: boolean } = { proactiveRuns: true, pushNotifications: true }) {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      imports: [NotificationSettingsPage],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: ConfigService, useValue: { appApiUrl: signal('http://localhost:8000') } },
        { provide: FEATURES, useValue: features },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(NotificationSettingsPage);
    fixture.detectChanges();
    return fixture;
  }

  async function loaded(prefs: NotificationPreferences, features?: Parameters<typeof setup>[0]) {
    const fixture = setup(features);
    const req = http.expectOne(URL);
    expect(req.request.context.get(SUPPRESS_ERROR_TOAST)).toBe(true);
    req.flush(prefs);
    await settle(fixture);
    return fixture;
  }

  function el<T extends HTMLElement>(root: HTMLElement, selector: string): T {
    const found = root.querySelector<T>(selector);
    expect(found, selector).not.toBeNull();
    return found as T;
  }

  function checkbox(root: HTMLElement, name: string): HTMLInputElement {
    return el<HTMLInputElement>(root, `input[formcontrolname="${name}"]`);
  }

  /** Let a flushed request's promise resolve, then render. */
  async function settle(fixture: { detectChanges(): void; whenStable(): Promise<unknown> }): Promise<void> {
    await new Promise(resolve => setTimeout(resolve));
    await fixture.whenStable();
    fixture.detectChanges();
  }

  afterEach(() => http.verify());

  it('shows skeletons with a status line while loading', () => {
    const fixture = setup();
    const root = fixture.nativeElement as HTMLElement;
    expect(root.querySelector('[role="status"]')?.textContent).toContain('Loading notification settings');
    http.expectOne(URL).flush(DEFAULTS);
  });

  it('shows what is stored', async () => {
    const fixture = await loaded(STORED);
    const root = fixture.nativeElement as HTMLElement;
    expect(checkbox(root, 'fyiOnBadge').checked).toBe(false);
    expect(el<HTMLInputElement>(root, 'input[aria-describedby="push-now-help"]').checked).toBe(true);
    expect(el<HTMLInputElement>(root, 'input[aria-describedby="push-today-help"]').checked).toBe(false);
    expect(el<HTMLInputElement>(root, 'input[aria-describedby="push-fyi-help"]').checked).toBe(false);
    expect(el<HTMLInputElement>(root, '#quiet-enabled').checked).toBe(true);
    expect(el<HTMLInputElement>(root, '#quiet-start').value).toBe('22:00');
    expect(el<HTMLInputElement>(root, '#quiet-end').value).toBe('06:30');
    expect(el<HTMLSelectElement>(root, '#quiet-timezone').value).toBe('America/Denver');
    const days = Array.from(root.querySelectorAll<HTMLInputElement>('[formarrayname="days"] input'));
    expect(days.map(d => d.checked)).toEqual([true, true, true, true, true, false, false]);
    expect(days[5].getAttribute('aria-label')).toBe('Saturday');
    expect(checkbox(root, 'nowBreaksThrough').checked).toBe(false);
  });

  it('saves the whole item with the version it read', async () => {
    const fixture = await loaded(STORED);
    const root = fixture.nativeElement as HTMLElement;
    checkbox(root, 'fyiOnBadge').click();
    const sat = root.querySelectorAll<HTMLInputElement>('[formarrayname="days"] input')[5];
    sat.click();
    el<HTMLButtonElement>(root, 'button[type="submit"]').click();

    const req = http.expectOne(r => r.method === 'PUT' && r.url === URL);
    expect(req.request.body).toEqual({
      timezone: 'America/Denver',
      quietHours: { start: '22:00', end: '06:30', days: [0, 1, 2, 3, 4, 5] },
      nowBreaksThrough: false,
      dailyPushLimit: null,
      channels: { now: ['bell', 'push'], today: ['bell'], fyi: ['bell'] },
      version: 3,
    });
    req.flush({ ...STORED, version: 4 });
    await settle(fixture);
    expect(root.textContent).toContain('Saved.');
  });

  it('sends every day as null, and no quiet hours when they are off', async () => {
    const fixture = await loaded({ ...STORED, quietHours: { start: '21:00', end: '07:00', days: null } });
    const root = fixture.nativeElement as HTMLElement;
    el<HTMLButtonElement>(root, 'button[type="submit"]').click();
    const first = http.expectOne(r => r.method === 'PUT');
    expect(first.request.body.quietHours).toEqual({ start: '21:00', end: '07:00', days: null });
    first.flush({ ...STORED, version: 4, quietHours: { start: '21:00', end: '07:00', days: null } });
    await settle(fixture);

    el<HTMLInputElement>(root, '#quiet-enabled').click();
    fixture.detectChanges();
    expect(root.querySelector('#quiet-start')).toBeNull();
    el<HTMLButtonElement>(root, 'button[type="submit"]').click();
    const second = http.expectOne(r => r.method === 'PUT');
    expect(second.request.body.quietHours).toBeNull();
    expect(second.request.body.version).toBe(4);
    second.flush({ ...STORED, version: 5, quietHours: null });
    await settle(fixture);
  });

  it('refuses quiet hours with the same start and end, before any request', async () => {
    const fixture = await loaded(STORED);
    const root = fixture.nativeElement as HTMLElement;
    const end = el<HTMLInputElement>(root, '#quiet-end');
    end.value = '22:00';
    end.dispatchEvent(new Event('input'));
    el<HTMLButtonElement>(root, 'button[type="submit"]').click();
    fixture.detectChanges();
    http.expectNone(r => r.method === 'PUT');
    expect(el(root, '#quiet-error').textContent).toContain('must differ');
    expect(end.getAttribute('aria-invalid')).toBe('true');
    expect(end.getAttribute('aria-describedby')).toBe('quiet-error');
  });

  it('starts a first save in the browser’s timezone', async () => {
    const fixture = await loaded(DEFAULTS);
    const root = fixture.nativeElement as HTMLElement;
    el<HTMLButtonElement>(root, 'button[type="submit"]').click();
    const req = http.expectOne(r => r.method === 'PUT');
    expect(req.request.body.timezone).toBe(Intl.DateTimeFormat().resolvedOptions().timeZone);
    expect(req.request.body.version).toBe(0);
    expect(req.request.body.channels).toEqual(DEFAULTS.channels);
    req.flush({ ...DEFAULTS, version: 1 });
    await settle(fixture);
  });

  it('offers Reload when another window saved first', async () => {
    const fixture = await loaded(STORED);
    const root = fixture.nativeElement as HTMLElement;
    el<HTMLButtonElement>(root, 'button[type="submit"]').click();
    http.expectOne(r => r.method === 'PUT').flush({ detail: 'changed' }, { status: 409, statusText: 'Conflict' });
    await settle(fixture);
    const alert = el(root, '[role="alert"]');
    expect(alert.textContent).toContain('another window');
    el<HTMLButtonElement>(alert, 'button').click();
    http.expectOne(r => r.method === 'GET').flush({ ...STORED, version: 4 });
    await settle(fixture);
  });

  it('turns on a daily limit on findings and sends it', async () => {
    const fixture = await loaded(STORED);
    const root = fixture.nativeElement as HTMLElement;
    const toggle = el<HTMLInputElement>(root, '#limit-enabled');
    expect(toggle.checked).toBe(false);
    expect(root.querySelector('#daily-limit')).toBeNull();

    toggle.click();
    fixture.detectChanges();
    const count = el<HTMLInputElement>(root, '#daily-limit');
    expect(count.closest('label')?.textContent).toContain('Notify me about at most');
    count.value = '2';
    count.dispatchEvent(new Event('input'));
    el<HTMLButtonElement>(root, 'button[type="submit"]').click();

    const req = http.expectOne(r => r.method === 'PUT');
    expect(req.request.body.dailyPushLimit).toBe(2);
    req.flush({ ...STORED, version: 4, dailyPushLimit: 2 });
    await settle(fixture);
  });

  it('shows a stored limit and clears it to no limit', async () => {
    const fixture = await loaded({ ...STORED, dailyPushLimit: 3 });
    const root = fixture.nativeElement as HTMLElement;
    expect(el<HTMLInputElement>(root, '#limit-enabled').checked).toBe(true);
    expect(el<HTMLInputElement>(root, '#daily-limit').value).toBe('3');

    el<HTMLInputElement>(root, '#limit-enabled').click();
    fixture.detectChanges();
    el<HTMLButtonElement>(root, 'button[type="submit"]').click();
    const req = http.expectOne(r => r.method === 'PUT');
    expect(req.request.body.dailyPushLimit).toBeNull();
    req.flush({ ...STORED, version: 4, dailyPushLimit: null });
    await settle(fixture);
  });

  it('refuses a daily limit outside 1 to 50, before any request', async () => {
    const fixture = await loaded({ ...STORED, dailyPushLimit: 3 });
    const root = fixture.nativeElement as HTMLElement;
    const count = el<HTMLInputElement>(root, '#daily-limit');
    count.value = '51';
    count.dispatchEvent(new Event('input'));
    el<HTMLButtonElement>(root, 'button[type="submit"]').click();
    fixture.detectChanges();
    http.expectNone(r => r.method === 'PUT');
    expect(el(root, '#limit-error').textContent).toContain('from 1 to 50');
    expect(count.getAttribute('aria-invalid')).toBe('true');
    expect(count.getAttribute('aria-describedby')).toBe('limit-error');
  });

  it('shows only the badge card while push is off, and keeps the phone settings it read', async () => {
    const fixture = await loaded(STORED, { proactiveRuns: true, pushNotifications: false });
    const root = fixture.nativeElement as HTMLElement;
    expect(root.querySelector('#phone-heading')).toBeNull();
    expect(root.querySelector('#badge-heading')).not.toBeNull();
    el<HTMLButtonElement>(root, 'button[type="submit"]').click();
    const req = http.expectOne(r => r.method === 'PUT');
    expect(req.request.body.quietHours).toEqual(STORED.quietHours);
    expect(req.request.body.channels.today).toEqual(['bell']);
    req.flush({ ...STORED, version: 4 });
    await settle(fixture);
  });
});
