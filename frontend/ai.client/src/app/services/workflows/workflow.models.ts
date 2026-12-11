/**
 * Saved workflows on the wire (docs/specs/workflow-designer.md §9.2, §20.3 "Built (PR-D.1)").
 * Shapes mirror app-api's `/workflows` routes and `apis.shared.workflows.sheet`. The SPA never
 * parses or writes the file: it reads and sends these.
 */

/** Names one workflow: the skill that carries it, and the file's name in it. */
export interface WorkflowRef {
  skillId: string;
  name: string;
}

/** One row of `GET /workflows`. `problem` is set, and the rest absent, when the file no longer parses. */
/**
 * What the caller may do with a workflow (§11.1): `owner` everything; `editor` (Can edit) also saves
 * its definition; `viewer` (Can use, or a role grant) opens, previews and starts it. Sharing and
 * deleting are the owner's.
 */
export type WorkflowPermission = 'owner' | 'editor' | 'viewer';

/** A person share's permission: Can use (`viewer`) or Can edit (`editor`). */
export type WorkflowSharePermission = 'viewer' | 'editor';

export interface WorkflowSummary extends WorkflowRef {
  skillName: string;
  title?: string;
  /** What a starter reads about it (#2787), plain text; absent for none. */
  description?: string;
  version?: number;
  stepCount?: number;
  isOwned: boolean;
  /** Absent from a server that predates sharing; read it with `permissionOf`. */
  permission?: WorkflowPermission;
  /** The owner's name, on a workflow a person shared with the caller. */
  sharedBy?: string;
  designerMade: boolean;
  problem?: string;
}

export interface WorkflowShareEntry {
  email: string;
  permission: WorkflowSharePermission;
}

/** Why the share dialog can't share one of a workflow's Agents: someone else's, a project's, or unreadable. */
export type WorkflowAgentShareBlock = 'not_yours' | 'project' | 'personal' | 'unavailable';

/**
 * One Agent a workflow uses, as its owner's share dialog shows it (workflow-designer §11.2): the
 * workflow's own (`runsIn`) and each Agent step's. `missing` and `skills` are on the owner's own
 * Agents only.
 */
export interface WorkflowAgentShare {
  agentId: string;
  /** Absent when the owner can't open the Agent either. */
  name?: string;
  emoji?: string;
  /** The Agent whose conversation the run opens in. */
  runsIn: boolean;
  /** The Agent steps it is, in table order. */
  steps: string[];
  /** The workflow's owner owns it, so the dialog can share it. */
  canShare: boolean;
  reason?: WorkflowAgentShareBlock;
  visibility?: 'PRIVATE' | 'SHARED' | 'PUBLIC';
  /** The workflow's people who can't use it yet. */
  missing: string[];
  /** Owner-authored skills that sharing it also lets people use, by name. */
  skills: string[];
}

/** `GET|POST|PATCH|DELETE /workflows/{skillId}/{name}/shares`. */
export interface WorkflowShares extends WorkflowRef {
  sharedWith: WorkflowShareEntry[];
  /** The caller owns it, so may add, change and remove people. */
  canManage: boolean;
  /** Owner only: every Agent the workflow uses (§11.2). Absent from a server that predates it. */
  agents?: WorkflowAgentShare[];
}

/** A workflow's permission for the caller, from the field or, on an older server, from `isOwned`. */
export function permissionOf(view: { isOwned: boolean; permission?: WorkflowPermission }): WorkflowPermission {
  return view.permission ?? (view.isOwned ? 'owner' : 'viewer');
}

/** Owner or Can edit: may save the workflow's definition. */
export function canEditWorkflow(view: { isOwned: boolean; permission?: WorkflowPermission }): boolean {
  return permissionOf(view) !== 'viewer';
}

/** Whether a run is held to the request: the lock is on and there is a request to hold to (#2822). */
export function locksRequest(workflow: { request?: string | null; requestLocked?: boolean | null }): boolean {
  return workflow.requestLocked === true && !!workflow.request?.trim();
}

/** How a permission reads in the UI. */
export function permissionLabel(permission: WorkflowPermission): string {
  return permission === 'owner' ? 'Owner' : permission === 'editor' ? 'Can edit' : 'Can use';
}

