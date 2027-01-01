import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { ConfigService } from '../../services/config.service';
import { ThreadsService } from '../threads.service';
import { ThreadNewerDayComponent } from './thread-newer-day.component';

const LISTED = { scope: 'ast-1', title: 'Chief of Staff', currentSessionId: 'day-2', day: '2026-12-02', unread: false };

describe('ThreadNewerDayComponent', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<ThreadNewerDayComponent>;

  beforeEach(() => {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: ConfigService, useValue: { appApiUrl: () => 'http://api' } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function answer(thread: object): Promise<void> {
    TestBed.tick();
    http.expectOne('http://api/threads').flush([thread]);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  async function show(sessionId: string, previousSessionId: string | null, listed: object = LISTED): Promise<void> {
    TestBed.inject(ThreadsService).openList();
    fixture = TestBed.createComponent(ThreadNewerDayComponent);
    fixture.componentRef.setInput('thread', { scope: 'ast-1', title: 'Chief of Staff', previousSessionId });
    fixture.componentRef.setInput('sessionId', sessionId);
    fixture.detectChanges();
    await answer(listed);
  }

  const link = (): HTMLAnchorElement | null => fixture.nativeElement.querySelector('a');

  it('offers the new day when one starts while an older one is open', async () => {
    await show('day-1', null, { ...LISTED, currentSessionId: 'day-1' });
    expect(link()).toBeNull();

    window.dispatchEvent(new Event('focus'));
    await answer({ ...LISTED, unread: true });
    expect(link()?.getAttribute('href')).toBe('/s/day-2');
    expect(link()?.textContent).toContain('New messages in the latest day');
  });

  it('leads back to the latest day from an earlier one', async () => {
    await show('day-1', null);
    expect(link()?.textContent).toContain('Go to the latest day');
  });

  it('never offers the day before, from a list read before this day began', async () => {
    await show('day-3', 'day-2');
    expect(link()).toBeNull();
  });
});
