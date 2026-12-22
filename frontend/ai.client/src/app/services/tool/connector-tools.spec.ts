import { describe, it, expect, afterEach, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideHttpClient } from '@angular/common/http';
import { signal } from '@angular/core';
import { ToolService, Tool } from './tool.service';
import { ConfigService } from '../config.service';
import {
  connectorTurnOnPreferences,
  isOnByUser,
  summarizeConnectorTools,
  toolsForConnector,
} from './connector-tools';

/**
 * A connector's tools, and turning them on. The rule must match the
 * backend's (`ToolCatalogService.enable_connector_tools`): turn on only when
 * none of the connector's tools are on by the user's choice, skipping pinned
 * and retiring ones.
 */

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

describe('connector tools', () => {
  it('lists only the tools that need the connector', () => {
    const tools = [tool('gmail'), tool('canvas', { requiresOauthProvider: 'canvas' }), tool('web', { requiresOauthProvider: null })];
    expect(toolsForConnector(tools, 'google').map((t) => t.toolId)).toEqual(['gmail']);
  });

  describe('isOnByUser', () => {
    it('ignores a pinned tool and a pinned sub-tool', () => {
      expect(isOnByUser(tool('kb', { alwaysOn: true, isEnabled: true }))).toBe(false);
      const drive = tool('drive', {
        isEnabled: true,
        serverTools: [
          { name: 'search', enabled: true, alwaysOn: true },
          { name: 'upload', enabled: false },
        ],
      });
      expect(isOnByUser(drive)).toBe(false);
    });

    it('counts one sub-tool the user has on', () => {
      const drive = tool('drive', {
        isEnabled: true,
        serverTools: [
          { name: 'search', enabled: true },
          { name: 'upload', enabled: false },
        ],
      });
      expect(isOnByUser(drive)).toBe(true);
    });
  });

  describe('summarizeConnectorTools', () => {
    it('counts what is on and offers Turn on when the user has none on', () => {
      const summary = summarizeConnectorTools([tool('gmail'), tool('kb', { alwaysOn: true, isEnabled: true })]);
      expect(summary.onCount).toBe(1);
      expect(summary.canTurnOn).toBe(true);
      expect(summary.tools.find((t) => t.toolId === 'kb')?.alwaysOn).toBe(true);
    });

    it('does not offer Turn on once one is on', () => {
      expect(summarizeConnectorTools([tool('gmail'), tool('calendar', { isEnabled: true })]).canTurnOn).toBe(false);
    });

    it('does not offer Turn on when only pinned or retiring tools are left', () => {
      const summary = summarizeConnectorTools([
        tool('kb', { alwaysOn: true, isEnabled: true }),
        tool('old', { status: 'deprecated' }),
      ]);
      expect(summary.canTurnOn).toBe(false);
    });
  });

  describe('connectorTurnOnPreferences', () => {
    it('turns on every tool but pinned and retiring ones, with each unpinned sub-tool', () => {
      const prefs = connectorTurnOnPreferences([
        tool('gmail'),
        tool('kb', { alwaysOn: true, isEnabled: true }),
        tool('old', { status: 'deprecated' }),
        tool('drive', {
          serverTools: [
            { name: 'search', enabled: true, alwaysOn: true },
            { name: 'upload', enabled: false },
          ],
        }),
      ]);
      expect(prefs).toEqual({ gmail: true, drive: true, 'drive::upload': true });
    });

    it('writes nothing when the user already has one on', () => {
      expect(connectorTurnOnPreferences([tool('gmail'), tool('calendar', { isEnabled: true })])).toEqual({});
    });
  });
});

describe('ToolService.turnOnConnectorTools', () => {
  let httpMock: HttpTestingController;

  async function setup(tools: Tool[]): Promise<ToolService> {
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        ToolService,
        { provide: ConfigService, useValue: { appApiUrl: signal('http://localhost:8000') } },
      ],
    });
    const service = TestBed.inject(ToolService);
    httpMock = TestBed.inject(HttpTestingController);
    await vi.waitFor(() => {
      httpMock.expectOne('http://localhost:8000/tools/').flush({ tools, categories: [], appRolesApplied: [] });
    });
    return service;
  }

  afterEach(() => {
    TestBed.resetTestingModule();
  });

  it('saves in one write, then re-reads the list the next turn sends from', async () => {
    const service = await setup([tool('gmail'), tool('calendar'), tool('web', { requiresOauthProvider: null })]);

    const done = service.turnOnConnectorTools('google');

    await vi.waitFor(() => {
      const put = httpMock.expectOne('http://localhost:8000/tools/preferences');
      expect(put.request.method).toBe('PUT');
      expect(put.request.body).toEqual({ preferences: { gmail: true, calendar: true } });
      put.flush({ message: 'ok' });
    });
    await vi.waitFor(() => {
      httpMock.expectOne('http://localhost:8000/tools/').flush({
        tools: [tool('gmail', { isEnabled: true }), tool('calendar', { isEnabled: true })],
        categories: [],
        appRolesApplied: [],
      });
    });

    expect(await done).toEqual(['gmail', 'calendar']);
    expect(service.enabledToolIds()).toEqual(['gmail', 'calendar']);
  });

  it('writes nothing when one is already on', async () => {
    const service = await setup([tool('gmail'), tool('calendar', { isEnabled: true })]);

    expect(await service.turnOnConnectorTools('google')).toEqual([]);
    httpMock.expectNone('http://localhost:8000/tools/preferences');
  });
});
