/**
 * The `/assistant` wire shapes (docs/specs/personal-assistants.md §4.4, §5.2, §7). app-api's
 * Pydantic models (`apis/shared/personal_assistants/models.py`) define them; these match.
 */

/** The caller's copy. Never its materialized instructions. */
export interface PersonalAssistant {
  assistantId: string;
  blueprintId: string;
  blueprintVersion: number;
  name: string;
  emoji: string;
  description: string;
  aboutUser: string;
  /** The question its blueprint asks about the user (§8.1); empty from a server that predates it. */
  aboutPrompt?: string;
  /** The user's own picks, in their order. Required tools are never among them. */
  sources: string[];
  requiredTools: string[];
  modelId?: string | null;
  /** The assistant's Memory Space, absent while Memory Spaces are off. */
  personalSpaceId?: string | null;
  createdAt: string;
  updatedAt: string;
}

/** One of a blueprint version's schedules as a client shows it (§7). */
export interface BlueprintScheduleSummary {
  id?: string | null;
  role: string;
  label: string;
  cadence: string;
  hourLocal?: number | null;
  weekday?: number | null;
  intervalValue?: number | null;
  intervalUnit?: string | null;
  activeHours?: { start: string; end: string } | null;
}

/** The blueprint the one-assistant rule offers the caller (§3.2). */
export interface AssistantOffer {
  blueprintId: string;
  version: number;
  name: string;
  emoji: string;
  description: string;
  aboutPrompt: string;
  modelId?: string | null;
  requiredTools: string[];
  recommendedTools: string[];
  forbiddenTools: string[];
  /** What setup will make; empty while scheduled runs can't make them. */
  schedules?: BlueprintScheduleSummary[];
}

/** Shown once after the copy adopted a new version (§4.3). */
export interface AdoptionNotice {
  fromVersion: number;
  toVersion: number;
  removedSources: string[];
  at?: string | null;
}

export interface SourceSignIn {
  providerId: string;
  toolIds: string[];
}

export interface AssistantAccess {
  modelAvailable: boolean;
  unavailableTools: string[];
  signIns?: SourceSignIn[];
}

export interface AssistantSchedule {
  scheduleId: string;
  label: string;
  role?: string | null;
  cadence: string;
  hourLocal?: number | null;
  intervalValue?: number | null;
  intervalUnit?: string | null;
  timezone: string;
  state: string;
  nextRunAt?: string | null;
  /** The user edited the prompt or standing instructions; a new version leaves them. */
  customized: boolean;
  /** A new version can still change it; false once the blueprint dropped it. */
  followsBlueprint: boolean;
}

/** `GET/POST/PATCH /assistant` and `POST /assistant/schedules`. */
export interface AssistantState {
  assistant?: PersonalAssistant | null;
  offer?: AssistantOffer | null;
  notice?: AdoptionNotice | null;
  access?: AssistantAccess | null;
  schedules?: AssistantSchedule[];
  /** False means the schedules exist but scheduled runs aren't on yet; absent means unknown or no schedules. */
  scheduledRunsEnabled?: boolean | null;
  /** The version's schedules the copy has none of, which can be added back (§7). */
  missingSchedules?: BlueprintScheduleSummary[];
}

export interface SourceServerTool {
  name: string;
  ref: string;
  description: string;
  required: boolean;
  recommended: boolean;
  selected: boolean;
}

/** One catalog tool the caller's role grants, minus what the blueprint forbids (§5.2). */
export interface SourceOption {
  toolId: string;
  displayName: string;
  description: string;
  category: string;
  requiresOauthProvider?: string | null;
  required: boolean;
  recommended: boolean;
  selected: boolean;
  /** False when one of the server's tools is forbidden: pick tool by tool. */
  wholeServer: boolean;
  serverTools: SourceServerTool[];
}

export interface AssistantSources {
  blueprintId: string;
  version: number;
  sources: SourceOption[];
  unavailableRequired: string[];
}

