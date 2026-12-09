import { afterEach, describe, expect, it } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { ConfigService } from '../../services/config.service';
import { FEATURES } from '../../services/features';
import { ThreadSummary } from '../../threads/thread.models';
import { ThreadsService } from '../../threads/threads.service';
import { AssistantState } from '../personal-assistant.models';
import { AssistantEntryComponent } from './assistant-entry.component';

const URL = 'http://localhost:8000/assistant';

const OFFER: AssistantState = {
  offer: {
    blueprintId: 'bp-1',
    version: 3,
    name: 'Chief of staff',
    emoji: '',
    description: '',
    aboutPrompt: '',
    requiredTools: [],
    recommendedTools: [],
    forbiddenTools: [],
  },
};

const MINE: AssistantState = {
  assistant: {
    assistantId: 'pa-1',
    blueprintId: 'bp-1',
    blueprintVersion: 3,
    name: 'Chief of staff',
    emoji: '',
    description: '',
    aboutUser: '',
    sources: [],
    requiredTools: [],
    createdAt: '2026-12-01T00:00:00Z',
    updatedAt: '2026-12-01T00:00:00Z',
  },
  schedules: [
    { scheduleId: 'sch-1', label: 'Brief', role: 'brief', cadence: 'daily', hourLocal: 7, timezone: 'UTC', state: 'active', customized: false, followsBlueprint: true },
  ],
  missingSchedules: [],
};

describe('AssistantEntryComponent', () => {
  let http: HttpTestingController;

  async function render(state: AssistantState | null, threads: ThreadSummary[] = []) {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      imports: [AssistantEntryComponent],
      providers: [
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: ConfigService, useValue: { appApiUrl: signal('http://localhost:8000') } },
        { provide: FEATURES, useValue: { personalAssistants: true } },
        { provide: ThreadsService, useValue: { threads: { hasValue: () => true, value: () => threads } } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(AssistantEntryComponent);
    fixture.detectChanges();
    const req = http.expectOne(URL);
    if (state) req.flush(state);
    else req.flush({ detail: 'Not found' }, { status: 404, statusText: 'Not Found' });
    for (let i = 0; i < 3; i++) {
      await new Promise(resolve => setTimeout(resolve));
      await fixture.whenStable();
      fixture.detectChanges();
    }
    return fixture.nativeElement as HTMLElement;
  }

  afterEach(() => http.verify());

  it('draws nothing when nothing is offered', async () => {
    const root = await render(null);
    expect(root.querySelector('a')).toBeNull();
    expect(root.textContent?.trim()).toBe('');
  });

  it('offers to create a personal assistant, with a line under it, opening the onboarding', async () => {
    const root = await render(OFFER);
    const link = root.querySelector('[data-testid="assistant-create"]');
    expect(link?.getAttribute('href')).toBe('/assistant/setup');
    expect(link?.textContent).toContain('Create a personal assistant');
    expect(link?.textContent).toContain('A morning brief and check-ins in one thread');
  });

  it('links an assistant with no thread yet to its page and says when its first brief comes', async () => {
    const root = await render(MINE);
    const row = root.querySelector('[data-testid="assistant-row"]');
    const [open, settings] = [...(row?.querySelectorAll('a') ?? [])];
    expect(open.getAttribute('href')).toBe('/assistant');
    expect(open.textContent).toContain('Chief of staff');
    expect(open.textContent).toContain('First brief at 7:00 AM');
    expect(settings.getAttribute('aria-label')).toBe('Chief of staff settings');
    expect(root.querySelector('[data-testid="assistant-create"]')).toBeNull();
  });

  it('opens the thread once it exists, with its newest line and unread dot', async () => {
    const root = await render(MINE, [
      {
        scope: 'pa-1',
        title: 'Chief of staff',
        currentSessionId: 'day-4',
        day: '2026-12-01',
        unread: true,
        lastLine: { at: '2026-12-01T14:05:00Z', who: 'post', text: 'Budget email needs you' },
      },
      { scope: 'other', title: 'Another', currentSessionId: 'day-9', day: '2026-12-01', unread: false, lastLine: null },
    ]);
    const [open, settings] = [...root.querySelectorAll('[data-testid="assistant-row"] a')];
    expect(open.getAttribute('href')).toBe('/s/day-4?assistantId=pa-1');
    expect(open.textContent).toContain('Budget email needs you');
    expect(open.textContent).toContain('(unread)');
    expect(settings.getAttribute('href')).toBe('/assistant');
  });
});
