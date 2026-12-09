import { describe, it, expect, beforeEach, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, provideRouter } from '@angular/router';
import { ToastService } from '../../services/toast/toast.service';
import { ManagedModel } from '../manage-models/models/managed-model.model';
import { ManagedModelsService } from '../manage-models/services/managed-models.service';
import { RoleOptionsService } from '../roles/services/role-options.service';
import { AdminTool } from '../tools/models/admin-tool.model';
import { AdminToolService } from '../tools/services/admin-tool.service';
import { BlueprintEditorPage, activeHours, readMark, serverEntries } from './blueprint-editor.page';
import { BlueprintContent, BlueprintDetail, emptyContent } from './models/blueprint.model';
import { PersonalAssistantsAdminService } from './services/personal-assistants-admin.service';
import { expectNamedDialog } from '../../../testing/cdk-dialog';

describe('activeHours', () => {
  it('is a window only when both times are set', () => {
    expect(activeHours('07:00', '22:00')).toEqual({ start: '07:00', end: '22:00' });
    expect(activeHours('07:00', '')).toBeNull();
    expect(activeHours(' ', ' ')).toBeNull();
  });
});

function tool(overrides: Partial<AdminTool>): AdminTool {
  return {
    toolId: 'tool',
    displayName: 'Tool',
    description: '',
    category: 'utility',
    protocol: 'local',
    status: 'active',
    requiresOauthProvider: null,
    forwardAuthToken: false,
    isPublic: false,
    allowedAppRoles: [],
    enabledByDefault: false,
    createdAt: '',
    updatedAt: '',
    createdBy: null,
    updatedBy: null,
    ...overrides,
  };
}

const MAIL = tool({
  toolId: 'mail_server',
  displayName: 'Mail',
  category: 'data',
  protocol: 'mcp_external',
  mcpConfig: {
    serverUrl: 'https://mcp.example.test/mcp',
    transport: 'streamable-http',
    authType: 'none',
    healthCheckEnabled: false,
    healthCheckIntervalSeconds: 300,
    tools: [
      { name: 'get_thread', needsApproval: false, readOnly: true },
      { name: 'send_message', needsApproval: true, writes: true },
      { name: 'create_draft', needsApproval: false, writes: true },
      { name: 'list_labels', needsApproval: false },
    ],
  },
} as Partial<AdminTool>);

const TOOLS: AdminTool[] = [
  MAIL,
  tool({ toolId: 'calendar', displayName: 'Calendar', category: 'data' }),
  tool({ toolId: 'calculator', displayName: 'Calculator' }),
  tool({ toolId: 'fetch_url_content', displayName: 'Fetch URL', category: 'research' }),
];

const MODELS = [
  { modelId: 'us.example.model-a', modelName: 'Model A', providerName: 'Example', enabled: true },
  { modelId: 'us.example.model-off', modelName: 'Model Off', providerName: 'Example', enabled: false },
] as ManagedModel[];

function draft(overrides: Partial<BlueprintContent> = {}): BlueprintContent {
  return {
    ...emptyContent(),
    name: 'Assistant',
    instructions: 'Help.',
    modelId: 'us.example.retired-model',
    // Deliberately unsorted, with a ref the catalog no longer has: a load must not move either.
    tools: {
      required: ['zeta_tool', 'mail_server::get_thread', 'calculator'],
      recommended: ['calendar'],
      forbidden: ['mail_server::send_message', 'fetch_url_content'],
    },
    loopSources: [{ source: 'mail_server', readTool: 'mail_server::get_thread' }],
    schedules: [
      {
        id: 's-0123abcd',
        role: 'brief',
        promptText: 'Brief me.',
        cadence: 'daily',
        hourLocal: 7,
        intervalValue: null,
        intervalUnit: null,
        weekday: null,
        activeHours: null,
        includeHeld: true,
        maxCostPerDay: null,
        actWithoutAsking: ['mail_server/create_draft'],
      },
    ],
    ...overrides,
  };
}

function detailOf(content: BlueprintContent): BlueprintDetail {
  return {
    blueprint: {
      blueprintId: 'bp-aaaaaaaaaaaa',
      name: content.name,
      emoji: '',
      status: 'draft',
      latestVersion: 0,
      roles: [],
      draft: content,
      createdAt: '',
      updatedAt: '',
    },
    issues: [
      { code: 'model_uncataloged', field: 'modelId', message: 'Model has no row.', blocking: true },
      { code: 'loop_read_not_read_only', field: 'loopSources', message: 'Not known to only read.', blocking: true },
    ],
    hasUnpublishedChanges: true,
    versions: [],
    assignments: [],
  };
}

