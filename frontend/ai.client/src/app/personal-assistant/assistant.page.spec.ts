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
import { ThreadSummary } from '../threads/thread.models';
import { ThreadsService } from '../threads/threads.service';
import { AssistantPage } from './assistant.page';
import { AssistantSources, AssistantState } from './personal-assistant.models';

const URL = 'http://localhost:8000/assistant';

const STATE: AssistantState = {
  assistant: {
    assistantId: 'pa-1',
    blueprintId: 'bp-1',
    blueprintVersion: 3,
    name: 'Chief of staff',
    emoji: '',
    description: 'A morning brief and check-ins.',
    aboutUser: 'I teach biology.',
    aboutPrompt: 'What do you teach?',
    sources: ['calendar'],
    requiredTools: ['calculator'],
    personalSpaceId: 'space-1',
    createdAt: '2026-12-01T00:00:00Z',
    updatedAt: '2026-12-01T00:00:00Z',
  },
  access: { modelAvailable: true, unavailableTools: [], signIns: [{ providerId: 'example-calendar', toolIds: ['calendar'] }] },
  schedules: [
    {
      scheduleId: 'sch-2',
      label: 'Chief of staff: check-in',
      role: 'watch',
      cadence: 'interval',
      intervalValue: 30,
      intervalUnit: 'minutes',
      timezone: 'America/Boise',
      state: 'active',
      customized: true,
      followsBlueprint: true,
    },
  ],
  missingSchedules: [{ id: 's-0000000b', role: 'brief', label: 'Chief of staff: brief', cadence: 'daily', hourLocal: 7 }],
  notice: { fromVersion: 2, toVersion: 3, removedSources: ['mail'] },
};

const SOURCES: AssistantSources = {
  blueprintId: 'bp-1',
  version: 3,
  unavailableRequired: [],
  sources: [
    {
      toolId: 'calculator',
      displayName: 'Calculator',
      description: '',
      category: 'utility',
      required: true,
      recommended: false,
      selected: false,
      wholeServer: true,
      serverTools: [],
    },
    {
      toolId: 'calendar',
      displayName: 'Calendar',
      description: '',
      category: 'gateway',
      requiresOauthProvider: 'example-calendar',
      required: false,
      recommended: true,
      selected: true,
      wholeServer: true,
      serverTools: [],
    },
    {
      toolId: 'files',
      displayName: 'Files',
      description: '',
      category: 'document',
      required: false,
      recommended: false,
      selected: false,
      wholeServer: true,
      serverTools: [],
    },
  ],
};

const THREAD: ThreadSummary = { scope: 'pa-1', title: 'Chief of staff', currentSessionId: 'day-4', day: '2026-12-01', unread: false };

