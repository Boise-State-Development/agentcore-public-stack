/**
 * Personal-assistant blueprints (docs/specs/personal-assistants.md §3). Mirrors
 * `apis/shared/personal_assistants/models.py`; the wire shape is camelCase.
 */

export type BlueprintScheduleRole = 'brief' | 'watch';
export type ScheduleCadence = 'daily' | 'weekday' | 'weekly' | 'interval';
export type IntervalUnit = 'minutes' | 'hours';

/** `"HH:MM"`, start inclusive, end exclusive; an end before the start crosses midnight. */
export interface BlueprintActiveHours {
  start: string;
  end: string;
}

export interface BlueprintSchedule {
  /**
   * Stable across drafts and versions; assigned by the server to a schedule saved
   * without one. Send it back unchanged: users' copies follow a schedule by its id.
   */
  id?: string | null;
  role: BlueprintScheduleRole;
  promptText: string;
  cadence: ScheduleCadence;
  hourLocal?: number | null;
  intervalValue?: number | null;
  intervalUnit?: IntervalUnit | null;
  /** 0 = Monday … 6 = Sunday; weekly only (Monday when unset). */
  weekday?: number | null;
  /** Local hours an interval schedule may run, in the user's time zone. */
  activeHours?: BlueprintActiveHours | null;
  includeHeld: boolean;
  /** USD a day; the server sends it as a string or a number. */
  maxCostPerDay?: string | number | null;
  actWithoutAsking: string[];
}

export interface BlueprintTools {
  required: string[];
  recommended: string[];
  forbidden: string[];
}

/**
 * A source tool that can carry an open loop, and the read call that checks one (PA.6b, §6.4).
 * `source` is the catalog id a loop's `ref.source` names; `readTool` is `source::toolName`
 * (or the source itself for a built-in). Publishing requires the read call to be read-only.
 */
export interface LoopSource {
  source: string;
  readTool: string;
}

/** The fields of a draft and of a published version. */
export interface BlueprintContent {
  name: string;
  emoji: string;
  description: string;
  instructions: string;
  aboutPrompt: string;
  modelId?: string | null;
  memoryTemplate: string;
  tools: BlueprintTools;
  /** Absent on a draft saved before PA.6b. */
  loopSources?: LoopSource[];
  schedules: BlueprintSchedule[];
  standingInstructions: string;
}

export interface Blueprint {
  blueprintId: string;
  name: string;
  emoji: string;
  status: 'draft' | 'published';
  latestVersion: number;
  roles: string[];
  draft: BlueprintContent;
  createdAt: string;
  updatedAt: string;
  publishedAt?: string | null;
  /** Users' assistants on each version, keyed by version number (`copiesV{n}`, §4.3). Zero counts are left out. */
  copies?: Record<string, number>;
}

export interface BlueprintIssue {
  code: string;
  field: string;
  message: string;
  blocking: boolean;
}

export interface BlueprintVersionSummary {
  version: number;
  name: string;
  modelId?: string | null;
  publishedAt: string;
  publishedByEmail?: string | null;
  /** Users' assistants currently on this version. */
  copies?: number;
}

export interface BlueprintVersion {
  blueprintId: string;
  version: number;
  content: BlueprintContent;
  publishedAt: string;
  publishedByEmail?: string | null;
}

/** How one role resolves on its own (§3.2). */
export interface RoleAssignmentView {
  roleId: string;
  roleLabel: string;
  priority: number;
  offeredBlueprintId?: string | null;
  shadowedBlueprintIds: string[];
}

/**
 * What publishing the draft would cost (§3.3): every assistant adopts the new version,
 * so each rewrites its cached prompt once. Estimated from the instructions at four
 * characters a token and the draft model's cache-write rate; `estimatedUsd` is absent
 * when the model has no price.
 */
export interface PublishPreview {
  copies: number;
  instructionTokens: number;
  modelId?: string | null;
  cacheWriteUsdPerMillion?: number | null;
  estimatedUsd?: number | null;
}

export interface BlueprintDetail {
  blueprint: Blueprint;
  issues: BlueprintIssue[];
  hasUnpublishedChanges: boolean;
  versions: BlueprintVersionSummary[];
  assignments: RoleAssignmentView[];
  publishPreview?: PublishPreview | null;
}

/** Users' assistants on any version of `blueprint`. */
export function copyCount(blueprint: Blueprint): number {
  return Object.values(blueprint.copies ?? {}).reduce((sum, n) => sum + Math.max(n, 0), 0);
}

/** "1 assistant" / "3 assistants". */
export function assistantsLabel(count: number): string {
  return count === 1 ? '1 assistant' : `${count} assistants`;
}

