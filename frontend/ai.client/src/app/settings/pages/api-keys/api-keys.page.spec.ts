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
    expect(el.querySelector('[data-testid="gateway-base-url"]')!.textContent!.trim()).toBe(
      'https://ai.example.edu/api/v1',
    );
    // Claude Code is the first tool; its base URL is the page's base.
    expect(el.querySelector('[data-testid="coding-tool-snippet"]')!.textContent).toContain(
      'export ANTHROPIC_BASE_URL="https://ai.example.edu/api"',
    );
    // The D6, expiry and Haiku notes are on the tab.
    expect(el.textContent).toContain('Use the same key in every tool.');
    expect(el.textContent).toContain('Keys expire after 90 days.');
    expect(el.textContent).toContain('Haiku 5.5');
  });

  it('marks the OpenAI SDK coming soon', () => {
    const { fixture, el } = build(true);
    el.querySelector<HTMLButtonElement>('#api-keys-view-coding-tools')!.click();
    fixture.detectChanges();
    expect(el.querySelector('[data-testid="coming-soon"]')).toBeNull();

    el.querySelector<HTMLButtonElement>('#coding-tool-tab-openai-python')!.click();
    fixture.detectChanges();
    expect(el.querySelector('[data-testid="coming-soon"]')).not.toBeNull();
    expect(el.querySelector('[data-testid="coding-tool-snippet"]')!.textContent).toContain(
      'base_url="https://ai.example.edu/api/v1"',
    );
  });
});
