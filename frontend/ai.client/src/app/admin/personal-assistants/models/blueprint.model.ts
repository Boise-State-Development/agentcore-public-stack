/**
 * Personal-assistant blueprints (docs/specs/personal-assistants.md §3). Mirrors
 * `apis/shared/personal_assistants/models.py`; the wire shape is camelCase.
 */

export type BlueprintScheduleRole = 'brief' | 'watch';
export type ScheduleCadence = 'daily' | 'weekday' | 'weekly' | 'interval';
export type IntervalUnit = 'minutes' | 'hours';

export interface BlueprintSchedule {
  role: BlueprintScheduleRole;
  promptText: string;
  cadence: ScheduleCadence;
  hourLocal?: number | null;
  intervalValue?: number | null;
  intervalUnit?: IntervalUnit | null;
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

export interface BlueprintDetail {
  blueprint: Blueprint;
  issues: BlueprintIssue[];
  hasUnpublishedChanges: boolean;
  versions: BlueprintVersionSummary[];
  assignments: RoleAssignmentView[];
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
    schedules: [],
    standingInstructions: '',
  };
}