export interface WorkflowListResponse {
  workflows: WorkflowSummary[];
}

/** `none`, exactly `one`, or `any` files a run takes. */
export type WorkflowFilesRule = 'none' | 'one' | 'any';

/** A step's Agent as the caller sees it. There is no name when the caller can't use it. */
export interface WorkflowAgentView {
  canRun: boolean;
  name?: string;
  emoji?: string;
  imageUrl?: string;
  hasIcon: boolean;
  modelId?: string;
  inputPricePerMillionTokens?: number;
  publishedVersion?: number;
  /** The Agent's published version moved since the step recorded it (§10). */
  changed: boolean;
  /**
   * The caller owns the Agent, so their run uses its draft (§10). False on a pinned step: the
   * pin runs for everyone, its owner included (§23.2).
   */
  runsDraft: boolean;
}

/** Why a pinned version can't run (`PinView.reason`, §23.2). */
export type WorkflowPinRefusalReason = 'unpublished' | 'above_published' | 'never_published' | 'missing';

/**
 * An Agent step's pinned version as the rule judges it now (`PinView`, workflow-designer §23.3).
 * Present only while version pinning is on, on an Agent step that records a version and whose
 * Agent the caller can use. `offerVersion` is the Agent's current published version when it differs
 * from `version`: what Use version moves the step to.
 */
export interface WorkflowStepPin {
  version: number;
  canRun: boolean;
  reason?: WorkflowPinRefusalReason;
  offerVersion?: number;
}

/** Why the caller can't run a prompt step's model (`ModelView.reason`). */
export type WorkflowModelUnavailableReason = 'no_catalog_row' | 'no_access' | 'retired' | 'unsupported' | 'unavailable';

/**
 * A prompt step's model as the caller sees it (workflow-designer §21.3). `modelId` is the id the
 * step runs on, after retirement; `requestedModelId` is the file's, when that differs.
 */
export interface WorkflowModelView {
  canRun: boolean;
  modelId: string;
  requestedModelId?: string;
  name?: string;
  inputPricePerMillionTokens?: number;
  reason?: WorkflowModelUnavailableReason;
}

/**
 * `agent` (an Agent step), `prompt` (one model call, no Agent, §21.3) or `checklist` (one model
 * call per field set, no Agent, §22.3).
 */
export type WorkflowStepKind = 'agent' | 'prompt' | 'checklist';

/** Why a checklist step's field set can't run (`FieldSetView.reason`). */
export type WorkflowFieldSetUnavailableReason = 'missing' | 'unreadable';

/**
 * One field set a checklist step runs, as the workflow's skill holds it now (`FieldSetView`,
 * §22.3). `fieldCount` is how many fields its call asks for, which the estimate reads.
 */
export interface WorkflowFieldSetView {
  name: string;
  canRun: boolean;
  title?: string;
  version?: string;
  fieldCount?: number;
  reason?: WorkflowFieldSetUnavailableReason;
}

export interface WorkflowStepView {
  name: string;
  kind: string;
  /** Empty on a prompt or checklist step. */
  agentId: string;
  agentVersion?: number;
  /** A prompt or checklist step's model, as the file names it. */
  modelId?: string;
  /** `request`, `files`, then other steps' names. */
  reads: string[];
  /** Its own request; a checklist step's guidance. */
  request?: string;
  effectiveRequest: string;
  /** The step's worker. On a prompt or checklist step, its model in this shape (name, modelId, rate, canRun). */
  agent: WorkflowAgentView;
  /** A prompt or checklist step's model as the caller sees it. */
  model?: WorkflowModelView;
  /** A checklist step's field sets, in the order it runs them, each as the skill holds it now. */
  fieldSets?: WorkflowFieldSetView[];
  /** Model calls the step makes: one per field set on a checklist step, one on a prompt step. */
  calls?: number;
  /** The version the step runs for everyone, while version pinning is on (§23.3). */
  pin?: WorkflowStepPin;
}

export interface WorkflowResultView {
  mode: string;
  reads?: string[];
  steps: string[];
  instruction?: string;
}

