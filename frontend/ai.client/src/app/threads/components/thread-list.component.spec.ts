import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideHttpClient } from '@angular/common/http';
import { Provider, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { PersonalAssistantService } from '../../personal-assistant/personal-assistant.service';
import { ConfigService } from '../../services/config.service';
import { FEATURES } from '../../services/features';
import { ThreadsService } from '../threads.service';
import { ThreadListComponent } from './thread-list.component';

describe('ThreadListComponent', () => {
  let http: HttpTestingController;

  function configure(extra: Provider[] = []): void {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      imports: [ThreadListComponent],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: ConfigService, useValue: { appApiUrl: () => 'http://api' } },
        ...extra,
      ],
    });
    http = TestBed.inject(HttpTestingController);
  }

  beforeEach(() => configure());

  afterEach(() => http.verify());

  async function render(body: object[]) {
    const fixture = TestBed.createComponent(ThreadListComponent);
    fixture.detectChanges();
    http.expectOne('http://api/threads').flush(body);
    await fixture.whenStable();
    fixture.detectChanges();
    return fixture;
  }

  it('lists each thread like a messages app: name, newest line, time, unread dot', async () => {
    const today = new Date();
    today.setHours(9, 5, 0, 0);
    const fixture = await render([
      {
        scope: 'ast-1',
        title: 'Chief of Staff',
        currentSessionId: 'day-2',
        day: '2026-12-01',
        unread: true,
        lastLine: { at: today.toISOString(), who: 'post', text: 'Budget email needs you' },
      },
      { scope: 'default', title: 'Assistant', currentSessionId: 'day-9', day: '2026-11-30', unread: false, lastLine: null },
    ]);
    const el = fixture.nativeElement as HTMLElement;
    const links = [...el.querySelectorAll('a')];
    expect(links.map(a => a.getAttribute('href'))).toEqual(['/s/day-2?assistantId=ast-1', '/s/day-9']);
    expect(links[0].textContent).toContain('Chief of Staff');
    expect(links[0].textContent).toContain('Budget email needs you');
    expect(links[0].textContent).toMatch(/9:05/);
    expect(links[0].textContent).toContain('(unread)');
    expect(links[1].textContent).not.toContain('(unread)');
  });

  it("prefixes the user's own last line, and clears a dot once the thread is opened", async () => {
    const fixture = await render([
      {
        scope: 'ast-1',
        title: 'Chief of Staff',
        currentSessionId: 'day-2',
        day: '2026-12-01',
        unread: true,
        lastLine: { at: '2026-12-01T15:00:00Z', who: 'user', text: 'draft a reply' },
      },
    ]);
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('You: draft a reply');
    TestBed.inject(ThreadsService).markRead('day-2');
    fixture.detectChanges();
    expect(el.textContent).not.toContain('(unread)');
  });

  it('shows nothing, not even a heading, before there is a thread', async () => {
    const fixture = await render([]);
    expect((fixture.nativeElement as HTMLElement).textContent?.trim()).toBe('');
  });

  it("leaves out the personal assistant's thread, which the sidebar shows as the assistant's own row", async () => {
    configure([
      { provide: FEATURES, useValue: { personalAssistants: true } },
      { provide: PersonalAssistantService, useValue: { assistant: signal({ assistantId: 'pa-1' }) } },
    ]);
    const fixture = await render([
      { scope: 'pa-1', title: 'Chief of staff', currentSessionId: 'day-2', day: '2026-12-01', unread: false, lastLine: null },
      { scope: 'ast-2', title: 'Research', currentSessionId: 'day-3', day: '2026-12-01', unread: false, lastLine: null },
    ]);
    const links = [...(fixture.nativeElement as HTMLElement).querySelectorAll('a')];
    expect(links.map(a => a.getAttribute('href'))).toEqual(['/s/day-3?assistantId=ast-2']);
  });
});
