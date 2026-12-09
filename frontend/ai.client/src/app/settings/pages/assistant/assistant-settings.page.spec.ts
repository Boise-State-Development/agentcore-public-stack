import { afterEach, describe, expect, it, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { ConfigService } from '../../../services/config.service';
import { FEATURES } from '../../../services/features';
import { OAuthConsentService } from '../../../services/oauth-consent/oauth-consent.service';
import { ThreadsService } from '../../../threads/threads.service';
import { ConnectorStatusService } from '../../connectors/services/connector-status.service';
import { UserConnectorsService } from '../../connectors/services/user-connectors.service';
import { AssistantSources, AssistantState } from '../../../personal-assistant/personal-assistant.models';
import { AssistantSettingsPage } from './assistant-settings.page';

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

describe('AssistantSettingsPage', () => {
  let http: HttpTestingController;
  const startUserConsent = vi.fn(async () => true);

  async function settle(fixture: { detectChanges(): void; whenStable(): Promise<unknown> }): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await new Promise(resolve => setTimeout(resolve));
      await fixture.whenStable();
      fixture.detectChanges();
    }
  }

  async function loaded(state: AssistantState = STATE) {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      imports: [AssistantSettingsPage],
      providers: [
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: ConfigService, useValue: { appApiUrl: signal('http://localhost:8000') } },
        { provide: FEATURES, useValue: { personalAssistants: true } },
        { provide: OAuthConsentService, useValue: { startUserConsent } },
        { provide: ThreadsService, useValue: { refresh: () => undefined } },
        { provide: UserConnectorsService, useValue: { ensureLoaded: () => undefined, displayNameFor: (id: string) => id } },
        {
          provide: ConnectorStatusService,
          useValue: { ensure: async () => undefined, stateFor: () => 'disconnected', markConnected: () => undefined },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(AssistantSettingsPage);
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
    expect(root.textContent).toContain('Your next message uses these sources.');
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

  it('offers setup without an assistant', async () => {
    const root = (
      await loaded({ offer: { ...{ blueprintId: 'bp-1', version: 1, name: 'Chief of staff', emoji: '', description: '', aboutPrompt: '', requiredTools: [], recommendedTools: [], forbiddenTools: [] } } })
    ).nativeElement as HTMLElement;
    expect(root.querySelector('a[href="/assistant/setup"]')).not.toBeNull();
  });
});
