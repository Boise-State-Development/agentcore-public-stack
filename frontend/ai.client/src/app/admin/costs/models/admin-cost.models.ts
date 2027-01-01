/**
 * TypeScript models for admin cost dashboard.
 * Mirrors backend Pydantic models from apis/app_api/admin/costs/models.py
 */

// ========== Model Breakdown ==========

export interface ModelBreakdownItem {
  cost: number;
  requests: number;
}

// ========== Top User Cost ==========

export interface TopUserCost {
  userId: string;
  totalCost: number;
  totalRequests: number;
  lastUpdated: string;

  // Optional enrichment fields
  email?: string;
  tierName?: string;
  quotaLimit?: number;
  quotaPercentage?: number;
}

// ========== System Cost Summary ==========

export interface SystemCostSummary {
  period: string; // "2025-01" or "2025-01-15"
  periodType: 'daily' | 'monthly';

  totalCost: number;
  totalRequests: number;
  activeUsers: number;

  totalInputTokens: number;
  totalOutputTokens: number;
  totalCacheSavings: number;

  modelBreakdown?: Record<string, ModelBreakdownItem>;
  lastUpdated: string;
}

// ========== Model Usage Summary ==========

/** One AWS service's cost for a period, as Cost Explorer reported it. */
export interface PlatformServiceCost {
  serviceName: string;
  cost: number;
  /**
   * `platform` — infrastructure this platform causes (ECS, AgentCore, NAT…).
   * `inference` — per-token model SKUs; reconciliation only, never summed
   *               into a total (our own ledger is the source for those).
   * `excluded`  — another team's resources in the same account, plus
   *               account-level charges no single application causes
   *               (Support, the Control Tower governance baseline).
   *               Returned rather than filtered so an operator can see what
   *               was held out of the total they are being shown.
   */
  category: 'platform' | 'inference' | 'excluded';
  /** Share of the PLATFORM subtotal, not of the grand total. */
  percentageOfPlatform: number;
}

/**
 * All-in platform cost for a period.
 *
 * Mirrors `PlatformCostSummary` in
 * backend/src/apis/app_api/admin/costs/models.py — a breaking change to
 * either needs both in the same PR.
 *
 * `inferenceCost` comes from our own per-user ledger; `platformCost` comes
 * from Cost Explorer. `ceInferenceCost` is Cost Explorer's own figure for the
 * model SKUs and exists ONLY to reconcile the two — it is never added to a
 * total, and a widening `reconciliationDeltaPercent` means our pricing tables
 * have drifted from what AWS actually charged.
 */
export interface PlatformCostSummary {
  period: string;
  /**
   * False when the daily sync has never run for this period — the feature is
   * opt-in per environment. Render an explanation, never a zero: "$0.00
   * platform cost" reads as "the infrastructure is free".
   */
  available: boolean;

  inferenceCost: number;
  platformCost: number;
  totalCost: number;
  excludedCost: number;

  platformSharePercent: number;

  activeUsers: number;
  costPerUser: number;
  inferenceCostPerUser: number;
  platformCostPerUser: number;

  ceInferenceCost: number;
  reconciliationDelta: number;
  reconciliationDeltaPercent: number;

  services: PlatformServiceCost[];

  /**
   * `deployment` — filtered to this stack's own resources via its `Project`
   * tag. `account` — the tag is not activated in the payer account, so these
   * figures cover everything in the account: a ceiling, not an attribution.
   * Always label which one the reader is looking at.
   */
  scope: 'deployment' | 'account';
  projectTag: string | null;

  partialMonth: boolean;
  coverageStart: string | null;
  coverageEnd: string | null;
  accountId: string | null;
  currency: string;
  syncedAt: string | null;
}

export interface ModelUsageSummary {
  modelId: string;
  modelName: string;
  provider: string;

  totalCost: number;
  totalRequests: number;
  uniqueUsers: number;
  avgCostPerRequest: number;

  totalInputTokens: number;
  totalOutputTokens: number;
}

// ========== Tier Usage Summary ==========

export interface TierUsageSummary {
  tierId: string;
  tierName: string;

  totalCost: number;
  totalUsers: number;
  usersAtLimit: number;
  usersWarned: number;
  avgUtilization: number;
}

// ========== Cost Trend ==========

export interface CostTrend {
  date: string;
  totalCost: number;
  totalRequests: number;
  activeUsers: number;
}

// ========== Admin Cost Dashboard ==========

