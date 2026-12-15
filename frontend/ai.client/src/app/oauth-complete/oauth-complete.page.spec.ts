import { describe, it, expect, afterEach, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, provideRouter } from '@angular/router';
import { signal } from '@angular/core';
import { OAuthCompletePage } from './oauth-complete.page';
import { SessionService } from '../auth/session.service';
import { ConfigService } from '../services/config.service';
import { ToolService } from '../services/tool/tool.service';

/**
 * The landing page finishes consent with `complete-consent`, whose answer now
 * says which tools connecting turned on. It re-reads the tool list when it is
 * the tab the user returns to chat in, and never names a tool: connected is
 * all the user needs to read.
 */

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

describe('OAuthCompletePage', () => {
  let fetchSpy: ReturnType<typeof vi.spyOn>;

  async function render(body: unknown): Promise<{ el: HTMLElement; reload: ReturnType<typeof vi.fn> }> {
    fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    );
    const reload = vi.fn(() => Promise.resolve());
    TestBed.configureTestingModule({
      imports: [OAuthCompletePage],
      providers: [
        provideRouter([]),
        {
          provide: ActivatedRoute,
          useValue: {
            snapshot: { queryParamMap: convertToParamMap({ provider_id: 'google', session_id: 'uri-1' }) },
          },
        },
        { provide: SessionService, useValue: { csrfHeaders: () => ({}) } },
        { provide: ConfigService, useValue: { appApiUrl: signal('http://localhost:8000') } },
        { provide: ToolService, useValue: { reload } },
      ],
    });
    const fixture = TestBed.createComponent(OAuthCompletePage);
    fixture.detectChanges();
    await settle();
    await settle();
    fixture.detectChanges();
    return { el: fixture.nativeElement as HTMLElement, reload };
  }

  afterEach(() => {
    fetchSpy?.mockRestore();
    TestBed.resetTestingModule();
  });

  it('re-reads the tool list when connecting turned tools on, without naming them', async () => {
    const { el, reload } = await render({ ok: true, enabled_tool_ids: ['gmail', 'calendar'] });

    expect(fetchSpy).toHaveBeenCalledWith(
      'http://localhost:8000/connectors/complete-consent',
      expect.objectContaining({ method: 'POST' }),
    );
    expect(el.textContent).toContain('Connected');
    expect(el.textContent).not.toMatch(/tool/i);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('reads nothing when none came on', async () => {
    const { el, reload } = await render({ ok: true });

    expect(el.textContent).toContain('Connected');
    expect(el.textContent).not.toMatch(/tool/i);
    expect(reload).not.toHaveBeenCalled();
  });
});
