/**
 * The designer's draft and the pure rules it is edited by (docs/specs/workflow-designer.md §4.1).
 *
 * A draft is the JSON the designer edits, plus a local key per step so a card keeps its identity
 * (and its focus) across a rename or a move. It is turned into a `PUT` body only when every step
 * has an Agent: Agent ids are per deployment, so a template's steps start with none and nothing
 * is saved until each is chosen.
 *
 * No coordinates anywhere. A step's stage is derived from what it reads (D2), and within a stage
 * steps keep their authored order.
 */

import {
  INPUT_READS,
  MAX_WORKFLOW_STEPS,
  WorkflowAgentView,
  WorkflowFieldSetView,
  WorkflowModelView,
  WorkflowDocument,
  WorkflowFiles,
  WorkflowResultMode,
  WorkflowStepPin,
  WorkflowView,
  WorkflowWrite,
} from './workflow.models';

export interface DraftStep {
  /** Local identity, never sent. */
  key: string;
  /** The step's name in the file, and what other steps' reads name. */
  name: string;
  /** Renamed after its Agent when one is picked (a blank step's placeholder name). */
  autoName: boolean;
  /**
   * `agent`; `prompt`, one model call over the run's files, with no Agent (workflow-designer
   * §21.3); or `checklist`, one model call per field set over the run's files (§22.3). A prompt or
   * checklist step names a model instead of an Agent.
   */
  kind: DraftStepKind;
  agentId: string | null;
  agentVersion: number | null;
  /** A prompt or checklist step's model; null on an Agent step, and on one with none chosen yet. */
  modelId: string | null;
  reads: string[];
  /** This step's own request; null takes the run's. A checklist step's guidance, never the run's request. */
  ownRequest: string | null;
  /** A checklist step's field sets from the workflow's skill, in the order it runs them; empty on every other kind. */
  fieldSets: string[];
}

export type DraftStepKind = 'agent' | 'prompt' | 'checklist';

/** A step that is model calls alone, with no Agent: a prompt step or a checklist step. */
export function isModelDraftStep(step: Pick<DraftStep, 'kind'>): boolean {
  return step.kind === 'prompt' || step.kind === 'checklist';
}

/** Field sets one checklist step may run (`MAX_CHECKLIST_FIELD_SETS` in the parser). */
export const MAX_CHECKLIST_FIELD_SETS = 16;

export interface WorkflowDraft {
  title: string;
  /** What a starter reads about it (#2787): one line of plain text; empty for none. */
  description: string;
  files: WorkflowFiles;
  request: string;
  /**
   * The card's "Lock the start" (#2822, #2863): starters can't change the request or chat before
   * Start. Holds a run only while `request` is set (`locksRequest`). Stored as `request_locked`.
   */
  requestLocked: boolean;
  steps: DraftStep[];
  result: { mode: WorkflowResultMode; reads: string[] | null; instruction: string | null };
  /** The Agent the run's conversation uses (§11.2); null for whatever conversation starts it. */
  agentId: string | null;
}

let keySeq = 0;
function nextKey(): string {
  keySeq += 1;
  return `s${keySeq}`;
}

/**
 * A new draft. Its title starts blank, and the designer saves nothing until it has one: the first save
 * makes the workflow's skill id and file name from the title, and neither changes after (#2861).
 */
export function blankDraft(title = ''): WorkflowDraft {
  return {
    title,
    description: '',
    files: 'any',
    request: '',
    requestLocked: false,
    steps: [],
    result: { mode: 'card', reads: null, instruction: null },
    agentId: null,
  };
}

/** The one template (§8.2): the worked example's shape, four reviewers and a result, no Agents yet. */
export const PROPOSAL_REVIEW_TEMPLATE = 'proposal-review';

export function templateDraft(template: string): WorkflowDraft | null {
  if (template !== PROPOSAL_REVIEW_TEMPLATE) return null;
  const step = (name: string): DraftStep => ({
    key: nextKey(),
    name,
    autoName: false,
    kind: 'agent',
    agentId: null,
    agentVersion: null,
    modelId: null,
    reads: [...INPUT_READS],
    ownRequest: null,
    fieldSets: [],
  });
  return {
    title: 'Proposal review',
    description: '',
    files: 'one',
    request: 'Review this proposal against the solicitation.',
    requestLocked: false,
    steps: [step('generalist'), step('colleague'), step('emotional_outsider'), step('fiscal_outsider')],
    result: { mode: 'card', reads: null, instruction: null },
    agentId: null,
  };
}