export interface AdminCostDashboard {
  currentPeriod: SystemCostSummary;
  topUsers: TopUserCost[];
  modelUsage: ModelUsageSummary[];
  tierUsage?: TierUsageSummary[];
  dailyTrends?: CostTrend[];
}

// ========== Session Cost Anatomy ==========

/**
 * Derived prompt-cache status for one model call.
 * Null on rows persisted before the cache-observability feature.
 */
export type CacheStatus =
  | 'first_write'
  | 'hit'
  /**
   * Read a leading prefix segment, re-wrote the rest against a live cache
   * entry. Costs like a miss despite the nonzero read — this is the shape
   * that used to be reported as `hit` with zero waste.
   */
  | 'partial_miss'
  | 'miss_ttl_expired'
  | 'miss_avoidable'
  | 'uncached'
  /**
   * The call's usage was never reported, so its cache outcome was not
   * measured — today only an interrupted turn's cut generation, whose
   * terminal usage event never arrived. Deliberately not a classification:
   * the tokens on such a row are an attribution (see `usageEstimated`), and a
   * plausible-looking `first_write` derived from them would send a cache
   * investigation after a call nobody measured.
   */
  | 'estimated';

/** Prompt-cache prefix hashes for one model call. */
export interface PrefixFingerprints {
  toolConfigHash?: string | null;
  systemPromptHash?: string | null;
  historyHash?: string | null;
  messageCount?: number | null;
}

/** The agent's stable static prefix, split: system prompt vs tool schemas. */
export interface PrefixTokens {
  system: number;
  tools: number;
}

/**
 * One compaction decision recorded before a model call (numbers only).
 * `kind`: `applied` (restore-time slice ran), `checkpoint` (a new checkpoint
 * was cut after the previous turn), `forced` / `floor_unreachable` (the
 * scheduling policy). `summaryTokens` is the summary's size at that moment.
 */
export interface CompactionEvent {
  kind: string;
  checkpoint?: number | null;
  summaryTokens?: number | null;
  summarizedTurns?: number | null;
  retainedMessages?: number | null;
  truncatedToolResults?: number | null;
  inputTokens?: number | null;
  /**
   * Document lifecycle kinds (`document_stripped` / `document_rehydrated` /
   * `document_offload`): documents touched, their estimated token weight,
   * and — for an offload — the prompt-cache gap when it fired.
   */
  documents?: number | null;
  documentTokens?: number | null;
  cacheGapSeconds?: number | null;
  /** `document_offload` only: digest tokens the evicted documents became, and aged page slices. */
  digestTokens?: number | null;
  slices?: number | null;
  sliceTokens?: number | null;
}

/** `document_read` retrievals one model call requested. */
export interface DocumentReads {
  calls: number;
  pages: number;
  bytes: number;
}

/** One model call within a session's cost anatomy. */
export type TurnOutcome = 'completed' | 'paused' | 'error' | 'stopped' | 'interrupted';

export interface SessionCallRow {
  timestamp: string;
  messageId?: number | null;
  modelId?: string | null;

  inputTokens: number;
  outputTokens: number;
  cacheReadTokens: number;
  cacheWriteTokens: number;

