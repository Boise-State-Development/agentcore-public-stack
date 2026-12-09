import { describe, expect, it, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { Component, signal } from '@angular/core';
import { ConnectorStatusService } from '../../settings/connectors/services/connector-status.service';
import { UserConnectorsService } from '../../settings/connectors/services/user-connectors.service';
import { SourceOption } from '../personal-assistant.models';
import { AssistantSourcesPickerComponent } from './assistant-sources-picker.component';

function server(overrides: Partial<SourceOption> = {}): SourceOption {
  return {
    toolId: 'issues',
    displayName: 'Issues',
    description: '',
    category: 'code',
    required: false,
    recommended: false,
    selected: false,
    wholeServer: true,
    serverTools: [
      { name: 'read', ref: 'issues::read', description: '', required: false, recommended: true, selected: false },
      { name: 'write', ref: 'issues::write', description: '', required: false, recommended: false, selected: false },
    ],
    ...overrides,
  };
}

@Component({
  imports: [AssistantSourcesPickerComponent],
  template: `<app-assistant-sources-picker [options]="options()" [(picks)]="picks" />`,
})
class HostComponent {
  readonly options = signal<SourceOption[]>([server()]);
  readonly picks = signal<Set<string>>(new Set());
}

function render(options: SourceOption[], picks: string[]) {
  TestBed.configureTestingModule({
    imports: [HostComponent],
    providers: [
      { provide: ConnectorStatusService, useValue: { stateFor: () => 'unknown', ensure: vi.fn() } },
      { provide: UserConnectorsService, useValue: { ensureLoaded: vi.fn() } },
    ],
  });
  const fixture = TestBed.createComponent(HostComponent);
  fixture.componentInstance.options.set(options);
  fixture.componentInstance.picks.set(new Set(picks));
  fixture.detectChanges();
  return fixture;
}

function box(fixture: { nativeElement: HTMLElement }, id: string): HTMLInputElement | null {
  return fixture.nativeElement.querySelector(`[id="src-${id}"]`);
}

describe('AssistantSourcesPickerComponent', () => {
  it('shows a whole server’s tool that is picked by itself, so the pick is never hidden', () => {
    const fixture = render([server()], ['issues::read']);

    expect(box(fixture, 'issues')?.checked).toBe(false);
    expect(box(fixture, 'issues::read')?.checked).toBe(true);
    expect(box(fixture, 'issues::write')?.checked).toBe(false);
  });

  it('keeps a whole server’s tools folded until the user opens them', () => {
    const fixture = render([server()], []);
    expect(box(fixture, 'issues::read')).toBeNull();

    const open = [...fixture.nativeElement.querySelectorAll('button')].find(b =>
      b.textContent?.includes('Choose its tools one by one'),
    ) as HTMLButtonElement;
    expect(open.getAttribute('aria-expanded')).toBe('false');
    open.click();
    fixture.detectChanges();

    box(fixture, 'issues::write')?.click();
    fixture.detectChanges();
    expect([...fixture.componentInstance.picks()]).toEqual(['issues::write']);
  });

  it('folds the tools away once the whole server is ticked', () => {
    const fixture = render([server()], ['issues', 'issues::read']);

    expect(box(fixture, 'issues')?.checked).toBe(true);
    expect(box(fixture, 'issues::read')).toBeNull();
  });

  it('lists a narrowed server tool by tool, with no whole-server box', () => {
    const fixture = render([server({ wholeServer: false })], []);

    expect(box(fixture, 'issues')).toBeNull();
    expect(box(fixture, 'issues::read')).not.toBeNull();
    expect(fixture.nativeElement.textContent).toContain('Choose its tools one by one.');
  });

  it('cuts a long tool description to its first sentence', () => {
    const option = server({ wholeServer: false });
    option.serverTools[0] = {
      ...option.serverTools[0],
      description: 'Reads one issue. Use it when you know the number.\n\nReturns the body and labels.',
    };
    const fixture = render([option], []);

    const label = fixture.nativeElement.querySelector('label[for="src-issues::read"]') as HTMLElement;
    expect(label.textContent).toContain('Reads one issue.');
    expect(label.textContent).not.toContain('Use it when');
  });

  it('locks a required source ticked', () => {
    const fixture = render([server({ toolId: 'calc', required: true, serverTools: [] })], []);

    const calc = box(fixture, 'calc');
    expect(calc?.checked).toBe(true);
    expect(calc?.disabled).toBe(true);
    expect(fixture.nativeElement.textContent).toContain('Always on');
  });
});