describe('AssistantPage', () => {
  let http: HttpTestingController;
  const startUserConsent = vi.fn(async () => true);

  async function settle(fixture: { detectChanges(): void; whenStable(): Promise<unknown> }): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await new Promise(resolve => setTimeout(resolve));
      await fixture.whenStable();
      fixture.detectChanges();
    }
  }

  async function loaded(state: AssistantState = STATE, threads: ThreadSummary[] = [], features: object = {}) {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      imports: [AssistantPage],
      providers: [
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: ConfigService, useValue: { appApiUrl: signal('http://localhost:8000') } },
        { provide: FEATURES, useValue: { personalAssistants: true, ...features } },
        { provide: OAuthConsentService, useValue: { startUserConsent } },
        {
          provide: ThreadsService,
          useValue: { refresh: () => undefined, threads: { hasValue: () => true, value: () => threads } },
        },
        { provide: UserConnectorsService, useValue: { ensureLoaded: () => undefined, displayNameFor: (id: string) => id } },
        {
          provide: ConnectorStatusService,
          useValue: { ensure: async () => undefined, stateFor: () => 'disconnected', markConnected: () => undefined },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(AssistantPage);
    fixture.detectChanges();
    http.expectOne(URL).flush(state);
    await settle(fixture);
    if (state.assistant) {
      http.expectOne(`${URL}/sources`).flush(SOURCES);
      await settle(fixture);
    }
    return fixture;
  }

  afterEach(() => http.verify());

  it('shows the notice, the schedules and what can be added back', async () => {
    const root = (await loaded()).nativeElement as HTMLElement;
    expect(root.textContent).toContain('Your assistant was updated by your admin.');
    expect(root.textContent).toContain('It can no longer use mail');
    expect(root.textContent).toContain('Chief of staff: check-in');
    expect(root.textContent).toContain('You edited this one');
    expect(root.textContent).toContain('Chief of staff: brief');
    expect(root.textContent).toContain('Add it back');
    expect(root.querySelector('a[href="/memory-spaces/space-1"]')).not.toBeNull();
  });

  it('locks the required source and ticks the selected ones', async () => {
    const root = (await loaded()).nativeElement as HTMLElement;
    const required = root.querySelector<HTMLInputElement>('#src-calculator');
    expect(required?.checked).toBe(true);
    expect(required?.disabled).toBe(true);
    expect(root.querySelector<HTMLInputElement>('#src-calendar')?.checked).toBe(true);
    expect(root.querySelector<HTMLInputElement>('#src-files')?.checked).toBe(false);
  });

  it('saves only the sources, without the required one', async () => {
    const fixture = await loaded();
    const root = fixture.nativeElement as HTMLElement;
    root.querySelector<HTMLInputElement>('#src-files')?.click();
    fixture.detectChanges();
    const save = [...root.querySelectorAll('button')].find(b => b.textContent?.includes('Save sources'));
    expect(save?.disabled).toBe(false);
    save?.click();
    const req = http.expectOne(URL);
    expect(req.request.method).toBe('PATCH');
    expect(req.request.body).toEqual({ sources: ['calendar', 'files'] });
    req.flush(STATE);
    await settle(fixture);
    http.expectOne(`${URL}/sources`).flush(SOURCES);
    await settle(fixture);
    expect(root.textContent).toContain('Your next message uses these sources.');
  });

  it('warns before removing a source open loops depend on, and removes it only when asked', async () => {
    const fixture = await loaded();
    const root = fixture.nativeElement as HTMLElement;
    root.querySelector<HTMLInputElement>('#src-calendar')?.click();
    fixture.detectChanges();
    [...root.querySelectorAll('button')].find(b => b.textContent?.includes('Save sources'))?.click();
    http.expectOne(URL).flush(
      {
        detail: '1 open loop depends on calendar.',
        code: 'open_loops',
        openLoops: [{ id: 'loop-1', text: 'Confirm the room booking', source: 'calendar' }],
      },
      { status: 409, statusText: 'Conflict' },
    );
    await settle(fixture);
    const warning = root.querySelector('[role="alert"]');
    expect(warning?.textContent).toContain('1 open loop depends on calendar.');
    expect(warning?.textContent).toContain('Confirm the room booking');

    [...root.querySelectorAll('button')].find(b => b.textContent?.includes('Remove anyway'))?.click();
    const req = http.expectOne(URL);
    expect(req.request.body).toEqual({ sources: [], confirmOpenLoops: true });
    req.flush(STATE);
    await settle(fixture);
    http.expectOne(`${URL}/sources`).flush(SOURCES);
    await settle(fixture);
    expect(root.querySelector('[role="alert"]')).toBeNull();
  });

  it('keeps the saved sources when the user backs out of the removal', async () => {
    const fixture = await loaded();
    const root = fixture.nativeElement as HTMLElement;
    root.querySelector<HTMLInputElement>('#src-calendar')?.click();
    fixture.detectChanges();
    [...root.querySelectorAll('button')].find(b => b.textContent?.includes('Save sources'))?.click();
    http.expectOne(URL).flush(
      {
        detail: '1 open loop depends on calendar.',
        code: 'open_loops',
        openLoops: [{ id: 'loop-1', text: 'Confirm the room booking', source: 'calendar' }],
      },
      { status: 409, statusText: 'Conflict' },
    );
    await settle(fixture);
    [...root.querySelectorAll('button')].find(b => b.textContent?.includes('Keep it checkable'))?.click();
    await settle(fixture);
    expect(root.querySelector('[role="alert"]')).toBeNull();
    expect(root.querySelector<HTMLInputElement>('#src-calendar')?.checked).toBe(true);
  });

  it('saves only the identity fields that changed', async () => {
    const fixture = await loaded();
    const root = fixture.nativeElement as HTMLElement;
    const about = root.querySelector<HTMLTextAreaElement>('#assistant-settings-about');
    expect(about).not.toBeNull();
    if (!about) return;
    about.value = 'I teach chemistry.';
    about.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    const save = [...root.querySelectorAll('button')].find(b => b.textContent?.trim() === 'Save');
    save?.click();
    const req = http.expectOne(URL);
    expect(req.request.body).toEqual({ aboutUser: 'I teach chemistry.' });
    req.flush(STATE);
    await settle(fixture);
  });

  it('adds a missing schedule back', async () => {
    const fixture = await loaded();
    const root = fixture.nativeElement as HTMLElement;
    [...root.querySelectorAll('button')].find(b => b.textContent?.includes('Add it back'))?.click();
    const req = http.expectOne(`${URL}/schedules`);
    expect(req.request.body.blueprintScheduleId).toBe('s-0000000b');
    expect(typeof req.request.body.timezone).toBe('string');
    req.flush({ ...STATE, missingSchedules: [], scheduledRunsEnabled: true });
    await settle(fixture);
    expect(root.textContent).toContain('Added Chief of staff: brief.');
    expect(root.textContent).not.toContain('Add it back');
  });

  it('asks the blueprint’s own question about the user', async () => {
    const root = (await loaded()).nativeElement as HTMLElement;
    expect(root.querySelector('label[for="assistant-settings-about"]')?.textContent).toContain('What do you teach?');
  });

  it('starts the thread from the page when there is none', async () => {
    const fixture = await loaded();
    const root = fixture.nativeElement as HTMLElement;
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    [...root.querySelectorAll('button')].find(b => b.textContent?.trim() === 'Start chatting')?.click();
    const req = http.expectOne(`${URL}/thread`);
    expect(req.request.method).toBe('POST');
    expect(typeof req.request.body.timezone).toBe('string');
    req.flush({ assistantId: 'pa-1', sessionId: 'day-1', created: true });
    await settle(fixture);
    expect(navigate).toHaveBeenCalledWith(['/s', 'day-1'], { queryParams: { assistantId: 'pa-1' } });
  });

  it('explains the thread while there is none, with no link to one', async () => {
    const root = (await loaded()).nativeElement as HTMLElement;
    expect(root.textContent).toContain('Your thread is where you talk with your assistant');
    expect(root.querySelector('a[href^="/s/"]')).toBeNull();
    expect(root.textContent).toContain('How it works');
    expect(root.textContent).toContain('It asks first');
  });

  it('opens the thread and its notes once the thread exists', async () => {
    const root = (await loaded(STATE, [THREAD])).nativeElement as HTMLElement;
    const links = [...root.querySelectorAll('a[href="/s/day-4?assistantId=pa-1"]')];
    expect(links.length).toBe(2);
    expect(root.textContent).not.toContain('Start chatting');
    expect([...root.querySelectorAll('button')].some(b => b.textContent?.trim() === 'Notes')).toBe(true);
  });

  it('links to notification settings only where that page exists', async () => {
    expect(((await loaded()).nativeElement as HTMLElement).querySelector('a[href="/settings/notifications"]')).toBeNull();
    const root = (await loaded(STATE, [], { proactiveRuns: true })).nativeElement as HTMLElement;
    expect(root.querySelector('a[href="/settings/notifications"]')).not.toBeNull();
  });

  it('turns scheduled runs on when the server says they are off', async () => {
    const fixture = await loaded({ ...STATE, scheduledRunsEnabled: false });
    const root = fixture.nativeElement as HTMLElement;
    expect(root.querySelector('[data-testid="runs-off"]')).not.toBeNull();
    [...root.querySelectorAll('button')].find(b => b.textContent?.includes('Turn on scheduled runs'))?.click();
    const req = http.expectOne('http://localhost:8000/runs/grant');
    expect(req.request.method).toBe('POST');
    req.flush({ enabled: true });
    await settle(fixture);
    expect(root.querySelector('[data-testid="runs-off"]')).toBeNull();
    expect(root.textContent).toContain('Scheduled runs are on.');
  });

  it('says nothing about scheduled runs when the server doesn’t know', async () => {
    const root = (await loaded({ ...STATE, scheduledRunsEnabled: null })).nativeElement as HTMLElement;
    expect(root.querySelector('[data-testid="runs-off"]')).toBeNull();
  });

  it('offers the onboarding without an assistant', async () => {
    const root = (
      await loaded({ offer: { blueprintId: 'bp-1', version: 1, name: 'Chief of staff', emoji: '', description: '', aboutPrompt: '', requiredTools: [], recommendedTools: [], forbiddenTools: [] } })
    ).nativeElement as HTMLElement;
    const link = root.querySelector('a[href="/assistant/setup"]');
    expect(link?.textContent).toContain('Get started');
    expect(root.textContent).toContain('One ongoing thread');
  });
});