  cost: number;
  cacheStatus?: CacheStatus | null;
  cacheGapSeconds?: number | null;
  /**
   * Seconds since the last call with the SAME prefix, present only when that
   * was an older call than the immediately previous one. Absent means the two
   * coincide; present explains a status that would otherwise look inconsistent
   * with `cacheGapSeconds` — e.g. a `miss_ttl_expired` sitting next to a short
   * gap, because an `@`-mention ran in between under a different prefix.
   */
  cachePrefixGapSeconds?: number | null;
  wastedUsd: number;
  /**
   * Present when this call's usage was estimated rather than reported by the
   * provider — an interrupted turn's cut generation. A field → method map
   * (`projection`, `native_count`, `chars_per_token`, `assumed_first_write`,
   * …), so the tokens and the cost on this row are never mistaken for a
   * measurement. Such a row's `cacheStatus` is `estimated` and its
   * `wastedUsd` is zero by construction.
   */
  usageEstimated?: Record<string, string> | null;
  /**
   * Which Agent ran this call, and whether that changed from the call before it (#756).
   *
   * An `@`-mention hands one turn to a different Agent, which genuinely re-writes the
   * prefix. On the row that is indistinguishable from the nondeterministic-ordering
   * regression the fingerprints exist to catch — both flip `toolConfigHash` and
   * `systemPromptHash` together — so this is what tells them apart.
   */
  turnAgentId?: string | null;
  agentSwitched?: boolean;
  /** Which build of inference-api served this call (release-ledger D1). */
  appVersion?: string | null;
  build?: string | null;
  /**
   * How this call's turn ended (release-ledger §5.1). Absent on rows written
   * before it shipped and on calls that are not a turn's.
   */
  outcome?: TurnOutcome | null;
  /** True only on the last row of a completed turn whose final call streamed no text. */
  emptyAnswer?: boolean;
  /**
   * This call ran on a different model than the call before it. A mid-conversation
   * model switch keeps the conversation, and each model has its own cache, so the first
   * call on the new model re-writes the prefix with unchanged fingerprints.
   */
  modelSwitched?: boolean;
  /** The compaction level the turn ran on; absent while the compaction settings are off. */
  compactionLevel?: string | null;
  prefixFingerprints?: PrefixFingerprints | null;
  /** Context ledger — absent on rows written before it shipped or with diagnostics off. */
  prefixTokens?: PrefixTokens | null;
  /** The conversation window's cumulative trimmed-message count at this call. */
  windowRemovedMessages?: number | null;
  /** Messages trimmed since the previous ledger-bearing call; > 0 means the prefix changed before this call. */
  windowTrimmed?: number | null;
  compactionEvents?: CompactionEvent[] | null;
  /**
   * Document context at this call (absent on rows written before it shipped).
   * `hasDocuments` + `documentDigests` classify the call: full document inline,
   * digest only, or neither. `documentTokens` is a heuristic (bytes/4, flat per
   * image), comparable across rows; `documentMime` is keyed by Bedrock's format
   * enum plus `image` — never a filename.
   */
  hasDocuments?: boolean | null;
  documentCount?: number | null;
  documentTokens?: number | null;
  documentDigests?: number | null;
  documentsAttached?: number | null;
  documentSlices?: number | null;
  documentSliceTokens?: number | null;
  documentMime?: Record<string, number> | null;
  documentReads?: DocumentReads | null;
}

/** Per-call cost anatomy for one session (admin cache-miss forensics). */
export interface SessionCostAnatomy {
  sessionId: string;
  calls: SessionCallRow[];

  totalCost: number;
  totalCacheReadTokens: number;
  totalCacheWriteTokens: number;
  avoidableMissCount: number;
  /**
   * Calls that hit a leading prefix segment and re-wrote the rest.
   * `partialMissUsd` is a subset of `wastedUsd`, never deducted from it.
   */
  partialMissCount: number;
  partialMissUsd: number;
  wastedUsd: number;
  /**
   * The subset of the two figures above that an Agent switch explains (#756).
   *
   * A *split*, never a deduction — the totals still carry every dollar spent, because
   * hiding what `@`-mentions cost would understate a feature worth measuring. Subtract
   * for unexplained waste, which is the number a prefix-stability regression moves.
   */
  agentSwitchMissCount: number;
  agentSwitchUsd: number;
  /**
   * The subset a model switch explains, excluding calls already counted as an Agent
   * switch, so the two pairs never overlap and both can be subtracted.
   */
  modelSwitchMissCount: number;
  modelSwitchUsd: number;
  /** cacheRead / (cacheRead + cacheWrite); null until any cache activity. */
  cacheEfficiency: number | null;
}

/**
 * One conversation in the "most expensive sessions" list.
 *
 * ⚠️ `totalCost` is the session's **lifetime** cost, not its cost within the
 * requested period — a runaway thread usually spans period boundaries, and
 * that whole-conversation number is the one support acts on. The period
 * selects which sessions are listed, not how their dollars are summed.
 */
export interface TopSessionCost {
  sessionId: string;
  userId: string;
  title?: string | null;
  totalCost: number;
  lastMessageAt?: string | null;
  createdAt?: string | null;
  messageCount?: number | null;
  lastContextTokens?: number | null;
  /** Prompt-cache waste booked to this session — a platform problem, not a heavy user. */
  partialMissCount?: number | null;
  partialMissUsd?: number | null;
  userPeriodCost?: number | null;
  shareOfUserPeriod?: number | null;
}

/** Most expensive conversations for a period, cost-sorted. */
export interface TopSessionsResponse {
  period: string;
  sessions: TopSessionCost[];
  /** How many top-cost users were fanned out over to build this list. */
  usersScanned: number;
  /** True when more users had period cost than were scanned. */
  truncated: boolean;
}

