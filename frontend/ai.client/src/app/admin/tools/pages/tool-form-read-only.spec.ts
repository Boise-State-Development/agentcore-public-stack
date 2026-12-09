import { afterEach, describe, expect, it, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { FormGroup } from '@angular/forms';
import { provideRouter } from '@angular/router';
import { MCPToolEntry } from '../models/admin-tool.model';
import { AdminToolService } from '../services/admin-tool.service';
import { ConnectorsService } from '../../connectors/services/connectors.service';
import { ToolFormPage, toolEntryOf } from './tool-form.page';

describe('toolEntryOf', () => {
  it('sends a read-only marker the admin ticked', () => {
    expect(toolEntryOf({ name: ' list_messages ', readOnly: true })).toEqual({
      name: 'list_messages',
      needsApproval: false,
      alwaysOn: false,
      readOnly: true,
      writes: false,
      description: null,
    });
  });

  it('keeps a write marker through a save', () => {
    expect(toolEntryOf({ name: 'send_message', writes: true }).writes).toBe(true);
  });

  it('never sends a tool as both read-only and a write', () => {
    const entry = toolEntryOf({ name: 'send_message', writes: true, readOnly: true });
    expect(entry.writes).toBe(true);
    expect(entry.readOnly).toBe(false);
  });
});

describe('ToolFormPage — Read-only on a tool marked as a write', () => {
  afterEach(() => TestBed.resetTestingModule());

  function row(entry: MCPToolEntry): FormGroup {
    TestBed.configureTestingModule({
      imports: [ToolFormPage],
      providers: [
        provideRouter([]),
        { provide: AdminToolService, useValue: { fetchTool: vi.fn(), discoverMCPTools: vi.fn() } },
        { provide: ConnectorsService, useValue: { getEnabledConnectors: () => [] } },
      ],
    });
    const cmp = TestBed.createComponent(ToolFormPage).componentInstance as unknown as {
      buildMcpToolRow(entry: MCPToolEntry): FormGroup;
    };
    return cmp.buildMcpToolRow(entry);
  }

  it('offers Read-only disabled and unticked, and keeps the write', () => {
    const built = row({ name: 'send_message', needsApproval: false, writes: true, readOnly: true });
    expect(built.get('readOnly')?.disabled).toBe(true);
    expect(built.get('readOnly')?.value).toBe(false);
    expect(toolEntryOf(built.getRawValue())).toMatchObject({ writes: true, readOnly: false });
  });

  it('offers Read-only on any other row', () => {
    const built = row({ name: 'get_message', needsApproval: false, readOnly: true });
    expect(built.get('readOnly')?.enabled).toBe(true);
    expect(toolEntryOf(built.getRawValue()).readOnly).toBe(true);
  });
});