export function draftFrom(view: WorkflowView): WorkflowDraft {
  return {
    title: view.title,
    description: view.description ?? '',
    files: view.files,
    request: view.request ?? '',
    requestLocked: view.requestLocked === true,
    steps: view.steps.map((step) => {
      const kind: DraftStepKind = step.kind === 'prompt' || step.kind === 'checklist' ? step.kind : 'agent';
      const model = kind !== 'agent';
      return {
        key: nextKey(),
        name: step.name,
        autoName: false,
        kind,
        agentId: model ? null : step.agentId,
        agentVersion: step.agentVersion ?? null,
        // The file's model, never its retirement successor: a save writes back what it read.
        modelId: model ? (step.modelId ?? step.model?.requestedModelId ?? step.model?.modelId ?? null) : null,
        reads: [...step.reads],
        ownRequest: step.request ?? null,
        fieldSets: kind === 'checklist' ? (step.fieldSets ?? []).map((set) => set.name) : [],
      };
    }),
    result: {
      mode: view.result.mode === 'merge' ? 'merge' : 'card',
      reads: view.result.reads ? [...view.result.reads] : null,
      instruction: view.result.instruction ?? null,
    },
    agentId: view.agentId ?? null,
  };
}

/**
 * A draft from the server's answer to a save, keeping the keys of `previous` by step name, so the
 * selected card and its focus survive the save.
 */
export function rekeyed(fresh: WorkflowDraft, previous: WorkflowDraft): WorkflowDraft {
  const keys = new Map(previous.steps.map((s) => [s.name, s.key]));
  return { ...fresh, steps: fresh.steps.map((s) => ({ ...s, key: keys.get(s.name) ?? s.key })) };
}

/** Every step has its worker (an Agent, or a model step's model and sets), so the draft can be sent. */
export function isComplete(draft: WorkflowDraft): boolean {
  return draft.steps.every(hasWorker);
}

/**
 * The step names what runs it: an Agent, or a prompt step's model. A checklist step also needs a
 * field set, and reads the run's files: the format refuses one without either (§22.3).
 */
export function hasWorker(step: DraftStep): boolean {
  if (step.kind === 'checklist') return !!step.modelId && step.fieldSets.length > 0 && step.reads.includes('files');
  return step.kind === 'prompt' ? !!step.modelId : !!step.agentId;
}

/**
 * The `PUT` body. A step with no recorded version takes the Agent's published version as the
 * server last reported it (`agents`), which is "the version when the step was added" (D6).
 * Null while any step has no Agent.
 */
export function toWrite(
  draft: WorkflowDraft,
  agents: ReadonlyMap<string, WorkflowAgentView> = new Map(),
  expectedVersion?: number,
): WorkflowWrite | null {
  if (!isComplete(draft)) return null;
  const body: WorkflowWrite = {
    title: draft.title.trim() || 'Untitled workflow',
    description: oneLine(draft.description) || null,
    files: draft.files,
    request: draft.request.trim() ? draft.request : null,
    requestLocked: draft.requestLocked,
    steps: draft.steps.map((step) => {
      const request = step.ownRequest !== null && step.ownRequest.trim() ? step.ownRequest : null;
      if (step.kind === 'prompt') {
        // The model is the step's worker; the file writes it on the step's `Worker:` line.
        return { name: step.name, kind: 'prompt', agentId: '', modelId: step.modelId as string, reads: [...step.reads], request };
      }
      if (step.kind === 'checklist') {
        // The file writes the sets on the section's `Field sets:` line, and the request after it as guidance.
        return {
          name: step.name,
          kind: 'checklist',
          agentId: '',
          modelId: step.modelId as string,
          reads: [...step.reads],
          request,
          fieldSets: [...step.fieldSets],
        };
      }
      return {
        name: step.name,
        kind: 'agent',
        agentId: step.agentId as string,
        agentVersion: step.agentVersion ?? agents.get(step.agentId as string)?.publishedVersion ?? null,
        reads: [...step.reads],
        request,
      };
    }),
    result: {
      mode: draft.result.mode,
      reads: draft.result.reads,
      instruction: draft.result.instruction?.trim() ? draft.result.instruction : null,
    },
    agentId: draft.agentId,
  };
  if (expectedVersion !== undefined) body.expectedVersion = expectedVersion;
  return body;
}