// ========== Content-free drill-down: user → conversations → profile ==========
//
// Nothing below carries user text or model-generated prose. The backend enforces
// that at the storage boundary (`apis.shared.observability.content_policy`) and
// walks its response models in a test; these interfaces mirror those models.

export type DiagnosisSeverity = 'high' | 'warn' | 'info';

/** One named finding from the backend's diagnosis rules. */
export interface SessionDiagnosis {
  code: string;
  severity: DiagnosisSeverity;
  headline: string;
  /** The numbers the rule compared and the threshold it compared them to. */
  evidence: Record<string, unknown>;
  suggestion: string;
  /** Repo-relative path of the spec or one-pager that argued the rule. */
  ref: string;
}

/**
 * One conversation in a user's content-free conversation list.
 *
 * `costKnown=false` means the cost aggregate was never written — the cost is
 * *unrecorded*, not zero. Optional counters are `null` on rows written before
 * they shipped, so the UI says "not tracked" rather than "0".
 */
export interface UserSessionSummary {
  sessionId: string;
  createdAt?: string | null;
  lastMessageAt?: string | null;
  status?: string | null;
  messageCount?: number | null;
  modelId?: string | null;
  enabledToolCount?: number | null;
  agentBound: boolean;
  lastContextTokens?: number | null;
  contextWindow?: number | null;
  /** lastContextTokens / contextWindow, 0..1, when both are known. */
  contextShare?: number | null;
  totalCost?: number | null;
  costKnown: boolean;
  shareOfUserPeriod?: number | null;
  cacheEfficiency?: number | null;
  wastedUsd?: number | null;
  partialMissUsd?: number | null;
  summarizedTurns?: number | null;
  summaryApproxTokens?: number | null;
  toolCallCount?: number | null;
  toolErrorCount?: number | null;
  compactionCount?: number | null;
  compactionAppliedCount?: number | null;
  compactionForcedCount?: number | null;
  compactionFloorUnreachableCount?: number | null;
  diagnosisCount: number;
  topDiagnosisSeverity?: DiagnosisSeverity | null;
}

export interface UserSessionsResponse {
  userId: string;
  /** The period the list was scoped to (YYYY-MM), or null for all time. */
  period?: string | null;
  /** The user's recorded cost for `period` — the denominator of each row's share. */
  userPeriodCost?: number | null;
  sessions: UserSessionSummary[];
  /** Rows before `limit` was applied. */
  total: number;
  /** Rows whose cost is unrecorded (listed, flagged, trailing under cost-sort). */
  unknownCostCount: number;
  /**
   * Soft-deleted conversations in the list (`status === 'deleted'`). Listed,
   * not hidden: a delete removes the row from the user's sidebar, not its cost
   * rows or its share of `userPeriodCost`.
   */
  deletedSessionCount?: number;
  deletedSessionCost?: number;
}

export type UserSessionsSort = 'cost' | 'recent' | 'context' | 'messages';

export interface UserSessionsRequestOptions {
  period?: string;
  allTime?: boolean;
  sort?: UserSessionsSort;
  limit?: number;
}

/** Per-session upload stats. Never filenames. */
export interface AttachmentProfile {
  count: number;
  totalBytes: number;
  byMime: Record<string, number>;
  /** Uploads with a ready DocumentDigest, and the rendered tokens they would cost in context. */
  digested?: number;
  digestTokens?: number;
}

/** One model call's context occupancy (input + cacheRead + cacheWrite). */
export interface ContextTrajectoryPoint {
  callIndex: number;
  timestamp: string;
  contextTokens: number;
  cacheStatus?: CacheStatus | null;
  modelId?: string | null;
  cost?: number | null;
  /** Per-call tool census when recorded: tool name → calls. */
  toolCalls?: Record<string, number> | null;
  /** Messages trimmed before this call, when the ledger recorded it. */
  windowTrimmed?: number | null;
  /** Kinds of compaction decision taken before this call. */
  compaction?: string[] | null;
}

export interface FingerprintChanges {
  systemPrompt: number;
  toolConfig: number;
  /** The subset of the two figures above that an Agent switch explains. */
  explainedByAgentSwitch: number;
}

export interface ToolCensusEntry {
  calls: number;
  errors: number;
  /**
   * Weight (release-ledger D4), summed over the session. `null` when no row
   * carried it (written before it shipped), which means "not measured", not 0.
   * `resultChars` counts text and JSON characters, plus 1,500 per image.
   */
  resultChars?: number | null;
  inputChars?: number | null;
  /** Strands' measured execution time over the `timedCalls` that reported one. */
  durationMs?: number | null;
  timedCalls?: number | null;
}

