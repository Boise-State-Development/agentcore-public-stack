import { afterEach, describe, expect, it, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Router, provideRouter } from '@angular/router';
import { ConfigService } from '../services/config.service';
import { FEATURES } from '../services/features';
import { OAuthConsentService } from '../services/oauth-consent/oauth-consent.service';
import { ConnectorStatusService } from '../settings/connectors/services/connector-status.service';
import { UserConnectorsService } from '../settings/connectors/services/user-connectors.service';
import { ThreadsService } from '../threads/threads.service';
import { AssistantSetupPage } from './assistant-setup.page';
import { AssistantSources, AssistantState } from './personal-assistant.models';

const URL = 'http://localhost:8000/assistant';

const OFFER: AssistantState = {
  offer: {
    blueprintId: 'bp-1',
    version: 3,
    name: 'Chief of staff',
    emoji: '',
    description: 'A morning brief and check-ins.',
    aboutPrompt: 'What do you teach?',
    requiredTools: ['calculator'],
    recommendedTools: ['calendar'],
    forbiddenTools: [],
    schedules: [
      { id: 's-0000000a', role: 'brief', label: 'Brief', cadence: 'daily', hourLocal: 7 },
      { id: 's-0000000b', role: 'watch', label: 'Check-in', cadence: 'interval', intervalValue: 30, intervalUnit: 'minutes' },
    ],
  },
};

const SOURCES: AssistantSources = {
  blueprintId: 'bp-1',
  version: 3,
  unavailableRequired: [],
  sources: [
    { toolId: 'calculator', displayName: 'Calculator', description: '', category: 'utility', required: true, recommended: false, selected: false, wholeServer: true, serverTools: [] },
    {
      toolId: 'calendar',
      displayName: 'Calendar',
      description: '',
      category: 'gateway',
      requiresOauthProvider: 'example-calendar',
      required: false,
      recommended: true,
      selected: false,
      wholeServer: true,
      serverTools: [],
    },
  ],
};

const CREATED: AssistantState = {
  assistant: {
    assistantId: 'pa-1',
    blueprintId: 'bp-1',
    blueprintVersion: 3,
    name: 'Chief of staff',
    emoji: '',
    description: '',
    aboutUser: 'I teach biology.',
    aboutPrompt: 'What do you teach?',
    sources: ['calendar'],
    requiredTools: ['calculator'],
    createdAt: '2026-12-01T00:00:00Z',
    updatedAt: '2026-12-01T00:00:00Z',
  },
  access: { modelAvailable: true, unavailableTools: [], signIns: [{ providerId: 'example-calendar', toolIds: ['calendar'] }] },
  schedules: [
    { scheduleId: 'sch-1', label: 'Brief', role: 'brief', cadence: 'daily', hourLocal: 8, timezone: 'UTC', state: 'active', customized: false, followsBlueprint: true },
  ],
  scheduledRunsEnabled: false,
  missingSchedules: [],
};

