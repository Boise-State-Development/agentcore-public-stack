import { ComponentRef } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ConfigService } from '../../../services/config.service';
import { AgentSpendResponse, AgentSpendRow } from '../models';
import { AgentsTabComponent } from './agents-tab.component';
import { dailyPoints, sortRows } from './agent-spend.util';

vi.mock('chart.js/auto', () => ({
  Chart: class {
    destroy(): void {}
  },
}));

function row(overrides: Partial<AgentSpendRow>): AgentSpendRow {
  return {
    kind: 'agent',
    agentId: 'a1',
    name: 'Rubric Builder',
    ownerName: 'Owner One',
    agents: 1,
    turns: 40,
    calls: 80,
    cost: 4,
    wastedUsd: 0.3,
    costShare: 0.4,
    kpis: {
      costPerTurn: { value: 0.1, n: 40 },
      wastePerTurn: { value: 0.0075, n: 40 },
      toolErrorRate: { value: 0.1, n: 40 },
    },
    daily: [{ date: '2026-11-02', cost: 4, turns: 40 }],
    ...overrides,
  };
}

const none = { value: null, n: 0 };
const small = row({
  agentId: 'a2',
  name: 'Course Planner',
  cost: 1,
  wastedUsd: 0,
  turns: 2,
  costShare: 0.1,
  kpis: { costPerTurn: { value: 0.5, n: 2 }, wastePerTurn: { value: 0, n: 2 }, toolErrorRate: { value: null, n: 2 } },
});
const hidden = row({ kind: 'hidden', agentId: null, name: null, ownerName: null, agents: 3, cost: 2, costShare: 0.2 });
const deleted = row({ kind: 'deleted', agentId: null, name: null, ownerName: null, agents: 1200, cost: 9 });
const noAgent = row({
  kind: 'no_agent',
  agentId: null,
  name: null,
  ownerName: null,
  agents: 0,
  cost: 3,
  wastedUsd: 1.25,
  costShare: 0.3,
  kpis: { costPerTurn: none, wastePerTurn: none, toolErrorRate: none },
  daily: [{ date: '2026-11-04', cost: 3, turns: 9 }],
});

function response(overrides: Partial<AgentSpendResponse> = {}): AgentSpendResponse {
  return { period: '2026-11', totalCost: 10, namesResolved: true, rows: [row({}), small, hidden, noAgent], ...overrides };
}