/** Which optional signals this session actually has ("not tracked" vs "0"). */
export interface DataCoverage {
  toolCensus: boolean;
  compactionCount: boolean;
  fingerprints: boolean;
  cost: boolean;
  prefixTokens?: boolean;
  windowTrim?: boolean;
  compactionEvents?: boolean;
  documents?: boolean;
  /** Any thumbs row, or a session rollup written while diagnostics were on. */
  feedback?: boolean;
}

/** Thumbs on one bucket of calls — counts, never content. */
export interface FeedbackCounts {
  up: number;
  down: number;
}

/** Turn classes from the document-context offload spec §6.1. */
export type TurnClass = 'full' | 'digestOnly' | 'retrieved' | 'none';

/**
 * The outcome signal joined to the cost rows. `byTurnClass` is null when no
 * cost row carries the turn-class fields (they arrive with offload PR-1);
 * that is "not tracked", not zero. `unjoined` thumbs have no cost row.
 */
export interface FeedbackProfile {
  up: number;
  down: number;
  byTurnClass?: Record<TurnClass, FeedbackCounts> | null;
  /**
   * Down-thumb reason codes, `{code: count}` over the closed set. The same
   * split the fleet view reports, for the one conversation drilled into.
   * A code, never free text.
   */
  reasons?: Record<string, number>;
  unjoined?: number;
  /** Down-thumbs followed by a retry-with-correction, and what the rework cost. */
  retried?: number;
  reworkUsd?: number | null;
  /** Implicit signals as messages touched per kind; null when none. Never summed with thumbs. */
  implicit?: { copied: number; continued: number } | null;
  /** Judged down-thumbs (eval sampling): counts and means only; null when none judged. */
  evaluations?: {
    judged: number;
    byEvaluator: Record<string, { n: number; mean: number }>;
    toolFailuresReported: number;
    toolFailuresCorroborated: number;
  } | null;
}

/** The content-free diagnostic profile of one conversation. */
export interface SessionProfile {
  sessionId: string;
  userId?: string | null;
  session: UserSessionSummary;
  callCount: number;
  peakContextTokens?: number | null;
  /** The trigger the conversation last ran under, or the deployment's own when unrecorded. */
  compactionThreshold: number;
  /** `sooner`, `standard` or `later`; absent while the compaction settings are off. */
  compactionLevel?: string | null;
  /** Whose choice the level was: `builtin`, `admin` or `user`. */
  compactionLevelSource?: string | null;
  writeReadRatio?: number | null;
  attachments: AttachmentProfile;
  contextTrajectory: ContextTrajectoryPoint[];
  modelMix: Record<string, number>;
  fingerprintChanges: FingerprintChanges;
  toolCensus: Record<string, ToolCensusEntry>;
  enabledToolIds: string[];
  diagnoses: SessionDiagnosis[];
  dataCoverage: DataCoverage;
  /** Latest recorded static prefix split (system prompt vs tool schemas). */
  prefixTokens?: PrefixTokens | null;
  /** Calls preceded by a window trim, and the messages the window has removed in total. */
  windowTrimCalls?: number;
  windowRemovedMessages?: number | null;
  /** Compaction decisions by kind across the session's calls. */
  compactionEventCounts?: Record<string, number>;
  /** The summary's token size at the most recent compaction decision. */
  lastSummaryTokens?: number | null;
  /** Thumbs up/down joined to the cost rows by (sessionId, messageId). */
  feedback?: FeedbackProfile;
  /**
   * Document lifecycle across the session's calls: calls that ran with the
   * full document inline vs. a digest only, the largest estimated document
   * footprint seen, and what `document_read` pulled back in total.
   */
  fullDocumentCalls?: number;
  digestOnlyCalls?: number;
  peakDocumentTokens?: number | null;
  documentReadCalls?: number;
  documentReadPages?: number;
}

// ========== API Request Options ==========

export interface DashboardRequestOptions {
  period?: string;
  topUsersLimit?: number;
  includeTrends?: boolean;
}

export interface TopUsersRequestOptions {
  period?: string;
  limit?: number;
  minCost?: number;
  tierId?: string;
}

export interface TopSessionsRequestOptions {
  period?: string;
  limit?: number;
  usersToScan?: number;
  minCost?: number;
}

export interface TrendsRequestOptions {
  startDate: string;
  endDate: string;
}

export interface ExportRequestOptions {
  period?: string;
  format: 'csv' | 'json';
}