/** The publish preview as one sentence, or `null` when no assistant would be affected. */
export function publishPreviewText(preview: PublishPreview | null | undefined): string | null {
  if (!preview || preview.copies < 1) return null;
  const each = preview.copies === 1 ? 'will rewrite its' : 'will each rewrite their';
  const sentence = `${assistantsLabel(preview.copies)} ${each} cached prompt once`;
  if (preview.estimatedUsd == null) return `${sentence}.`;
  const usd = preview.estimatedUsd < 0.01 ? 'under $0.01' : `about $${preview.estimatedUsd.toFixed(2)}`;
  return `${sentence}, ${usd}.`;
}

export interface BlueprintListResponse {
  blueprints: Blueprint[];
  assignments: RoleAssignmentView[];
}

/** The body of a refused write: a message and, for a publish, the blocking findings. */
export interface BlueprintRefusal {
  detail: string;
  issues?: BlueprintIssue[];
}

/** Memory Space templates a blueprint can start a user's space from (`apis/shared/memory/templates.py`). */
export const MEMORY_TEMPLATE_OPTIONS: ReadonlyArray<{ id: string; label: string }> = [
  { id: 'chief-of-staff', label: 'Chief of Staff' },
  { id: 'blank', label: 'Blank Wiki' },
  { id: 'research-notebook', label: 'Research Notebook' },
];

export function emptyContent(): BlueprintContent {
  return {
    name: '',
    emoji: '',
    description: '',
    instructions: '',
    aboutPrompt: '',
    modelId: null,
    memoryTemplate: 'chief-of-staff',
    tools: { required: [], recommended: [], forbidden: [] },
    loopSources: [],
    schedules: [],
    standingInstructions: '',
  };
}

// ---- Tool lists ------------------------------------------------------------------------

/** The three tool lists of a blueprint (§3.1). */
export type ToolListName = keyof BlueprintTools;

export const TOOL_LISTS: ReadonlyArray<{ name: ToolListName; label: string }> = [
  { name: 'required', label: 'Required' },
  { name: 'recommended', label: 'Recommended' },
  { name: 'forbidden', label: 'Forbidden' },
];

/** The catalog id a ref names: `gmail::send` → `gmail`. */
export function refBase(ref: string): string {
  const at = ref.indexOf('::');
  return at === -1 ? ref : ref.slice(0, at);
}

/** One server tool's name in a scoped ref, or `null` for a whole tool or server. */
export function refToolName(ref: string): string | null {
  const at = ref.indexOf('::');
  return at === -1 ? null : ref.slice(at + 2) || null;
}

/**
 * Whether two refs can't sit in two lists together: the same ref, or one server where
 * either side is the whole server. Two different tools of one server don't collide, so a
 * blueprint can require a mail tool's read call and forbid its send. This is the overlap
 * the backend refuses (`materialize.is_forbidden`, `tool_redundant`); the UI only keeps
 * the admin from making it, and the save's check stays the verdict.
 */
export function refsCollide(a: string, b: string): boolean {
  if (refBase(a) !== refBase(b)) return false;
  return a === b || refToolName(a) === null || refToolName(b) === null;
}

/** The first other list holding a ref that collides with `ref`, or `null`. */
export function listHolding(
  ref: string,
  tools: BlueprintTools,
  except: ToolListName,
): ToolListName | null {
  for (const { name } of TOOL_LISTS) {
    if (name !== except && tools[name].some((held) => refsCollide(held, ref))) return name;
  }
  return null;
}

/**
 * The refs `list` holds after the tool selector reports `next`.
 *
 * The selector adds a server whole. When another list already holds some of that server's
 * tools, the whole server would collide with them, so it is added as its tools that no
 * other list holds instead (none of them: nothing is added). Every other ref is kept as the
 * selector reported it, in its order, so refs it never touched (one no longer in the
 * catalog included) stay exactly where they were.
 */
export function resolveListSelection(
  tools: BlueprintTools,
  list: ToolListName,
  next: Iterable<string>,
  serverTools: (toolId: string) => readonly string[],
): string[] {
  const before = new Set(tools[list]);
  const out: string[] = [];
  const push = (ref: string) => {
    if (!out.includes(ref)) out.push(ref);
  };
  for (const ref of next) {
    if (before.has(ref) || refToolName(ref) !== null || listHolding(ref, tools, list) === null) {
      push(ref);
      continue;
    }
    for (const name of serverTools(ref)) {
      const scoped = `${ref}::${name}`;
      if (listHolding(scoped, tools, list) === null) push(scoped);
    }
  }
  return out;
}

/** A schedule's `actWithoutAsking` entry: `{catalogId}/{toolName}` (proactive-trust §7.5). */
export function actEntry(source: string, toolName: string): string {
  return `${source}/${toolName}`;
}

/** An `actWithoutAsking` entry's two parts. */
export function parseActEntry(entry: string): { source: string; toolName: string } {
  const at = entry.indexOf('/');
  return at === -1 ? { source: entry, toolName: '' } : { source: entry.slice(0, at), toolName: entry.slice(at + 1) };
}
