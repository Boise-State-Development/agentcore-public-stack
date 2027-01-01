import { LedgerKpi } from './release-ledger.models';

/**
 * What a row of the Agents tab covers. Only `agent` and `unresolved` are one
 * Agent; the others are groups, so the column adds up to the total.
 */
export type AgentSpendKind = 'agent' | 'deleted' | 'unresolved' | 'other' | 'hidden' | 'no_agent';

export interface AgentSpendDay {
  /** `YYYY-MM-DD`, UTC. Days with no calls are absent. */
  date: string;
  cost: number;
  turns: number;
}

export interface AgentSpendRow {
  kind: AgentSpendKind;
  agentId: string | null;
  name: string | null;
  ownerName: string | null;
  /** How many Agents the row covers; 0 for `no_agent`. */
  agents: number;
  turns: number;
  calls: number;
  cost: number;
  /** Given on every row, also where `wastePerTurn` is not. */
  wastedUsd: number;
  costShare: number | null;
  /** `costPerTurn`, `wastePerTurn`, `toolErrorRate`; a `null` value is not enough evidence, never zero. */
  kpis: Record<string, LedgerKpi>;
  daily: AgentSpendDay[];
}

/** `GET /admin/costs/agents?period=YYYY-MM`. */
export interface AgentSpendResponse {
  period: string;
  totalCost: number;
  /** False when Agent names could not be read: rows show ids and hidden Agents are not grouped. */
  namesResolved: boolean;
  rows: AgentSpendRow[];
}