/**
 * A description as the file holds it: one line, trimmed. The format's `description:` is a single
 * frontmatter line, so a pasted line break becomes a space rather than a refused save.
 */
export function oneLine(text: string): string {
  // Every separator the server's reader splits on (Python's `splitlines`), U+2028 from a pasted PDF included.
  return text.replace(/\s*[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]+\s*/g, ' ').trim();
}

/** Whether two drafts would save the same definition (the dirty check; keys are ignored). */
export function sameDraft(a: WorkflowDraft, b: WorkflowDraft): boolean {
  const strip = (d: WorkflowDraft) => ({
    title: d.title.trim(),
    description: oneLine(d.description),
    files: d.files,
    request: d.request.trim(),
    requestLocked: d.requestLocked,
    steps: d.steps.map((s) => ({
      name: s.name,
      kind: s.kind,
      agentId: isModelDraftStep(s) ? null : s.agentId,
      agentVersion: isModelDraftStep(s) ? null : s.agentVersion,
      modelId: isModelDraftStep(s) ? s.modelId : null,
      reads: [...s.reads].sort(),
      ownRequest: s.ownRequest?.trim() || null,
      // Authored order is what the step runs, so it is compared as is.
      fieldSets: s.kind === 'checklist' ? [...s.fieldSets] : [],
    })),
    result: { mode: d.result.mode, reads: d.result.reads, instruction: d.result.instruction?.trim() || null },
    agentId: d.agentId,
  });
  return JSON.stringify(strip(a)) === JSON.stringify(strip(b));
}

/**
 * Stages, each a list of step keys in authored order (D2): a step that reads no other step is in
 * stage 1, and one that reads another is in the stage after the latest one it reads. Reads the
 * format refuses (a cycle, a missing step) never reach here, but are read as no edge rather than
 * looping.
 */
export function stagesOf(steps: readonly DraftStep[]): string[][] {
  const byName = new Map(steps.map((step) => [step.name, step]));
  const depth = new Map<string, number>();
  const visiting = new Set<string>();
  const depthOf = (step: DraftStep): number => {
    const known = depth.get(step.key);
    if (known !== undefined) return known;
    if (visiting.has(step.key)) return 0;
    visiting.add(step.key);
    let d = 0;
    for (const read of step.reads) {
      const other = byName.get(read);
      if (other && other.key !== step.key) d = Math.max(d, depthOf(other) + 1);
    }
    visiting.delete(step.key);
    depth.set(step.key, d);
    return d;
  };
  const stages: string[][] = [];
  for (const step of steps) {
    const d = depthOf(step);
    while (stages.length <= d) stages.push([]);
    stages[d].push(step.key);
  }
  return stages.length ? stages : [[]];
}

/** The steps whose results `step` reads, by name. */
export function stepReads(step: DraftStep): string[] {
  return step.reads.filter((read) => !(INPUT_READS as readonly string[]).includes(read));
}

/**
 * Move a step up or down within its stage. Order across stages is untouched, because a stage is
 * not a place a step can be put (§4.3). Returns the same draft when the step is already at that end.
 */
export function moveStep(draft: WorkflowDraft, key: string, delta: -1 | 1): WorkflowDraft {
  const stage = stagesOf(draft.steps).find((keys) => keys.includes(key));
  if (!stage) return draft;
  const at = stage.indexOf(key);
  const neighbour = stage[at + delta];
  if (neighbour === undefined) return draft;
  const steps = [...draft.steps];
  const i = steps.findIndex((s) => s.key === key);
  const j = steps.findIndex((s) => s.key === neighbour);
  [steps[i], steps[j]] = [steps[j], steps[i]];
  return { ...draft, steps };
}

/**
 * A step name from a label, unique among `taken`. The same rule the server uses when it names a
 * step after an Agent (`step_name_for`); the name is an identifier in the JSON, not file syntax.
 */
