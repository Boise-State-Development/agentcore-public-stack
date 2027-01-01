/**
 * Compaction settings: how soon a long conversation's earlier messages are summarized.
 * Mirrors `apis/app_api/admin/compaction/routes.py`.
 *
 * The backend resolves every number and validates every write; the SPA renders what it returns.
 */

export type CompactionLevel = 'sooner' | 'standard' | 'later';

/** Lowest trigger to highest. */
export const COMPACTION_LEVELS: readonly CompactionLevel[] = ['sooner', 'standard', 'later'];

/** An admin's numbers for one level. Null or absent: the deployment's own number runs. */
export interface CompactionLevelOverride {
  ceilingRatio?: number | null;
  ceilingCapTokens?: number | null;
}

/** An admin's numbers for every level. Null or absent: the deployment's own number runs. */
export interface CompactionSharedOverride {
  floorRatio?: number | null;
  hardCeilingRatio?: number | null;
  hardCeilingMultiplier?: number | null;
  protectedTurns?: number | null;
}

/** Whether users may take one conversation past a model's long-prompt price line (spec §3.11). */
export interface CompactionLongContext {
  userOptInEnabled: boolean;
  /** The latest trigger for such a conversation. Null: the built-in number runs. */
  ceilingCapTokens: number | null;
}

export interface CompactionSettings {
  defaultLevel: CompactionLevel;
  userChoiceEnabled: boolean;
  allowedLevels: CompactionLevel[];
  levels: Partial<Record<CompactionLevel, CompactionLevelOverride>>;
  shared: CompactionSharedOverride;
  longContext: CompactionLongContext;
  /** 0 when nothing is stored. Sent back on a write; a stale one is refused with a 409. */
  version: number;
  updatedAt: string | null;
  updatedBy: string | null;
}

export type CompactionSettingsUpdate = Omit<CompactionSettings, 'updatedAt' | 'updatedBy'>;

export interface CompactionThresholds {
  /** Prompt tokens at which a conversation is summarized. */
  ceiling: number;
  /** Tokens of recent history a summary keeps. */
  floor: number | null;
  /** Prompt tokens at which the summary is applied even while the cache is warm. */
  hardCeiling: number | null;
  /** The level was lowered to stay under the model's higher long-prompt price. */
  longContextCapped: boolean;
}

/** What a conversation past the price line does on a model with a long-context window. */
export interface CompactionLongContextPreview {
  contextWindow: number;
  ceiling: number;
  floor: number | null;
  hardCeiling: number | null;
  /** False when it still summarizes before the higher price starts, so the model doesn't offer it. */
  passesLine: boolean;
}

export interface CompactionModelPreview {
  modelId: string;
  modelName: string;
  contextWindow: number | null;
  levels: Record<CompactionLevel, CompactionThresholds>;
  /** Admin tab only, and only on a model with a long-context window. */
  longContext?: CompactionLongContextPreview | null;
}

export interface CompactionSettingsResponse {
  settings: CompactionSettings;
  /** Why the stored settings are being ignored, or null. */
  problem: string | null;
  /** False when compaction is off or in legacy mode: levels then have no effect. */
  levelsApply: boolean;
  /** The numbers in force, overrides applied. */
  levelValues: Record<CompactionLevel, { ceilingRatio: number; ceilingCapTokens: number }>;
  sharedValues: {
    floorRatio: number;
    hardCeilingRatio: number;
    hardCeilingMultiplier: number;
    protectedTurns: number;
  };
  /** The long-context cap in force, whether or not users may opt in. */
  longContextCapTokens: number;
  models: CompactionModelPreview[];
}
