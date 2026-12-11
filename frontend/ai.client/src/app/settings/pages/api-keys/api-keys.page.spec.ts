import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { of } from 'rxjs';
import { ApiKeysPage } from './api-keys.page';
import { ApiKeyService } from './api-key.service';
import { ConfigService } from '../../../services/config.service';
import { ModelService } from '../../../session/services/model/model.service';
import { ToastService } from '../../../services/toast/toast.service';
import { FEATURES } from '../../../services/features';
import { environment } from '../../../../environments/environment';

describe('ApiKeysPage "Use with coding tools" tab', () => {
  function build(apiKeyGateway: boolean) {
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        { provide: ApiKeyService, useValue: { getKey: () => of(null) } },
        { provide: ConfigService, useValue: { appApiUrl: signal('https://ai.example.edu/api') } },
        {
          provide: ModelService,
          useValue: { availableModels: signal([]), modelsLoading: signal(false) },
        },
        { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
        { provide: FEATURES, useValue: { ...environment.features, apiKeyGateway } },
      ],
    });
    const fixture = TestBed.createComponent(ApiKeysPage);
    fixture.detectChanges();
    return { fixture, el: fixture.nativeElement as HTMLElement };
  }

  afterEach(() => TestBed.resetTestingModule());

  it('is hidden while the gateway flag is off', () => {
    const { el } = build(false);
    expect(el.querySelector('#api-keys-view-coding-tools')).toBeNull();
    expect(el.querySelector('app-coding-tools-setup')).toBeNull();
    // The existing examples are still there.
    expect(el.textContent).toContain('Usage Examples');
  });

  it('is offered while the flag is on, with the API examples selected first', () => {
    const { el } = build(true);
    const tab = el.querySelector<HTMLButtonElement>('#api-keys-view-coding-tools');
    expect(tab).not.toBeNull();
    expect(tab!.getAttribute('aria-selected')).toBe('false');
    expect(el.textContent).toContain('Usage Examples');
    expect(el.querySelector('app-coding-tools-setup')).toBeNull();
  });

  it('shows setup built from the page base URL once selected', () => {
    const { fixture, el } = build(true);
    el.querySelector<HTMLButtonElement>('#api-keys-view-coding-tools')!.click();
    fixture.detectChanges();

    expect(el.querySelector('app-coding-tools-setup')).not.toBeNull();
    expect(el.textContent).not.toContain('Usage Examples');
    // Two bases by wire format, so an Anthropic-format tool never gets /v1/v1.
    expect(
      el.querySelector('[data-testid="gateway-base-url-anthropic"]')!.textContent!.trim(),
    ).toBe('https://ai.example.edu/api');
    expect(el.querySelector('[data-testid="gateway-base-url-openai"]')!.textContent!.trim()).toBe(
      'https://ai.example.edu/api/v1',
    );
    // Claude Code is the first tool; its base URL is the page's base.
    const panel = el.querySelector('#coding-tool-panel')!;
    expect(panel.querySelector('[data-testid="coding-tool-snippet"]')!.textContent).toContain(
      '"ANTHROPIC_BASE_URL": "https://ai.example.edu/api"',
    );
    // The D6, expiry and Haiku notes are on the tab.
    expect(el.textContent).toContain('Use the same key in every tool.');
    expect(el.textContent).toContain('Keys expire after 90 days.');
    expect(el.textContent).toContain('Haiku 5.5');
  });

  it('shows the OpenAI SDK as a live tool, with no "Soon" badge', () => {
    const { fixture, el } = build(true);
    el.querySelector<HTMLButtonElement>('#api-keys-view-coding-tools')!.click();
    fixture.detectChanges();

    const tab = el.querySelector<HTMLButtonElement>('#coding-tool-tab-openai-python')!;
    expect(tab.textContent!.trim()).toBe('OpenAI SDK');
    tab.click();
    fixture.detectChanges();
    const code = el.querySelector(
      '#coding-tool-panel [data-testid="coding-tool-snippet"]',
    )!.textContent!;
    expect(code).toContain('from openai import OpenAI');
    expect(code).toContain('base_url="https://ai.example.edu/api/v1"');
  });

  it('links each example tab to its panel only while that panel is shown', () => {
    const { fixture, el } = build(true);
    const apiTab = el.querySelector('#api-keys-view-api')!;
    const codingTab = el.querySelector<HTMLButtonElement>('#api-keys-view-coding-tools')!;
    expect(apiTab.getAttribute('aria-controls')).toBe('api-keys-panel-api');
    expect(codingTab.getAttribute('aria-controls')).toBeNull();
    const apiPanel = el.querySelector('#api-keys-panel-api')!;
    expect(apiPanel.getAttribute('role')).toBe('tabpanel');
    expect(apiPanel.getAttribute('aria-labelledby')).toBe('api-keys-view-api');

    codingTab.click();
    fixture.detectChanges();
    expect(codingTab.getAttribute('aria-controls')).toBe('api-keys-panel-coding-tools');
    const codingPanel = el.querySelector('#api-keys-panel-coding-tools')!;
    expect(codingPanel.getAttribute('role')).toBe('tabpanel');
    expect(codingPanel.getAttribute('aria-labelledby')).toBe('api-keys-view-coding-tools');
  });

  it('does not call the API examples a tab panel when there is no tablist', () => {
    const { el } = build(false);
    expect(el.querySelector('#api-keys-panel-api')!.getAttribute('role')).toBeNull();
  });

  it('announces a copy to screen readers through one polite live region', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    const { fixture, el } = build(true);
    el.querySelector<HTMLButtonElement>('#api-keys-view-coding-tools')!.click();
    fixture.detectChanges();

    const live = el.querySelectorAll('app-coding-tools-setup [aria-live]');
    expect(live.length).toBe(1);
    expect(live[0].getAttribute('aria-live')).toBe('polite');
    expect(live[0].textContent!.trim()).toBe('');

    el.querySelector<HTMLButtonElement>(
      '[aria-label="Copy Anthropic-format tools base URL"]',
    )!.click();
    await Promise.resolve();
    fixture.detectChanges();
    expect(writeText).toHaveBeenCalledWith('https://ai.example.edu/api');
    expect(live[0].textContent!.trim()).toBe('Copied');
  });
});