describe('AgentsTabComponent', () => {
  let fixture: ComponentFixture<AgentsTabComponent>;
  let ref: ComponentRef<AgentsTabComponent>;
  let http: HttpTestingController;
  let el: HTMLElement;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: ConfigService, useValue: { appApiUrl: () => '/api' } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(AgentsTabComponent);
    ref = fixture.componentRef;
    el = fixture.nativeElement;
    ref.setInput('period', '2026-11');
    fixture.detectChanges();
  });

  afterEach(() => http.verify());

  async function answer(period: string, body: AgentSpendResponse): Promise<void> {
    http.expectOne(`/api/admin/costs/agents?period=${period}`).flush(body);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  const names = () => [...el.querySelectorAll('tbody th button span.block:first-child')].map(n => n.textContent?.trim());
  const button = (text: string) =>
    [...el.querySelectorAll('button')].find(b => b.textContent?.includes(text)) as HTMLButtonElement;

  it('announces the first load, then lists Agents with the grouped rows after them', async () => {
    expect(el.querySelector('[role="status"]')?.textContent).toContain('Loading cost by Agent');
    await answer('2026-11', response());
    expect(names()).toEqual(['Rubric Builder', 'Course Planner', 'Projects and personal assistants', 'No Agent']);
    expect(el.textContent).toContain('$10.00 of model usage');
    expect(el.textContent).toContain('Owner One');
  });

  it('describes waste as including expected re-writes', async () => {
    await answer('2026-11', response());
    expect(el.textContent).toContain('It includes expected cases, such as switching models.');
  });

  it('keeps deleted Agents in one row under the Agents, however much they cost', async () => {
    await answer('2026-11', response({ rows: [row({}), small, deleted, hidden, noAgent] }));
    expect(names()).toEqual(['Rubric Builder', 'Course Planner', 'Deleted Agents', 'Projects and personal assistants', 'No Agent']);
    expect(button('Deleted Agents').textContent).toContain('1,200 in total');
  });

  it('shows a dash, never zero, where there is no figure, and the waste in dollars all the same', async () => {
    await answer('2026-11', response());
    const cells = [...(el.querySelectorAll('tbody tr')[3] as HTMLElement).querySelectorAll('td')].map(c => c.textContent?.trim());
    expect(cells).toEqual(['40', '$3.00', '—', '$1.25', '—', '—', '30.0%']);
  });

  it('sorts by a column and says so, keeping the grouped rows last', async () => {
    await answer('2026-11', response());
    button('Cost / turn').click();
    fixture.detectChanges();
    expect(names()).toEqual(['Course Planner', 'Rubric Builder', 'Projects and personal assistants', 'No Agent']);
    const header = button('Cost / turn').closest('th');
    expect(header?.getAttribute('aria-sort')).toBe('descending');
    button('Cost / turn').click();
    fixture.detectChanges();
    expect(names()[0]).toBe('Rubric Builder');
    expect(header?.getAttribute('aria-sort')).toBe('ascending');
  });

  it('opens one row at a time on its daily chart', async () => {
    await answer('2026-11', response());
    button('Rubric Builder').click();
    fixture.detectChanges();
    expect(button('Rubric Builder').getAttribute('aria-expanded')).toBe('true');
    expect(el.querySelector('#agent-spend-daily canvas')?.getAttribute('aria-label')).toContain('2026-11-01 to 2026-11-04');
    button('No Agent').click();
    fixture.detectChanges();
    expect(el.querySelectorAll('#agent-spend-daily')).toHaveLength(1);
    expect(button('Rubric Builder').getAttribute('aria-expanded')).toBe('false');
  });

  it('asks again for a new month and closes the open row', async () => {
    await answer('2026-11', response());
    button('Rubric Builder').click();
    ref.setInput('period', '2026-10');
    fixture.detectChanges();
    await answer('2026-10', response({ period: '2026-10', rows: [] }));
    expect(el.textContent).toContain('No model usage recorded for this month.');
    expect(el.querySelector('#agent-spend-daily')).toBeNull();
  });

  it('asks for nothing in the demo month', async () => {
    await answer('2026-11', response());
    ref.setInput('period', 'demo');
    fixture.detectChanges();
    expect(el.textContent).toContain('The demo month has no Agent figures');
    expect(names()).toEqual([]);
  });

  it('says when names could not be read', async () => {
    await answer('2026-11', response({ namesResolved: false, rows: [row({ kind: 'unresolved', name: null, ownerName: null })] }));
    expect(el.textContent).toContain('Agent names couldn’t be loaded');
    expect(names()).toEqual(['a1']);
  });

  it('offers a retry when the load fails', async () => {
    http.expectOne('/api/admin/costs/agents?period=2026-11').flush('no', { status: 500, statusText: 'Error' });
    await fixture.whenStable();
    fixture.detectChanges();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('couldn’t be loaded');
    button('Try again').click();
    fixture.detectChanges();
    await answer('2026-11', response());
    expect(names()).toHaveLength(4);
  });
});

describe('agent-spend.util', () => {
  it('puts a missing value last in both directions', () => {
    const rows = [small, row({})];
    for (const descending of [true, false]) {
      expect(sortRows(rows, { column: 'toolErrorRate', descending }).map(r => r.agentId)).toEqual(['a1', 'a2']);
    }
  });

  it('sorts by total waste', () => {
    expect(sortRows([small, row({})], { column: 'wastedUsd', descending: true }).map(r => r.agentId)).toEqual(['a1', 'a2']);
  });

  it('fills quiet days with zero, up to the last day anything ran', () => {
    expect(dailyPoints(row({}), response()).map(p => p.totalCost)).toEqual([0, 4, 0, 0]);
  });
});
