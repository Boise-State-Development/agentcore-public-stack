import { afterEach, describe, expect, it, vi } from 'vitest';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Router, provideRouter } from '@angular/router';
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
  let fixture: ComponentFixture<AssistantEntryComponent>;

  async function settle(): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await new Promise(resolve => setTimeout(resolve));
      await fixture.whenStable();
      fixture.detectChanges();
    }
  }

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
        { provide: ThreadsService, useValue: { refresh: () => undefined, threads: { hasValue: () => true, value: () => threads } } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(AssistantEntryComponent);
    fixture.detectChanges();
    const req = http.expectOne(URL);
    if (state) req.flush(state);
    else req.flush({ detail: 'Not found' }, { status: 404, statusText: 'Not Found' });
    await settle();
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

  it('starts the thread of an assistant that has none, saying so when it fails', async () => {
    const root = await render(MINE);
    const row = root.querySelector('[data-testid="assistant-row"]');
    const open = row?.querySelector('button');
    expect(open?.textContent).toContain('Chief of staff');
    expect(open?.textContent).toContain('Start chatting');
    expect(row?.querySelector('a')?.getAttribute('aria-label')).toBe('Chief of staff settings');
    expect(root.querySelector('[data-testid="assistant-create"]')).toBeNull();

    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    open?.click();
    http.expectOne(`${URL}/thread`).flush({}, { status: 503, statusText: 'Unavailable' });
    await settle();
    expect(open?.textContent).toContain('Couldn’t open the chat. Try again.');
    open?.click();
    http.expectOne(`${URL}/thread`).flush({ assistantId: 'pa-1', sessionId: 'day-1', created: true });
    await settle();
    expect(navigate).toHaveBeenCalledWith(['/s', 'day-1'], { queryParams: { assistantId: 'pa-1' } });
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