async function render(content: BlueprintContent = draft()) {
  const service = {
    get: vi.fn().mockResolvedValue(detailOf(content)),
    saveDraft: vi.fn((_id: string, saved: BlueprintContent) => Promise.resolve(detailOf(saved))),
  };
  const resourceOf = (value: unknown) => ({ hasValue: () => true, isLoading: () => false, error: () => undefined, value: () => value });
  TestBed.resetTestingModule();
  TestBed.configureTestingModule({
    imports: [BlueprintEditorPage],
    providers: [
      provideRouter([]),
      { provide: ActivatedRoute, useValue: { snapshot: { paramMap: convertToParamMap({ id: 'bp-aaaaaaaaaaaa' }) } } },
      { provide: PersonalAssistantsAdminService, useValue: service },
      { provide: AdminToolService, useValue: { toolsResource: resourceOf({ tools: TOOLS }), getTools: () => TOOLS } },
      { provide: ManagedModelsService, useValue: { modelsResource: resourceOf({ models: MODELS }), getManagedModels: () => MODELS } },
      { provide: RoleOptionsService, useValue: { getRoles: () => [] } },
      { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
    ],
  });
  const fixture = TestBed.createComponent(BlueprintEditorPage);
  fixture.detectChanges();
  await fixture.whenStable();
  fixture.detectChanges();
  const el = fixture.nativeElement as HTMLElement;
  const save = async (): Promise<BlueprintContent> => {
    (el.querySelector('button[type="submit"]') as HTMLButtonElement).click();
    await fixture.whenStable();
    return service.saveDraft.mock.calls.at(-1)![1];
  };
  return { fixture, el, service, save };
}

function chipLabels(el: HTMLElement, list: string): string[] {
  return [...el.querySelectorAll(`#pa-list-${list} li`)].map((li) => li.querySelector('span')!.textContent!.trim());
}

function button(el: HTMLElement, text: string): HTMLButtonElement {
  return [...el.querySelectorAll('button')].find((b) => b.textContent!.trim() === text) as HTMLButtonElement;
}

/** Opens a list's picker dialog from its card's button; resolves to the CDK container. */
async function openList(el: HTMLElement, fixture: { detectChanges(): void }, list: string): Promise<HTMLElement> {
  (el.querySelector(`#pa-choose-${list}`) as HTMLButtonElement).click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  fixture.detectChanges();
  const containers = document.querySelectorAll<HTMLElement>('.cdk-dialog-container');
  return containers[containers.length - 1];
}

function pickerRow(container: HTMLElement, name: string): HTMLElement {
  return [...container.querySelectorAll<HTMLElement>('app-tool-selector li')].find(
    (li) => li.querySelector('[id$="-name"]')?.textContent?.trim() === name,
  )!;
}

async function closeWith(container: HTMLElement, fixture: { detectChanges(): void; whenStable(): Promise<unknown> }, text: string) {
  button(container, text).click();
  await fixture.whenStable();
  fixture.detectChanges();
}

describe('BlueprintEditorPage', () => {
  beforeEach(() => vi.clearAllMocks());

  it('saves an untouched draft exactly as it loaded: refs, order and every other field', async () => {
    const { save } = await render();
    expect(await save()).toEqual(draft());
  });

  it('keeps a model the catalog no longer has, selected and marked missing', async () => {
    const { el } = await render();
    const select = el.querySelector('#pa-model') as HTMLSelectElement;
    expect(select.value).toBe('us.example.retired-model');
    expect(select.selectedOptions[0].textContent).toContain('(not in the catalog)');
    expect(el.textContent).toContain('isn\'t in the model catalog');
    expect(el.querySelector('#pa-model')!.parentElement!.textContent).toContain('Model has no row.');
    // Only enabled catalog models are offered.
    const offered = [...select.querySelectorAll('optgroup option')].map((o) => o.textContent!.trim());
    expect(offered).toEqual(['Model A']);
  });

  it('shows each list as chips by catalog name, and a remove drops only that ref', async () => {
    const { el, fixture, save } = await render();
    expect(chipLabels(el, 'required')).toEqual(['zeta_tool · not in the catalog', 'Mail › get_thread', 'Calculator']);
    expect(chipLabels(el, 'forbidden')).toEqual(['Mail › send_message', 'Fetch URL']);

    (el.querySelector('button[aria-label="Remove Calculator from Required"]') as HTMLButtonElement).click();
    fixture.detectChanges();
    expect((await save()).tools.required).toEqual(['zeta_tool', 'mail_server::get_thread']);
  });

  it('groups two or more tools of one server under its name, and removes the group at once', async () => {
    const { el, fixture, save } = await render();
    const dialog = await openList(el, fixture, 'recommended');
    (pickerRow(dialog, 'Mail').querySelector('input') as HTMLInputElement).click();
    fixture.detectChanges();
    await closeWith(dialog, fixture, 'Done');

    // The server's tools no other list holds, in the catalog's order.
    expect((await save()).tools.recommended).toEqual(['calendar', 'mail_server::create_draft', 'mail_server::list_labels']);
    const group = el.querySelectorAll('#pa-list-recommended > ul > li')[1];
    expect(group.textContent).toContain('Mail');
    expect(group.textContent).toContain('· 2 tools');
    expect([...group.querySelectorAll('li > span')].map((s) => s.textContent!.trim())).toEqual(['create_draft', 'list_labels']);
    expect(group.querySelector('button[aria-label="Remove Mail › list_labels from Recommended"]')).not.toBeNull();
    // A small group starts open, and its toggle closes it.
    const tools = group.querySelector('ul') as HTMLUListElement;
    const toggle = group.querySelector('button[aria-expanded]') as HTMLButtonElement;
    expect(tools.hidden).toBe(false);
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    toggle.click();
    fixture.detectChanges();
    expect(tools.hidden).toBe(true);
    expect(toggle.getAttribute('aria-expanded')).toBe('false');

    (group.querySelector('button[aria-label="Remove all 2 Mail tools from Recommended"]') as HTMLButtonElement).click();
    fixture.detectChanges();
    expect((await save()).tools.recommended).toEqual(['calendar']);
  });

  it('keeps a tool out of a second list', async () => {
    const { el, fixture } = await render();
    const dialog = await openList(el, fixture, 'forbidden');
    expect(pickerRow(dialog, 'Calculator').textContent).toContain('In Required');
    expect((pickerRow(dialog, 'Calculator').querySelector('input') as HTMLInputElement).disabled).toBe(true);
    expect(pickerRow(dialog, 'Mail').textContent).toContain('Some of its tools are in Required');
    await closeWith(dialog, fixture, 'Cancel');
  });

  it('opens each list in its own named dialog, focused on search, and returns focus to its button', async () => {
    const { el, fixture } = await render();
    const opener = el.querySelector('#pa-choose-required') as HTMLButtonElement;
    opener.focus();
    const dialog = await openList(el, fixture, 'required');
    expectNamedDialog(dialog, { name: 'Choose required tools' });
    expect(document.activeElement?.getAttribute('type')).toBe('search');
    expect(dialog.contains(document.activeElement)).toBe(true);
    await closeWith(dialog, fixture, 'Cancel');
    expect(document.activeElement).toBe(opener);
  });

  it('applies ticks only on Done; Cancel drops them and an unchanged Done writes nothing', async () => {
    const { el, fixture, save, service } = await render();
    let dialog = await openList(el, fixture, 'required');
    (pickerRow(dialog, 'Calculator').querySelector('input') as HTMLInputElement).click();
    fixture.detectChanges();
    expect(dialog.textContent).toContain('2 entries');
    await closeWith(dialog, fixture, 'Cancel');
    expect(chipLabels(el, 'required')).toContain('Calculator');

    dialog = await openList(el, fixture, 'required');
    await closeWith(dialog, fixture, 'Done');
    // Nothing changed, so the form is still clean and saves exactly what loaded.
    expect(await save()).toEqual(draft());
    expect(service.saveDraft).toHaveBeenCalledTimes(1);
  });

  it('shows a loop check with its catalog mark and its finding, and adds one by source and call', async () => {
    const { el, fixture, save } = await render();
    expect(el.textContent).toContain('Mail › get_thread');
    expect(el.textContent).toContain('Marked read-only');
    expect(el.textContent).toContain('Not known to only read.');

    const picker = el.querySelector('app-blueprint-call-picker')!;
    const source = picker.querySelector('select') as HTMLSelectElement;
    // A source that already has a loop check can't take a second.
    expect((source.querySelector('option[value="mail_server"]') as HTMLOptionElement).disabled).toBe(true);
    source.value = 'calendar';
    source.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    (picker.querySelector('button[aria-label="Add loop check"]') as HTMLButtonElement).click();
    fixture.detectChanges();
    expect((await save()).loopSources).toEqual([
      { source: 'mail_server', readTool: 'mail_server::get_thread' },
      { source: 'calendar', readTool: 'calendar' },
    ]);
  });

  it('adds a schedule action as {catalogId}/{toolName}', async () => {
    const { el, fixture, save } = await render();
    const picker = el.querySelectorAll('app-blueprint-call-picker')[1];
    const [source] = [...picker.querySelectorAll('select')] as HTMLSelectElement[];
    source.value = 'mail_server';
    source.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    const call = picker.querySelectorAll('select')[1] as HTMLSelectElement;
    // Writes first: those are the calls a watch run would otherwise ask about.
    expect(call.querySelector('optgroup')!.getAttribute('label')).toBe('Writes');
    call.value = 'send_message';
    call.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    (picker.querySelector('button[aria-label="Add an action to schedule 1"]') as HTMLButtonElement).click();
    fixture.detectChanges();
    expect((await save()).schedules[0].actWithoutAsking).toEqual(['mail_server/create_draft', 'mail_server/send_message']);
  });
});

describe('serverEntries', () => {
  it('reads an MCP server’s list and calls a built-in null', () => {
    expect(serverEntries(MAIL)!.map((e) => e.name)).toContain('get_thread');
    expect(serverEntries(TOOLS[1])).toBeNull();
    expect(serverEntries(undefined)).toBeNull();
  });
});

describe('readMark', () => {
  it('reports only the catalog’s own marks', () => {
    expect(readMark({ name: 'a', needsApproval: false, readOnly: true })).toBe('read-only');
    expect(readMark({ name: 'b', needsApproval: false, writes: true })).toBe('writes');
    expect(readMark({ name: 'c', needsApproval: false })).toBe('unmarked');
  });
});
