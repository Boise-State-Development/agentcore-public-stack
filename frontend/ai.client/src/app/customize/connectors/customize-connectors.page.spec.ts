import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { signal } from '@angular/core';
import { CustomizeConnectorsPage } from './customize-connectors.page';
import { UserConnectorsService } from '../../settings/connectors/services/user-connectors.service';
import { OAuthConsentService, OAuthCompleteMessage } from '../../services/oauth-consent/oauth-consent.service';
import { UserConnector } from '../../settings/connectors/models/user-connector.model';
import { ToolService, Tool } from '../../services/tool/tool.service';
import { ToastService } from '../../services/toast/toast.service';

/**
 * The page speaks of connectors only, never tools. A connected connector with
 * none of its tools on reads "Connected, turned off" and offers Turn on:
 * connected with every tool off is the case where the agent silently never
 * gets them.
 */

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

const GOOGLE: UserConnector = {
  providerId: 'google',
  displayName: 'Google',
  providerType: 'google',
  iconName: 'heroCloud',
  scopes: [],
};
const CANVAS: UserConnector = { ...GOOGLE, providerId: 'canvas', displayName: 'Canvas', providerType: 'canvas' };

function tool(toolId: string, overrides: Partial<Tool> = {}): Tool {
  return {
    toolId,
    displayName: toolId,
    description: '',
    category: 'productivity',
    icon: null,
    protocol: 'mcp_external',
    status: 'active',
    grantedBy: ['staff'],
    enabledByDefault: false,
    userEnabled: null,
    isEnabled: false,
    requiresOauthProvider: 'google',
    ...overrides,
  } as Tool;
}

describe('CustomizeConnectorsPage', () => {
  let fixture: ComponentFixture<CustomizeConnectorsPage>;
  let tools: ReturnType<typeof signal<Tool[]>>;
  let completion: ReturnType<typeof signal<OAuthCompleteMessage | null>>;
  let connected: Record<string, boolean>;
  let turnOn: ReturnType<typeof vi.fn>;
  let toastSuccess: ReturnType<typeof vi.fn>;

  async function render(initialTools: Tool[]): Promise<HTMLElement> {
    tools = signal(initialTools);
    completion = signal<OAuthCompleteMessage | null>(null);
    turnOn = vi.fn(async () => {
      tools.update((ts) => ts.map((t) => (t.requiresOauthProvider === 'google' ? { ...t, isEnabled: true } : t)));
      return ['gmail', 'calendar'];
    });
    toastSuccess = vi.fn();

    TestBed.configureTestingModule({
      imports: [CustomizeConnectorsPage],
      providers: [
        provideRouter([]),
        {
          provide: UserConnectorsService,
          useValue: {
            connectorsResource: {
              value: signal([GOOGLE, CANVAS]),
              isLoading: () => false,
              error: () => null,
              reload: () => undefined,
            },
            ensureLoaded: () => undefined,
            getStatus: async (id: string) => ({ connected: !!connected[id] }),
          },
        },
        {
          provide: OAuthConsentService,
          useValue: {
            completion,
            acknowledgeCompletion: () => completion.set(null),
            inFlightProviders: signal(new Set<string>()),
          },
        },
        {
          provide: ToolService,
          useValue: { tools, ensureLoaded: async () => undefined, turnOnConnectorTools: turnOn },
        },
        { provide: ToastService, useValue: { success: toastSuccess, error: vi.fn() } },
      ],
    });
    fixture = TestBed.createComponent(CustomizeConnectorsPage);
    fixture.detectChanges();
    await settle();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function rowFor(el: HTMLElement, name: string): HTMLElement {
    const row = Array.from(el.querySelectorAll<HTMLElement>('ul > li')).find(
      (li) => li.querySelector('h3')?.textContent?.trim() === name,
    );
    if (!row) throw new Error(`no row for ${name}`);
    return row;
  }

  function turnOnButton(row: HTMLElement): HTMLButtonElement | undefined {
    return Array.from(row.querySelectorAll<HTMLButtonElement>('button')).find(
      (b) => b.textContent?.trim() === 'Turn on',
    );
  }

  beforeEach(() => {
    connected = {};
  });

  afterEach(() => TestBed.resetTestingModule());

  it('never lists tools', async () => {
    connected = { google: true };
    const el = await render([
      tool('gmail', { displayName: 'Gmail', isEnabled: true }),
      tool('kb_drive', { displayName: 'Campus Drive', alwaysOn: true, isEnabled: true }),
    ]);

    const google = rowFor(el, 'Google');
    expect(google.textContent).toContain('Connected');
    expect(google.textContent).not.toContain('turned off');
    expect(google.textContent).not.toContain('Gmail');
    expect(google.textContent).not.toMatch(/tools? on/);
    expect(google.querySelector('a[href="/customize/tools"]')).toBeNull();
  });

  it('offers Turn on for a connected connector with none of its tools on, and turns them on', async () => {
    connected = { google: true };
    const el = await render([tool('gmail'), tool('calendar')]);

    const google = rowFor(el, 'Google');
    expect(google.textContent).toContain('Connected, turned off');
    expect(turnOnButton(google)?.getAttribute('aria-label')).toBe('Turn on Google');
    turnOnButton(google)?.click();
    await settle();
    fixture.detectChanges();

    expect(turnOn).toHaveBeenCalledWith('google');
    expect(toastSuccess).toHaveBeenCalledWith('Google turned on.');
    expect(turnOnButton(rowFor(el, 'Google'))).toBeUndefined();
    expect(rowFor(el, 'Google').textContent).not.toContain('turned off');
  });

  it('does not offer Turn on before connecting, or once one tool is on', async () => {
    let el = await render([tool('gmail'), tool('calendar')]);
    expect(turnOnButton(rowFor(el, 'Google'))).toBeUndefined();
    TestBed.resetTestingModule();

    connected = { google: true };
    el = await render([tool('gmail', { isEnabled: true }), tool('calendar')]);
    expect(turnOnButton(rowFor(el, 'Google'))).toBeUndefined();
    expect(rowFor(el, 'Google').textContent).not.toContain('turned off');
  });

  it('marks a connector connected without naming the tools connecting turned on', async () => {
    const el = await render([tool('gmail')]);

    completion.set({
      type: 'agentcore-oauth-complete',
      status: 'success',
      providerId: 'google',
      error: null,
      enabledToolIds: ['gmail'],
    });
    // The consent service's reload brings the tool back on.
    tools.set([tool('gmail', { isEnabled: true })]);
    fixture.detectChanges();

    expect(rowFor(el, 'Google').textContent).toContain('Connected');
    expect(rowFor(el, 'Google').textContent).not.toContain('turned off');
    expect(toastSuccess).not.toHaveBeenCalled();
  });
});