export interface AssistantSetupBody {
  blueprintId: string;
  name?: string;
  aboutUser: string;
  sources: string[];
  brief?: { hourLocal: number };
  timezone?: string;
}

export interface AssistantUpdateBody {
  name?: string;
  aboutUser?: string;
  sources?: string[];
  /** Go ahead with a sources change that leaves open loops with no way to be checked (§6.4). */
  confirmOpenLoops?: boolean;
}

/** An open loop a sources change would leave unchecked, from a `PATCH /assistant` 409. */
export interface DependentOpenLoop {
  id: string;
  text: string;
  source: string;
}

export const ABOUT_USER_MAX = 2000;

/** The hour the brief defaults to: the offer's brief schedule, else 7. */
export function defaultBriefHour(offer: AssistantOffer | null | undefined): number {
  const brief = offer?.schedules?.find(s => s.role === 'brief' && s.cadence !== 'interval');
  return brief?.hourLocal ?? 7;
}

/** "7:00 AM" for an hour of the day. */
export function hourLabel(hour: number): string {
  const suffix = hour < 12 ? 'AM' : 'PM';
  const twelve = hour % 12 === 0 ? 12 : hour % 12;
  return `${twelve}:00 ${suffix}`;
}

const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

/** When a schedule runs, in words: "Every day at 7:00 AM", "Every 30 minutes, 07:00–22:00". */
export function cadenceLabel(s: {
  cadence: string;
  hourLocal?: number | null;
  weekday?: number | null;
  intervalValue?: number | null;
  intervalUnit?: string | null;
  activeHours?: { start: string; end: string } | null;
}): string {
  if (s.cadence === 'interval') {
    const value = s.intervalValue ?? 1;
    const unit = s.intervalUnit === 'hours' ? (value === 1 ? 'hour' : 'hours') : value === 1 ? 'minute' : 'minutes';
    const every = value === 1 ? `Every ${unit}` : `Every ${value} ${unit}`;
    return s.activeHours ? `${every}, ${s.activeHours.start}–${s.activeHours.end}` : every;
  }
  const at = s.hourLocal != null ? ` at ${hourLabel(s.hourLocal)}` : '';
  if (s.cadence === 'weekly') {
    const day = s.weekday != null ? WEEKDAYS[s.weekday] ?? 'week' : 'week';
    return `Every ${day}${at}`;
  }
  if (s.cadence === 'weekday') return `Weekdays${at}`;
  return `Every day${at}`;
}

/** The browser's IANA time zone, or UTC when it can't say. */
export function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  } catch {
    return 'UTC';
  }
}

/**
 * The refs a Sources screen saves: each whole server ticked, else each ticked tool of it. Required
 * ones are left out (the server strips them anyway, and they are the blueprint's, not the user's).
 */
export function selectedRefs(options: SourceOption[], picked: ReadonlySet<string>): string[] {
  const refs: string[] = [];
  for (const option of options) {
    if (option.required) continue;
    if (option.wholeServer && picked.has(option.toolId)) {
      refs.push(option.toolId);
      continue;
    }
    for (const tool of option.serverTools) {
      if (!tool.required && picked.has(tool.ref)) refs.push(tool.ref);
    }
  }
  return refs;
}

/** What a Sources screen starts ticked: the copy's picks, or at setup the recommended ones. */
export function initialPicks(options: SourceOption[], mode: 'setup' | 'settings'): Set<string> {
  const picks = new Set<string>();
  const on = (o: { selected: boolean; recommended: boolean }) => (mode === 'setup' ? o.recommended : o.selected);
  for (const option of options) {
    if (option.required) continue;
    if (option.wholeServer && on(option)) {
      picks.add(option.toolId);
      continue;
    }
    for (const tool of option.serverTools) {
      if (!tool.required && on(tool)) picks.add(tool.ref);
    }
  }
  return picks;
}
