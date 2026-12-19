import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { of } from 'rxjs';
import { ApiKeysPage } from './api-keys.page';
import { ApiKey, ApiKeyService } from './api-key.service';
import { ConfigService } from '../../../services/config.service';
import { ModelService } from '../../../session/services/model/model.service';
import { ToastService } from '../../../services/toast/toast.service';
import { FEATURES } from '../../../services/features';
import { environment } from '../../../../environments/environment';

const DAY = 24 * 60 * 60 * 1000;

function keyExpiringIn(days: number, lastUsed: string | null = null): ApiKey {
  const expires = Date.now() + days * DAY;
  return {
    key_id: 'k1',
    name: 'laptop',
    created_at: new Date(expires - 90 * DAY).toISOString(),
    expires_at: new Date(expires).toISOString(),
    last_used_at: lastUsed,
  };
}

describe('ApiKeysPage', () => {
  function build(apiKeyGateway: boolean, key: ApiKey | null = null) {
    TestBed.resetTestingModule();
    const getKey = vi.fn(() => of(key));
    const toast = { success: vi.fn(), error: vi.fn(), info: vi.fn() };
    TestBed.configureTestingModule({
      providers: [
        { provide: ApiKeyService, useValue: { getKey } },
        { provide: ConfigService, useValue: { appApiUrl: signal('https://ai.example.edu/api') } },
        {
          provide: ModelService,
          useValue: { availableModels: signal([]), modelsLoading: signal(false) },
        },
        { provide: ToastService, useValue: toast },
        { provide: FEATURES, useValue: { ...environment.features, apiKeyGateway } },
      ],
    });
    const fixture = TestBed.createComponent(ApiKeysPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const openTab = (id: string) => {
      el.querySelector<HTMLButtonElement>(`#api-keys-view-${id}`)!.click();
      fixture.detectChanges();
    };
    return { fixture, el, openTab, getKey, toast };
  }

  afterEach(() => TestBed.resetTestingModule());

  describe('key card', () => {
    it('invites a first key when there is none', () => {
      const { el } = build(true);
      expect(el.querySelector('[data-testid="api-key-empty"]')).not.toBeNull();
      expect(el.querySelector('[data-testid="api-key-create"]')!.textContent).toContain(
        'Create API key',
      );
    });

    it('shows an active key with its days left', () => {
      const { el } = build(true, keyExpiringIn(60));
      expect(el.querySelector('[data-testid="api-key-name"]')!.textContent).toContain('laptop');
      expect(el.querySelector('[data-testid="api-key-status"]')!.textContent).toContain('Active');
      expect(el.querySelector('[data-testid="api-key-days-left"]')!.textContent).toContain(
        '60 of 90 days left',
      );
      expect(el.querySelector('[role="progressbar"]')!.getAttribute('aria-valuenow')).toBe('60');
    });

    it('asks for a rotation in the last two weeks', () => {
      const { el } = build(true, keyExpiringIn(9));
      expect(el.querySelector('[data-testid="api-key-status"]')!.textContent).toContain(
        'Expires in 9 days',
      );
      expect(el.textContent).toContain('stops working');
      expect(el.querySelector('[data-testid="api-key-rotate"]')!.textContent).toContain(
        'Rotate key',
      );
    });

    it('offers a new key once the old one has expired', () => {
      const { el } = build(true, keyExpiringIn(-2));
      expect(el.querySelector('[data-testid="api-key-status"]')!.textContent).toContain('Expired');
      expect(el.querySelector('[data-testid="api-key-rotate"]')!.textContent).toContain(
        'Create new key',
      );
    });
  });

  describe('tabs', () => {
    it('hides Coding tools while the gateway flag is off', () => {
      const { el } = build(false);
      expect(el.querySelector('#api-keys-view-coding-tools')).toBeNull();
      expect(el.querySelector('app-coding-tools-setup')).toBeNull();
      expect(el.querySelector('#api-keys-view-api')).not.toBeNull();
      expect(el.querySelector('[data-testid="choose-coding-tools"]')).toBeNull();
    });

    it('opens on Get started for someone without a working key', () => {
      const { el } = build(true);
      expect(el.querySelector('#api-keys-view-start')!.getAttribute('aria-selected')).toBe('true');
      expect(el.querySelector('#api-keys-panel-start')!.getAttribute('role')).toBe('tabpanel');
      expect(el.querySelector('[data-testid="get-started-steps"]')).not.toBeNull();
    });

    it('opens on Coding tools for someone whose key already works', () => {
      const { el } = build(true, keyExpiringIn(60, new Date().toISOString()));
      expect(el.querySelector('#api-keys-view-coding-tools')!.getAttribute('aria-selected')).toBe(
        'true',
      );
      expect(el.querySelector('app-coding-tools-setup')).not.toBeNull();
    });

    it('links each tab to its panel only while that panel is shown', () => {
      const { el, openTab } = build(true);
      const apiTab = el.querySelector('#api-keys-view-api')!;
      expect(apiTab.getAttribute('aria-controls')).toBeNull();
      openTab('api');
      expect(apiTab.getAttribute('aria-controls')).toBe('api-keys-panel-api');
      const panel = el.querySelector('#api-keys-panel-api')!;
      expect(panel.getAttribute('role')).toBe('tabpanel');
      expect(panel.getAttribute('aria-labelledby')).toBe('api-keys-view-api');
    });

    it('moves between tabs with the arrow keys', () => {
      const { fixture, el } = build(true);
      const list = el.querySelector<HTMLElement>('[aria-label="API key guides"]')!;
      list.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
      fixture.detectChanges();
      expect(el.querySelector('#api-keys-view-coding-tools')!.getAttribute('aria-selected')).toBe(
        'true',
      );
      list.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));
      fixture.detectChanges();
      expect(el.querySelector('#api-keys-view-api')!.getAttribute('aria-selected')).toBe('true');
    });

    it('jumps from a Get started choice to its tab', () => {
      const { fixture, el } = build(true);
      el.querySelector<HTMLButtonElement>('[data-testid="choose-api"]')!.click();
      fixture.detectChanges();
      expect(el.textContent).toContain('Usage Examples');
    });
  });

  describe('first request', () => {
    it('ticks itself off and celebrates when a request arrives', () => {
      const unused = keyExpiringIn(60);
      const { fixture, el, getKey, toast } = build(true, unused);
      expect(el.querySelector('[data-testid="first-request-step"]')!.textContent).toContain(
        'Check now',
      );

      getKey.mockReturnValue(of({ ...unused, last_used_at: new Date().toISOString() }));
      window.dispatchEvent(new Event('focus'));
      fixture.detectChanges();

      expect(toast.success).toHaveBeenCalledWith('Your key works', 'We saw its first request.');
      expect(el.querySelector('[data-testid="first-request-step"]')!.textContent).toContain(
        'Your key works',
      );
    });

    it('does not re-check on focus once the key has been used', () => {
      const { getKey } = build(true, keyExpiringIn(60, new Date().toISOString()));
      getKey.mockClear();
      window.dispatchEvent(new Event('focus'));
      expect(getKey).not.toHaveBeenCalled();
    });
  });

  describe('API examples', () => {
    it('builds the request from the page base URL', () => {
      const { el, openTab } = build(false);
      openTab('api');
      expect(el.querySelector('[data-testid="api-code-example"]')!.textContent).toContain(
        'https://ai.example.edu/api/chat/api-converse',
      );
    });

    it('switches language from its own tabs', () => {
      const { fixture, el, openTab } = build(false);
      openTab('api');
      el.querySelector<HTMLButtonElement>('#api-lang-python')!.click();
      fixture.detectChanges();
      expect(el.querySelector('#api-lang-python')!.getAttribute('aria-selected')).toBe('true');
      expect(el.querySelector('[data-testid="api-code-example"]')!.textContent).toContain(
        'import',
      );
    });
  });

  describe('Coding tools tab', () => {
    it('shows setup built from the page base URL', () => {
      const { el, openTab } = build(true);
      openTab('coding-tools');

      // Two bases by wire format, so an Anthropic-format tool never gets /v1/v1.
      expect(
        el.querySelector('[data-testid="gateway-base-url-anthropic"]')!.textContent!.trim(),
      ).toBe('https://ai.example.edu/api');
      expect(
        el.querySelector('[data-testid="gateway-base-url-openai"]')!.textContent!.trim(),
      ).toBe('https://ai.example.edu/api/v1');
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
      const { fixture, el, openTab } = build(true);
      openTab('coding-tools');

      const tab = el.querySelector<HTMLButtonElement>('#coding-tool-tab-openai-python')!;
      expect(tab.querySelector('[data-testid="coding-tool-label"]')!.textContent!.trim()).toBe(
        'OpenAI SDK',
      );
      expect(tab.textContent).not.toContain('Soon');
      tab.click();
      fixture.detectChanges();
      const code = el.querySelector(
        '#coding-tool-panel [data-testid="coding-tool-snippet"]',
      )!.textContent!;
      expect(code).toContain('from openai import OpenAI');
      expect(code).toContain('base_url="https://ai.example.edu/api/v1"');
    });

    it('announces a copy to screen readers through one polite live region', async () => {
      const writeText = vi.fn().mockResolvedValue(undefined);
      Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
      const { fixture, el, openTab } = build(true);
      openTab('coding-tools');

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
});