export function stepNameFor(label: string, taken: readonly string[]): string {
  let base = label
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 40)
    .replace(/_+$/g, '');
  if (!base || !/^[a-z]/.test(base)) base = base ? `step_${base}` : 'step';
  if ((INPUT_READS as readonly string[]).includes(base)) base = `${base}_step`;
  const used = new Set(taken);
  let candidate = base;
  let n = 2;
  while (used.has(candidate)) {
    candidate = `${base}_${n}`;
    n += 1;
  }
  return candidate;
}

/**
 * A new Agent step, appended to stage `stage` (0-based), or null at the cap. In stage 1 it reads the
 * request and the files; in a later stage it also reads every step of the stage before, which is
 * what puts it there (§4.1), and the author unticks what it should not read. `stage` may be one
 * past the last stage, which starts a new one.
 */
export function addStep(draft: WorkflowDraft, stage = 0): { draft: WorkflowDraft; key: string } | null {
  if (draft.steps.length >= MAX_WORKFLOW_STEPS) return null;
  const stages = stagesOf(draft.steps);
  const at = Math.max(0, Math.min(stage, stages.length));
  const byKey = new Map(draft.steps.map((s) => [s.key, s.name]));
  const before = at > 0 ? (stages[at - 1] ?? []).map((k) => byKey.get(k)!) : [];
  const key = nextKey();
  const step: DraftStep = {
    key,
    name: stepNameFor('step', draft.steps.map((s) => s.name)),
    autoName: true,
    kind: 'agent',
    agentId: null,
    agentVersion: null,
    modelId: null,
    reads: [...INPUT_READS, ...before],
    ownRequest: null,
    fieldSets: [],
  };
  return { draft: { ...draft, steps: [...draft.steps, step] }, key };
}

/**
 * The steps that read `key`'s result, directly or through other steps, each with the step it
 * reads on the way there (null when it reads `key` itself). Any of them is a read `key` can't take,
 * because it would make a cycle, which the format refuses (§4.1).
 */
export function readersOf(steps: readonly DraftStep[], key: string): Map<string, string | null> {
  const target = steps.find((s) => s.key === key);
  const found = new Map<string, string | null>();
  if (!target) return found;
  let frontier = [target.name];
  while (frontier.length) {
    const next: string[] = [];
    for (const name of frontier) {
      for (const step of steps) {
        if (step.key === key || found.has(step.key) || !step.reads.includes(name)) continue;
        // A direct reader reads the target itself; one further on, through the step it reads.
        found.set(step.key, name === target.name ? null : name);
        next.push(step.name);
      }
    }
    frontier = next;
  }
  return found;
}

/** The steps the Result takes, by name, in step order: every step while `reads` is null. */
export function resultSteps(draft: WorkflowDraft): string[] {
  const reads = draft.result.reads;
  const names = draft.steps.map((s) => s.name);
  return reads === null ? names : names.filter((n) => reads.includes(n));
}

/**
 * Include or leave out one step's result. Every step ticked is stored as null, which the format
 * writes as no `Reads:` line (the result takes every step, steps added later included). The last
 * one can't be left out: the format refuses a result that reads no step.
 */
export function toggleResultRead(draft: WorkflowDraft, name: string): WorkflowDraft {
  const current = resultSteps(draft);
  const next = current.includes(name) ? current.filter((n) => n !== name) : [...current, name];
  if (!next.length) return draft;
  const ordered = draft.steps.map((s) => s.name).filter((n) => next.includes(n));
  const reads = ordered.length === draft.steps.length ? null : ordered;
  return { ...draft, result: { ...draft.result, reads } };
}

export function setResult(
  draft: WorkflowDraft,
  patch: Partial<Pick<WorkflowDraft['result'], 'mode' | 'instruction'>>,
): WorkflowDraft {
  return { ...draft, result: { ...draft.result, ...patch } };
}

/** Set the Agent the run's conversation uses (§11.2), or none. */
export function setWorkflowAgent(draft: WorkflowDraft, agentId: string | null): WorkflowDraft {
  return { ...draft, agentId: agentId || null };
}

/** Remove a step, and every read of it (other steps' and the result's). */
export function removeStep(draft: WorkflowDraft, key: string): WorkflowDraft {
  const gone = draft.steps.find((s) => s.key === key);
  if (!gone) return draft;
  const steps = draft.steps
    .filter((s) => s.key !== key)
    .map((s) => ({ ...s, reads: s.reads.filter((r) => r !== gone.name) }));
  // A result left reading nothing takes every step again: the format refuses one that reads none.
  const left = draft.result.reads?.filter((r) => r !== gone.name) ?? null;
  const reads = left && left.length ? left : null;
  return { ...draft, steps, result: { ...draft.result, reads } };
}