export interface WorkflowView extends WorkflowRef {
  title: string;
  /** What a starter reads about the workflow (#2787), plain text; absent for none. */
  description?: string;
  version: number;
  files: WorkflowFilesRule;
  request?: string;
  /** Starters can't change the request (#2822); absent when they can. Holds a run only while `request` is set. */
  requestLocked?: boolean;
  steps: WorkflowStepView[];
  result: WorkflowResultView;
  /** The Agent the run's conversation uses (§11.2); absent for whatever conversation starts it. */
  agentId?: string;
  /** That Agent as the caller sees it. */
  agent?: WorkflowAgentView;
  fingerprint: string;
  isOwned: boolean;
  permission?: WorkflowPermission;
}

export type WorkflowSheetBlockerCode =
  | 'too_few_steps'
  | 'step_unavailable'
  | 'same_agent_twice'
  | 'reads_step'
  /** A prompt step while `PROMPT_STEPS_ENABLED` is off. */
  | 'prompt_steps_off'
  /** A prompt or checklist step on a model the caller can't run (`model.reason` says why). */
  | 'model_unavailable'
  /** A checklist step while `CHECKLIST_STEPS_ENABLED` is off. */
  | 'checklist_steps_off'
  /** A checklist step naming a set the skill no longer has, or one with a `list` field. */
  | 'field_set_unavailable'
  /** A pinned version the rule refuses (§23.2): its step's `pin` says why, and what Use version offers. */
  | 'agent_version_unavailable'
  /** The caller can't use the Agent the workflow runs in (§11.2). No step removal clears it. */
  | 'workflow_agent_unavailable';

/** The blockers a step carries that its removal clears: the run starts without it (§20.1). */
export const STEP_BLOCKER_CODES: ReadonlySet<WorkflowSheetBlockerCode> = new Set([
  'step_unavailable',
  'prompt_steps_off',
  'model_unavailable',
  'checklist_steps_off',
  'field_set_unavailable',
  'agent_version_unavailable',
]);

export interface WorkflowSheetBlocker {
  code: WorkflowSheetBlockerCode;
  message: string;
  step?: string;
}

export interface WorkflowSheet {
  startable: boolean;
  blockers: WorkflowSheetBlocker[];
  /** A merged Result only (PR-D.5b): what the one merge turn will ask, the file's instruction or the default. */
  mergeInstruction?: string;
}

/** `GET`, `POST` and `PUT` on `/workflows` all answer with this. */
export interface WorkflowDocument {
  workflow: WorkflowView;
  sheet: WorkflowSheet;
  /** PUT only: false for `?validate=true` and for a save that changed nothing. */
  written?: boolean;
}

/** The body of `PUT /workflows/{skillId}/{name}`. `version` is the server's and is never sent. */
export interface WorkflowDefinition {
  title: string;
  /** One line of plain text, at most `MAX_WORKFLOW_DESCRIPTION_CHARS`; null or empty for none. */
  description?: string | null;
  files: WorkflowFilesRule;
  request?: string | null;
  /** Starters can't change the request (#2822); false or absent when they can. */
  requestLocked?: boolean;
  steps: {
    name: string;
    kind: string;
    /** Empty on a prompt or checklist step. */
    agentId: string;
    agentVersion?: number | null;
    /** A prompt or checklist step's model; absent on an Agent step. */
    modelId?: string | null;
    reads: string[];
    /** Its own request; a checklist step's guidance. */
    request?: string | null;
    /** A checklist step's field sets, in the order it runs them; absent on every other kind. */
    fieldSets?: string[];
  }[];
  result: { mode: string; reads?: string[] | null; instruction?: string | null };
  /** The Agent the run's conversation uses (§11.2); null or empty for none. */
  agentId?: string | null;
}

/** The saved workflow a run was started from, on its `WFRUN#` row (PR-D.2). */
export interface WorkflowRunSource extends WorkflowRef {
  title: string;
  fingerprint: string;
  version?: number;
  files?: WorkflowFilesRule;
  /** The run is held to the file's requests (#2822): approve ignores any request edit. */
  requestLocked?: boolean;
  /** Steps the starter took out before the run opened, with every step that read them. */
  removedSteps?: string[];
}
