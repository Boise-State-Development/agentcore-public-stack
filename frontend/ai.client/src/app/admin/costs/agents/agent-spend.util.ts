import { TrendChartPoint } from '../components/cost-trends-chart.component';
import { AgentSpendResponse, AgentSpendRow } from '../models';

export type AgentSortColumn = 'cost' | 'turns' | 'costPerTurn' | 'wastedUsd' | 'wastePerTurn' | 'toolErrorRate';

export interface AgentSort {
  column: AgentSortColumn;
  descending: boolean;
}

/** Grouped rows sit under the Agents whatever the sort: they are remainders, not competitors. */
export function isSingleAgent(row: AgentSpendRow): boolean {
  return row.kind === 'agent' || row.kind === 'unresolved';
}

export function rowKey(row: AgentSpendRow): string {
  return row.agentId ?? row.kind;
}

export function rowName(row: AgentSpendRow): string {
  switch (row.kind) {
    case 'agent':
      return row.name || 'Untitled Agent';
    case 'deleted':
      return 'Deleted Agents';
    case 'unresolved':
      return row.agentId ?? 'Unknown Agent';
    case 'other':
      return row.agents === 1 ? '1 smaller Agent' : `${row.agents} smaller Agents`;
    case 'hidden':
      return 'Projects and personal assistants';
    case 'no_agent':
      return 'No Agent';
  }
}

/** The quiet second line: whose Agent it is, or what a grouped row holds. */
export function rowDetail(row: AgentSpendRow): string {
  switch (row.kind) {
    case 'agent':
      return row.ownerName ?? '';
    case 'unresolved':
      return '';
    case 'other':
      return 'Past the largest Agents listed above';
    case 'deleted':
      return `${row.agents.toLocaleString('en-US')} in total`;
    case 'hidden':
      return `${row.agents.toLocaleString('en-US')} in total, not listed by name`;
    case 'no_agent':
      return 'Plain chats, API keys, voice and background calls';
  }
}

function sortValue(row: AgentSpendRow, column: AgentSortColumn): number | null {
  if (column === 'cost') return row.cost;
  if (column === 'turns') return row.turns;
  if (column === 'wastedUsd') return row.wastedUsd;
  return row.kpis[column]?.value ?? null;
}

/** Agents by the chosen column, a missing value last either way, then the grouped rows as sent. */
export function sortRows(rows: readonly AgentSpendRow[], sort: AgentSort): AgentSpendRow[] {
  const agents = rows.filter(isSingleAgent).sort((a, b) => {
    const left = sortValue(a, sort.column);
    const right = sortValue(b, sort.column);
    if (left === null || right === null) {
      return left === right ? b.cost - a.cost : left === null ? 1 : -1;
    }
    return (sort.descending ? right - left : left - right) || b.cost - a.cost;
  });
  return [...agents, ...rows.filter(row => !isSingleAgent(row))];
}

/**
 * One row's days for the chart, from the 1st to the last day anything ran, with
 * a zero for a day this row did not run. Without them a quiet week would be
 * drawn as if the days either side of it were neighbours.
 */
export function dailyPoints(row: AgentSpendRow, response: AgentSpendResponse): TrendChartPoint[] {
  const lastDay = response.rows
    .flatMap(r => r.daily.map(d => d.date))
    .reduce((latest, date) => (date > latest ? date : latest), '');
  if (!lastDay) return [];
  const byDate = new Map(row.daily.map(d => [d.date, d]));
  return Array.from({ length: Number(lastDay.slice(8, 10)) }, (_, i) => {
    const date = `${response.period}-${String(i + 1).padStart(2, '0')}`;
    const day = byDate.get(date);
    return { date, totalCost: day?.cost ?? 0, totalRequests: day?.turns ?? 0 };
  });
}