describe('AssistantSetupPage', () => {
  let http: HttpTestingController;
  const refresh = vi.fn();

  async function settle(fixture: { detectChanges(): void; whenStable(): Promise<unknown> }): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await new Promise(resolve => setTimeout(resolve));
      await fixture.whenStable();
      fixture.detectChanges();
    }
  }

  async function loaded(state: AssistantState = OFFER, features: object = {}) {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      imports: [AssistantSetupPage],
      providers: [
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: ConfigService, useValue: { appApiUrl: signal('http://localhost:8000') } },
        { provide: FEATURES, useValue: { personalAssistants: true, ...features } },
        { provide: OAuthConsentService, useValue: { startUserConsent: async () => true } },
        { provide: ThreadsService, useValue: { refresh } },
        { provide: UserConnectorsService, useValue: { ensureLoaded: () => undefined, displayNameFor: (id: string) => id } },
        {
          provide: ConnectorStatusService,
          useValue: { ensure: async () => undefined, stateFor: () => 'disconnected', markConnected: () => undefined },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(AssistantSetupPage);
    fixture.detectChanges();
    http.expectOne(URL).flush(state);
    await settle(fixture);
    return fixture;
  }

  function press(root: HTMLElement, label: string): void {
    [...root.querySelectorAll('button')].find(b => b.textContent?.trim() === label)?.click();
  }

  afterEach(() => http.verify());

  it('opens on a welcome that teaches the four lessons and writes nothing', async () => {
    const root = (await loaded()).nativeElement as HTMLElement;
    expect(root.querySelector('h1')?.textContent).toContain('Create your personal assistant');
    for (const title of ['A morning brief and check-ins', 'One ongoing thread', 'It remembers', 'It asks first']) {
      expect(root.textContent).toContain(title);
    }
    expect(root.textContent).toContain('You choose what it reads. Your admin sets how it behaves.');
    expect([...root.querySelectorAll('a')].find(a => a.textContent?.trim() === 'Not now')?.getAttribute('href')).toBe('/');
  });

  it('walks about you, sources and the brief, then creates the assistant and says what happens next', async () => {
    const fixture = await loaded();
    const root = fixture.nativeElement as HTMLElement;

    press(root, 'Get started');
    await settle(fixture);
    expect(root.textContent).toContain('Step 1 of 3');
    expect(root.querySelector('label[for="assistant-about"]')?.textContent).toContain('What do you teach?');
    const about = root.querySelector<HTMLTextAreaElement>('#assistant-about');
    if (!about) throw new Error('no about field');
    about.value = 'I teach biology.';
    about.dispatchEvent(new Event('input'));

    press(root, 'Next');
    http.expectOne(`${URL}/sources`).flush(SOURCES);
    await settle(fixture);
    expect(root.textContent).toContain('Step 2 of 3');
    expect(root.querySelector<HTMLInputElement>('#src-calendar')?.checked).toBe(true);

    press(root, 'Next');
    await settle(fixture);
    expect(root.textContent).toContain('Step 3 of 3');
    expect(root.textContent).toContain('A check-in stays quiet unless it finds something you should see.');
    const hour = root.querySelector<HTMLSelectElement>('#assistant-brief-hour');
    if (!hour) throw new Error('no hour select');
    hour.value = '8';
    hour.dispatchEvent(new Event('change'));
    await settle(fixture);

    press(root, 'Create assistant');
    const req = http.expectOne(URL);
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toMatchObject({
      blueprintId: 'bp-1',
      name: 'Chief of staff',
      aboutUser: 'I teach biology.',
      sources: ['calendar'],
      brief: { hourLocal: 8 },
    });
    req.flush(CREATED);
    await settle(fixture);

    expect(root.querySelector('h1')?.textContent).toContain('Chief of staff is ready');
    expect(root.textContent).toContain('Say hello now, or wait for your first brief, which arrives at 8:00 AM.');
    expect(root.textContent).toContain('example-calendar');
    expect(root.textContent).not.toContain('On your phone');
    expect(root.querySelector('a[href="/assistant"]')?.textContent).toContain('Settings');
    expect(refresh).toHaveBeenCalled();

    press(root, 'Turn on scheduled runs');
    http.expectOne('http://localhost:8000/runs/grant').flush({ enabled: true });
    await settle(fixture);
    expect(root.textContent).toContain('Scheduled runs are on.');
    expect(root.textContent).not.toContain('Turn on scheduled runs');

    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    press(root, 'Chat with Chief of staff');
    http.expectOne(`${URL}/thread`).flush({ detail: 'Not right now.' }, { status: 503, statusText: 'Unavailable' });
    await settle(fixture);
    expect(root.querySelector('[role="alert"]')?.textContent).toContain('Not right now.');
    press(root, 'Chat with Chief of staff');
    http.expectOne(`${URL}/thread`).flush({ assistantId: 'pa-1', sessionId: 'day-1', created: false });
    await settle(fixture);
    expect(navigate).toHaveBeenCalledWith(['/s', 'day-1'], { queryParams: { assistantId: 'pa-1' } });
  });

  it('goes back a step without losing what was typed', async () => {
    const fixture = await loaded();
    const root = fixture.nativeElement as HTMLElement;
    press(root, 'Get started');
    await settle(fixture);
    const name = root.querySelector<HTMLInputElement>('#assistant-name');
    if (!name) throw new Error('no name field');
    name.value = 'Robin';
    name.dispatchEvent(new Event('input'));
    press(root, 'Next');
    http.expectOne(`${URL}/sources`).flush(SOURCES);
    await settle(fixture);
    press(root, 'Back');
    await settle(fixture);
    expect(root.querySelector<HTMLInputElement>('#assistant-name')?.value).toBe('Robin');
  });

  it('points someone who already has an assistant at its page', async () => {
    const root = (await loaded(CREATED)).nativeElement as HTMLElement;
    expect(root.textContent).toContain('You already have an assistant');
    expect(root.querySelector('a[href="/assistant"]')).not.toBeNull();
  });

  it('says so when nothing is offered', async () => {
    const root = (await loaded({})).nativeElement as HTMLElement;
    expect(root.textContent).toContain('No assistant is offered to you right now.');
  });
});