/**
 * Give a step its Agent. The version it recorded belongs to the old Agent, so it is cleared and
 * the save records the new one's. A step still on its placeholder name takes the Agent's, and
 * every read of the old name follows it.
 */
export function chooseAgent(draft: WorkflowDraft, key: string, agentId: string, agentName: string): WorkflowDraft {
  const step = draft.steps.find((s) => s.key === key);
  if (!step || isModelDraftStep(step) || step.agentId === agentId) return draft;
  const taken = draft.steps.filter((s) => s.key !== key).map((s) => s.name);
  const name = step.autoName ? stepNameFor(agentName, taken) : step.name;
  const rename = (read: string) => (read === step.name ? name : read);
  const steps = draft.steps.map((s) =>
    s.key === key
      ? { ...s, name, agentId, agentVersion: null }
      : { ...s, reads: s.reads.map(rename) },
  );
  const reads = draft.result.reads?.map(rename) ?? null;
  return { ...draft, steps, result: { ...draft.result, reads } };
}

/**
 * Make a step an Agent step, a prompt step (§21.3) or a checklist step (§22.3). Its reads and
 * request are kept; the worker of the old kind is cleared, so the step is complete again once the
 * new kind's is chosen. A prompt step's model carries over to a checklist step and back, since both
 * run on one. A checklist step always reads the run's files, so becoming one ticks them. A step
 * still on its placeholder name takes the new kind's placeholder.
 */
export function setStepKind(draft: WorkflowDraft, key: string, kind: DraftStepKind): WorkflowDraft {
  const step = draft.steps.find((s) => s.key === key);
  if (!step || step.kind === kind) return draft;
  const keepModel = isModelDraftStep(step) && kind !== 'agent';
  const reads = kind === 'checklist' && !step.reads.includes('files') ? [...step.reads, 'files'] : step.reads;
  const next: DraftStep = {
    ...step,
    kind,
    agentId: null,
    agentVersion: null,
    modelId: keepModel ? step.modelId : null,
    reads,
    fieldSets: kind === 'checklist' ? step.fieldSets : [],
  };
  const changed = { ...draft, steps: draft.steps.map((s) => (s.key === key ? next : s)) };
  // Still on its placeholder name: it takes the new kind's, and stays a placeholder.
  return step.autoName ? renamed(changed, key, kind === 'agent' ? 'step' : kind) : changed;
}

/** Give a prompt or checklist step its model. Its name stays: several such steps can share one model. */
export function choosePromptModel(draft: WorkflowDraft, key: string, modelId: string): WorkflowDraft {
  const step = draft.steps.find((s) => s.key === key);
  if (!step || !isModelDraftStep(step) || step.modelId === modelId) return draft;
  return { ...draft, steps: draft.steps.map((s) => (s.key === key ? { ...s, modelId } : s)) };
}

/**
 * Add a field set to a checklist step (at the end: authored order is the order it runs) or take it
 * off. Never past `MAX_CHECKLIST_FIELD_SETS`, and never twice, both of which the parser refuses.
 */
export function toggleFieldSet(draft: WorkflowDraft, key: string, name: string): WorkflowDraft {
  const step = draft.steps.find((s) => s.key === key);
  if (!step || step.kind !== 'checklist') return draft;
  const has = step.fieldSets.includes(name);
  if (!has && step.fieldSets.length >= MAX_CHECKLIST_FIELD_SETS) return draft;
  const fieldSets = has ? step.fieldSets.filter((n) => n !== name) : [...step.fieldSets, name];
  return { ...draft, steps: draft.steps.map((s) => (s.key === key ? { ...s, fieldSets } : s)) };
}

/** Move one of a checklist step's field sets up or down; the same draft at an end. */
export function moveFieldSet(draft: WorkflowDraft, key: string, name: string, delta: -1 | 1): WorkflowDraft {
  const step = draft.steps.find((s) => s.key === key);
  if (!step || step.kind !== 'checklist') return draft;
  const at = step.fieldSets.indexOf(name);
  const to = at + delta;
  if (at < 0 || to < 0 || to >= step.fieldSets.length) return draft;
  const fieldSets = [...step.fieldSets];
  [fieldSets[at], fieldSets[to]] = [fieldSets[to], fieldSets[at]];
  return { ...draft, steps: draft.steps.map((s) => (s.key === key ? { ...s, fieldSets } : s)) };
}

/**
 * Rename a step from a label the author typed, by the server's naming rule (`stepNameFor`), and
 * every read of the old name with it. The name is what other steps' reads and the Result name.
 */
export function renameStep(draft: WorkflowDraft, key: string, label: string): WorkflowDraft {
  const step = draft.steps.find((s) => s.key === key);
  if (!step || !label.trim()) return draft;
  const next = renamed(draft, key, label);
  return { ...next, steps: next.steps.map((s) => (s.key === key ? { ...s, autoName: false } : s)) };
}

function renamed(draft: WorkflowDraft, key: string, label: string): WorkflowDraft {
  const step = draft.steps.find((s) => s.key === key);
  if (!step) return draft;
  const taken = draft.steps.filter((s) => s.key !== key).map((s) => s.name);
  const name = stepNameFor(label, taken);
  if (name === step.name) return draft;
  const rename = (read: string) => (read === step.name ? name : read);
  const steps = draft.steps.map((s) => (s.key === key ? { ...s, name } : { ...s, reads: s.reads.map(rename) }));
  const reads = draft.result.reads?.map(rename) ?? null;
  return { ...draft, steps, result: { ...draft.result, reads } };
}

export function updateStep(draft: WorkflowDraft, key: string, patch: Partial<Pick<DraftStep, 'reads' | 'ownRequest'>>): WorkflowDraft {
  return { ...draft, steps: draft.steps.map((s) => (s.key === key ? { ...s, ...patch } : s)) };
}

/** Move an Agent step to another recorded version: Use version on a pinned step (§23.2). */
export function setAgentVersion(draft: WorkflowDraft, key: string, agentVersion: number): WorkflowDraft {
  return {
    ...draft,
    steps: draft.steps.map((s) => (s.key === key && !isModelDraftStep(s) && s.agentId ? { ...s, agentVersion } : s)),
  };
}

/**
 * Each pinned Agent step's pin as the server last judged it (§23.3), by step name, with the Agent
 * and version it judged, so a step whose Agent or version has moved since waits for the next preview.
 */
export function pinViews(document: WorkflowDocument | null): Map<string, { agentId: string; pin: WorkflowStepPin }> {
  const map = new Map<string, { agentId: string; pin: WorkflowStepPin }>();
  for (const step of document?.workflow.steps ?? []) {
    if (step.kind !== 'prompt' && step.kind !== 'checklist' && step.agentId && step.pin) {
      map.set(step.name, { agentId: step.agentId, pin: step.pin });
    }
  }
  return map;
}

/** Each Agent the server last described, by id, from a document. A prompt or checklist step has none. */
export function agentViews(document: WorkflowDocument | null): Map<string, WorkflowAgentView> {
  const map = new Map<string, WorkflowAgentView>();
  for (const step of document?.workflow.steps ?? []) {
    if (step.kind !== 'prompt' && step.kind !== 'checklist' && step.agentId) map.set(step.agentId, step.agent);
  }
  return map;
}

/** Each prompt or checklist step's model as the server last judged it for the caller, by the step's name. */
export function modelViews(document: WorkflowDocument | null): Map<string, WorkflowModelView> {
  const map = new Map<string, WorkflowModelView>();
  for (const step of document?.workflow.steps ?? []) {
    if ((step.kind === 'prompt' || step.kind === 'checklist') && step.model) map.set(step.name, step.model);
  }
  return map;
}

/**
 * Each field set the server last read for a checklist step, by set name: its title, its field
 * count, and whether it can run (§22.3). Keyed by name alone, since a set is one file in the skill
 * whichever step names it.
 */
export function fieldSetViews(document: WorkflowDocument | null): Map<string, WorkflowFieldSetView> {
  const map = new Map<string, WorkflowFieldSetView>();
  for (const step of document?.workflow.steps ?? []) {
    for (const set of step.fieldSets ?? []) map.set(set.name, set);
  }
  return map;
}
